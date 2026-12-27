import os
import photos
from werkzeug.exceptions import HTTPException
import secrets
import hashlib
from datetime import date, datetime
from urllib.parse import urlsplit

from bson import ObjectId
from flask import Flask, abort, redirect, render_template, request
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import PyMongoError

from remote_mcp import remote

app = Flask(__name__)
app.register_blueprint(remote)
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024
uri = os.getenv("MONGODB_URI")
db = MongoClient(uri, serverSelectionTimeoutMS=5000)["management"]["food"] if uri else None


@app.get("/uptime")
def uptime():
    return {"ok": True}


@app.before_request
def protect():
    if request.blueprint == "remote" or request.endpoint in ("uptime", "static"):
        return
    auth = request.authorization
    password = os.getenv("FOOD_PASSWORD_SHA256", "")
    if not password or not auth or auth.type != "basic" or auth.username != "food" or not secrets.compare_digest(
        hashlib.sha256((auth.password or "").encode()).hexdigest(), password
    ):
        return "請登入", 401, {"WWW-Authenticate": 'Basic realm="Pantry"'}
    if request.method != "GET" and request.method != "HEAD":
        origin = request.headers.get("Origin", "")
        if request.path.startswith("/api/"):
            if not request.is_json or origin:
                abort(403)
        elif urlsplit(origin).netloc != request.host or urlsplit(origin).scheme != ("https" if os.getenv("RENDER") else request.scheme):
            abort(403)
    if db is None:
        return unavailable()


def unavailable(error=None):
    message = "尚未連上資料庫，請確認 Render 的 MONGODB_URI 與 MongoDB 網路設定。"
    if request.path.startswith("/api/"):
        return {"error": message}, 503
    return render_template("pantry.html", error=message), 503


app.register_error_handler(PyMongoError, unavailable)


@app.after_request
def headers(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: https://res.cloudinary.com https://drive.google.com https://*.googleusercontent.com; frame-ancestors 'none'; form-action 'self'"
    if request.endpoint == "remote.authorize":
        response.headers["Content-Security-Policy"] += " https://oauth-redirect.googleusercontent.com https://oauth-redirect-sandbox.googleusercontent.com https://oauth-redirect-test.googleusercontent.com"
        # Keep the Origin header on same-site form POSTs, but suppress it on redirects.
        response.headers["Referrer-Policy"] = "no-referrer" if 300 <= response.status_code < 400 else "same-origin"
    return response


def identity(value):
    if not ObjectId.is_valid(value):
        abort(404)
    return {"_id": ObjectId(value)}


def get_item(value):
    return db.find_one(identity(value)) or abort(404)


def fields(data):
    if not isinstance(data, dict):
        abort(400)
    result = {}
    for key, limit in (("name", 80), ("amount", 40), ("remarks", 500), ("exp_date", 10)):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > limit:
            abort(400)
        result[key] = value.strip()
        if not result[key] and key != "remarks":
            abort(400)
    try:
        result["exp_date"] = date.fromisoformat(result["exp_date"]).isoformat()
    except ValueError:
        abort(400)
    return result


@app.errorhandler(HTTPException)
def http_error(error):
    message = "上傳請求超過 12 MiB。" if error.code == 413 else error.description
    if request.path.startswith("/api/"):
        return {"error": message}, error.code
    return render_template("pantry.html", error=message), error.code


def cleanup(row):
    for old in row.get("pending_photos", []):
        photos.destroy(old)
        db.update_one({"_id": row["_id"]}, {"$pull": {"pending_photos": old}})


def save(data, item_id=None, photo=None):
    values = fields(data)
    previous = get_item(item_id) if item_id else {}
    if photo:
        values.update(photos.upload(photo.stream))
    try:
        if not item_id:
            values["upload_date"] = today().isoformat()
            db.insert_one(values)
            return values
        change = {"$set": values}
        query = identity(item_id)
        if photo:
            old = previous.get("cloudinary_id")
            query["cloudinary_id"] = old
            if old:
                change["$addToSet"] = {"pending_photos": old}
        row = db.find_one_and_update(query, change, return_document=ReturnDocument.AFTER)
    except PyMongoError:
        # A lost response may still mean the database committed the new photo.
        if photo and not db.find_one({"cloudinary_id": values["cloudinary_id"]}):
            photos.destroy(values["cloudinary_id"])
        raise
    if not row:
        if photo:
            photos.destroy(values["cloudinary_id"])
        abort(409, "紀錄已變更，請重新整理。")
    cleanup(row)
    return row


def delete_food(item_id):
    row = get_item(item_id)
    cleanup(row)
    photo_id = row.get("cloudinary_id")
    if photo_id:
        photos.destroy(photo_id)
    if not db.delete_one({**identity(item_id), "cloudinary_id": photo_id}).deleted_count:
        abort(409, "圖片已變更，請重新整理後確認。")


def today():
    from datetime import timezone, timedelta
    return datetime.now(timezone(timedelta(hours=8))).date()


def page_items(page, projection=None):
    return list(db.find({}, projection).sort([("exp_date", 1), ("_id", 1)]).skip(page * 8).limit(9))


@app.get("/")
@app.get("/management/<int:page>")
def inventory(page=0):
    rows = page_items(page)
    if page and not rows:
        return redirect("/")
    for row in rows[:8]:
        try:
            row["days"] = (date.fromisoformat(row["exp_date"]) - today()).days
        except (ValueError, TypeError, KeyError):
            row["days"] = None
    return render_template("pantry.html", rows=rows[:8], page=page, more=len(rows)>8)


@app.get("/edit/<item_id>")
@app.get("/upload")
def form(item_id=None):
    return render_template("pantry.html", editing=True, item=get_item(item_id) if item_id else {})


@app.post("/upload")
@app.post("/update/<item_id>")
def submit(item_id=None):
    save(request.form.to_dict(), item_id, request.files.get("food_img"))
    return redirect("/")


@app.post("/delete/<item_id>")
def remove(item_id):
    delete_food(item_id)
    return redirect("/")


def public_item(row):
    return {"id": str(row["_id"]), **{k: row.get(k, "") for k in ("name", "amount", "exp_date", "remarks")}}


@app.get("/api/food")
def listing():
    page = request.args.get("page", 0, type=int)
    if not 0 <= page <= 100000:
        abort(400)
    rows = page_items(page, {"img_link": 0})
    return {"items": [public_item(r) for r in rows[:8]], "more": len(rows) > 8}


@app.post("/api/food")
def create():
    return public_item(save(request.json)), 201


@app.put("/api/food/<item_id>")
def replace(item_id):
    return public_item(save(request.json, item_id))


@app.delete("/api/food/<item_id>")
def delete(item_id):
    if not isinstance(request.json, dict) or request.json.get("confirm") is not True:
        abort(400)
    delete_food(item_id)
    return {"deleted": item_id}
