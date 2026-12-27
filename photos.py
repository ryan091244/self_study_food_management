"""Pantry-owned Cloudinary images. Never derive deletion targets from URLs."""
import io
import os
import re
import secrets

import cloudinary.uploader
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.exceptions import BadGateway, BadRequest, ServiceUnavailable


def credentials():
    config = {key: os.getenv("CLOUDINARY_" + key.upper(), "").strip()
              for key in ("cloud_name", "api_key", "api_secret")}
    if not all(config.values()):
        raise ServiceUnavailable("尚未設定 Cloudinary 憑證。可先不附照片儲存。")
    return {**config, "timeout": 10, "secure": True}


def compress(stream):
    try:
        with Image.open(stream, formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > 20_000_000 or getattr(source, "is_animated", False):
                raise BadRequest("請選擇 2,000 萬像素以內的靜態圖片。")
            source.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(source)
            image = image.convert("RGBA" if image.has_transparency_data else "RGB")
            image.info.clear()
            output = io.BytesIO()
            image.save(output, "WEBP", quality=80, method=4)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        raise BadRequest("無法讀取照片，請使用有效的 JPEG、PNG 或 WebP。") from None


def upload(stream):
    options = credentials()
    content = compress(stream)
    public_id = "pantry/" + secrets.token_hex(16)
    try:
        result = cloudinary.uploader.upload(content, public_id=public_id, overwrite=False, **options)
        if result["public_id"] == public_id and result["secure_url"].startswith("https://res.cloudinary.com/"):
            return {"cloudinary_id": public_id, "img_link": result["secure_url"]}
    except Exception:
        pass
    raise BadGateway("照片上傳失敗，請確認 Cloudinary 設定後重試。")


def destroy(public_id):
    options = credentials()
    if not re.fullmatch(r"pantry/[0-9a-f]{32}", public_id):
        raise BadGateway("圖片識別碼異常，已停止刪除。")
    try:
        result = cloudinary.uploader.destroy(public_id, invalidate=True, **options)
        if result.get("result") in ("ok", "not found"):
            return
    except Exception:
        pass
    raise BadGateway("照片清除尚未完成，食物紀錄仍保留。請重新整理後再試。")
