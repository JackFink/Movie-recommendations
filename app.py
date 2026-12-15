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
    search_movies_tmdb,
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
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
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


def _sync_guest_data_to_user(anon_client_id, user_id):
    merged_watched = db.merge_watched_movies(anon_client_id, user_id)
    merged_wishlist = db.merge_wishlist_movies(anon_client_id, user_id)
    merged_prefs = db.merge_user_preferences(anon_client_id, user_id)
    return {
        "merged_watched": merged_watched,
        "merged_wishlist": merged_wishlist,
        "merged_preferences": merged_prefs,
    }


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


def _score_and_rank_candidates(candidates, prefs, implicit_weights, genre_map, quick_genre_id, wishlist_ids):
    if not candidates:
        return []

    max_pop = max((float(c.get("popularity") or 1.0) for c in candidates), default=1.0) or 1.0
    pref_set = set(prefs.get("preferred_genres") or [])
    mode = prefs.get("taste_mode") or "balanced"

    scored = []
    for raw in candidates:
        m = dict(raw)
        gids = m.get("genre_ids") or []
        matched_pref = [g for g in gids if g in pref_set]
        reasons = []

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

        # 3. 추천 성향(Taste Mode)별 품질·인기도·최신성 점수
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
            if vote_avg >= 7.3:
                reasons.append(f"고평점 ★{vote_avg:.1f}")
        elif mode == "hidden_gem":
            gem_bonus = 12.0 if (15 <= vote_cnt <= 2500 and vote_avg >= 7.0) or (vote_cnt == 0 and vote_avg >= 7.5) else 0.0
            mode_score = eff_rating * 5.5 + gem_bonus + (1.0 - pop_norm * 0.5) * 8.0
            if gem_bonus > 0:
                reasons.append("숨은 명작")
        elif mode == "latest":
            rel_year = int(m.get("release_year") or 2000)
            recency = max(0.0, min(30.0, (rel_year - 2000) * 1.15))
            mode_score = recency * 1.6 + pop_norm * 15.0 + eff_rating * 1.5
            if rel_year >= 2025:
                reasons.append(f"{rel_year} 최신작")
        else:
            mode_score = pop_norm * 26.0 + eff_rating * 3.0
            if vote_avg >= 7.7 and len(reasons) < 2:
                reasons.append(f"평점 ★{vote_avg:.1f}")

        m["match_score"] = round(pref_score + imp_score + mode_score, 2)
        m["match_reasons"] = reasons[:2]
        m["is_wishlisted"] = m["id"] in wishlist_ids
        scored.append(m)

    scored.sort(key=lambda x: (x["match_score"], float(x.get("popularity") or 0.0)), reverse=True)
    return scored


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


# -------------------------
# 취향 · 장르 설정 API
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
    top_imp = sorted(imp_weights.items(), key=lambda kv: kv[1], reverse=True)[:3]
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
    """영화 제목으로 검색하여 시청 완료 또는 보고 싶은 영화에 선택·추가할 후보를 반환합니다."""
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
        formatted.append(
            {
                "id": int(mid),
                "title": title,
                "original_title": m.get("original_title") or "",
                "release_date": m.get("release_date") or "",
                "poster_path": m.get("poster_path"),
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
    for lang in langs[:3]:
        for page in range(1, 3):
            discovered = discover_movies(
                genre_id=quick_genre_id,
                preferred_genres=prefs.get("preferred_genres"),
                excluded_genres=prefs.get("excluded_genres"),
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
            if page >= discovered.get("total_pages", 1):
                break


@app.route("/api/recommendations", methods=["GET", "OPTIONS"])
def api_recommendations():
    """취향·장르 설정, 시청 완료 제외, 보고 싶은 영화 상태를 반영한 맞춤 영화 10선을 반환합니다."""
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
        candidates = db.query_personalized_candidates(
            owner_key=owner_key,
            genre_id=quick_genre_id,
            excluded_genres=prefs.get("excluded_genres"),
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

    ranked = _score_and_rank_candidates(
        candidates=candidates,
        prefs=prefs,
        implicit_weights=implicit_weights,
        genre_map=genre_map,
        quick_genre_id=quick_genre_id,
        wishlist_ids=wishlist_ids,
    )[:limit]

    enriched = [_enrich_movie(m, genre_map, include_ost=include_ost) for m in ranked]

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
    """보고 싶은 영화 목록 조회·추가(단건/다중)·전체 비우기 API."""
    if request.method == "OPTIONS":
        return ("", 204)
    ensure_db_ready()
    owner_key = _resolve_owner_key()

    if request.method == "GET":
        items = db.list_wishlist_movies(owner_key)
        for item in items:
            if item.get("trailer_id"):
                item["youtube_id"] = item["trailer_id"]
                item["youtube_title"] = item.get("trailer_title") or f"{item['movie_title']} 공식 예고편"
                item["youtube_thumbnail"] = (
                    item.get("trailer_thumbnail")
                    or f"https://i.ytimg.com/vi/{item['trailer_id']}/hqdefault.jpg"
                )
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
    """보고 싶은 영화 목록에서 시청 완료 목록으로 원클릭 이동합니다."""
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


if __name__ == "__main__":
    ensure_db_ready()
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
