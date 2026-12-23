import os
from flask import Flask, Response, jsonify, request
import redis
from haystack_store import HaystackVolumeStore

app = Flask(__name__)

DATA_DIR = os.environ.get("STORAGE_DATA_DIR", os.path.join(os.path.dirname(__file__), "storage_data"))
REDIS_HOST = os.environ.get("PHOTO_REDIS_HOST", "127.0.0.1")
REDIS_PORT = int(os.environ.get("PHOTO_REDIS_PORT", "6379"))
CACHE_TTL = int(os.environ.get("PHOTO_CACHE_TTL", "300"))
PORT = int(os.environ.get("STORAGE_PORT", "5001"))

# Photo in-memory cache (Redis on Computer B)
photo_cache = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=0, decode_responses=False)

# Active Haystack volumes managed by Computer B
volumes = {}


def get_volume(volume_id: str) -> HaystackVolumeStore:
    if volume_id not in volumes:
        volumes[volume_id] = HaystackVolumeStore(DATA_DIR, volume_id)
    return volumes[volume_id]


def make_cache_key(volume_id: str, photo_id: str) -> str:
    return f"photo:{volume_id}:{photo_id}"


@app.route("/health", methods=["GET"])
def health():
    redis_ok = photo_cache.ping()
    return jsonify({"status": "ok", "node": "computer_b_photo_store", "redis": bool(redis_ok)})


@app.route("/store/<volume_id>/<photo_id>", methods=["POST"])
def write_photo(volume_id: str, photo_id: str):
    data = request.get_data()
    if not data:
        return jsonify({"error": "Empty photo payload"}), 400

    content_type = request.headers.get("Content-Type", "application/octet-stream")
    volume = get_volume(volume_id)
    meta = volume.write_needle(photo_id, content_type, data)

    print(
        f"[STORE WRITE] volume={volume_id} photo_id={photo_id} "
        f"offset={meta['offset']} size={meta['size']} bytes"
    )
    return jsonify(
        {
            "photo_id": photo_id,
            "volume_id": volume_id,
            "offset": meta["offset"],
            "size": meta["size"],
        }
    ), 201


@app.route("/store/<volume_id>/<photo_id>", methods=["GET"])
def read_photo(volume_id: str, photo_id: str):
    cache_key = make_cache_key(volume_id, photo_id)

    # 1. Check Haystack in-memory photo cache (Redis)
    cached = photo_cache.get(cache_key)
    if cached is not None:
        ctype_bytes, image_bytes = cached.split(b"\n", 1)
        content_type = ctype_bytes.decode("utf-8")
        print(f"[PHOTO CACHE HIT] volume={volume_id} photo_id={photo_id} (served from Redis)")
        resp = Response(image_bytes, mimetype=content_type)
        resp.headers["X-Photo-Cache"] = "HIT"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # 2. Cache miss -> single-seek read from Haystack volume file on disk
    volume = get_volume(volume_id)
    needle = volume.read_needle(photo_id)
    if needle is None:
        return jsonify({"error": "Photo not found"}), 404

    content_type, image_bytes = needle

    # Populate in-memory photo cache for subsequent accesses
    packed_value = content_type.encode("utf-8") + b"\n" + image_bytes
    photo_cache.setex(cache_key, CACHE_TTL, packed_value)

    print(f"[PHOTO CACHE MISS] volume={volume_id} photo_id={photo_id} (read from Haystack volume, cached in Redis)")
    resp = Response(image_bytes, mimetype=content_type)
    resp.headers["X-Photo-Cache"] = "MISS"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/store/<volume_id>/<photo_id>", methods=["DELETE"])
def delete_photo(volume_id: str, photo_id: str):
    volume = get_volume(volume_id)
    deleted = volume.delete_needle(photo_id)
    photo_cache.delete(make_cache_key(volume_id, photo_id))

    if not deleted:
        return jsonify({"error": "Photo not found"}), 404

    print(f"[STORE DELETE] volume={volume_id} photo_id={photo_id} (tombstone written, evicted from Redis)")
    return jsonify({"deleted": True, "photo_id": photo_id, "volume_id": volume_id})


if __name__ == "__main__":
    print(f"Starting Haystack Photo Storage Service (Computer B) on 0.0.0.0:{PORT}")
    print(f"Volume directory: {DATA_DIR} | Photo Cache Redis: {REDIS_HOST}:{REDIS_PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False)
