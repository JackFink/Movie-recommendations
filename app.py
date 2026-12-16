import os
import logging
from datetime import date
from urllib.parse import quote
from flask import Flask, request, jsonify, send_from_directory, send_file, abort
from flask_cors import CORS

import db
import auth
import media_store
import music_client
from tmdb_api_client import (
    get_tmdb_api_key,
    get_youtube_api_key,
    is_youtube_quota_available,
    get_genres,
    get_kr_ott_providers,
    get_popular_movies,
    get_kr_upcoming_movies,
    discover_kr_upcoming_theatrical,
    get_movie_kr_theatrical_info,
    search_movies_tmdb,
    discover_movies,
    get_movie_trailer,
    get_movie_full_details,
    get_company_details,
    get_person_filmography,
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
        media_store.ensure_media_dirs()
        _db_initialized = True


@app.after_request
def apply_cors_and_cache_headers(response):
    """GitHub Pages(HTTPS), Chrome LNA 및 로컬 캐시 미디어 장기 캐시 헤더를 적용합니다."""
    if request.path.startswith("/api/"):
        origin = request.headers.get("Origin", "*")
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Client-Id, Authorization"
        response.headers["Access-Control-Allow-Private-Network"] = "true"
        if request.path.startswith("/api/media/") and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
    return response


@app.route("/", methods=["GET"])
def serve_index():
    return send_from_directory(DOCS_DIR, "index.html")


@app.route("/music", methods=["GET"])
@app.route("/music.html", methods=["GET"])
def serve_music_page():
    return send_from_directory(DOCS_DIR, "music.html")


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


def _sync_guest_data_to_user(anon_client_id, user_id):
    merged_watched = db.merge_watched_movies(anon_client_id, user_id)
    merged_wishlist = db.merge_wishlist_movies(anon_client_id, user_id)
    merged_prefs = db.merge_user_preferences(anon_client_id, user_id)
    return {
        "merged_watched": merged_watched,
        "merged_wishlist": merged_wishlist,
        "merged_preferences": merged_prefs,
    }


def _format_kr_certification(raw_cert):
    c = (raw_cert or "").strip().upper()
    if not c:
        return None
    mapping = {
        "ALL": "전체 관람가",
        "전체": "전체 관람가",
        "전체관람가": "전체 관람가",
        "12": "12세 관람가",
        "12세": "12세 관람가",
        "12세이상관람가": "12세 관람가",
        "15": "15세 관람가",
        "15세": "15세 관람가",
        "15세이상관람가": "15세 관람가",
        "18": "청소년 관람불가",
        "19": "청소년 관람불가",
        "청소년관람불가": "청소년 관람불가",
        "RESTRICTED": "제한상영가",
    }
    return mapping.get(c, raw_cert.strip())


def _attach_theatrical_fields(movie, kr_info=None, today_dt=None):
    today_obj = today_dt or date.today()
    kr_date = (
        (kr_info or {}).get("kr_release_date")
        or movie.get("kr_release_date")
        or ""
    ).strip()[:10]
    rel_type = (kr_info or {}).get("release_type") or movie.get("kr_release_type")
    cert_raw = (kr_info or {}).get("certification") or movie.get("kr_certification") or ""
    note = (kr_info or {}).get("release_note") or movie.get("kr_release_note") or ""

    days_until = None
    d_day_label = None
    if len(kr_date) == 10:
        try:
            target_dt = date.fromisoformat(kr_date)
            days_until = (target_dt - today_obj).days
            if days_until == 0:
                d_day_label = "오늘 극장 개봉 (D-Day)"
            elif days_until > 0:
                d_day_label = f"개봉 D-{days_until}"
            elif -21 <= days_until < 0:
                d_day_label = "현재 상영관 상영중"
        except ValueError:
            days_until = None

    movie["kr_theatrical_date"] = kr_date or None
    movie["kr_release_type_label"] = (
        "제한 상영관 개봉" if rel_type == 2 else ("상영관 정식 개봉" if kr_date else None)
    )
    movie["certification_label"] = _format_kr_certification(cert_raw)
    movie["kr_release_note"] = note or None
    movie["days_until_release"] = days_until
    movie["d_day_label"] = d_day_label
    if days_until is not None and days_until >= -21:
        movie["theater_booking_url"] = (
            f"https://search.naver.com/search.naver?query={quote(movie['title'] + ' 상영시간표')}"
        )
    else:
        movie["theater_booking_url"] = None
    return movie


def _enrich_movie(movie, genre_map, ott_map=None, kr_map=None, include_ost=True, today_dt=None):
    mid = movie["id"]
    movie["genre_names"] = [genre_map.get(gid, "기타") for gid in movie.get("genre_ids", [])]

    # 로컬 디스크 캐시 포스터 및 고해상도 와이드 스틸(backdrop) 경로 부여
    movie["poster_cache_url"] = media_store.build_poster_cache_url(movie.get("poster_path"), "w500")
    movie["poster_large_cache_url"] = media_store.build_poster_cache_url(movie.get("poster_path"), "w780")
    movie["poster_small_cache_url"] = media_store.build_poster_cache_url(movie.get("poster_path"), "w200")
    movie["backdrop_cache_url"] = media_store.build_poster_cache_url(movie.get("backdrop_path"), "w1280")

    # 한국 상영관 개봉일·D-Day·관람등급 부여
    _attach_theatrical_fields(movie, (kr_map or {}).get(mid), today_dt=today_dt)

    # OTT 제공 배지 매핑
    providers = []
    for p in (ott_map or {}).get(mid, []):
        providers.append(
            {
                "id": p["id"],
                "name": p["name"],
                "logo_path": p.get("logo_path"),
                "logo_cache_url": media_store.build_logo_cache_url(p.get("logo_path")),
            }
        )
    movie["ott_providers"] = providers

    # 1. 공식 예고편 (DB 영구 캐시 히트 시 TMDB API 재호출 0회)
    if movie.get("trailer_checked"):
        db.record_api_metric("tmdb", hit=True)
    else:
        trailer = get_movie_trailer(mid) if get_tmdb_api_key() else None
        if get_tmdb_api_key():
            db.save_trailer_cache(mid, trailer)
        if trailer:
            movie["trailer_id"] = trailer["id"]
            movie["trailer_title"] = trailer["title"]
            movie["trailer_thumbnail"] = trailer["thumbnail"]

    if movie.get("trailer_id"):
        vid = movie["trailer_id"]
        movie["youtube_id"] = vid
        movie["youtube_link"] = f"https://www.youtube.com/watch?v={vid}"
        movie["youtube_title"] = movie.get("trailer_title") or f"{movie['title']} 예고편"
        movie["youtube_thumbnail"] = movie.get("trailer_thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        movie["youtube_thumb_cache_url"] = media_store.build_yt_thumb_cache_url(vid)
    else:
        movie["youtube_id"] = None
        movie["youtube_link"] = None
        movie["youtube_title"] = None
        movie["youtube_thumbnail"] = None
        movie["youtube_thumb_cache_url"] = None

    # 2. 공식 OST (DB 영구 캐시 히트 시 YouTube API 100유닛 호출 완전 절약)
    if movie.get("ost_checked"):
        db.record_api_metric("youtube", hit=True)
    elif include_ost and is_youtube_quota_available():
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
        oid = movie["ost_id"]
        movie["ost_youtube_id"] = oid
        movie["ost_youtube_link"] = f"https://www.youtube.com/watch?v={oid}"
        movie["ost_youtube_title"] = movie.get("ost_title") or f"{movie['title']} OST"
        movie["ost_youtube_thumbnail"] = movie.get("ost_thumbnail") or f"https://i.ytimg.com/vi/{oid}/hqdefault.jpg"
        movie["ost_thumb_cache_url"] = media_store.build_yt_thumb_cache_url(oid)
    else:
        movie["ost_youtube_id"] = None
        movie["ost_youtube_link"] = None
        movie["ost_youtube_title"] = None
        movie["ost_youtube_thumbnail"] = None
        movie["ost_thumb_cache_url"] = None

    return movie


def _score_and_rank_candidates(
    candidates, prefs, implicit_weights, genre_map, ott_map, quick_genre_id, wishlist_ids
):
    if not candidates:
        return []

    max_pop = max((float(c.get("popularity") or 1.0) for c in candidates), default=1.0) or 1.0
    pref_set = set(prefs.get("preferred_genres") or [])
    pref_ott_set = set(prefs.get("preferred_providers") or [])
    mode = prefs.get("taste_mode") or "balanced"

    scored = []
    for raw in candidates:
        m = dict(raw)
        mid = m["id"]
        gids = m.get("genre_ids") or []
        matched_pref = [g for g in gids if g in pref_set]
        reasons = []

        # 구독 OTT 제공 일치 태그
        movie_otts = (ott_map or {}).get(mid, [])
        matched_otts = [o["name"] for o in movie_otts if o["id"] in pref_ott_set]
        if matched_otts:
            reasons.append("구독 OTT: " + "·".join(matched_otts[:2]))

        # 1. 명시적 선호 장르 가중치
        if pref_set and not quick_genre_id:
            if matched_pref:
                pref_score = 40.0 + (len(matched_pref) - 1) * 15.0
                matched_names = [genre_map.get(g, "") for g in matched_pref if genre_map.get(g)]
                if matched_names:
                    reasons.append("선호 장르: " + "·".join(matched_names[:2]))
            else:
                pref_score = -25.0
        else:
            pref_score = 0.0

        # 2. 시청 완료 / 보고 싶은 영화 이력 기반 암묵적 취향 가중치
        imp_vals = sorted([implicit_weights.get(g, 0.0) for g in gids], reverse=True)
        imp_score = (
            (imp_vals[0] * 14.0 + (imp_vals[1] * 6.0 if len(imp_vals) > 1 else 0.0))
            if imp_vals
            else 0.0
        )
        if imp_vals and imp_vals[0] >= 0.6 and not matched_pref:
            top_gid = max(gids, key=lambda g: implicit_weights.get(g, 0.0))
            if genre_map.get(top_gid):
                reasons.append(f"내 취향({genre_map[top_gid]})")

        # 3. 추천 성향별 점수
        pop_norm = min(1.0, float(m.get("popularity") or 0.0) / max_pop)
        vote_avg = float(m.get("vote_average") or 0.0)
        vote_cnt = int(m.get("vote_count") or 0)
        conf = min(1.0, vote_cnt / 100.0) if vote_cnt > 0 else 0.5
        eff_rating = vote_avg * (0.5 + 0.5 * conf)

        if mode == "popular":
            mode_score = pop_norm * 45.0 + eff_rating * 1.5
            if pop_norm >= 0.5 and len(reasons) < 2:
                reasons.append("인기 트렌드")
        elif mode == "acclaimed":
            mode_score = eff_rating * 6.0 + pop_norm * 10.0
            if vote_avg >= 7.3 and len(reasons) < 2:
                reasons.append(f"고평점 ★{vote_avg:.1f}")
        elif mode == "hidden_gem":
            gem_bonus = (
                12.0
                if (15 <= vote_cnt <= 2500 and vote_avg >= 7.0) or (vote_cnt == 0 and vote_avg >= 7.5)
                else 0.0
            )
            mode_score = eff_rating * 5.5 + gem_bonus + (1.0 - pop_norm * 0.5) * 8.0
            if gem_bonus > 0 and len(reasons) < 2:
                reasons.append("숨은 명작")
        elif mode == "latest":
            rel_year = int(m.get("release_year") or 2000)
            recency = max(0.0, min(30.0, (rel_year - 2000) * 1.15))
            mode_score = recency * 1.6 + pop_norm * 15.0 + eff_rating * 1.5
            if rel_year >= 2025 and len(reasons) < 2:
                reasons.append(f"{rel_year} 최신작")
        else:
            mode_score = pop_norm * 26.0 + eff_rating * 3.0
            if vote_avg >= 7.7 and len(reasons) < 2:
                reasons.append(f"평점 ★{vote_avg:.1f}")

        m["match_score"] = round(pref_score + imp_score + mode_score, 2)
        m["match_reasons"] = reasons[:2]
        m["is_wishlisted"] = mid in wishlist_ids
        scored.append(m)

    scored.sort(key=lambda x: (x["match_score"], float(x.get("popularity") or 0.0)), reverse=True)
    return scored


# -------------------------
# 로컬 디스크 썸네일 캐시 스트리밍 API
# -------------------------

@app.route("/api/media/poster/<size>/<filename>", methods=["GET", "OPTIONS"])
def api_media_poster(size, filename):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    local_path, mime = media_store.get_or_cache_poster(size, filename)
    if not local_path:
        abort(404)
    return send_file(local_path, mimetype=mime, max_age=2592000)


@app.route("/api/media/logo/<filename>", methods=["GET", "OPTIONS"])
def api_media_logo(filename):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    local_path, mime = media_store.get_or_cache_logo(filename)
    if not local_path:
        abort(404)
    return send_file(local_path, mimetype=mime, max_age=2592000)


@app.route("/api/media/profile/<filename>", methods=["GET", "OPTIONS"])
def api_media_profile(filename):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    local_path, mime = media_store.get_or_cache_profile(filename)
    if not local_path:
        abort(404)
    return send_file(local_path, mimetype=mime, max_age=2592000)


@app.route("/api/media/yt/<video_id>", methods=["GET", "OPTIONS"])
def api_media_yt(video_id):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    local_path, mime = media_store.get_or_cache_yt_thumb(video_id)
    if not local_path:
        abort(404)
    return send_file(local_path, mimetype=mime, max_age=2592000)


@app.route("/api/media/music/<filename>", methods=["GET", "OPTIONS"])
def api_media_music_artwork(filename):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    local_path, mime = media_store.get_or_cache_music_artwork(filename)
    if not local_path:
        abort(404)
    return send_file(local_path, mimetype=mime, max_age=2592000)


# -------------------------
# 헬스체크 · 캐시 절감 통계 · 인증 API
# -------------------------

@app.route("/api/health", methods=["GET", "OPTIONS"])
def api_health():
    if request.method == "OPTIONS":
        return ("", 204)
    try:
        ensure_db_ready()
        stats = db.get_datacenter_stats()
        stats["media_storage"] = media_store.get_media_storage_stats()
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


@app.route("/api/cache/stats", methods=["GET", "OPTIONS"])
def api_cache_stats():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    dc = db.get_datacenter_stats()
    dc["media_storage"] = media_store.get_media_storage_stats()
    return jsonify(dc)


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
        if str(exc) == "google_account_exists":
            return jsonify(
                {"error": "이미 Google 로그인으로 가입된 이메일입니다. Google 로그인 버튼을 이용해 주세요."}
            ), 409
        return jsonify({"error": "이미 가입된 이메일 주소입니다."}), 409

    sync_info = _sync_guest_data_to_user(anon_client_id, user["id"])
    token = auth.create_access_token(user)
    return jsonify(
        {
            "token": token,
            "user": auth.serialize_public_user(user),
            **sync_info,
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

    sync_info = _sync_guest_data_to_user(anon_client_id, user["id"])
    token = auth.create_access_token(user)
    return jsonify(
        {
            "token": token,
            "user": auth.serialize_public_user(user),
            **sync_info,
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
    sync_info = _sync_guest_data_to_user(anon_client_id, user["id"])
    token = auth.create_access_token(user)
    return jsonify(
        {
            "token": token,
            "user": auth.serialize_public_user(user),
            **sync_info,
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


@app.route("/api/auth/profile", methods=["PUT", "PATCH", "OPTIONS"])
def api_auth_update_profile():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    user = _get_authenticated_user()
    if not user:
        return jsonify({"error": "로그인이 필요한 기능입니다."}), 401

    payload = request.get_json(silent=True) or {}
    display_name = (payload.get("display_name") or "").strip()
    if not display_name or len(display_name) > 32:
        return jsonify({"error": "닉네임은 1자 이상 32자 이하로 입력해 주세요."}), 400

    updated = db.update_user_display_name(user["id"], display_name)
    token = auth.create_access_token(updated)
    return jsonify(
        {
            "token": token,
            "user": auth.serialize_public_user(updated),
            "message": "닉네임이 변경되었습니다.",
        }
    )


@app.route("/api/auth/password", methods=["PUT", "POST", "OPTIONS"])
def api_auth_update_password():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    user = _get_authenticated_user()
    if not user:
        return jsonify({"error": "로그인이 필요한 기능입니다."}), 401

    payload = request.get_json(silent=True) or {}
    current_password = payload.get("current_password") or ""
    new_password = payload.get("new_password") or ""
    has_existing_pw = bool(user.get("password_hash"))

    if has_existing_pw:
        if not current_password:
            return jsonify({"error": "현재 비밀번호를 입력해 주세요."}), 400
        if not auth.verify_password(user.get("password_hash"), current_password):
            return jsonify({"error": "현재 비밀번호가 일치하지 않습니다."}), 401

    if len(new_password) < 8:
        return jsonify({"error": "새 비밀번호는 8자 이상으로 설정해 주세요."}), 400

    if has_existing_pw and current_password == new_password:
        return jsonify({"error": "새 비밀번호는 현재 비밀번호와 다르게 설정해 주세요."}), 400

    updated = db.update_user_password_hash(user["id"], auth.hash_password(new_password))
    return jsonify(
        {
            "user": auth.serialize_public_user(updated),
            "message": "비밀번호가 변경되었습니다." if has_existing_pw else "이메일 로그인용 비밀번호가 설정되었습니다.",
        }
    )


@app.route("/api/auth/review-visibility", methods=["PUT", "PATCH", "OPTIONS"])
def api_auth_review_visibility():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    user = _get_authenticated_user()
    if not user:
        return jsonify({"error": "로그인이 필요한 기능입니다."}), 401

    payload = request.get_json(silent=True) or {}
    mode = (payload.get("review_visibility_mode") or "").strip()
    if mode not in db.VALID_VISIBILITY_MODES:
        return jsonify({"error": "공개 범위는 일괄 공개, 개별 선택, 일괄 비공개 중 하나여야 합니다."}), 400

    updated = db.update_user_review_visibility(user["id"], mode)
    mode_labels = {
        "public_all": "일괄 공개",
        "per_review": "개별 선택",
        "private_all": "일괄 비공개",
    }
    return jsonify(
        {
            "user": auth.serialize_public_user(updated),
            "message": f"별점·한줄평 공개 범위가 '{mode_labels[mode]}'(으)로 변경되었습니다.",
        }
    )


@app.route("/api/auth/account", methods=["DELETE", "OPTIONS"])
def api_auth_delete_account():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    user = _get_authenticated_user()
    if not user:
        return jsonify({"error": "로그인이 필요한 기능입니다."}), 401

    payload = request.get_json(silent=True) or {}
    has_existing_pw = bool(user.get("password_hash"))

    if has_existing_pw:
        password = payload.get("password") or ""
        if not password or not auth.verify_password(user.get("password_hash"), password):
            return jsonify({"error": "현재 비밀번호가 일치하지 않아 탈퇴를 진행할 수 없습니다."}), 401
    else:
        confirm_email = (payload.get("confirm_email") or "").strip().lower()
        user_email = (user.get("email") or "").strip().lower()
        if not confirm_email or confirm_email != user_email:
            return jsonify({"error": "본인 확인용 가입 이메일 주소가 일치하지 않습니다."}), 400

    summary = db.delete_user_account_cascade(user["id"])
    return jsonify(
        {
            "status": "deleted",
            **summary,
            "message": "회원 탈퇴 및 모든 개인 기록 삭제가 완료되었습니다.",
        }
    )


# -------------------------
# OTT 제공사 및 OTT별 실시간 인기 목록 API
# -------------------------

@app.route("/api/ott/providers", methods=["GET", "OPTIONS"])
def api_ott_providers():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    providers = db.fetch_ott_providers()
    if get_tmdb_api_key() and all(not p.get("logo_path") for p in providers):
        kr_list = get_kr_ott_providers()
        if kr_list:
            db.upsert_ott_provider_logos(kr_list)
            providers = db.fetch_ott_providers()

    for p in providers:
        p["logo_cache_url"] = media_store.build_logo_cache_url(p.get("logo_path"))
    return jsonify(providers)


@app.route("/api/ott/popular", methods=["GET", "OPTIONS"])
def api_ott_popular():
    """선택한 한국 OTT 플랫폼에서 지금 인기 있는 영화 TOP 목록을 DB 캐시 우선으로 반환합니다."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    provider_id = _parse_optional_int(request.args.get("provider_id"))
    if not provider_id:
        return jsonify({"error": "유효한 OTT provider_id가 필요합니다."}), 400

    exclude_watched = request.args.get("exclude_watched", "true").lower() != "false"
    include_ost = request.args.get("include_ost", "false").lower() == "true"
    limit = min(max(_parse_optional_int(request.args.get("limit")) or 10, 1), 20)
    owner_key = _resolve_owner_key()

    _, genre_map = _ensure_genres_map()

    rows = db.query_ott_popular_movies(
        provider_id=provider_id,
        owner_key=owner_key,
        exclude_watched=exclude_watched,
        limit=limit,
    )

    if len(rows) < limit and get_tmdb_api_key():
        for page in range(1, 3):
            discovered = discover_movies(
                with_watch_providers=[provider_id],
                watch_region="KR",
                watch_monetization="flatrate",
                taste_mode="popular",
                page=page,
            )
            results = discovered.get("results", [])
            if not results:
                break
            db.upsert_movies(results)
            db.upsert_movie_ott_links(provider_id, results, start_rank=(page - 1) * 20 + 1)
            rows = db.query_ott_popular_movies(
                provider_id=provider_id,
                owner_key=owner_key,
                exclude_watched=exclude_watched,
                limit=limit,
            )
            if len(rows) >= limit or page >= discovered.get("total_pages", 1):
                break

    movie_ids = [r["id"] for r in rows]
    ott_map = db.get_ott_map_for_movies(movie_ids)
    kr_map = db.get_kr_theatrical_map(movie_ids)
    watched_ids = db.get_watched_id_set(owner_key)
    ratings_map = db.get_user_ratings_map(owner_key)
    wishlist_ids = db.get_wishlist_id_set(owner_key)
    providers_by_id = {p["id"]: p["name"] for p in db.fetch_ott_providers()}
    ott_name = providers_by_id.get(provider_id, "OTT")

    enriched = []
    for idx, r in enumerate(rows):
        m = _enrich_movie(dict(r), genre_map, ott_map=ott_map, kr_map=kr_map, include_ost=include_ost)
        m["is_watched"] = m["id"] in watched_ids
        m["is_wishlisted"] = m["id"] in wishlist_ids
        my_rev = ratings_map.get(m["id"])
        m["user_rating"] = my_rev["user_rating"] if my_rev else None
        rank_num = r.get("rank_order") or (idx + 1)
        m["match_reasons"] = [f"{ott_name} 인기 #{rank_num}"]
        enriched.append(m)

    return jsonify(
        {
            "provider_id": provider_id,
            "provider_name": ott_name,
            "exclude_watched": exclude_watched,
            "count": len(enriched),
            "watched_count": len(watched_ids),
            "wishlist_count": len(wishlist_ids),
            "movies": enriched,
        }
    )


@app.route("/api/upcoming", methods=["GET", "OPTIONS"])
def api_upcoming():
    """대한민국 상영관 개봉예정작 목록과 극장 개봉예정일(D-Day)·관람등급을 캐시 우선 반환합니다."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    today_obj = date.today()
    today_iso = today_obj.isoformat()
    sort_mode = "popularity" if request.args.get("sort") == "popularity" else "date"
    genre_id = _parse_optional_int(request.args.get("genre_id"))
    exclude_watched = request.args.get("exclude_watched", "true").lower() != "false"
    include_ost = request.args.get("include_ost", "false").lower() == "true"
    limit = min(max(_parse_optional_int(request.args.get("limit")) or 12, 1), 24)
    owner_key = _resolve_owner_key()

    _, genre_map = _ensure_genres_map()
    prefs = db.get_user_preferences(owner_key)
    pref_set = set(prefs.get("preferred_genres") or [])

    rows = db.query_upcoming_movies(
        today_iso=today_iso,
        genre_id=genre_id,
        owner_key=owner_key,
        exclude_watched=exclude_watched,
        sort_by=sort_mode,
        limit=limit,
    )

    if len(rows) < limit and get_tmdb_api_key():
        if not genre_id:
            up_list = get_kr_upcoming_movies(page=1)
            if up_list:
                db.upsert_movies(up_list)
                db.seed_preliminary_kr_dates(up_list)
        for page in range(1, 3):
            disc = discover_kr_upcoming_theatrical(
                genre_id=genre_id,
                sort_mode=sort_mode,
                page=page,
            )
            items = disc.get("results", [])
            if not items:
                break
            db.upsert_movies(items)
            db.seed_preliminary_kr_dates(items)
            rows = db.query_upcoming_movies(
                today_iso=today_iso,
                genre_id=genre_id,
                owner_key=owner_key,
                exclude_watched=exclude_watched,
                sort_by=sort_mode,
                limit=limit,
            )
            if len(rows) >= limit or page >= disc.get("total_pages", 1):
                break

    # 상영관 상세 개봉일·관람등급 영구 캐시 확인 (이미 checked=1이면 외부 API 호출 0회)
    for r in rows:
        mid = r["id"]
        if r.get("kr_checked"):
            db.record_api_metric("tmdb", hit=True)
        elif get_tmdb_api_key():
            info = get_movie_kr_theatrical_info(mid, today_iso=today_iso)
            db.save_kr_theatrical_release(mid, info)
            if info:
                r["kr_release_date"] = info.get("kr_release_date") or r.get("kr_release_date")
                r["kr_release_type"] = info.get("release_type")
                r["kr_certification"] = info.get("certification")
                r["kr_release_note"] = info.get("release_note")
                r["kr_checked"] = 1

    # 상세 확인 후 개봉일이 오늘 이전으로 보정된 항목 제외 및 재정렬
    valid_rows = [r for r in rows if (r.get("kr_release_date") or "") >= today_iso]
    if sort_mode == "popularity":
        valid_rows.sort(key=lambda x: (-float(x.get("popularity") or 0.0), x.get("kr_release_date") or ""))
    else:
        valid_rows.sort(key=lambda x: (x.get("kr_release_date") or "", -float(x.get("popularity") or 0.0)))

    movie_ids = [r["id"] for r in valid_rows]
    ott_map = db.get_ott_map_for_movies(movie_ids)
    watched_ids = db.get_watched_id_set(owner_key)
    ratings_map = db.get_user_ratings_map(owner_key)
    wishlist_ids = db.get_wishlist_id_set(owner_key)

    enriched = []
    for r in valid_rows[:limit]:
        m = _enrich_movie(dict(r), genre_map, ott_map=ott_map, include_ost=include_ost, today_dt=today_obj)
        m["is_watched"] = m["id"] in watched_ids
        m["is_wishlisted"] = m["id"] in wishlist_ids
        my_rev = ratings_map.get(m["id"])
        m["user_rating"] = my_rev["user_rating"] if my_rev else None

        reasons = []
        if m.get("d_day_label"):
            reasons.append(m["d_day_label"])
        matched_pref = [genre_map.get(g) for g in (m.get("genre_ids") or []) if g in pref_set and genre_map.get(g)]
        if matched_pref:
            reasons.append("선호 장르: " + "·".join(matched_pref[:2]))
        elif m.get("kr_release_note"):
            reasons.append(m["kr_release_note"])
        m["match_reasons"] = reasons[:2]
        enriched.append(m)

    return jsonify(
        {
            "today": today_iso,
            "sort": sort_mode,
            "genre_id": genre_id or "all",
            "count": len(enriched),
            "watched_count": len(watched_ids),
            "wishlist_count": len(wishlist_ids),
            "movies": enriched,
        }
    )


# -------------------------
# 취향 · 장르 · 구독 OTT 설정 API
# -------------------------

@app.route("/api/preferences", methods=["GET", "POST", "PUT", "OPTIONS"])
def api_preferences():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()
    _, genre_map = _ensure_genres_map()

    if request.method in ("POST", "PUT"):
        payload = request.get_json(silent=True) or {}
        saved = db.save_user_preferences(owner_key, payload)
    else:
        saved = db.get_user_preferences(owner_key)

    imp_weights = db.get_implicit_genre_weights(owner_key)
    top_imp = sorted(
        [(gid, w) for gid, w in imp_weights.items() if w > 0],
        key=lambda kv: kv[1],
        reverse=True,
    )[:3]
    saved["learned_genres"] = [
        {"id": gid, "name": genre_map.get(gid, "기타"), "weight": w}
        for gid, w in top_imp
        if genre_map.get(gid)
    ]
    return jsonify(saved)


# -------------------------
# 영화 검색 · 추천 · 목록 API
# -------------------------

@app.route("/api/genres", methods=["GET", "OPTIONS"])
def api_genres():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    genres, _ = _ensure_genres_map()
    return jsonify(genres)


@app.route("/api/movies/search", methods=["GET", "OPTIONS"])
def api_movies_search():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify({"query": "", "count": 0, "results": []})

    owner_key = _resolve_owner_key()
    _, genre_map = _ensure_genres_map()

    results = []
    if get_tmdb_api_key():
        tmdb_hits = search_movies_tmdb(q, page=1)
        if tmdb_hits:
            db.upsert_movies(tmdb_hits)
            results = tmdb_hits

    if not results:
        results = db.search_movies_local(q, limit=20)

    watched_ids = db.get_watched_id_set(owner_key)
    wishlist_ids = db.get_wishlist_id_set(owner_key)

    formatted = []
    for m in results[:20]:
        mid = m.get("id")
        title = m.get("title") or m.get("original_title")
        if not mid or not title:
            continue
        gids = [int(g) for g in (m.get("genre_ids") or []) if str(g).isdigit()]
        poster = m.get("poster_path")
        formatted.append(
            {
                "id": int(mid),
                "title": title,
                "original_title": m.get("original_title") or "",
                "release_date": m.get("release_date") or "",
                "poster_path": poster,
                "poster_small_cache_url": media_store.build_poster_cache_url(poster, "w200"),
                "vote_average": float(m.get("vote_average") or 0.0),
                "overview": m.get("overview") or "",
                "genre_ids": gids,
                "genre_names": [genre_map.get(g, "기타") for g in gids],
                "is_watched": int(mid) in watched_ids,
                "is_wishlisted": int(mid) in wishlist_ids,
            }
        )

    return jsonify({"query": q, "count": len(formatted), "results": formatted})


def _refill_candidates_from_tmdb(quick_genre_id, prefs, eff_year_from, eff_year_to):
    langs = prefs.get("preferred_languages") or [None]
    prov_list = prefs.get("preferred_providers") or None
    for lang in langs[:3]:
        for page in range(1, 3):
            discovered = discover_movies(
                genre_id=quick_genre_id,
                preferred_genres=prefs.get("preferred_genres"),
                excluded_genres=prefs.get("excluded_genres"),
                with_watch_providers=prov_list,
                taste_mode=prefs.get("taste_mode", "balanced"),
                min_rating=prefs.get("min_rating"),
                original_language=lang,
                year_from=eff_year_from,
                year_to=eff_year_to,
                page=page,
            )
            items = discovered.get("results", [])
            if not items:
                break
            db.upsert_movies(items)
            if prov_list and len(prov_list) == 1:
                db.upsert_movie_ott_links(prov_list[0], items, start_rank=(page - 1) * 20 + 100)
            if page >= discovered.get("total_pages", 1):
                break


@app.route("/api/recommendations", methods=["GET", "OPTIONS"])
def api_recommendations():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    owner_key = _resolve_owner_key()
    prefs = db.get_user_preferences(owner_key)

    quick_genre_id = _parse_optional_int(request.args.get("genre_id"))
    arg_yf = _parse_optional_int(request.args.get("year_from"))
    arg_yt = _parse_optional_int(request.args.get("year_to"))
    single_year = _parse_optional_int(request.args.get("year"))
    if single_year and not arg_yf and not arg_yt:
        arg_yf = single_year
        arg_yt = single_year

    eff_year_from = arg_yf if "year_from" in request.args or single_year else prefs.get("year_from")
    eff_year_to = arg_yt if "year_to" in request.args or single_year else prefs.get("year_to")
    if eff_year_from and eff_year_to and eff_year_from > eff_year_to:
        eff_year_from, eff_year_to = eff_year_to, eff_year_from

    limit = min(max(_parse_optional_int(request.args.get("limit")) or 10, 1), 20)
    include_ost = request.args.get("include_ost", "false").lower() == "true"

    _, genre_map = _ensure_genres_map()

    candidates = db.query_personalized_candidates(
        owner_key=owner_key,
        genre_id=quick_genre_id,
        excluded_genres=prefs.get("excluded_genres"),
        preferred_providers=prefs.get("preferred_providers"),
        min_rating=prefs.get("min_rating", 0.0),
        preferred_languages=prefs.get("preferred_languages"),
        year_from=eff_year_from,
        year_to=eff_year_to,
        exclude_wishlist=prefs.get("exclude_wishlist", True),
        pool_limit=150,
    )

    pref_set = set(prefs.get("preferred_genres") or [])
    matching_cnt = (
        sum(1 for c in candidates if pref_set.intersection(c.get("genre_ids") or []))
        if (pref_set and not quick_genre_id)
        else len(candidates)
    )

    if matching_cnt < max(limit, 12) and get_tmdb_api_key():
        _refill_candidates_from_tmdb(quick_genre_id, prefs, eff_year_from, eff_year_to)
        # 여러 구독 OTT가 선택된 경우 각 OTT별로도 캐시 보충하여 DB 내 매핑 보장
        for pid in (prefs.get("preferred_providers") or [])[:4]:
            d_ott = discover_movies(with_watch_providers=[pid], watch_region="KR", page=1)
            if d_ott.get("results"):
                db.upsert_movies(d_ott["results"])
                db.upsert_movie_ott_links(pid, d_ott["results"], start_rank=1)

        candidates = db.query_personalized_candidates(
            owner_key=owner_key,
            genre_id=quick_genre_id,
            excluded_genres=prefs.get("excluded_genres"),
            preferred_providers=prefs.get("preferred_providers"),
            min_rating=prefs.get("min_rating", 0.0),
            preferred_languages=prefs.get("preferred_languages"),
            year_from=eff_year_from,
            year_to=eff_year_to,
            exclude_wishlist=prefs.get("exclude_wishlist", True),
            pool_limit=150,
        )

    implicit_weights = db.get_implicit_genre_weights(owner_key)
    wishlist_ids = db.get_wishlist_id_set(owner_key)
    watched_ids = db.get_watched_id_set(owner_key)
    cand_ott_map = db.get_ott_map_for_movies([c["id"] for c in candidates])

    ranked = _score_and_rank_candidates(
        candidates=candidates,
        prefs=prefs,
        implicit_weights=implicit_weights,
        genre_map=genre_map,
        ott_map=cand_ott_map,
        quick_genre_id=quick_genre_id,
        wishlist_ids=wishlist_ids,
    )[:limit]

    kr_map = db.get_kr_theatrical_map([m["id"] for m in ranked])
    enriched = [
        _enrich_movie(m, genre_map, ott_map=cand_ott_map, kr_map=kr_map, include_ost=include_ost)
        for m in ranked
    ]

    return jsonify(
        {
            "count": len(enriched),
            "filters": {
                "genre_id": quick_genre_id or "all",
                "year_from": eff_year_from,
                "year_to": eff_year_to,
                "include_ost": include_ost,
            },
            "preferences": prefs,
            "owner_type": "user" if owner_key.startswith("user:") else "guest",
            "watched_count": len(watched_ids),
            "wishlist_count": len(wishlist_ids),
            "movies": enriched,
        }
    )


@app.route("/api/movies/<int:movie_id>/ost", methods=["GET", "OPTIONS"])
def api_movie_ost(movie_id):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    title = (request.args.get("title") or "").strip()
    cached = db.get_media_cache(movie_id)
    if cached and cached.get("ost_checked"):
        db.record_api_metric("youtube", hit=True)
        if cached.get("ost_id"):
            oid = cached["ost_id"]
            return jsonify(
                {
                    "found": True,
                    "cached": True,
                    "ost": {
                        "id": oid,
                        "title": cached.get("ost_title"),
                        "thumbnail": cached.get("ost_thumbnail"),
                        "thumb_cache_url": media_store.build_yt_thumb_cache_url(oid),
                        "link": f"https://www.youtube.com/watch?v={oid}",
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
        if ost_item:
            ost_item["thumb_cache_url"] = media_store.build_yt_thumb_cache_url(ost_item["id"])
        return jsonify({"found": bool(ost_item), "cached": False, "ost": ost_item})

    return jsonify({"found": False, "reason": "youtube_quota_exceeded", "ost": None})


def _format_runtime_label(minutes):
    if not minutes or int(minutes) <= 0:
        return None
    m = int(minutes)
    hours, rem = divmod(m, 60)
    if hours > 0 and rem > 0:
        return f"{hours}시간 {rem}분 ({m}분)"
    if hours > 0:
        return f"{hours}시간 ({m}분)"
    return f"{m}분"


def _attach_person_media(person):
    p = dict(person)
    pp = p.get("profile_path")
    p["profile_cache_url"] = media_store.build_profile_cache_url(pp)
    p["profile_fallback_url"] = f"https://image.tmdb.org/t/p/w185{pp}" if pp else None
    return p


def _resolve_production_companies(raw_companies):
    if not raw_companies:
        return []
    company_ids = [c["id"] for c in raw_companies if c.get("id")]
    cached_map = db.get_production_companies_map(company_ids)
    has_tmdb_key = bool(get_tmdb_api_key())

    resolved = []
    for c in raw_companies:
        cid = c.get("id")
        if not cid:
            continue
        cid = int(cid)
        if cid in cached_map:
            db.record_api_metric("tmdb", hit=True)
            comp = cached_map[cid]
        elif has_tmdb_key:
            fetched_c = get_company_details(cid)
            if fetched_c:
                db.save_production_company(fetched_c)
                comp = fetched_c
            else:
                comp = {
                    "id": cid,
                    "name": c.get("name") or f"제작사 #{cid}",
                    "logo_path": c.get("logo_path"),
                    "origin_country": c.get("origin_country") or "",
                    "homepage": "",
                }
                db.save_production_company(comp)
        else:
            comp = {
                "id": cid,
                "name": c.get("name") or f"제작사 #{cid}",
                "logo_path": c.get("logo_path"),
                "origin_country": c.get("origin_country") or "",
                "homepage": "",
            }

        official_hp = (comp.get("homepage") or "").strip()
        has_official = official_hp.startswith(("http://", "https://"))
        logo_path = comp.get("logo_path") or c.get("logo_path")
        resolved.append(
            {
                "id": cid,
                "name": comp.get("name") or c.get("name") or f"제작사 #{cid}",
                "origin_country": comp.get("origin_country") or c.get("origin_country") or "",
                "logo_path": logo_path,
                "logo_cache_url": media_store.build_logo_cache_url(logo_path),
                "logo_fallback_url": f"https://image.tmdb.org/t/p/w92{logo_path}" if logo_path else None,
                "official_homepage": official_hp if has_official else None,
                "has_official_homepage": has_official,
                "link_url": official_hp if has_official else f"https://www.themoviedb.org/company/{cid}",
            }
        )
    return resolved


@app.route("/api/movies/<int:movie_id>/detail", methods=["GET", "OPTIONS"])
def api_movie_detail(movie_id):
    """영화 줄거리 전문·감독·출연진·제작사(공식 페이지)·러닝타임 및 내 별점·공개 한줄평을 반환합니다."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    owner_key = _resolve_owner_key()
    auth_user = _get_authenticated_user()
    _, genre_map = _ensure_genres_map()

    details_cached = db.get_movie_details_cache(movie_id)
    base_movie = db.get_single_movie(movie_id)

    if details_cached is not None and details_cached.get("companies_checked"):
        db.record_api_metric("tmdb", hit=True)
    elif get_tmdb_api_key():
        fetched = get_movie_full_details(movie_id)
        if fetched:
            if not base_movie and fetched.get("movie_base"):
                db.upsert_movies([fetched["movie_base"]])
                base_movie = db.get_single_movie(movie_id)
            db.save_movie_details_cache(movie_id, fetched)
            details_cached = db.get_movie_details_cache(movie_id)

    if not base_movie and not details_cached:
        return jsonify({"error": "해당 영화 상세 정보를 찾을 수 없습니다."}), 404

    if not base_movie:
        base_movie = {
            "id": int(movie_id),
            "title": f"영화 #{movie_id}",
            "original_title": "",
            "overview": (details_cached or {}).get("overview_full") or "",
            "poster_path": None,
            "release_date": "",
            "vote_average": 0.0,
            "vote_count": 0,
            "genre_ids": [],
        }

    ott_map = db.get_ott_map_for_movies([movie_id])
    kr_map = db.get_kr_theatrical_map([movie_id])
    if movie_id not in kr_map and get_tmdb_api_key():
        kr_info = get_movie_kr_theatrical_info(movie_id)
        db.save_kr_theatrical_release(movie_id, kr_info)
        kr_map = db.get_kr_theatrical_map([movie_id])

    movie_obj = _enrich_movie(dict(base_movie), genre_map, ott_map=ott_map, kr_map=kr_map, include_ost=False)

    det = details_cached or {
        "runtime": None,
        "tagline": "",
        "overview_full": movie_obj.get("overview") or "",
        "directors": [],
        "cast": [],
        "countries": [],
        "companies": [],
    }

    runtime_val = det.get("runtime")
    overview_full = det.get("overview_full") or movie_obj.get("overview") or ""
    directors = [_attach_person_media(d) for d in (det.get("directors") or [])]
    cast_all = [_attach_person_media(c) for c in (det.get("cast") or [])]
    production_companies = _resolve_production_companies(det.get("companies") or [])

    my_review = db.get_user_movie_review(owner_key, movie_id)
    wishlist_ids = db.get_wishlist_id_set(owner_key)
    public_reviews = db.get_public_movie_reviews(
        movie_id,
        current_user_id=(auth_user["id"] if auth_user else None),
    )

    movie_obj.update(
        {
            "runtime": runtime_val,
            "runtime_label": _format_runtime_label(runtime_val),
            "tagline": det.get("tagline") or "",
            "overview_full": overview_full,
            "countries": det.get("countries") or [],
            "production_companies": production_companies,
            "directors": directors,
            "cast": cast_all,
            "cast_preview_limit": 5,
            "cast_total_count": len(cast_all),
            "is_watched": bool(my_review),
            "is_wishlisted": movie_id in wishlist_ids,
        }
    )

    return jsonify(
        {
            "movie": movie_obj,
            "my_review": my_review or {
                "is_watched": False,
                "movie_id": int(movie_id),
                "user_rating": None,
                "review_comment": "",
                "is_public": False,
                "reviewed_at": None,
            },
            "account_visibility_mode": (
                (auth_user.get("review_visibility_mode") or "per_review") if auth_user else "guest_local"
            ),
            "public_reviews": public_reviews,
        }
    )


def _sort_and_enrich_filmography_items(items, sort_mode, genre_map, watched_ids, wishlist_ids, ratings_map):
    cloned = [dict(x) for x in (items or [])]
    if sort_mode == "latest":
        cloned.sort(
            key=lambda m: (
                1 if m.get("release_date") else 0,
                m.get("release_date") or "",
                float(m.get("popularity") or 0.0),
            ),
            reverse=True,
        )
    else:
        cloned.sort(
            key=lambda m: (
                0 if "archive footage" not in (m.get("role") or "").lower() else 1,
                -float(m.get("popularity") or 0.0),
                -float(m.get("vote_average") or 0.0),
            )
        )

    enriched = []
    for m in cloned:
        mid = int(m["id"])
        pp = m.get("poster_path")
        m["poster_cache_url"] = media_store.build_poster_cache_url(pp, "w500")
        m["poster_small_cache_url"] = media_store.build_poster_cache_url(pp, "w200")
        m["genre_names"] = [genre_map.get(gid, "기타") for gid in (m.get("genre_ids") or []) if genre_map.get(gid)]
        m["is_watched"] = mid in watched_ids
        m["is_wishlisted"] = mid in wishlist_ids
        rev = ratings_map.get(mid)
        m["user_rating"] = rev["user_rating"] if rev else None
        enriched.append(m)
    return enriched


@app.route("/api/people/<int:person_id>/filmography", methods=["GET", "OPTIONS"])
def api_person_filmography(person_id):
    """감독·출연 배우의 연출작·출연작 필모그래피 목록을 DB 캐시 우선으로 반환합니다."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    owner_key = _resolve_owner_key()
    preferred_role = (request.args.get("role") or "").strip().lower()
    sort_mode = "latest" if request.args.get("sort") == "latest" else "popularity"
    _, genre_map = _ensure_genres_map()

    cached = db.get_person_filmography_cache(person_id)
    if cached is not None:
        db.record_api_metric("tmdb", hit=True)
    elif get_tmdb_api_key():
        fetched = get_person_filmography(person_id)
        if fetched:
            db.save_person_filmography_cache(person_id, fetched)
            top_seed = sorted(
                (fetched.get("directed") or []) + (fetched.get("acted") or []),
                key=lambda x: float(x.get("popularity") or 0.0),
                reverse=True,
            )[:40]
            if top_seed:
                db.upsert_movies(top_seed)
            cached = db.get_person_filmography_cache(person_id)

    if not cached:
        return jsonify({"error": "해당 감독 또는 배우의 필모그래피 정보를 찾을 수 없습니다."}), 404

    watched_ids = db.get_watched_id_set(owner_key)
    wishlist_ids = db.get_wishlist_id_set(owner_key)
    ratings_map = db.get_user_ratings_map(owner_key)

    directed_list = _sort_and_enrich_filmography_items(
        cached.get("directed"), sort_mode, genre_map, watched_ids, wishlist_ids, ratings_map
    )
    acted_list = _sort_and_enrich_filmography_items(
        cached.get("acted"), sort_mode, genre_map, watched_ids, wishlist_ids, ratings_map
    )

    if preferred_role == "director" and directed_list:
        default_tab = "directed"
    elif preferred_role == "actor" and acted_list:
        default_tab = "acted"
    elif cached.get("known_for_department") == "Directing" and directed_list:
        default_tab = "directed"
    else:
        default_tab = "acted" if acted_list else "directed"

    pp = cached.get("profile_path")
    dept_map = {"Directing": "연출 · 감독", "Acting": "연기 · 배우", "Writing": "각본", "Production": "제작"}
    person_info = {
        "id": cached["person_id"],
        "name": cached["name"],
        "known_for_department": cached.get("known_for_department") or "",
        "department_label": dept_map.get(cached.get("known_for_department"), cached.get("known_for_department") or "영화인"),
        "profile_path": pp,
        "profile_cache_url": media_store.build_profile_cache_url(pp),
        "profile_fallback_url": f"https://image.tmdb.org/t/p/w185{pp}" if pp else None,
        "birthday": cached.get("birthday") or "",
        "place_of_birth": cached.get("place_of_birth") or "",
        "homepage": cached.get("homepage") or None,
    }

    return jsonify(
        {
            "person": person_info,
            "sort": sort_mode,
            "default_tab": default_tab,
            "directed_count": len(directed_list),
            "acted_count": len(acted_list),
            "directed": directed_list,
            "acted": acted_list,
        }
    )


@app.route("/api/watched/<int:movie_id>/review", methods=["PUT", "POST", "OPTIONS"])
def api_watched_save_review(movie_id):
    """시청 완료 영화의 0.5점 단위 별점·한줄평·개별 공개 여부를 저장하고 공개 리뷰 목록을 갱신합니다."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    owner_key = _resolve_owner_key()
    auth_user = _get_authenticated_user()
    payload = request.get_json(silent=True) or {}

    try:
        saved = db.upsert_watched_review(
            owner_key=owner_key,
            movie_id=movie_id,
            user_rating=payload.get("user_rating"),
            review_comment=payload.get("review_comment") or "",
            is_public=bool(payload.get("is_public", False)),
            movie_title=payload.get("title") or "",
            poster_path=payload.get("poster_path"),
        )
    except ValueError:
        return jsonify({"error": "별점은 0.5점 단위(0.5 ~ 5.0점, 별 반개 지원)로 선택해 주세요."}), 400

    public_reviews = db.get_public_movie_reviews(
        movie_id,
        current_user_id=(auth_user["id"] if auth_user else None),
    )
    return jsonify(
        {
            "status": "saved",
            "review": saved,
            "watched_count": len(db.get_watched_id_set(owner_key)),
            "wishlist_count": len(db.get_wishlist_id_set(owner_key)),
            "public_reviews": public_reviews,
            "message": "별점 및 한줄평이 저장되었습니다.",
        }
    )


@app.route("/api/watched", methods=["GET", "POST", "DELETE", "OPTIONS"])
def api_watched():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()

    if request.method == "GET":
        items = db.list_watched_movies(owner_key)
        for it in items:
            it["poster_small_cache_url"] = media_store.build_poster_cache_url(it.get("poster_path"), "w200")
        return jsonify({"owner_key": owner_key, "count": len(items), "items": items})

    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        if isinstance(payload.get("items"), list):
            added = db.add_watched_movies_batch(owner_key, payload["items"])
            items = db.list_watched_movies(owner_key)
            return jsonify({"status": "added", "added_count": added, "watched_count": len(items), "items": items})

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
        return jsonify(
            {
                "status": "added",
                "watched_count": len(items),
                "wishlist_count": len(db.get_wishlist_id_set(owner_key)),
                "items": items,
            }
        )

    if request.method == "DELETE":
        db.clear_watched_movies(owner_key)
        return jsonify({"status": "cleared", "watched_count": 0, "items": []})


@app.route("/api/watched/batch", methods=["POST", "OPTIONS"])
def api_watched_batch():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()
    payload = request.get_json(silent=True) or {}
    batch_items = payload.get("items")
    if not isinstance(batch_items, list) or not batch_items:
        return jsonify({"error": "추가할 영화 목록(items)을 선택해 주세요."}), 400
    added = db.add_watched_movies_batch(owner_key, batch_items)
    items = db.list_watched_movies(owner_key)
    return jsonify(
        {
            "status": "added",
            "added_count": added,
            "watched_count": len(items),
            "wishlist_count": len(db.get_wishlist_id_set(owner_key)),
            "items": items,
        }
    )


@app.route("/api/watched/<int:movie_id>", methods=["DELETE", "OPTIONS"])
def api_watched_delete_one(movie_id):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()
    db.remove_watched_movie(owner_key, movie_id)
    items = db.list_watched_movies(owner_key)
    return jsonify({"status": "removed", "watched_count": len(items), "items": items})


@app.route("/api/wishlist", methods=["GET", "POST", "DELETE", "OPTIONS"])
def api_wishlist():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()

    if request.method == "GET":
        items = db.list_wishlist_movies(owner_key)
        for item in items:
            item["poster_small_cache_url"] = media_store.build_poster_cache_url(item.get("poster_path"), "w200")
            if item.get("trailer_id"):
                item["youtube_id"] = item["trailer_id"]
                item["youtube_title"] = item.get("trailer_title") or f"{item['movie_title']} 공식 예고편"
                item["youtube_thumb_cache_url"] = media_store.build_yt_thumb_cache_url(item["trailer_id"])
            else:
                item["youtube_id"] = None
        return jsonify({"owner_key": owner_key, "count": len(items), "items": items})

    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        if isinstance(payload.get("items"), list):
            added = db.add_wishlist_movies_batch(owner_key, payload["items"])
        else:
            movie_id = _parse_optional_int(payload.get("movie_id"))
            if not movie_id:
                return jsonify({"error": "유효한 movie_id가 필요합니다."}), 400
            added = db.add_wishlist_movie(
                owner_key=owner_key,
                movie_id=movie_id,
                movie_title=payload.get("title") or "",
                poster_path=payload.get("poster_path"),
                release_date=payload.get("release_date") or "",
                vote_average=float(payload.get("vote_average") or 0.0),
            )
        items = db.list_wishlist_movies(owner_key)
        return jsonify({"status": "added", "added_count": added, "wishlist_count": len(items), "items": items})

    if request.method == "DELETE":
        db.clear_wishlist_movies(owner_key)
        return jsonify({"status": "cleared", "wishlist_count": 0, "items": []})


@app.route("/api/wishlist/<int:movie_id>", methods=["DELETE", "OPTIONS"])
def api_wishlist_delete_one(movie_id):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()
    db.remove_wishlist_movie(owner_key, movie_id)
    items = db.list_wishlist_movies(owner_key)
    return jsonify({"status": "removed", "wishlist_count": len(items), "items": items})


@app.route("/api/wishlist/<int:movie_id>/complete", methods=["POST", "OPTIONS"])
def api_wishlist_complete(movie_id):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()
    db.move_wishlist_to_watched(owner_key, movie_id)
    wish_items = db.list_wishlist_movies(owner_key)
    watched_items = db.list_watched_movies(owner_key)
    return jsonify(
        {
            "status": "completed",
            "wishlist_count": len(wish_items),
            "watched_count": len(watched_items),
            "items": wish_items,
        }
    )


@app.route("/api/popular_movies", methods=["GET", "OPTIONS"])
def api_popular_movies():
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


# -------------------------
# 국내 · 해외 공식 음악 순위 및 누적 음원 카탈로그 API (방식 A)
# -------------------------

@app.route("/api/music/charts", methods=["GET", "OPTIONS"])
def api_music_charts():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    chart_code = (request.args.get("chart") or "kr_ytm_songs").strip()
    raw_limit = (request.args.get("limit") or "").strip().lower()
    if not raw_limit or raw_limit in ("all", "0"):
        limit = None
    else:
        parsed_lim = _parse_optional_int(raw_limit)
        limit = max(1, min(parsed_lim, 200)) if parsed_lim else None

    force_refresh = (request.args.get("refresh") or "").strip().lower() == "true"

    result = music_client.get_or_sync_music_chart(
        chart_code=chart_code,
        limit=limit,
        force_refresh=force_refresh,
    )
    return jsonify(
        {
            "chart": result["chart"],
            "updated_at": result["updated_at"],
            "cached": result["cached"],
            "count": len(result["items"]),
            "items": result["items"],
            "available_charts": music_client.MUSIC_CHARTS,
            "platforms": music_client.DOMESTIC_MUSIC_PLATFORMS,
            "catalog_stats": db.get_music_catalog_stats(),
        }
    )


@app.route("/api/music/tracks", methods=["GET", "OPTIONS"])
def api_music_tracks_catalog():
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    query = (request.args.get("q") or "").strip() or None
    year = _parse_optional_int(request.args.get("year"))
    genre = (request.args.get("genre") or "").strip() or None
    limit = _parse_optional_int(request.args.get("limit")) or 100
    limit = max(1, min(limit, 300))
    offset = max(0, _parse_optional_int(request.args.get("offset")) or 0)

    data = db.fetch_music_tracks_catalog(
        query=query,
        year=year,
        genre=genre,
        limit=limit,
        offset=offset,
    )
    serialized = [
        music_client.serialize_music_track(r, rank_order=offset + idx + 1)
        for idx, r in enumerate(data["items"])
    ]
    return jsonify(
        {
            "total": data["total"],
            "count": len(serialized),
            "offset": offset,
            "limit": limit,
            "items": serialized,
            "stats": db.get_music_catalog_stats(),
            "platforms": music_client.DOMESTIC_MUSIC_PLATFORMS,
        }
    )


@app.route("/api/music/tracks/<track_key>/video", methods=["GET", "OPTIONS"])
def api_music_track_resolve_video(track_key):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    clean_key = (track_key or "").strip()
    if not clean_key:
        return jsonify({"error": "유효한 track_key가 필요합니다."}), 400

    prefer_audio = (request.args.get("prefer_audio") or "true").strip().lower() != "false"
    resolved = music_client.resolve_track_youtube_video(clean_key, prefer_audio=prefer_audio)
    if not resolved:
        return jsonify({"error": "해당 음원 정보를 찾을 수 없습니다."}), 404
    return jsonify(resolved)


@app.route("/api/music/tracks/<track_key>/album", methods=["GET", "OPTIONS"])
def api_music_track_album(track_key):
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()

    clean_key = (track_key or "").strip()
    if not clean_key:
        return jsonify({"error": "유효한 track_key가 필요합니다."}), 400

    album_data = music_client.get_or_sync_track_album(clean_key)
    if not album_data:
        return jsonify({"error": "해당 음원 또는 앨범 정보를 찾을 수 없습니다."}), 404

    return jsonify(
        {
            "album": album_data["album"],
            "tracks": album_data["tracks"],
            "selected_track_key": album_data["selected_track_key"],
            "cached": album_data["cached"],
            "catalog_stats": db.get_music_catalog_stats(),
        }
    )


if __name__ == "__main__":
    ensure_db_ready()
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
