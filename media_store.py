import os
import re
import logging
import tempfile
import requests

import db

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEDIA_CACHE_DIR = os.getenv("MEDIA_CACHE_DIR", os.path.join(BASE_DIR, "media_files"))

SAFE_IMAGE_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]+\.(jpg|jpeg|png|webp)$", re.IGNORECASE)
SAFE_YT_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{6,20}$")
VALID_POSTER_SIZES = ("w500", "w200", "w780", "w1280")
DOWNLOAD_TIMEOUT = 10


def ensure_media_dirs():
    for sub in ("posters", "logos", "yt", "profiles", "music"):
        os.makedirs(os.path.join(MEDIA_CACHE_DIR, sub), exist_ok=True)


def _guess_mimetype(filename):
    lower = filename.lower()
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith(".webp"):
        return "image/webp"
    return "image/jpeg"


def build_poster_cache_url(poster_path, size="w500"):
    if not poster_path:
        return None
    clean_name = str(poster_path).lstrip("/")
    if not SAFE_IMAGE_NAME_RE.match(clean_name):
        return None
    s = size if size in VALID_POSTER_SIZES else "w500"
    return f"/api/media/poster/{s}/{clean_name}"


def build_logo_cache_url(logo_path):
    if not logo_path:
        return None
    clean_name = str(logo_path).lstrip("/")
    if not SAFE_IMAGE_NAME_RE.match(clean_name):
        return None
    return f"/api/media/logo/{clean_name}"


def build_profile_cache_url(profile_path):
    if not profile_path:
        return None
    clean_name = str(profile_path).lstrip("/")
    if not SAFE_IMAGE_NAME_RE.match(clean_name):
        return None
    return f"/api/media/profile/{clean_name}"


def build_yt_thumb_cache_url(video_id):
    if not video_id or not SAFE_YT_ID_RE.match(str(video_id)):
        return None
    return f"/api/media/yt/{video_id}"


def build_music_artwork_cache_url(artwork_filename):
    if not artwork_filename:
        return None
    clean_name = str(artwork_filename).lstrip("/")
    if not SAFE_IMAGE_NAME_RE.match(clean_name):
        return None
    return f"/api/media/music/{clean_name}"


def _atomic_download(urls, dest_path):
    dest_dir = os.path.dirname(dest_path)
    os.makedirs(dest_dir, exist_ok=True)

    for url in urls:
        try:
            resp = requests.get(url, timeout=DOWNLOAD_TIMEOUT)
            if resp.status_code == 200 and resp.content:
                fd, tmp_path = tempfile.mkstemp(dir=dest_dir, suffix=".tmp")
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(resp.content)
                    os.replace(tmp_path, dest_path)
                except Exception:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                    raise
                return True
        except requests.exceptions.RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", "network_error")
            logger.warning("원격 이미지 다운로드 실패 (status=%s)", status)
    return False


def get_or_cache_poster(size, filename):
    if size not in VALID_POSTER_SIZES or not SAFE_IMAGE_NAME_RE.match(filename or ""):
        return None, None

    ensure_media_dirs()
    local_path = os.path.join(MEDIA_CACHE_DIR, "posters", f"{size}_{filename}")
    mime = _guess_mimetype(filename)

    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        db.record_api_metric("thumb", hit=True)
        return local_path, mime

    remote_url = f"https://image.tmdb.org/t/p/{size}/{filename}"
    db.record_api_metric("thumb", hit=False)
    if _atomic_download([remote_url], local_path):
        return local_path, mime
    return None, None


def get_or_cache_logo(filename):
    if not SAFE_IMAGE_NAME_RE.match(filename or ""):
        return None, None

    ensure_media_dirs()
    local_path = os.path.join(MEDIA_CACHE_DIR, "logos", filename)
    mime = _guess_mimetype(filename)

    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        db.record_api_metric("thumb", hit=True)
        return local_path, mime

    remote_url = f"https://image.tmdb.org/t/p/w92/{filename}"
    db.record_api_metric("thumb", hit=False)
    if _atomic_download([remote_url], local_path):
        return local_path, mime
    return None, None


def get_or_cache_profile(filename):
    if not SAFE_IMAGE_NAME_RE.match(filename or ""):
        return None, None

    ensure_media_dirs()
    local_path = os.path.join(MEDIA_CACHE_DIR, "profiles", filename)
    mime = _guess_mimetype(filename)

    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        db.record_api_metric("thumb", hit=True)
        return local_path, mime

    remote_url = f"https://image.tmdb.org/t/p/w185/{filename}"
    db.record_api_metric("thumb", hit=False)
    if _atomic_download([remote_url], local_path):
        return local_path, mime
    return None, None


def get_or_cache_yt_thumb(video_id):
    if not SAFE_YT_ID_RE.match(video_id or ""):
        return None, None

    ensure_media_dirs()
    local_path = os.path.join(MEDIA_CACHE_DIR, "yt", f"{video_id}.jpg")

    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        db.record_api_metric("thumb", hit=True)
        return local_path, "image/jpeg"

    urls = [
        f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg",
    ]
    db.record_api_metric("thumb", hit=False)
    if _atomic_download(urls, local_path):
        return local_path, "image/jpeg"
    return None, None


ALLOWED_MUSIC_ARTWORK_PREFIXES = (
    "https://is1-ssl.mzstatic.com/",
    "https://is2-ssl.mzstatic.com/",
    "https://is3-ssl.mzstatic.com/",
    "https://is4-ssl.mzstatic.com/",
    "https://is5-ssl.mzstatic.com/",
    "https://i.ytimg.com/",
    "https://img.youtube.com/",
    "https://image.tmdb.org/",
)


def get_or_cache_music_artwork(filename, remote_url=None):
    clean_name = str(filename or "").lstrip("/")
    if not SAFE_IMAGE_NAME_RE.match(clean_name):
        return None, None

    ensure_media_dirs()
    local_path = os.path.join(MEDIA_CACHE_DIR, "music", clean_name)
    mime = _guess_mimetype(clean_name)

    if os.path.isfile(local_path) and os.path.getsize(local_path) > 0:
        db.record_api_metric("thumb", hit=True)
        return local_path, mime

    target_url = (remote_url or db.get_music_artwork_remote_url(clean_name) or "").strip()
    if not target_url or not any(target_url.startswith(pref) for pref in ALLOWED_MUSIC_ARTWORK_PREFIXES):
        return None, None

    db.record_api_metric("thumb", hit=False)
    if _atomic_download([target_url], local_path):
        return local_path, mime
    return None, None


def get_media_storage_stats():
    ensure_media_dirs()
    files_count = 0
    total_bytes = 0
    by_kind = {"posters": 0, "logos": 0, "yt": 0, "profiles": 0, "music": 0}

    for sub in ("posters", "logos", "yt", "profiles", "music"):
        folder = os.path.join(MEDIA_CACHE_DIR, sub)
        if not os.path.isdir(folder):
            continue
        for entry in os.scandir(folder):
            if entry.is_file() and not entry.name.endswith(".tmp"):
                files_count += 1
                by_kind[sub] += 1
                try:
                    total_bytes += entry.stat().st_size
                except OSError:
                    pass

    return {
        "files_count": files_count,
        "by_kind": by_kind,
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
    }
