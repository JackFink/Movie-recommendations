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


def get_kr_upcoming_movies(page=1, language="ko-KR"):
    """대한민국(region=KR) 상영관 개봉예정작 목록을 조회합니다 (12시간 쿼리 캐시 적용)."""
    api_key = get_tmdb_api_key()
    if not api_key:
        return []

    today_str = date.today().isoformat()
    cache_key = f"upcoming:KR:{language}:{today_str}:p{int(page)}"
    cached = db.get_query_cache(cache_key)
    if cached is not None:
        db.record_api_metric("tmdb", hit=True)
        return cached

    endpoint = f"{BASE_URL}/movie/upcoming"
    params = {
        "api_key": api_key,
        "language": language,
        "region": "KR",
        "page": int(page),
    }
    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        results = response.json().get("results", [])
        if results:
            db.set_query_cache(cache_key, "upcoming_kr", results, ttl_seconds=43200)
        return results
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.error("한국 개봉예정작 조회 오류 (page=%s, status=%s)", page, status)
        return []


def discover_kr_upcoming_theatrical(genre_id=None, sort_mode="date", page=1, language="ko-KR"):
    """대한민국 상영관(with_release_type=2|3) 개봉예정작을 오늘 이후 기준으로 탐색·캐싱합니다."""
    api_key = get_tmdb_api_key()
    if not api_key:
        return {"results": [], "page": page, "total_pages": 0}

    today_str = date.today().isoformat()
    sort_by = "release_date.asc" if sort_mode == "date" else "popularity.desc"
    params = {
        "api_key": api_key,
        "language": language,
        "region": "KR",
        "release_date.gte": today_str,
        "with_release_type": "2|3",
        "sort_by": sort_by,
        "include_adult": "false",
        "include_video": "false",
        "page": int(page),
    }
    if genre_id and str(genre_id) != "all":
        params["with_genres"] = str(genre_id)

    cache_key = _make_cache_key(f"discover_kr_upcoming:{today_str}", params)
    cached = db.get_query_cache(cache_key)
    if cached is not None:
        db.record_api_metric("tmdb", hit=True)
        return cached

    endpoint = f"{BASE_URL}/discover/movie"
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
            db.set_query_cache(cache_key, "discover_upcoming_kr", payload, ttl_seconds=43200)
        return payload
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.error("한국 상영관 예정작 Discover 오류 (status=%s)", status)
        return {"results": [], "page": page, "total_pages": 0}


def parse_kr_theatrical_from_release_dates(results_list, today_iso=None):
    """TMDB /release_dates 응답 배열에서 한국 상영관(type 2, 3) 개봉일·관람등급·재개봉 여부를 추출합니다."""
    today_str = today_iso or date.today().isoformat()
    earliest_global_year = None
    kr_entries = []

    for country_block in results_list or []:
        iso = country_block.get("iso_3166_1")
        entries = country_block.get("release_dates") or []
        for entry in entries:
            d_str = (entry.get("release_date") or "")[:10]
            if len(d_str) >= 4 and d_str[:4].isdigit():
                yr = int(d_str[:4])
                if earliest_global_year is None or yr < earliest_global_year:
                    earliest_global_year = yr
        if iso == "KR":
            kr_entries.extend(entries)

    if not kr_entries:
        return None

    # 관람등급 폴백 (영화제 type=1 항목에만 등급이 먼저 기재된 경우 대응)
    fallback_cert = ""
    premiere_note = ""
    for e in kr_entries:
        c = (e.get("certification") or "").strip()
        if c and not fallback_cert:
            fallback_cert = c
        if e.get("type") == 1 and (e.get("note") or "").strip() and not premiere_note:
            premiere_note = (e.get("note") or "").strip()

    theatrical = []
    for e in kr_entries:
        rtype = e.get("type")
        d_str = (e.get("release_date") or "")[:10]
        if rtype in (2, 3) and len(d_str) == 10:
            theatrical.append(
                {
                    "date": d_str,
                    "type": int(rtype),
                    "cert": (e.get("certification") or "").strip(),
                    "note": (e.get("note") or "").strip(),
                }
            )

    if not theatrical:
        return None

    upcoming_theatrical = [t for t in theatrical if t["date"] >= today_str]
    if upcoming_theatrical:
        # 곧 다가오는 상영관 개봉일 최우선 (동일 날짜면 정식 개봉 type=3 우선)
        upcoming_theatrical.sort(key=lambda t: (t["date"], 0 if t["type"] == 3 else 1))
        chosen = upcoming_theatrical[0]
    else:
        # 기개봉작은 가장 최근 상영관 개봉일 선택
        theatrical.sort(key=lambda t: (t["date"], 1 if t["type"] == 3 else 0), reverse=True)
        chosen = theatrical[0]

    cert = chosen["cert"] or fallback_cert
    notes = []
    if earliest_global_year and chosen["date"][:4].isdigit():
        if int(chosen["date"][:4]) - earliest_global_year >= 2:
            notes.append("극장 재개봉")
    if chosen["note"]:
        notes.append(chosen["note"])
    elif chosen["type"] == 2:
        notes.append("제한 상영관 개봉")

    return {
        "kr_release_date": chosen["date"],
        "release_type": chosen["type"],
        "certification": cert,
        "release_note": " · ".join(notes),
    }


def get_movie_kr_theatrical_info(movie_id, today_iso=None):
    """TMDB /movie/{id}/release_dates를 호출해 대한민국 상영관 개봉 정보를 추출합니다."""
    api_key = get_tmdb_api_key()
    if not api_key:
        return None

    endpoint = f"{BASE_URL}/movie/{movie_id}/release_dates"
    params = {"api_key": api_key}
    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        results_list = response.json().get("results", [])
        return parse_kr_theatrical_from_release_dates(results_list, today_iso=today_iso)
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.warning("한국 개봉일 상세 조회 오류 (movie_id=%s, status=%s)", movie_id, status)
        return None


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


def get_movie_full_details(movie_id, language="ko-KR"):
    """단일 TMDB 호출(append_to_response=credits)로 영화 러닝타임·줄거리 전문·감독·출연진을 수집합니다."""
    api_key = get_tmdb_api_key()
    if not api_key:
        return None

    endpoint = f"{BASE_URL}/movie/{int(movie_id)}"
    params = {
        "api_key": api_key,
        "language": language,
        "append_to_response": "credits",
    }
    try:
        db.record_api_metric("tmdb", hit=False)
        response = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "network_error")
        logger.warning("영화 상세·출연진 조회 오류 (movie_id=%s, status=%s)", movie_id, status)
        return None

    credits = data.get("credits") or {}
    directors = []
    seen_dirs = set()
    for crew in credits.get("crew") or []:
        if crew.get("job") == "Director" and crew.get("name"):
            key = crew.get("id") or crew.get("name")
            if key not in seen_dirs:
                seen_dirs.add(key)
                directors.append(
                    {
                        "id": crew.get("id"),
                        "name": crew["name"],
                        "profile_path": crew.get("profile_path"),
                    }
                )

    cast_list = []
    for actor in (credits.get("cast") or [])[:30]:
        if not actor.get("name"):
            continue
        cast_list.append(
            {
                "id": actor.get("id"),
                "name": actor["name"],
                "character": (actor.get("character") or "").strip(),
                "profile_path": actor.get("profile_path"),
            }
        )

    countries = [
        c["name"]
        for c in (data.get("production_countries") or [])
        if c.get("name")
    ]
    genre_ids = [int(g["id"]) for g in (data.get("genres") or []) if g.get("id")]

    movie_base = {
        "id": data.get("id") or int(movie_id),
        "title": data.get("title") or data.get("original_title") or f"영화 #{movie_id}",
        "original_title": data.get("original_title") or "",
        "original_language": data.get("original_language") or "",
        "overview": data.get("overview") or "",
        "poster_path": data.get("poster_path"),
        "backdrop_path": data.get("backdrop_path"),
        "release_date": data.get("release_date") or "",
        "popularity": data.get("popularity") or 0.0,
        "vote_average": data.get("vote_average") or 0.0,
        "vote_count": data.get("vote_count") or 0,
        "genre_ids": genre_ids,
    }

    return {
        "movie_base": movie_base,
        "runtime": data.get("runtime"),
        "tagline": (data.get("tagline") or "").strip(),
        "overview_full": (data.get("overview") or "").strip(),
        "directors": directors,
        "cast": cast_list,
        "countries": countries,
    }
