import os
import logging
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

import db
import auth
from tmdb_api_client import (
    get_tmdb_api_key,
    get_youtube_api_key,
    is_youtube_quota_available,
    get_genres,
    get_popular_movies,
    discover_movies,
    get_movie_trailer,
    search_youtube,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("movie-api")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOCS_DIR = os.path.join(BASE_DIR, "docs")

app = Flask(__name__, static_folder=DOCS_DIR, static_url_path="")
CORS(app, resources={r"/api/*": {"origins": "*"}})

_db_initialized = False


def ensure_db_ready():
    global _db_initialized
    if not _db_initialized:
        db.init_db()
        _db_initialized = True


@app.after_request
def apply_cors_and_pna_headers(response):
    """GitHub Pages(HTTPS) 및 Chrome Local Network Access 프리플라이트 요청을 허용합니다."""
    if request.path.startswith("/api/"):
        origin = request.headers.get("Origin", "*")
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Client-Id, Authorization"
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


@app.route("/", methods=["GET"])
def serve_index():
    """docs/index.html 정적 문서를 직접 서빙합니다."""
    return send_from_directory(DOCS_DIR, "index.html")


def _get_client_id():
    cid = (
        request.args.get("client_id")
        or request.headers.get("X-Client-Id")
        or (request.get_json(silent=True) or {}).get("client_id")
        or ""
    ).strip()
    return cid[:128] if cid else "anonymous"


def _extract_bearer_token():
    header = (request.headers.get("Authorization") or "").strip()
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return ""


def _get_authenticated_user():
    token = _extract_bearer_token()
    if not token:
        return None
    payload = auth.decode_access_token(token)
    if not payload or not payload.get("sub"):
        return None
    try:
        return db.get_user_by_id(int(payload["sub"]))
    except (ValueError, TypeError):
        return None


def _resolve_owner_key():
    """로그인된 회원이면 'user:{id}', 비로그인이면 브라우저 'client_id'를 반환합니다."""
    user = _get_authenticated_user()
    if user:
        return f"user:{user['id']}"
    return _get_client_id()


def _parse_optional_int(value):
    if value is None or str(value).strip() in ("", "all", "null", "None"):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _ensure_genres_map():
    genres = db.fetch_genres()
    if not genres and get_tmdb_api_key():
        fetched = get_genres()
        if fetched:
            db.upsert_genres(fetched)
            genres = db.fetch_genres()
    return genres, {g["id"]: g["name"] for g in genres}


def _enrich_movie(movie, genre_map, include_ost=True):
    mid = movie["id"]
    movie["genre_names"] = [genre_map.get(gid, "기타") for gid in movie.get("genre_ids", [])]

    # 1. 공식 예고편 (TMDB Videos API 캐시 우선 -> YouTube 할당량 0 소모)
    if not movie.get("trailer_checked"):
        trailer = get_movie_trailer(mid) if get_tmdb_api_key() else None
        if get_tmdb_api_key():
            db.save_trailer_cache(mid, trailer)
        if trailer:
            movie["trailer_id"] = trailer["id"]
            movie["trailer_title"] = trailer["title"]
            movie["trailer_thumbnail"] = trailer["thumbnail"]

    if movie.get("trailer_id"):
        movie["youtube_id"] = movie["trailer_id"]
        movie["youtube_link"] = f"https://www.youtube.com/watch?v={movie['trailer_id']}"
        movie["youtube_title"] = movie.get("trailer_title") or f"{movie['title']} 예고편"
        movie["youtube_thumbnail"] = (
            movie.get("trailer_thumbnail")
            or f"https://i.ytimg.com/vi/{movie['trailer_id']}/hqdefault.jpg"
        )
    else:
        movie["youtube_id"] = None
        movie["youtube_link"] = None
        movie["youtube_title"] = None
        movie["youtube_thumbnail"] = None

    # 2. 공식 OST (DB 영구 캐시 우선 -> 캐시 미스 시에만 YouTube API 최소 호출)
    if not movie.get("ost_checked") and include_ost and is_youtube_quota_available():
        ost_query = f"{movie['title']} Official OST"
        ost_results = search_youtube(ost_query, max_results=1, official_only=True)
        if is_youtube_quota_available():
            ost_item = ost_results[0] if ost_results else None
            db.save_ost_cache(mid, ost_item)
            if ost_item:
                movie["ost_id"] = ost_item["id"]
                movie["ost_title"] = ost_item["title"]
                movie["ost_thumbnail"] = ost_item["thumbnail"]
                movie["ost_checked"] = 1

    if movie.get("ost_id"):
        movie["ost_youtube_id"] = movie["ost_id"]
        movie["ost_youtube_link"] = f"https://www.youtube.com/watch?v={movie['ost_id']}"
        movie["ost_youtube_title"] = movie.get("ost_title") or f"{movie['title']} OST"
        movie["ost_youtube_thumbnail"] = (
            movie.get("ost_thumbnail")
            or f"https://i.ytimg.com/vi/{movie['ost_id']}/hqdefault.jpg"
        )
    else:
        movie["ost_youtube_id"] = None
        movie["ost_youtube_link"] = None
        movie["ost_youtube_title"] = None
        movie["ost_youtube_thumbnail"] = None

    return movie


# -------------------------
# 헬스체크 및 인증(Auth) API
# -------------------------

@app.route("/api/health", methods=["GET", "OPTIONS"])
def api_health():
    if request.method == "OPTIONS":
        return ("", 204)
    try:
        ensure_db_ready()
        stats = db.get_datacenter_stats()
        return jsonify(
            {
                "status": "ok",
                "tmdb_configured": bool(get_tmdb_api_key()),
                "youtube_configured": bool(get_youtube_api_key()),
                "youtube_quota_available": is_youtube_quota_available(),
                "google_auth_configured": bool(auth.get_google_client_id()),
                "datacenter": stats,
            }
        )
    except Exception as exc:
        logger.exception("헬스체크 오류: %s", exc)
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/api/auth/config", methods=["GET", "OPTIONS"])
def api_auth_config():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    g_cid = auth.get_google_client_id()
    return jsonify(
        {
            "email_enabled": True,
            "google_enabled": bool(g_cid),
            "google_client_id": g_cid or None,
        }
    )


@app.route("/api/auth/register", methods=["POST", "OPTIONS"])
def api_auth_register():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    payload = request.get_json(silent=True) or {}
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""
    display_name = (payload.get("display_name") or "").strip()
    anon_client_id = _get_client_id()

    if not auth.validate_email_format(email):
        return jsonify({"error": "올바른 이메일 주소를 입력해 주세요."}), 400
    if len(password) < 8:
        return jsonify({"error": "비밀번호는 8자 이상으로 설정해 주세요."}), 400

    try:
        user = db.create_email_user(
            email=email,
            password_hash=auth.hash_password(password),
            display_name=display_name,
        )
    except ValueError as exc:
        reason = str(exc)
        if reason == "google_account_exists":
            return jsonify(
                {"error": "이미 Google 로그인으로 가입된 이메일입니다. Google 로그인 버튼을 이용해 주세요."}
            ), 409
        return jsonify({"error": "이미 가입된 이메일 주소입니다."}), 409

    merged = db.merge_watched_movies(anon_client_id, user["id"])
    token = auth.create_access_token(user)
    return jsonify(
        {
            "token": token,
            "user": auth.serialize_public_user(user),
            "merged_watched": merged,
        }
    ), 201


@app.route("/api/auth/login", methods=["POST", "OPTIONS"])
def api_auth_login():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    payload = request.get_json(silent=True) or {}
    email = (payload.get("email") or "").strip().lower()
    password = payload.get("password") or ""
    anon_client_id = _get_client_id()

    if not email or not password:
        return jsonify({"error": "이메일과 비밀번호를 모두 입력해 주세요."}), 400

    user = db.get_user_by_email(email)
    if not user:
        return jsonify({"error": "이메일 또는 비밀번호가 일치하지 않습니다."}), 401

    if user.get("google_sub") and not user.get("password_hash"):
        return jsonify(
            {"error": "Google 로그인으로 가입된 계정입니다. Google 로그인 버튼을 이용해 주세요."}
        ), 400

    if not auth.verify_password(user.get("password_hash"), password):
        return jsonify({"error": "이메일 또는 비밀번호가 일치하지 않습니다."}), 401

    merged = db.merge_watched_movies(anon_client_id, user["id"])
    token = auth.create_access_token(user)
    return jsonify(
        {
            "token": token,
            "user": auth.serialize_public_user(user),
            "merged_watched": merged,
        }
    )


@app.route("/api/auth/google", methods=["POST", "OPTIONS"])
def api_auth_google():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    payload = request.get_json(silent=True) or {}
    credential = (payload.get("credential") or "").strip()
    anon_client_id = _get_client_id()

    if not credential:
        return jsonify({"error": "Google 인증 토큰이 전달되지 않았습니다."}), 400

    try:
        g_info = auth.verify_google_credential(credential)
    except Exception as exc:
        logger.warning("Google ID 토큰 검증 실패: %s", exc)
        return jsonify({"error": "Google 로그인 검증에 실패했습니다. 잠시 후 다시 시도해 주세요."}), 401

    user = db.upsert_google_user(
        google_sub=g_info["google_sub"],
        email=g_info["email"],
        display_name=g_info["display_name"],
        avatar_url=g_info["avatar_url"],
    )
    merged = db.merge_watched_movies(anon_client_id, user["id"])
    token = auth.create_access_token(user)
    return jsonify(
        {
            "token": token,
            "user": auth.serialize_public_user(user),
            "merged_watched": merged,
        }
    )


@app.route("/api/auth/me", methods=["GET", "OPTIONS"])
def api_auth_me():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    token = _extract_bearer_token()
    if not token:
        return jsonify({"authenticated": False, "user": None})

    user = _get_authenticated_user()
    if not user:
        return jsonify({"authenticated": False, "user": None}), 401

    return jsonify({"authenticated": True, "user": auth.serialize_public_user(user)})


# -------------------------
# 영화 추천 및 시청 이력 API
# -------------------------

@app.route("/api/genres", methods=["GET", "OPTIONS"])
def api_genres():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    genres, _ = _ensure_genres_map()
    return jsonify(genres)


@app.route("/api/recommendations", methods=["GET", "OPTIONS"])
def api_recommendations():
    """장르·연도 필터 및 회원(또는 비로그인) 시청 완료 제외 기준 인기 영화 10선을 반환합니다."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    genre_id = _parse_optional_int(request.args.get("genre_id"))
    year_from = _parse_optional_int(request.args.get("year_from"))
    year_to = _parse_optional_int(request.args.get("year_to"))
    single_year = _parse_optional_int(request.args.get("year"))
    if single_year and not year_from and not year_to:
        year_from = single_year
        year_to = single_year

    if year_from and year_to and year_from > year_to:
        year_from, year_to = year_to, year_from

    limit = min(max(_parse_optional_int(request.args.get("limit")) or 10, 1), 20)
    include_ost = request.args.get("include_ost", "false").lower() == "true"
    owner_key = _resolve_owner_key()

    _, genre_map = _ensure_genres_map()

    rows = db.query_recommendations(
        genre_id=genre_id,
        year_from=year_from,
        year_to=year_to,
        client_id=owner_key,
        limit=limit,
    )

    if len(rows) < limit and get_tmdb_api_key():
        for page in range(1, 5):
            discovered = discover_movies(
                genre_id=genre_id,
                year_from=year_from,
                year_to=year_to,
                page=page,
            )
            results = discovered.get("results", [])
            if not results:
                break
            db.upsert_movies(results)
            rows = db.query_recommendations(
                genre_id=genre_id,
                year_from=year_from,
                year_to=year_to,
                client_id=owner_key,
                limit=limit,
            )
            if len(rows) >= limit or page >= discovered.get("total_pages", 1):
                break

    enriched = [_enrich_movie(dict(m), genre_map, include_ost=include_ost) for m in rows]
    watched_list = db.list_watched_movies(owner_key)

    return jsonify(
        {
            "count": len(enriched),
            "filters": {
                "genre_id": genre_id or "all",
                "year_from": year_from,
                "year_to": year_to,
                "include_ost": include_ost,
            },
            "owner_type": "user" if owner_key.startswith("user:") else "guest",
            "watched_count": len(watched_list),
            "movies": enriched,
        }
    )


@app.route("/api/movies/<int:movie_id>/ost", methods=["GET", "OPTIONS"])
def api_movie_ost(movie_id):
    """특정 영화의 공식 OST를 온디맨드 조회·캐싱합니다."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    title = (request.args.get("title") or "").strip()
    cached = db.get_media_cache(movie_id)
    if cached and cached.get("ost_checked"):
        if cached.get("ost_id"):
            return jsonify(
                {
                    "found": True,
                    "cached": True,
                    "ost": {
                        "id": cached["ost_id"],
                        "title": cached.get("ost_title"),
                        "thumbnail": cached.get("ost_thumbnail"),
                        "link": f"https://www.youtube.com/watch?v={cached['ost_id']}",
                    },
                }
            )
        return jsonify({"found": False, "cached": True, "ost": None})

    if not get_youtube_api_key():
        return jsonify({"found": False, "reason": "missing_youtube_key", "ost": None})
    if not is_youtube_quota_available():
        return jsonify({"found": False, "reason": "youtube_quota_exceeded", "ost": None})

    query = f"{title} Official OST" if title else f"movie {movie_id} Official OST"
    results = search_youtube(query, max_results=1, official_only=True)
    if is_youtube_quota_available():
        ost_item = results[0] if results else None
        db.save_ost_cache(movie_id, ost_item)
        return jsonify({"found": bool(ost_item), "cached": False, "ost": ost_item})

    return jsonify({"found": False, "reason": "youtube_quota_exceeded", "ost": None})


@app.route("/api/watched", methods=["GET", "POST", "DELETE", "OPTIONS"])
def api_watched():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()

    if request.method == "GET":
        items = db.list_watched_movies(owner_key)
        return jsonify({"owner_key": owner_key, "count": len(items), "items": items})

    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        movie_id = _parse_optional_int(payload.get("movie_id"))
        if not movie_id:
            return jsonify({"error": "유효한 movie_id가 필요합니다."}), 400
        db.add_watched_movie(
            client_id=owner_key,
            movie_id=movie_id,
            movie_title=payload.get("title") or "",
            poster_path=payload.get("poster_path"),
        )
        items = db.list_watched_movies(owner_key)
        return jsonify({"status": "added", "watched_count": len(items), "items": items})

    if request.method == "DELETE":
        db.clear_watched_movies(owner_key)
        return jsonify({"status": "cleared", "watched_count": 0, "items": []})


@app.route("/api/watched/<int:movie_id>", methods=["DELETE", "OPTIONS"])
def api_watched_delete_one(movie_id):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()
    db.remove_watched_movie(owner_key, movie_id)
    items = db.list_watched_movies(owner_key)
    return jsonify({"status": "removed", "watched_count": len(items), "items": items})


@app.route("/api/popular_movies", methods=["GET", "OPTIONS"])
def api_popular_movies():
    """하위 호환용 인기 영화 목록 JSON 엔드포인트."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    rows = db.query_recommendations(limit=20)
    if not rows and get_tmdb_api_key():
        fetched = get_popular_movies(page=1)
        if fetched:
            db.upsert_movies(fetched)
            rows = db.query_recommendations(limit=20)
    return jsonify(rows)


if __name__ == "__main__":
    ensure_db_ready()
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
