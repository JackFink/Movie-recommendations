import os
import json
import time
import hashlib
import logging
from datetime import date
import requests
from dotenv import load_dotenv

import db

load_dotenv()

logger = logging.getLogger(__name__)

BASE_URL = "https://api.themoviedb.org/3"
YOUTUBE_BASE_URL = "https://www.googleapis.com/youtube/v3"
REQUEST_TIMEOUT = 10

_youtube_quota_cooldown_until = 0.0

OFFICIAL_CHANNEL_KEYWORDS = (
    "official",
    "ost",
    "soundtrack",
    "vevo",
    "records",
    "music",
    "topic",
    "entertainment",
    "studios",
    "pictures",
)

PLACEHOLDER_PREFIXES = ("your_", "발급받은_", "입력", "<", "replace")


def _clean_api_key(raw_val):
    val = (raw_val or "").strip()
    if not val:
        return ""
    lower = val.lower()
    if any(lower.startswith(p) for p in PLACEHOLDER_PREFIXES):
        return ""
    if not val.isascii():
        return ""
    return val


def get_tmdb_api_key():
    return _clean_api_key(os.getenv("TMDB_API_KEY"))


def get_youtube_api_key():
    return _clean_api_key(os.getenv("YOUTUBE_API_KEY"))


def is_youtube_quota_available():
    return bool(get_youtube_api_key()) and time.time() >= _youtube_quota_cooldown_until


def _make_cache_key(prefix, params_dict):
    safe_copy = {k: v for k, v in sorted(params_dict.items()) if k != "api_key"}
    digest = hashlib.sha256(json.dumps(safe_copy, sort_keys=True).encode("utf-8")).hexdigest()[:24]
    return f"{prefix}:{digest}"


def get_genres(language="ko-KR"):
    """TMDB에서 영화 장르 목록을 가져옵니다."""
    api_key = get_tmdb_api_key()
    if not api_key:
        return []

    cache_key = f"genres:{language}"
    cached = db.get_query_cache(cache_key)
    if cached is not None:
        db.record_api_metric("tmdb", hit=True)
        return cached

    endpoint = f"{BASE_URL}/genre/movie/list"
    params = {"api_key": api_key, "language": language}
    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        genres = response.json().get("genres", [])
        if genres:
            db.set_query_cache(cache_key, "genres", genres, ttl_seconds=604800)
        return genres
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.error("장르 목록 조회 오류 (status=%s)", status)
        return []


def get_kr_ott_providers(language="ko-KR"):
    """한국(watch_region=KR) 기준 OTT 스트리밍 제공사 목록을 조회·캐싱합니다."""
    api_key = get_tmdb_api_key()
    if not api_key:
        return []

    cache_key = f"ott_providers:KR:{language}"
    cached = db.get_query_cache(cache_key)
    if cached is not None:
        db.record_api_metric("tmdb", hit=True)
        return cached

    endpoint = f"{BASE_URL}/watch/providers/movie"
    params = {"api_key": api_key, "language": language, "watch_region": "KR"}
    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        results = response.json().get("results", [])
        if results:
            db.set_query_cache(cache_key, "ott_providers", results, ttl_seconds=604800)
        return results
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.error("OTT 제공사 조회 오류 (status=%s)", status)
        return []


def get_popular_movies(page=1, language="ko-KR"):
    """TMDB에서 인기 영화 목록을 조회합니다 (12시간 쿼리 캐시 적용)."""
    api_key = get_tmdb_api_key()
    if not api_key:
        return []

    cache_key = f"popular:{language}:p{int(page)}"
    cached = db.get_query_cache(cache_key)
    if cached is not None:
        db.record_api_metric("tmdb", hit=True)
        return cached

    endpoint = f"{BASE_URL}/movie/popular"
    params = {"api_key": api_key, "language": language, "page": page}
    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        results = response.json().get("results", [])
        if results:
            db.set_query_cache(cache_key, "popular", results, ttl_seconds=43200)
        return results
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.error("인기 영화 조회 오류 (page=%s, status=%s)", page, status)
        return []


def search_movies_tmdb(query, page=1, language="ko-KR"):
    """영화 제목 키워드로 영화를 검색합니다 (24시간 쿼리 캐시 적용)."""
    api_key = get_tmdb_api_key()
    q = (query or "").strip()
    if not api_key or not q:
        return []

    params = {
        "api_key": api_key,
        "language": language,
        "query": q.lower(),
        "page": int(page),
        "include_adult": "false",
    }
    cache_key = _make_cache_key("search", params)
    cached = db.get_query_cache(cache_key)
    if cached is not None:
        db.record_api_metric("tmdb", hit=True)
        return cached

    endpoint = f"{BASE_URL}/search/movie"
    params["query"] = q
    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        results = response.json().get("results", [])
        db.set_query_cache(cache_key, "search", results, ttl_seconds=86400)
        return results
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.error("TMDB 영화 검색 오류 (status=%s)", status)
        return []


def discover_movies(
    genre_id=None,
    preferred_genres=None,
    excluded_genres=None,
    with_watch_providers=None,
    watch_region="KR",
    watch_monetization="flatrate",
    taste_mode="balanced",
    min_rating=None,
    original_language=None,
    year_from=None,
    year_to=None,
    page=1,
    language="ko-KR",
):
    """TMDB Discover 엔드포인트로 OTT·다중 장르·취향 조건 영화를 조회·캐싱합니다 (12시간 TTL)."""
    api_key = get_tmdb_api_key()
    if not api_key:
        return {"results": [], "page": page, "total_pages": 0}

    sort_map = {
        "balanced": "popularity.desc",
        "popular": "popularity.desc",
        "acclaimed": "vote_average.desc",
        "hidden_gem": "vote_average.desc",
        "latest": "primary_release_date.desc",
    }
    sort_by = sort_map.get(taste_mode, "popularity.desc")

    endpoint = f"{BASE_URL}/discover/movie"
    params = {
        "api_key": api_key,
        "language": language,
        "sort_by": sort_by,
        "include_adult": "false",
        "include_video": "false",
        "page": int(page),
    }

    if with_watch_providers:
        clean_prov = [str(int(p)) for p in with_watch_providers if str(p).isdigit()]
        if clean_prov:
            params["watch_region"] = watch_region
            params["with_watch_providers"] = "|".join(clean_prov)
            if watch_monetization:
                params["with_watch_monetization_types"] = watch_monetization

    if genre_id and str(genre_id) != "all":
        params["with_genres"] = str(genre_id)
    elif preferred_genres:
        clean_pref = [str(int(g)) for g in preferred_genres if str(g).isdigit()]
        if clean_pref:
            params["with_genres"] = "|".join(clean_pref)

    if excluded_genres:
        clean_excl = [str(int(g)) for g in excluded_genres if str(g).isdigit()]
        if clean_excl:
            params["without_genres"] = "|".join(clean_excl)

    if min_rating and float(min_rating) > 0:
        params["vote_average.gte"] = float(min_rating)
        params["vote_count.gte"] = 30

    if taste_mode == "acclaimed":
        params["vote_count.gte"] = max(int(params.get("vote_count.gte", 0)), 150)
    elif taste_mode == "hidden_gem":
        params["vote_count.gte"] = max(int(params.get("vote_count.gte", 0)), 40)
        params["vote_count.lte"] = 2500
    elif taste_mode == "latest":
        params["vote_count.gte"] = max(int(params.get("vote_count.gte", 0)), 5)
        if not year_to:
            params["primary_release_date.lte"] = date.today().isoformat()

    if original_language:
        params["with_original_language"] = str(original_language).strip()

    if year_from:
        params["primary_release_date.gte"] = f"{int(year_from):04d}-01-01"
    if year_to:
        params["primary_release_date.lte"] = f"{int(year_to):04d}-12-31"

    cache_key = _make_cache_key("discover", params)
    cached = db.get_query_cache(cache_key)
    if cached is not None:
        db.record_api_metric("tmdb", hit=True)
        return cached

    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        data = response.json()
        payload = {
            "results": data.get("results", []),
            "page": data.get("page", page),
            "total_pages": data.get("total_pages", 0),
        }
        if payload["results"]:
            db.set_query_cache(cache_key, "discover", payload, ttl_seconds=43200)
        return payload
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.error("Discover 영화 조회 오류 (status=%s)", status)
        return {"results": [], "page": page, "total_pages": 0}


def _fetch_tmdb_videos(movie_id, language):
    api_key = get_tmdb_api_key()
    if not api_key:
        return []
    endpoint = f"{BASE_URL}/movie/{movie_id}/videos"
    params = {"api_key": api_key, "language": language}
    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        return response.json().get("results", [])
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.warning("TMDB 비디오 조회 오류 (movie_id=%s, lang=%s, status=%s)", movie_id, language, status)
        return []


def get_movie_trailer(movie_id):
    """TMDB Videos API를 사용해 YouTube 할당량 소모 없이 공식 예고편/티저 정보를 조회합니다."""
    type_priority = {"Trailer": 0, "Teaser": 1, "Clip": 2}

    for lang in ("ko-KR", "en-US"):
        videos = _fetch_tmdb_videos(movie_id, lang)
        yt_videos = [v for v in videos if v.get("site") == "YouTube" and v.get("key")]
        if yt_videos:
            yt_videos.sort(
                key=lambda v: (
                    0 if v.get("official") else 1,
                    type_priority.get(v.get("type"), 3),
                )
            )
            chosen = yt_videos[0]
            vid = chosen["key"]
            return {
                "id": vid,
                "title": chosen.get("name") or "공식 예고편",
                "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                "link": f"https://www.youtube.com/watch?v={vid}",
            }
    return None


def search_youtube(query, max_results=1, official_only=False):
    """YouTube Data API v3에서 영상을 검색합니다 (할당량 403 보호 및 호출 통계 기록 포함)."""
    global _youtube_quota_cooldown_until

    yt_key = get_youtube_api_key()
    if not yt_key or time.time() < _youtube_quota_cooldown_until:
        return []

    fetch_count = max(max_results, 5) if official_only else max_results
    endpoint = f"{YOUTUBE_BASE_URL}/search"
    params = {
        "key": yt_key,
        "q": query,
        "part": "snippet",
        "type": "video",
        "maxResults": fetch_count,
        "videoEmbeddable": "true",
    }

    try:
        db.record_api_metric("youtube", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        if response.status_code in (400, 403):
            logger.warning("YouTube API 키 오류 또는 할당량 제한(status=%s): 30분간 호출을 유예합니다.", response.status_code)
            _youtube_quota_cooldown_until = time.time() + 1800
            return []
        response.raise_for_status()
        items = response.json().get("items", [])

        official_matches = []
        fallback_matches = []

        for item in items:
            vid = item.get("id", {}).get("videoId")
            snippet = item.get("snippet", {})
            if not vid:
                continue
            channel_title = snippet.get("channelTitle", "")
            video_title = snippet.get("title", "")
            thumbnails = snippet.get("thumbnails", {})
            thumb_url = (
                thumbnails.get("medium", {}).get("url")
                or thumbnails.get("high", {}).get("url")
                or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
            )
            entry = {
                "id": vid,
                "title": video_title,
                "channel": channel_title,
                "thumbnail": thumb_url,
                "link": f"https://www.youtube.com/watch?v={vid}",
            }

            if official_only:
                lower_channel = channel_title.lower()
                lower_title = video_title.lower()
                if any(kw in lower_channel for kw in OFFICIAL_CHANNEL_KEYWORDS):
                    official_matches.append(entry)
                elif any(kw in lower_title for kw in ("official", "ost", "soundtrack")):
                    fallback_matches.append(entry)
            else:
                official_matches.append(entry)

        chosen = official_matches if official_matches else fallback_matches
        return chosen[:max_results]
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.error("YouTube 검색 오류 (query=%s, status=%s)", query, status)
        return []
