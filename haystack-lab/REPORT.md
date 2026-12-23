# Lab 3 Report: Haystack File System

**Course:** 00304N — Distributed Processing  
**University:** Alexandria National University — College of Computing (Cyber Security Program)  
**Instructor:** Dr. Laurine Armeya  

---

## 1. Team Members

| Name | Student ID | Email Address |
| :--- | :--- | :--- |
| `[Student 1 Full Name]` | `[Student 1 ID]` | `[student1@anu.edu.eg]` |
| `[Student 2 Full Name]` | `[Student 2 ID]` | `[student2@anu.edu.eg]` |
| `[Student 3 Full Name]` | `[Student 3 ID]` | `[student3@anu.edu.eg]` |

---

## 2. System Design

### 2.1 Architectural Overview

Our implementation models Facebook's Haystack object storage architecture across **two networked machines** (**Computer A** and **Computer B**) connected over a local network, without relying on an external CDN (all client traffic enters directly through our web front end). We separate metadata management (the **Directory**) from binary photo storage (the **Photo Store**), and equip each store with its own independent **Redis** in-memory cache.

```
[ Client Browser ]
        |
        | HTTP (:8080)
        v
+-------------------------------------------------------------------+
| COMPUTER A (Front-End & Directory Node)                           |
|                                                                   |
|   +-----------------------------------------------------------+   |
|   | NGINX Reverse Proxy (:8080)                               |   |
|   |  - "/" , "/upload", "/photo/<id>"  --> 127.0.0.1:5000     |   |
|   |  - "/store/<vol>/<id>"             --> Computer_B_IP:5001 |   |
|   +--------------------+--------------------------+-----------+   |
|                        |                          |               |
|                        v                          | (Over LAN)    |
|   +------------------------------------+          |               |
|   | Directory Web Application (:5000)  |          |               |
|   +---------+-----------------+--------+          |               |
|             |                 |                   |               |
|    1. Check |        2. Miss  |                   |               |
|             v                 v                   |               |
|   +----------------+  +----------------+          |               |
|   | Metadata Cache |  | Metadata DB    |          |               |
|   | (Redis :6379)  |  | (MongoDB)      |          |               |
|   +----------------+  +----------------+          |               |
+---------------------------------------------------+---------------+
                                                    |
                                                    v
+-------------------------------------------------------------------+
| COMPUTER B (Photo Storage Node)                                   |
|                                                                   |
|   +-----------------------------------------------------------+   |
|   | Haystack Photo Storage Service (:5001)                    |   |
|   +-----------------+-------------------------+---------------+   |
|                     |                         |                   |
|            1. Check |                2. Miss  | (Single Seek)     |
|                     v                         v                   |
|           +------------------+      +-------------------------+   |
|           | Photo Cache      |      | Haystack Volume File    |   |
|           | (Redis :6379)    |      | (vol_1.haystack on disk)|   |
|           +------------------+      +-------------------------+   |
+-------------------------------------------------------------------+
```

### 2.2 Component Breakdown

1. **Web Front-End / Reverse Proxy (NGINX on Computer A, Port `8080`):**
   - Acts as the single entry point for all browser requests.
   - Routes application and directory requests (`/`, `/upload`, `/photo/<id>`, `/api/photos/<id>`) to the Directory Web Application on Computer A (`:5000`).
   - Routes object data requests (`/store/<volume_id>/<photo_id>`) directly across the network to the Photo Storage Service on Computer B (`<COMPUTER_B_IP>:5001`).

2. **Directory Store & Metadata Cache (Computer A):**
   - **Request-Handling / Directory App (Python & Flask, Port `5000`):** Handles upload coordination, resolves `photo_id` queries, and returns references (`/store/vol_1/<photo_id>`) to photo objects.
   - **Metadata Database (MongoDB, Port `27017`):** Persists structured metadata documents (`photo_id`, `filename`, `content_type`, `volume_id`, `offset`, `size`, `object_url`, and `created_at`) indexed uniquely on `photo_id`.
   - **Metadata In-Memory Cache (Redis, Port `6379`):** Stores serialized JSON metadata under `dir:photo:<photo_id>` with a configurable TTL (`300s`).

3. **Photo Object Store & Photo Cache (Computer B):**
   - **Photo Storage Service (Python & Flask, Port `5001`):** Exposes `POST`, `GET`, and `DELETE` on `/store/<volume_id>/<photo_id>`.
   - **Haystack Volume Store (`vol_1.haystack`):** Following the core principle of the Haystack paper, photos are not saved as individual files on the operating system filesystem. Instead, multiple photos ("needles") are appended sequentially into a single binary volume file (`vol_1.haystack`). Each needle has the binary structure:
     `[MAGIC (8B) | FLAGS (1B) | KEY_LEN (2B) | CTYPE_LEN (2B) | DATA_LEN (4B) | photo_id | content_type | image_bytes | CRC32 (4B)]`
     Computer B maintains an in-memory hash table mapping `photo_id -> (offset, size, content_type, deleted)`, rebuilt on startup by scanning needle headers. Reading an uncached photo requires **at most one disk `seek(offset)` and `read(size)`**, followed by CRC32 checksum verification.
   - **Photo In-Memory Cache (Redis, Port `6379`):** Caches raw binary image data and MIME type under `photo:<volume_id>:<photo_id>` in memory so repeated requests avoid disk I/O completely.

### 2.3 Request Workflows

- **Write (Upload):** The client posts an image to NGINX (`POST /upload`), which forwards it to the Directory App on Computer A. The Directory App assigns a unique `photo_id` and streams the payload to Computer B (`POST /store/vol_1/<photo_id>`). Computer B appends the needle to `vol_1.haystack`, updates its in-memory offset index, and returns `(offset, size)`. Computer A then inserts the metadata record and object reference (`/store/vol_1/<photo_id>`) into MongoDB.
- **Read (Cache Miss -> Cache Hit):**
  1. The client requests `/photo/<photo_id>` via NGINX. Computer A checks its Directory Redis cache; on a **MISS**, it queries MongoDB, populates Redis, and returns the page containing the object reference `/store/vol_1/<photo_id>`.
  2. The browser requests `/store/vol_1/<photo_id>` from NGINX, which proxies the request directly over the network to Computer B (`:5001`).
  3. Computer B checks its Photo Redis cache. On a **MISS**, it performs a single seek/read on `vol_1.haystack`, verifies the CRC32 checksum, stores the photo in Computer B's Redis cache, and returns the image.
  4. Subsequent client accesses to `/store/vol_1/<photo_id>` go through NGINX directly to Computer B and are served immediately from Computer B's in-memory Redis cache (**HIT**).
- **Delete:** Computer A instructs Computer B to delete the needle (`DELETE /store/vol_1/<photo_id>`). Computer B appends a lightweight tombstone record (`FLAG_DELETED = 1`), marks the in-memory index entry as deleted, and evicts the key from Photo Redis. Computer A removes the document from MongoDB and evicts the key from Directory Redis.

---

## 3. Design Considerations and Trade-Offs

1. **Packed Append-Only Volume File vs. One File per Photo:**
   - *Decision:* Pack photos as binary needles inside a single `vol_1.haystack` volume file with an in-memory offset map.
   - *Trade-off:* Eliminates filesystem directory/inode lookup overhead and ensures deterministic single-seek disk reads on cache misses, matching Facebook's Haystack design. The trade-off is that deletions use soft-delete tombstones, meaning disk space is not reclaimed immediately until offline volume compaction is performed.

2. **MongoDB vs. Cassandra for the Directory:**
   - *Decision:* Use MongoDB for the Directory metadata store.
   - *Trade-off:* MongoDB uses significantly less RAM on two-laptop deployments compared to Cassandra's JVM footprint while offering fast B-tree unique index lookups on `photo_id`. The trade-off is that Cassandra provides stronger multi-master write throughput across large multi-datacenter clusters, whereas a single-primary MongoDB setup prioritizes read/write simplicity and strong consistency at smaller scale.

3. **Cache-Aside (Lazy Population) vs. Write-Through Caching:**
   - *Decision:* Populate both Redis caches lazily on read misses (`Cache-Aside`) with a 300-second TTL rather than writing every uploaded photo directly into Redis.
   - *Trade-off:* Prevents newly uploaded photos that are rarely viewed from evicting popular ("hot") photos out of limited RAM. The cost is one initial cache miss on the very first read of a photo.

4. **Direct NGINX Routing for `/store/` vs. Application-Level Proxying:**
   - *Decision:* Configure NGINX on Computer A to proxy `/store/` directly to Computer B (`<COMPUTER_B_IP>:5001`) instead of streaming image bytes through Computer A's Python Flask process.
   - *Trade-off:* Reduces CPU/memory load on the Directory application and allows subsequent accesses using the object URL to hit Computer B's photo cache directly without touching the Directory database or cache. Requires Computer B's storage port (`5001`) to be reachable from Computer A over the LAN.

---

## 4. Greatest Challenges Experienced

1. **Cross-Host Networking, Firewall Rules, and Proxy Headers:**
   - Getting Computer A and Computer B to communicate reliably over Wi-Fi required binding Computer B's service to `0.0.0.0:5001`, opening inbound TCP ports (`8080` on Computer A and `5001` on Computer B) in Windows Defender Firewall, and fixing NGINX's `Host` header forwarding (`proxy_set_header Host $http_host;`) so HTTP redirects after photo uploads did not strip port `:8080`.

2. **Binary Needle Framing and Crash-Safe Index Recovery:**
   - Storing multiple variable-length images inside one binary file meant any off-by-one byte calculation would corrupt all subsequent needles. Using fixed big-endian `struct` headers (`>8sBHHI`), CRC32 checksums, and sequential header scanning on startup ensured accurate index reconstruction even across service restarts and deletions.

3. **Distinguishing Server-Side Redis Caching from Browser Caching:**
   - During testing, the web browser cached downloaded images locally in its own HTTP cache, preventing repeat requests from reaching NGINX and Computer B. Adding `Cache-Control: no-store` alongside custom `X-Directory-Cache` and `X-Photo-Cache` headers allowed us to verify and demonstrate real server-side Redis `MISS` -> `HIT` transitions accurately.
