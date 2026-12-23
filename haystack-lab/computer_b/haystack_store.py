import os
import struct
import threading
import zlib

# Binary needle layout inside the Haystack volume file:
# [MAGIC: 8s] [FLAGS: B] [KEY_LEN: H] [CTYPE_LEN: H] [DATA_LEN: I] [ key | content_type | data ] [CRC32: I]
MAGIC = b"HAYSTACK"
HEADER_FMT = ">8sBHHI"
HEADER_SIZE = struct.calcsize(HEADER_FMT)
FOOTER_FMT = ">I"
FOOTER_SIZE = struct.calcsize(FOOTER_FMT)

FLAG_ACTIVE = 0
FLAG_DELETED = 1


class HaystackVolumeStore:
    """
    Append-only volume store inspired by Facebook's Haystack paper.
    Packs multiple photos ('needles') into a single volume file on disk
    and keeps an in-memory index mapping photo_id -> (offset, size, flags)
    so each cache-miss read requires a single disk seek + read.
    """

    def __init__(self, data_dir: str, volume_id: str = "vol_1"):
        self.data_dir = data_dir
        self.volume_id = volume_id
        os.makedirs(self.data_dir, exist_ok=True)
        self.volume_path = os.path.join(self.data_dir, f"{self.volume_id}.haystack")
        self._lock = threading.Lock()
        # In-memory index: photo_id -> {"offset": int, "size": int, "content_type": str, "deleted": bool}
        self.index = {}
        self._load_or_init_volume()

    def _load_or_init_volume(self):
        if not os.path.exists(self.volume_path):
            with open(self.volume_path, "wb") as _:
                pass
            return

        # Scan the append-only volume sequentially on startup to rebuild the in-memory index
        with open(self.volume_path, "rb") as f:
            while True:
                offset = f.tell()
                header_bytes = f.read(HEADER_SIZE)
                if not header_bytes or len(header_bytes) < HEADER_SIZE:
                    break

                magic, flags, key_len, ctype_len, data_len = struct.unpack(HEADER_FMT, header_bytes)
                if magic != MAGIC:
                    raise ValueError(f"Corrupted volume header at offset {offset}")

                key_bytes = f.read(key_len)
                ctype_bytes = f.read(ctype_len)
                # Skip over image payload during startup scan for fast index reconstruction
                f.seek(data_len + FOOTER_SIZE, os.SEEK_CUR)

                photo_id = key_bytes.decode("utf-8")
                content_type = ctype_bytes.decode("utf-8")
                total_record_size = HEADER_SIZE + key_len + ctype_len + data_len + FOOTER_SIZE

                if flags == FLAG_DELETED:
                    if photo_id in self.index:
                        self.index[photo_id]["deleted"] = True
                else:
                    self.index[photo_id] = {
                        "offset": offset,
                        "size": total_record_size,
                        "data_len": data_len,
                        "content_type": content_type,
                        "deleted": False,
                    }

    def write_needle(self, photo_id: str, content_type: str, data: bytes) -> dict:
        key_bytes = photo_id.encode("utf-8")
        ctype_bytes = content_type.encode("utf-8")
        header = struct.pack(
            HEADER_FMT,
            MAGIC,
            FLAG_ACTIVE,
            len(key_bytes),
            len(ctype_bytes),
            len(data),
        )
        checksum = zlib.crc32(data) & 0xFFFFFFFF
        footer = struct.pack(FOOTER_FMT, checksum)
        record = header + key_bytes + ctype_bytes + data + footer

        with self._lock:
            with open(self.volume_path, "ab") as f:
                offset = f.tell()
                f.write(record)
                f.flush()

            entry = {
                "offset": offset,
                "size": len(record),
                "data_len": len(data),
                "content_type": content_type,
                "deleted": False,
            }
            self.index[photo_id] = entry
            return entry

    def read_needle(self, photo_id: str):
        with self._lock:
            entry = self.index.get(photo_id)
            if not entry or entry["deleted"]:
                return None

            offset = entry["offset"]
            size = entry["size"]

        # Single seek + single read from the Haystack volume file
        with open(self.volume_path, "rb") as f:
            f.seek(offset)
            raw = f.read(size)

        magic, flags, key_len, ctype_len, data_len = struct.unpack(HEADER_FMT, raw[:HEADER_SIZE])
        if magic != MAGIC or flags == FLAG_DELETED:
            return None

        payload_start = HEADER_SIZE + key_len + ctype_len
        payload_end = payload_start + data_len
        ctype = raw[HEADER_SIZE + key_len : payload_start].decode("utf-8")
        data = raw[payload_start:payload_end]
        (stored_crc,) = struct.unpack(FOOTER_FMT, raw[payload_end : payload_end + FOOTER_SIZE])

        if (zlib.crc32(data) & 0xFFFFFFFF) != stored_crc:
            raise ValueError(f"CRC mismatch when reading photo {photo_id}")

        return ctype, data

    def delete_needle(self, photo_id: str) -> bool:
        with self._lock:
            entry = self.index.get(photo_id)
            if not entry or entry["deleted"]:
                return False

            # Append a lightweight tombstone record and mark deleted in memory
            key_bytes = photo_id.encode("utf-8")
            ctype_bytes = entry["content_type"].encode("utf-8")
            header = struct.pack(HEADER_FMT, MAGIC, FLAG_DELETED, len(key_bytes), len(ctype_bytes), 0)
            footer = struct.pack(FOOTER_FMT, 0)

            with open(self.volume_path, "ab") as f:
                f.write(header + key_bytes + ctype_bytes + footer)
                f.flush()

            entry["deleted"] = True
            return True
