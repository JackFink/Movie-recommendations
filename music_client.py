import os
import re
import html
import time
import hashlib
import logging
from datetime import datetime, timezone
from urllib.parse import quote
import requests

import db
import media_store
from tmdb_api_client import (
    YOUTUBE_BASE_URL,
    REQUEST_TIMEOUT,
    get_youtube_api_key,
    is_youtube_quota_available,
    search_youtube,
)

logger = logging.getLogger(__name__)

ITUNES_RSS_URL_TEMPLATE = "https://itunes.apple.com/{country}/rss/topsongs/limit={limit}/json"
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
MUSIC_CHART_TTL_SECONDS = int(os.getenv("MUSIC_CHART_TTL_SECONDS", "21600"))

# 대한민국 공인 써클차트(구 가온차트) 반영 기준 국내 이용 가능 8대 음원 스트리밍 플랫폼 전수 목록
DOMESTIC_MUSIC_PLATFORMS = [
    {
        "id": "melon",
        "name": "멜론",
        "url_template": "https://www.melon.com/search/total/index.htm?q={query}",
        "note": None,
    },
    {
        "id": "genie",
        "name": "지니뮤직",
        "url_template": "https://www.genie.co.kr/search/searchMain?query={query}",
        "note": None,
    },
    {
        "id": "flo",
        "name": "플로",
        "url_template": "https://www.music-flo.com/search/all?keyword={query}",
        "note": None,
    },
    {
        "id": "bugs",
        "name": "벅스",
        "url_template": "https://music.bugs.co.kr/search/integrated?q={query}",
        "note": None,
    },
    {
        "id": "vibe",
        "name": "네이버 바이브",
        "url_template": "https://vibe.naver.com/search?query={query}",
        "note": "2026-12-31 서비스 종료 예정",
    },
    {
        "id": "youtube_music",
        "name": "유튜브 뮤직",
        "url_template": "https://music.youtube.com/search?q={query}",
        "note": None,
    },
    {
        "id": "spotify",
        "name": "스포티파이",
        "url_template": "https://open.spotify.com/search/{query}",
        "note": None,
    },
    {
        "id": "apple_music",
        "name": "애플 뮤직",
        "url_template": "https://music.apple.com/kr/search?term={query}",
        "note": None,
    },
]

MUSIC_CHARTS = [
    {
        "code": "kr_popular",
        "label": "한국 인기 TOP 20",
        "region": "KR",
        "source": "youtube_chart",
        "badge": "국내 실시간",
        "description": "YouTube Data API 공식 한국 인기 음악 순위",
    },
    {
        "code": "us_top_songs",
        "label": "미국 Top Songs",
        "region": "US",
        "source": "itunes_rss",
        "badge": "미국 공식",
        "description": "Apple iTunes 미국 공식 인기 음원 순위",
    },
    {
        "code": "us_popular_mv",
        "label": "미국 인기 MV·음원",
        "region": "US",
        "source": "youtube_chart",
        "badge": "미국 실시간",
        "description": "YouTube Data API 공식 미국 인기 음악 순위",
    },
    {
        "code": "gb_top_songs",
        "label": "영국 Top Songs",
        "region": "GB",
        "source": "itunes_rss",
        "badge": "영국 공식",
        "description": "Apple iTunes 영국 공식 인기 음원 순위",
    },
    {
        "code": "jp_top_songs",
        "label": "일본 Top Songs",
        "region": "JP",
        "source": "itunes_rss",
        "badge": "일본 공식",
        "description": "Apple iTunes 일본 공식 인기 음원 순위",
    },
    {
        "code": "movie_ost",
        "label": "인기 영화 공식 OST",
        "region": "GLOBAL",
        "source": "movie_ost",
        "badge": "영화 OST",
        "description": "인기·개봉예정 영화 공식 사운드트랙 순위",
    },
]

MUSIC_CHART_MAP = {c["code"]: c for c in MUSIC_CHARTS}

_NOISE_BRACKET_RE = re.compile(
    r"(\[[^\]]*(?:mv|m/v|official|audio|video|lyric|lyrics|teaser|ost|live|4k|hd|가사|공식|뮤직비디오)[^\]]*\]"
    r"|\([^\)]*(?:mv|m/v|official|audio|video|lyric|lyrics|visualizer|teaser|live|4k|hd|가사|공식|뮤직비디오)[^\)]*\))",
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"\s*(?:\||｜|/|-)?\s*(?:official\s+(?:music\s+)?video|official\s+mv|official\s+audio|m/v|mv|lyric\s+video|visualizer)\s*$",
    re.IGNORECASE,
)
_CHANNEL_SUFFIX_RE = re.compile(
    r"\s*(?:-\s*topic|official|vevo|entertainment|music|records|labels?)\s*$",
    re.IGNORECASE,
)
_QUOTE_WRAP_RE = re.compile(r"^['\"‘’“”『「](.+?)['\"‘’“”』」]$")


def build_platform_links(title, artist_name=""):
    clean_title = (title or "").strip()
    clean_artist = (artist_name or "").strip()
    if clean_artist and clean_artist.lower() not in ("unknown artist", "various artists"):
        raw_query = f"{clean_artist} {clean_title}".strip()
    else:
        raw_query = clean_title
    encoded = quote(raw_query)
    links = []
    for p in DOMESTIC_MUSIC_PLATFORMS:
        links.append(
            {
                "id": p["id"],
                "name": p["name"],
                "url": p["url_template"].format(query=encoded),
                "note": p["note"],
            }
        )
    return links


def clean_channel_artist_name(channel_title):
    text = html.unescape(str(channel_title or "")).strip()
    if not text:
        return "Unknown Artist"
    cleaned = _CHANNEL_SUFFIX_RE.sub("", text).strip(" -_·|")
    return cleaned or text


def parse_video_music_title(raw_title, channel_title=""):
    """YouTube 영상 제목에서 노이즈 태그([MV], Official Video 등)를 제거하고 가수·곡명을 분리합니다."""
    unescaped = html.unescape(str(raw_title or "")).strip()
    fallback_artist = clean_channel_artist_name(channel_title)
    if not unescaped:
        return fallback_artist, "Untitled"

    cleaned = _NOISE_BRACKET_RE.sub(" ", unescaped)
    cleaned = _TRAILING_NOISE_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_·|/")

    # 패턴 1: 가수 '곡명' 또는 가수 "곡명"
    quoted_match = re.match(r"^(.{1,40}?)\s+['\"‘“『「]([^'\"’”』」]{1,80})['\"’”』」](.*)$", cleaned)
    if quoted_match:
        cand_artist = quoted_match.group(1).strip(" -_·|")
        cand_title = quoted_match.group(2).strip()
        if cand_artist and cand_title:
            return cand_artist, cand_title

    # 패턴 2: 가수 - 곡명 / 가수 _ 곡명 / 가수 – 곡명
    for sep in (" - ", " – ", " — ", " _ "):
        if sep in cleaned:
            left, right = cleaned.split(sep, 1)
            left = left.strip(" -_·|")
            right = _QUOTE_WRAP_RE.sub(r"\1", right.strip(" -_·|"))
            if left and right:
                return left, right

    clean_single = _QUOTE_WRAP_RE.sub(r"\1", cleaned)
    return fallback_artist, (clean_single or unescaped)


def _upgrade_itunes_artwork(url):
    val = (url or "").strip()
    if not val:
        return ""
    return re.sub(r"/\d+x\d+bb\.(jpg|png|webp)", r"/300x300bb.\1", val, flags=re.IGNORECASE)


def _extract_year(date_str):
    s = str(date_str or "").strip()
    if len(s) >= 4 and s[:4].isdigit():
        yr = int(s[:4])
        if 1900 <= yr <= 2100:
            return yr
    return None


def _normalize_token(text):
    return re.sub(r"[^0-9a-z가-힣]+", "", str(text or "").lower())


def lookup_itunes_song_metadata(title, artist_name="", country="US"):
    """공식 Apple iTunes Search API로 곡의 정식 앨범명·가수·발매연도·장르·앨범아트를 조회합니다."""
    clean_title = (title or "").strip()
    clean_artist = (artist_name or "").strip()
    if not clean_title:
        return None

    term = (
        f"{clean_artist} {clean_title}".strip()
        if clean_artist and clean_artist.lower() not in ("unknown artist",)
        else clean_title
    )
    params = {
        "term": term,
        "country": (country or "US").upper(),
        "media": "music",
        "entity": "song",
        "limit": 3,
    }
    try:
        db.record_api_metric("music", hit=False)
        resp = requests.get(ITUNES_SEARCH_URL, params=params, timeout=5)
        if resp.status_code != 200:
            return None
        results = resp.json().get("results") or []
    except requests.exceptions.RequestException as exc:
        logger.debug("iTunes 메타데이터 조회 생략 (term=%s, err=%s)", term, type(exc).__name__)
        return None

    if not results:
        return None

    norm_title = _normalize_token(clean_title)
    norm_artist = _normalize_token(clean_artist)
    chosen = None
    best_score = -1
    for item in results:
        it_title = _normalize_token(item.get("trackName"))
        it_artist = _normalize_token(item.get("artistName"))
        score = 0
        if norm_title and it_title:
            if norm_title == it_title:
                score += 4
            elif norm_title in it_title or it_title in norm_title:
                score += 2
        if norm_artist and it_artist:
            if norm_artist == it_artist or norm_artist in it_artist or it_artist in norm_artist:
                score += 3
        if score > best_score:
            best_score = score
            chosen = item

    if not chosen or best_score < 2:
        return None

    track_id = str(chosen.get("trackId") or "").strip()
    rel_date = str(chosen.get("releaseDate") or "").strip()[:10]
    artwork_url = _upgrade_itunes_artwork(chosen.get("artworkUrl100"))
    return {
        "itunes_track_id": track_id or None,
        "title": (chosen.get("trackName") or clean_title).strip(),
        "artist_name": (chosen.get("artistName") or clean_artist or "Unknown Artist").strip(),
        "album_name": (chosen.get("collectionName") or "").strip() or None,
        "release_date": rel_date or None,
        "release_year": _extract_year(rel_date),
        "genre": (chosen.get("primaryGenreName") or "").strip() or None,
        "duration_ms": chosen.get("trackTimeMillis"),
        "preview_url": (chosen.get("previewUrl") or "").strip() or None,
        "artwork_remote_url": artwork_url or None,
        "artwork_filename": f"it_{track_id}.jpg" if track_id and artwork_url else None,
    }


def _build_track_key(itunes_track_id=None, youtube_video_id=None, title="", artist_name=""):
    if itunes_track_id:
        return f"itunes_{itunes_track_id}"
    if youtube_video_id:
        return f"yt_{youtube_video_id}"
    digest = hashlib.sha256(f"{artist_name.lower()}::{title.lower()}".encode("utf-8")).hexdigest()[:16]
    return f"track_{digest}"


def fetch_itunes_top_songs_chart(country="US", limit=20):
    """공식 Apple iTunes 국가별 Top Songs RSS JSON 차트를 수집하고 정규화 트랙 목록을 반환합니다."""
    cc = (country or "US").lower()
    url = ITUNES_RSS_URL_TEMPLATE.format(country=cc, limit=max(1, min(int(limit), 50)))
    try:
        db.record_api_metric("music", hit=False)
        resp = requests.get(url, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        entries = resp.json().get("feed", {}).get("entry") or []
    except requests.exceptions.RequestException as exc:
        logger.warning("iTunes Top Songs 조회 오류 (country=%s, err=%s)", country, exc)
        return []

    if isinstance(entries, dict):
        entries = [entries]

    tracks = []
    for entry in entries[:limit]:
        it_id = str(entry.get("id", {}).get("attributes", {}).get("im:id") or "").strip()
        title = (entry.get("im:name", {}).get("label") or "").strip()
        artist = (entry.get("im:artist", {}).get("label") or "Unknown Artist").strip()
        album = (entry.get("im:collection", {}).get("im:name", {}).get("label") or "").strip() or None
        rel_raw = (entry.get("im:releaseDate", {}).get("label") or "").strip()
        rel_date = rel_raw[:10] if len(rel_raw) >= 10 else None
        rel_year = _extract_year(rel_raw)
        genre = (entry.get("category", {}).get("attributes", {}).get("label") or "").strip() or None

        images = entry.get("im:image") or []
        raw_img = images[-1].get("label") if images and isinstance(images, list) else ""
        artwork_url = _upgrade_itunes_artwork(raw_img)

        preview_url = None
        duration_ms = None
        links = entry.get("link") or []
        if isinstance(links, dict):
            links = [links]
        for lk in links:
            attrs = lk.get("attributes") or {}
            if attrs.get("im:assetType") == "preview" or str(attrs.get("type") or "").startswith("audio/"):
                preview_url = (attrs.get("href") or "").strip() or None
                dur_el = lk.get("im:duration", {}).get("label")
                if dur_el and str(dur_el).isdigit():
                    duration_ms = int(dur_el)
                break

        if not title:
            continue

        existing = db.find_existing_music_track(itunes_track_id=it_id, title=title, artist_name=artist)
        tkey = existing["track_key"] if existing else _build_track_key(itunes_track_id=it_id, title=title, artist_name=artist)
        tracks.append(
            {
                "track_key": tkey,
                "title": title,
                "artist_name": artist,
                "album_name": album or f"{title} - Single",
                "release_year": rel_year,
                "release_date": rel_date,
                "genre": genre,
                "duration_ms": duration_ms,
                "itunes_track_id": it_id or None,
                "youtube_video_id": existing.get("youtube_video_id") if existing else None,
                "movie_id": existing.get("movie_id") if existing else None,
                "artwork_remote_url": artwork_url or None,
                "artwork_filename": f"it_{it_id}.jpg" if it_id and artwork_url else None,
                "preview_url": preview_url,
                "source_provider": f"itunes_{cc}",
                "metadata_enriched": 1,
            }
        )
    return tracks


def fetch_youtube_popular_music_chart(region_code="KR", limit=20, enrich_metadata=True):
    """YouTube Data API v3 공식 인기 음악 차트(videoCategoryId=10)를 수집하고 앨범·가수·연도를 보강합니다."""
    yt_key = get_youtube_api_key()
    if not yt_key or not is_youtube_quota_available():
        return []

    endpoint = f"{YOUTUBE_BASE_URL}/videos"
    params = {
        "key": yt_key,
        "part": "snippet",
        "chart": "mostPopular",
        "videoCategoryId": "10",
        "regionCode": (region_code or "KR").upper(),
        "maxResults": max(1, min(int(limit), 50)),
    }
    try:
        db.record_api_metric("youtube", hit=False)
        resp = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        items = resp.json().get("items") or []
    except requests.exceptions.RequestException as exc:
        logger.warning("YouTube 인기 음악 차트 조회 오류 (region=%s, err=%s)", region_code, exc)
        return []

    tracks = []
    search_country = "JP" if str(region_code).upper() == "JP" else "US"
    for item in items[:limit]:
        vid = str(item.get("id") or "").strip()
        snippet = item.get("snippet") or {}
        raw_title = snippet.get("title") or ""
        channel_title = snippet.get("channelTitle") or ""
        published_at = str(snippet.get("publishedAt") or "").strip()
        pub_date = published_at[:10] if len(published_at) >= 10 else None
        pub_year = _extract_year(published_at)

        if not vid or not raw_title:
            continue

        existing = db.find_existing_music_track(youtube_video_id=vid)
        if existing and existing.get("metadata_enriched"):
            db.record_api_metric("music", hit=True)
            tracks.append(existing)
            continue

        parsed_artist, parsed_title = parse_video_music_title(raw_title, channel_title=channel_title)
        enriched = (
            lookup_itunes_song_metadata(parsed_title, artist_name=parsed_artist, country=search_country)
            if enrich_metadata
            else None
        )

        thumbs = snippet.get("thumbnails") or {}
        yt_thumb = (
            thumbs.get("high", {}).get("url")
            or thumbs.get("medium", {}).get("url")
            or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        )

        if enriched:
            matched_existing = db.find_existing_music_track(
                itunes_track_id=enriched.get("itunes_track_id"),
                youtube_video_id=vid,
            )
            tkey = (
                matched_existing["track_key"]
                if matched_existing
                else _build_track_key(
                    itunes_track_id=enriched.get("itunes_track_id"),
                    youtube_video_id=vid,
                    title=enriched["title"],
                    artist_name=enriched["artist_name"],
                )
            )
            tracks.append(
                {
                    "track_key": tkey,
                    "title": enriched["title"],
                    "artist_name": enriched["artist_name"],
                    "album_name": enriched.get("album_name") or f"{enriched['title']} - Single",
                    "release_year": enriched.get("release_year") or pub_year,
                    "release_date": enriched.get("release_date") or pub_date,
                    "genre": enriched.get("genre") or "Music",
                    "duration_ms": enriched.get("duration_ms"),
                    "itunes_track_id": enriched.get("itunes_track_id"),
                    "youtube_video_id": vid,
                    "movie_id": matched_existing.get("movie_id") if matched_existing else None,
                    "artwork_remote_url": enriched.get("artwork_remote_url") or yt_thumb,
                    "artwork_filename": enriched.get("artwork_filename") or f"yt_{vid}.jpg",
                    "preview_url": enriched.get("preview_url"),
                    "source_provider": f"youtube_{str(region_code).lower()}",
                    "metadata_enriched": 1,
                }
            )
        else:
            tkey = existing["track_key"] if existing else _build_track_key(youtube_video_id=vid, title=parsed_title, artist_name=parsed_artist)
            tracks.append(
                {
                    "track_key": tkey,
                    "title": parsed_title,
                    "artist_name": parsed_artist,
                    "album_name": f"{parsed_title} (Single / MV)",
                    "release_year": pub_year,
                    "release_date": pub_date,
                    "genre": "K-Pop / Music" if str(region_code).upper() == "KR" else "Music",
                    "duration_ms": None,
                    "itunes_track_id": None,
                    "youtube_video_id": vid,
                    "movie_id": None,
                    "artwork_remote_url": yt_thumb,
                    "artwork_filename": f"yt_{vid}.jpg",
                    "preview_url": None,
                    "source_provider": f"youtube_{str(region_code).lower()}",
                    "metadata_enriched": 1 if enrich_metadata else 0,
                }
            )
    return tracks


def build_movie_ost_chart(limit=20, allow_youtube_lookup=True, enrich_metadata=True):
    """DB에 저장된 인기·개봉예정 영화의 공식 OST를 기반으로 영화 OST 차트와 음원 메타데이터를 구축합니다."""
    seed_movies = db.fetch_ost_seed_movies(limit=max(limit + 8, 25))
    tracks = []
    yt_lookups_done = 0

    for mv in seed_movies:
        if len(tracks) >= limit:
            break
        mid = mv["id"]
        m_title = (mv.get("title") or "").strip()
        orig_title = (mv.get("original_title") or m_title).strip()
        rel_date = (mv.get("release_date") or "").strip()[:10] or None
        rel_year = mv.get("release_year") or _extract_year(rel_date)

        ost_vid = (mv.get("ost_id") or "").strip()
        ost_raw_title = (mv.get("ost_title") or "").strip()

        if not ost_vid and allow_youtube_lookup and not mv.get("ost_checked") and yt_lookups_done < 5 and is_youtube_quota_available():
            found = search_youtube(f"{orig_title} official soundtrack OST", max_results=1, official_only=True)
            yt_lookups_done += 1
            if found:
                db.save_ost_cache(mid, found[0])
                ost_vid = found[0]["id"]
                ost_raw_title = found[0]["title"]
            else:
                db.save_ost_cache(mid, None)

        existing = db.find_existing_music_track(youtube_video_id=ost_vid) if ost_vid else None
        if existing and existing.get("metadata_enriched"):
            db.record_api_metric("music", hit=True)
            tracks.append(existing)
            continue

        if ost_raw_title:
            cand_artist, cand_title = parse_video_music_title(ost_raw_title, channel_title=f"{m_title} OST")
        else:
            cand_artist = f"{m_title} Soundtrack"
            cand_title = f"{m_title} Main Theme"

        enriched = (
            lookup_itunes_song_metadata(f"{orig_title} soundtrack", artist_name="", country="US")
            if enrich_metadata
            else None
        )

        if enriched:
            tkey = _build_track_key(
                itunes_track_id=enriched.get("itunes_track_id"),
                youtube_video_id=ost_vid or None,
                title=enriched["title"],
                artist_name=enriched["artist_name"],
            )
            tracks.append(
                {
                    "track_key": tkey,
                    "title": enriched["title"],
                    "artist_name": enriched["artist_name"],
                    "album_name": enriched.get("album_name") or f"{m_title} (Original Motion Picture Soundtrack)",
                    "release_year": enriched.get("release_year") or rel_year,
                    "release_date": enriched.get("release_date") or rel_date,
                    "genre": enriched.get("genre") or "Soundtrack",
                    "duration_ms": enriched.get("duration_ms"),
                    "itunes_track_id": enriched.get("itunes_track_id"),
                    "youtube_video_id": ost_vid or None,
                    "movie_id": mid,
                    "artwork_remote_url": enriched.get("artwork_remote_url")
                    or (f"https://i.ytimg.com/vi/{ost_vid}/hqdefault.jpg" if ost_vid else None),
                    "artwork_filename": enriched.get("artwork_filename")
                    or (f"yt_{ost_vid}.jpg" if ost_vid else None),
                    "preview_url": enriched.get("preview_url"),
                    "source_provider": "movie_ost",
                    "metadata_enriched": 1,
                }
            )
        elif ost_vid or mv.get("poster_path"):
            poster_clean = str(mv.get("poster_path") or "").lstrip("/")
            art_remote = (
                f"https://i.ytimg.com/vi/{ost_vid}/hqdefault.jpg"
                if ost_vid
                else (f"https://image.tmdb.org/t/p/w500/{poster_clean}" if poster_clean else None)
            )
            art_file = f"yt_{ost_vid}.jpg" if ost_vid else (f"ost_{mid}.jpg" if poster_clean else None)
            tkey = f"yt_{ost_vid}" if ost_vid else f"ost_movie_{mid}"
            tracks.append(
                {
                    "track_key": tkey,
                    "title": cand_title,
                    "artist_name": cand_artist,
                    "album_name": f"{m_title} OST",
                    "release_year": rel_year,
                    "release_date": rel_date,
                    "genre": "Soundtrack",
                    "duration_ms": None,
                    "itunes_track_id": None,
                    "youtube_video_id": ost_vid or None,
                    "movie_id": mid,
                    "artwork_remote_url": art_remote,
                    "artwork_filename": art_file,
                    "preview_url": None,
                    "source_provider": "movie_ost",
                    "metadata_enriched": 1 if enrich_metadata else 0,
                }
            )

    return tracks


def _is_chart_fresh(updated_at_iso, ttl_seconds=MUSIC_CHART_TTL_SECONDS):
    if not updated_at_iso:
        return False
    try:
        dt = datetime.fromisoformat(str(updated_at_iso))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - dt).total_seconds()
        return age < ttl_seconds
    except ValueError:
        return False


def serialize_music_track(row, rank_order=None):
    artwork_filename = row.get("artwork_filename")
    yt_id = (row.get("youtube_video_id") or "").strip() or None
    artwork_cache_url = media_store.build_music_artwork_cache_url(artwork_filename)
    if not artwork_cache_url and yt_id:
        artwork_cache_url = media_store.build_yt_thumb_cache_url(yt_id)

    title = (row.get("title") or "").strip()
    artist = (row.get("artist_name") or "Unknown Artist").strip()
    return {
        "rank": rank_order if rank_order is not None else row.get("rank_order"),
        "track_key": row.get("track_key"),
        "title": title,
        "artist_name": artist,
        "album_name": row.get("album_name") or f"{title} - Single",
        "release_year": row.get("release_year"),
        "release_date": row.get("release_date"),
        "genre": row.get("genre") or "Music",
        "duration_ms": row.get("duration_ms"),
        "itunes_track_id": row.get("itunes_track_id"),
        "youtube_video_id": yt_id,
        "youtube_link": f"https://www.youtube.com/watch?v={yt_id}" if yt_id else None,
        "movie_id": row.get("movie_id"),
        "movie_title": row.get("movie_title"),
        "artwork_cache_url": artwork_cache_url,
        "artwork_remote_url": row.get("artwork_remote_url"),
        "preview_url": row.get("preview_url"),
        "source_provider": row.get("source_provider"),
        "platform_links": build_platform_links(title, artist),
    }


def sync_music_chart(chart_code, limit=20, enrich_metadata=True):
    meta = MUSIC_CHART_MAP.get(chart_code)
    if not meta:
        return []

    source = meta["source"]
    region = meta["region"]
    if source == "youtube_chart":
        tracks = fetch_youtube_popular_music_chart(region_code=region, limit=limit, enrich_metadata=enrich_metadata)
    elif source == "itunes_rss":
        tracks = fetch_itunes_top_songs_chart(country=region, limit=limit)
    elif source == "movie_ost":
        tracks = build_movie_ost_chart(limit=limit, allow_youtube_lookup=True, enrich_metadata=enrich_metadata)
    else:
        tracks = []

    if tracks:
        db.upsert_music_tracks(tracks)
        ordered_keys = list(dict.fromkeys(t["track_key"] for t in tracks if t.get("track_key")))
        db.replace_music_chart_entries(chart_code, ordered_keys[:limit])
    return tracks


def get_or_sync_music_chart(chart_code, limit=20, force_refresh=False):
    code = chart_code if chart_code in MUSIC_CHART_MAP else "kr_popular"
    meta = MUSIC_CHART_MAP[code]

    cached = db.fetch_music_chart(code, limit=limit)
    if cached["items"] and not force_refresh and _is_chart_fresh(cached["updated_at"]):
        db.record_api_metric("music", hit=True)
        return {
            "chart": meta,
            "updated_at": cached["updated_at"],
            "cached": True,
            "items": [serialize_music_track(r) for r in cached["items"]],
        }

    sync_music_chart(code, limit=limit, enrich_metadata=True)
    refreshed = db.fetch_music_chart(code, limit=limit)
    return {
        "chart": meta,
        "updated_at": refreshed["updated_at"],
        "cached": False,
        "items": [serialize_music_track(r) for r in refreshed["items"]],
    }


def resolve_track_youtube_video(track_key):
    """iTunes 차트 곡 등 아직 YouTube 영상 ID가 없는 트랙을 클릭할 때 1회 공식 영상을 검색·영구 저장합니다."""
    track = db.get_music_track(track_key)
    if not track:
        return None

    existing_vid = (track.get("youtube_video_id") or "").strip()
    if existing_vid:
        db.record_api_metric("youtube", hit=True)
        return {
            "track_key": track_key,
            "youtube_video_id": existing_vid,
            "youtube_link": f"https://www.youtube.com/watch?v={existing_vid}",
            "title": f"{track['artist_name']} - {track['title']}",
            "cached": True,
        }

    query = f"{track['artist_name']} {track['title']} official audio MV"
    found = search_youtube(query, max_results=1, official_only=False)
    if found:
        vid = found[0]["id"]
        db.update_music_track_youtube_id(track_key, vid)
        return {
            "track_key": track_key,
            "youtube_video_id": vid,
            "youtube_link": f"https://www.youtube.com/watch?v={vid}",
            "title": found[0].get("title") or f"{track['artist_name']} - {track['title']}",
            "cached": False,
        }
    return {
        "track_key": track_key,
        "youtube_video_id": None,
        "preview_url": track.get("preview_url"),
        "title": f"{track['artist_name']} - {track['title']}",
        "cached": False,
    }


def sync_all_music_charts(limit=20, prefetch_artworks=True):
    total_synced = 0
    for chart in MUSIC_CHARTS:
        code = chart["code"]
        tracks = sync_music_chart(code, limit=limit, enrich_metadata=True)
        total_synced += len(tracks)
        if prefetch_artworks:
            for t in tracks[:10]:
                fname = t.get("artwork_filename")
                rurl = t.get("artwork_remote_url")
                if fname and rurl:
                    media_store.get_or_cache_music_artwork(fname, remote_url=rurl)
        time.sleep(0.1)
    return total_synced
