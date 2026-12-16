import os
import re
from datetime import datetime, timedelta, timezone
import jwt
from werkzeug.security import generate_password_hash, check_password_hash
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from dotenv import load_dotenv

load_dotenv()

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PLACEHOLDER_PREFIXES = ("your_", "복사한_", "발급받은_", "입력", "<", "replace", "change_this")
DEFAULT_FALLBACK_JWT_SECRET = "movie-rec-local-dev-jwt-secret-key-at-least-32-bytes"
TOKEN_EXPIRE_DAYS = 30


def get_google_client_id():
    raw = (os.getenv("GOOGLE_CLIENT_ID") or "").strip()
    if not raw or not raw.isascii():
        return ""
    lower = raw.lower()
    if any(lower.startswith(p) for p in PLACEHOLDER_PREFIXES):
        return ""
    if not lower.endswith(".apps.googleusercontent.com"):
        return ""
    return raw


def get_jwt_secret():
    raw = (os.getenv("JWT_SECRET_KEY") or "").strip()
    if not raw or any(raw.lower().startswith(p) for p in PLACEHOLDER_PREFIXES) or len(raw) < 32:
        return DEFAULT_FALLBACK_JWT_SECRET
    return raw


def validate_email_format(email):
    norm = (email or "").strip().lower()
    return bool(EMAIL_REGEX.match(norm))


def hash_password(plain_password):
    return generate_password_hash(plain_password)


def verify_password(password_hash, plain_password):
    if not password_hash or not plain_password:
        return False
    return check_password_hash(password_hash, plain_password)


def create_access_token(user):
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user["id"]),
        "email": user["email"],
        "name": user["display_name"],
        "iat": now,
        "exp": now + timedelta(days=TOKEN_EXPIRE_DAYS),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm="HS256")


def decode_access_token(token):
    if not token:
        return None
    try:
        return jwt.decode(token, get_jwt_secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def verify_google_credential(credential_jwt):
    client_id = get_google_client_id()
    if not client_id:
        raise ValueError("서버에 GOOGLE_CLIENT_ID가 설정되지 않았습니다.")

    info = id_token.verify_oauth2_token(
        credential_jwt,
        google_requests.Request(),
        client_id,
    )
    issuer = info.get("iss")
    if issuer not in ("accounts.google.com", "https://accounts.google.com"):
        raise ValueError("유효하지 않은 Google 토큰 발급자입니다.")
    if not info.get("email_verified"):
        raise ValueError("이메일 인증이 완료되지 않은 Google 계정입니다.")

    return {
        "google_sub": info["sub"],
        "email": info["email"].strip().lower(),
        "display_name": info.get("name") or info["email"].split("@")[0],
        "avatar_url": info.get("picture"),
    }


def serialize_public_user(user):
    if not user:
        return None
    return {
        "id": user["id"],
        "email": user["email"],
        "display_name": user["display_name"],
        "avatar_url": user.get("avatar_url"),
        "has_google": bool(user.get("google_sub")),
        "has_password": bool(user.get("password_hash")),
        "review_visibility_mode": user.get("review_visibility_mode") or "per_review",
    }
