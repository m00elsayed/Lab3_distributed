import json
import os
import uuid
from datetime import datetime, timezone

from flask import Flask, abort, jsonify, redirect, render_template, request, url_for
from pymongo import MongoClient
import redis
import requests

app = Flask(__name__)

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017/")
DIR_REDIS_HOST = os.environ.get("DIR_REDIS_HOST", "127.0.0.1")
DIR_REDIS_PORT = int(os.environ.get("DIR_REDIS_PORT", "6379"))
DIR_CACHE_TTL = int(os.environ.get("DIR_CACHE_TTL", "300"))

# Network address of Computer B's Photo Storage Service
COMPUTER_B_URL = os.environ.get("STORAGE_SERVICE_URL", "http://127.0.0.1:5001").rstrip("/")
DEFAULT_VOLUME = os.environ.get("DEFAULT_VOLUME", "vol_1")
PORT = int(os.environ.get("DIRECTORY_PORT", "5000"))

# Directory database (MongoDB on Computer A)
mongo_client = MongoClient(MONGO_URI)
db = mongo_client["haystack_directory"]
photos_col = db["photos"]
photos_col.create_index("photo_id", unique=True)

# Directory in-memory metadata cache (Redis on Computer A)
dir_cache = redis.Redis(host=DIR_REDIS_HOST, port=DIR_REDIS_PORT, db=0, decode_responses=True)


def make_dir_cache_key(photo_id: str) -> str:
    return f"dir:photo:{photo_id}"


def lookup_photo_metadata(photo_id: str):
    """
    Looks up photo metadata in the Directory cache (Redis) first.
    Falls back to the Directory database (MongoDB) on a cache miss.
    Returns (metadata_dict, cache_status_str) or (None, 'MISS').
    """
    cache_key = make_dir_cache_key(photo_id)
    cached_json = dir_cache.get(cache_key)
    if cached_json is not None:
        print(f"[DIRECTORY CACHE HIT] photo_id={photo_id} (served from Redis)")
        return json.loads(cached_json), "HIT"

    doc = photos_col.find_one({"photo_id": photo_id}, {"_id": 0})
    if doc is None:
        return None, "MISS"

    dir_cache.setex(cache_key, DIR_CACHE_TTL, json.dumps(doc))
    print(f"[DIRECTORY CACHE MISS] photo_id={photo_id} (fetched from MongoDB, cached in Redis)")
    return doc, "MISS"


@app.route("/health", methods=["GET"])
def health():
    mongo_client.admin.command("ping")
    redis_ok = dir_cache.ping()
    return jsonify(
        {
            "status": "ok",
            "node": "computer_a_directory",
            "mongodb": True,
            "redis": bool(redis_ok),
            "storage_target": COMPUTER_B_URL,
        }
    )


@app.route("/", methods=["GET"])
def index():
    photos = list(photos_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("index.html", photos=photos, storage_target=COMPUTER_B_URL)


@app.route("/upload", methods=["POST"])
def upload():
    file = request.files.get("photo")
    if not file or not file.filename:
        return "No photo selected", 400

    image_bytes = file.read()
    if not image_bytes:
        return "Uploaded file is empty", 400

    photo_id = uuid.uuid4().hex[:12]
    content_type = file.mimetype or "application/octet-stream"
    volume_id = DEFAULT_VOLUME

    # 1. Write photo object to Computer B's Haystack Photo Storage Service
    store_endpoint = f"{COMPUTER_B_URL}/store/{volume_id}/{photo_id}"
    resp = requests.post(
        store_endpoint,
        data=image_bytes,
        headers={"Content-Type": content_type},
        timeout=15,
    )
    if resp.status_code != 201:
        return f"Storage service error: {resp.text}", 502

    store_info = resp.json()

    # 2. Save object reference and metadata in the Directory database (MongoDB)
    # Using cache-aside: cache is populated on read so first access shows MISS -> HIT
    metadata = {
        "photo_id": photo_id,
        "filename": file.filename,
        "content_type": content_type,
        "volume_id": volume_id,
        "offset": store_info["offset"],
        "size": len(image_bytes),
        "object_url": f"/store/{volume_id}/{photo_id}",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    photos_col.insert_one(dict(metadata))

    print(
        f"[DIRECTORY WRITE] photo_id={photo_id} filename={file.filename} "
        f"ref={metadata['object_url']} offset={store_info['offset']}"
    )
    return redirect(url_for("view_photo", photo_id=photo_id))


@app.route("/photo/<photo_id>", methods=["GET"])
def view_photo(photo_id: str):
    metadata, dir_cache_status = lookup_photo_metadata(photo_id)
    if metadata is None:
        abort(404, description="Photo metadata not found in Directory")

    resp = app.make_response(
        render_template("photo.html", photo=metadata, dir_cache_status=dir_cache_status)
    )
    resp.headers["X-Directory-Cache"] = dir_cache_status
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/photos/<photo_id>", methods=["GET"])
def api_get_photo_reference(photo_id: str):
    metadata, dir_cache_status = lookup_photo_metadata(photo_id)
    if metadata is None:
        return jsonify({"error": "Photo not found in Directory"}), 404

    resp = jsonify({"metadata": metadata, "directory_cache": dir_cache_status})
    resp.headers["X-Directory-Cache"] = dir_cache_status
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/photo/<photo_id>/delete", methods=["POST"])
def delete_photo(photo_id: str):
    doc = photos_col.find_one({"photo_id": photo_id}, {"_id": 0})
    if doc is None:
        abort(404)

    volume_id = doc["volume_id"]
    store_endpoint = f"{COMPUTER_B_URL}/store/{volume_id}/{photo_id}"
    requests.delete(store_endpoint, timeout=10)

    photos_col.delete_one({"photo_id": photo_id})
    dir_cache.delete(make_dir_cache_key(photo_id))

    print(f"[DIRECTORY DELETE] photo_id={photo_id} removed from MongoDB and Redis")
    return redirect(url_for("index"))


if __name__ == "__main__":
    print(f"Starting Haystack Directory Service (Computer A) on 127.0.0.1:{PORT}")
    print(f"MongoDB: {MONGO_URI} | Directory Cache Redis: {DIR_REDIS_HOST}:{DIR_REDIS_PORT}")
    print(f"Remote Photo Storage Service (Computer B): {COMPUTER_B_URL}")
    app.run(host="0.0.0.0", port=PORT, debug=False)
