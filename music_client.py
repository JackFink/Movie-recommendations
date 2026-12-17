import os
import re
import json
import html
import time
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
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
ITUNES_LOOKUP_URL = "https://itunes.apple.com/lookup"
DEEZER_SEARCH_URL = "https://api.deezer.com/search"
DEEZER_ALBUM_URL_TEMPLATE = "https://api.deezer.com/album/{album_id}"
MUSICBRAINZ_ARTIST_URL = "https://musicbrainz.org/ws/2/artist"
MUSIC_CHART_TTL_SECONDS = int(os.getenv("MUSIC_CHART_TTL_SECONDS", "21600"))

_ARTIST_SUBGENRE_CACHE = {}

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

# Google 공식 YouTube Music Global Charts (UCrKZcyOJVWnJ60zM1XWllNw) 재생목록 기반 8개 탭 (차트별 원본 곡 수 유동 노출)
MUSIC_CHARTS = [
    {
        "code": "kr_ytm_songs",
        "label": "한국 인기곡",
        "region": "KR",
        "source": "ytm_playlist",
        "playlist_id": "PL4fGSI1pDJn6jXS_Tv_N9B8Z0HTRVJE0m",
        "badge": "YouTube Music",
        "description": "YouTube Music 공식 한국 인기곡 순위 (Top Songs South Korea)",
    },
    {
        "code": "global_ytm_songs",
        "label": "글로벌 인기곡",
        "region": "GLOBAL",
        "source": "ytm_playlist",
        "playlist_id": "PL4fGSI1pDJn6puJdseH2Rt9sMvt9E2M4i",
        "badge": "YouTube Music",
        "description": "YouTube Music 공식 전 세계 글로벌 인기곡 순위 (Top Songs Global)",
    },
    {
        "code": "kr_ytm_mv",
        "label": "한국 일간 인기 MV",
        "region": "KR",
        "source": "ytm_playlist",
        "playlist_id": "PL4fGSI1pDJn6Q7vxp4-2ETPMtSuAPuZ8Y",
        "badge": "YouTube Music",
        "description": "YouTube Music 공식 한국 일간 인기 뮤직비디오 순위",
    },
    {
        "code": "kr_ytm_shorts",
        "label": "한국 쇼츠 인기곡",
        "region": "KR",
        "source": "ytm_playlist",
        "playlist_id": "PL4fGSI1pDJn4oJ3H-ggbThNvEuMVN9whP",
        "badge": "YouTube Music",
        "description": "YouTube Music 공식 한국 쇼츠 일간 인기곡 순위",
    },
    {
        "code": "us_ytm_songs",
        "label": "미국 인기곡",
        "region": "US",
        "source": "ytm_playlist",
        "playlist_id": "PL4fGSI1pDJn6O1LS0XSdF3RyO0Rq_LDeI",
        "badge": "YouTube Music",
        "description": "YouTube Music 공식 미국 인기곡 순위 (Top Songs United States)",
    },
    {
        "code": "gb_ytm_songs",
        "label": "영국 인기곡",
        "region": "GB",
        "source": "ytm_playlist",
        "playlist_id": "PL4fGSI1pDJn6_f5P3MnzXg9l3GDfnSlXa",
        "badge": "YouTube Music",
        "description": "YouTube Music 공식 영국 인기곡 순위 (Top Songs United Kingdom)",
    },
    {
        "code": "jp_ytm_songs",
        "label": "일본 인기곡",
        "region": "JP",
        "source": "ytm_playlist",
        "playlist_id": "PL4fGSI1pDJn4-UIb6RKHdxam-oAUULIGB",
        "badge": "YouTube Music",
        "description": "YouTube Music 공식 일본 인기곡 순위 (Top Songs Japan)",
    },
    {
        "code": "movie_ost",
        "label": "인기 영화 공식 OST",
        "region": "GLOBAL",
        "source": "movie_ost",
        "playlist_id": None,
        "badge": "영화 OST",
        "description": "인기·개봉예정 영화 공식 사운드트랙 순위",
    },
]

MUSIC_CHART_MAP = {c["code"]: c for c in MUSIC_CHARTS}

LEGACY_CHART_ALIASES = {
    "kr_popular": "kr_ytm_songs",
    "us_top_songs": "us_ytm_songs",
    "us_popular_mv": "us_ytm_songs",
    "gb_top_songs": "gb_ytm_songs",
    "jp_top_songs": "jp_ytm_songs",
}

# Wikipedia 토픽 · Deezer · MusicBrainz 세부 장르 -> 한글 표준 세부 장르 매핑
SUBGENRE_TOKEN_MAP = (
    (("hip_hop", "hip hop", "hip-hop", "rap", "trap", "k-hip-hop", "boom bap"), "힙합/랩"),
    (("rhythm_and_blues", "r&b", "contemporary r&b", "neo soul", "neo-soul"), "R&B"),
    (("soul_music", "soul"), "소울"),
    (("korean ballad", "k-ballad", "ballad"), "발라드"),
    (("singer-songwriter", "singer_songwriter"), "싱어송라이터"),
    (("dance-pop", "dance pop", "dance_music", "dance"), "댄스 팝"),
    (("electronic_music", "electronic", "electropop", "synth-pop", "synthpop", "edm", "house", "techno"), "일렉트로닉"),
    (("independent_music", "indie", "alternative", "shoegaze", "dream pop"), "인디/얼터너티브"),
    (("heavy_metal", "metal"), "메탈"),
    (("punk_rock", "punk"), "펑크"),
    (("rock_music", "pop_rock", "pop rock", "hard rock", "rock", "band"), "록/밴드"),
    (("jazz", "bossa nova"), "재즈"),
    (("classical_music", "classical", "orchestra"), "클래식"),
    (("folk_music", "folk", "acoustic"), "포크/어쿠스틱"),
    (("country_music", "country"), "컨트리"),
    (("latin_music", "latin", "reggaeton"), "라틴"),
    (("reggae", "ska"), "레게"),
    (("blues", "funk"), "블루스/펑크"),
    (("Christian_music", "christian", "gospel"), "가스펠/CCM"),
    (("soundtrack", "film score", "original score"), "사운드트랙"),
    (("pop_music", "synth", "pop"), "팝"),
)

_EQUIVALENT_GENRE_PAIRS = {
    "pop": "팝",
    "팝": "팝",
    "hip-hop/rap": "힙합/랩",
    "hip hop/rap": "힙합/랩",
    "힙합/랩": "힙합/랩",
    "r&b/soul": "R&B",
    "r&b": "R&B",
    "electronic": "일렉트로닉",
    "일렉트로닉": "일렉트로닉",
    "dance": "댄스 팝",
    "댄스 팝": "댄스 팝",
    "alternative": "인디/얼터너티브",
    "인디/얼터너티브": "인디/얼터너티브",
    "rock": "록/밴드",
    "록/밴드": "록/밴드",
    "jazz": "재즈",
    "재즈": "재즈",
    "classical": "클래식",
    "클래식": "클래식",
    "country": "컨트리",
    "컨트리": "컨트리",
    "latin": "라틴",
    "라틴": "라틴",
    "reggae": "레게",
    "레게": "레게",
    "soundtrack": "사운드트랙",
    "사운드트랙": "사운드트랙",
}

_IGNORED_GENERIC_GENRES = {
    "music",
    "music_of_asia",
    "asian music",
    "music_of_latin_america",
    "world",
    "k-pop",
    "kpop",
    "j-pop",
    "jpop",
    "performing_arts",
    "entertainment",
}

_NOISE_BRACKET_RE = re.compile(
    r"(\[[^\]]*(?:mv|m/v|official|audio|video|lyric|lyrics|teaser|ost|live|4k|hd|가사|공식|뮤직비디오|performance|visualizer)[^\]]*\]"
    r"|\([^\)]*(?:mv|m/v|official|audio|video|lyric|lyrics|visualizer|teaser|live|4k|hd|가사|공식|뮤직비디오|performance)[^\)]*\))",
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"\s*(?:\||｜|/|-)?\s*(?:official\s+(?:music\s+)?video|official\s+mv|official\s+audio|visual\s+artwork|m/v|mv|lyric\s+video|visualizer|film)\s*$",
    re.IGNORECASE,
)
_CHANNEL_SUFFIX_RE = re.compile(
    r"\s*(?:-\s*topic|official|vevo|entertainment|music|records|labels?|world|tv)\s*$",
    re.IGNORECASE,
)
_QUOTE_WRAP_RE = re.compile(r"^['\"‘’“”『「](.+?)['\"‘’“”』」]$")
_ISO_DUR_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", re.IGNORECASE)


def parse_iso8601_duration_ms(iso_str):
    s = str(iso_str or "").strip()
    m = _ISO_DUR_RE.match(s)
    if not m:
        return None
    hrs = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    secs = int(m.group(3) or 0)
    total_sec = hrs * 3600 + mins * 60 + secs
    return total_sec * 1000 if total_sec > 0 else None


def map_raw_tags_to_ko_subgenres(raw_tags):
    """외부 API의 영문 장르/토픽 문자열 목록을 한국어 표준 세부 장르 리스트로 변환합니다."""
    mapped = []
    for raw in (raw_tags or []):
        token = str(raw or "").strip()
        if not token:
            continue
        if "/wiki/" in token:
            token = token.split("/wiki/")[-1]
        lower = token.lower().strip()
        if lower in _IGNORED_GENERIC_GENRES:
            continue
        for keywords, ko_label in SUBGENRE_TOKEN_MAP:
            if any(kw.lower() in lower for kw in keywords):
                if ko_label not in mapped:
                    mapped.append(ko_label)
                break
    # 구체적인 세부 장르가 이미 있으면 범용 '팝'은 뒤로 배치하고 최대 3개까지 유지
    if len(mapped) > 1 and "팝" in mapped:
        mapped = [x for x in mapped if x != "팝"] + ["팝"]
    return mapped[:3]


def parse_subgenres_field(row_or_val):
    if isinstance(row_or_val, dict):
        val = row_or_val.get("subgenres")
        if val is None:
            val = row_or_val.get("subgenres_json")
    else:
        val = row_or_val
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str) and val.strip().startswith("["):
        try:
            arr = json.loads(val)
            if isinstance(arr, list):
                return [str(x).strip() for x in arr if str(x).strip()]
        except ValueError:
            pass
    return []


def build_genre_display(primary_genre, subgenres):
    """상위 장르(예: K-Pop)와 세부 장르(예: 힙합/랩, 일렉트로닉)를 중복 없이 함께 표기합니다."""
    g = (primary_genre or "").strip()
    subs = parse_subgenres_field(subgenres)

    if not g or g.lower() in ("music", "k-pop / music"):
        if subs:
            return " · ".join(subs)
        return "Music"

    g_canon = _EQUIVALENT_GENRE_PAIRS.get(g.lower(), g.lower())
    filtered_subs = []
    for s in subs:
        s_canon = _EQUIVALENT_GENRE_PAIRS.get(s.lower(), s.lower())
        if s_canon != g_canon and s not in filtered_subs:
            filtered_subs.append(s)

    if not filtered_subs:
        return g
    return " · ".join([g] + filtered_subs)


def lookup_deezer_subgenres(title, artist_name=""):
    """공식 Deezer 공개 REST API로 앨범의 실제 세부 음악 장르(힙합/랩, 댄스, 록 등)를 보조 조회합니다."""
    clean_title = (title or "").strip()
    clean_artist = (artist_name or "").strip()
    if not clean_title:
        return []
    q = f"{clean_artist} {clean_title}".strip() if clean_artist else clean_title
    try:
        r = requests.get(DEEZER_SEARCH_URL, params={"q": q, "limit": 1}, timeout=3.5)
        if r.status_code != 200:
            return []
        data = r.json().get("data") or []
        if not data:
            return []
        alb_id = data[0].get("album", {}).get("id")
        if not alb_id:
            return []
        ra = requests.get(DEEZER_ALBUM_URL_TEMPLATE.format(album_id=alb_id), timeout=3.5)
        if ra.status_code != 200:
            return []
        raw_names = [g.get("name") for g in (ra.json().get("genres", {}).get("data") or []) if g.get("name")]
        return map_raw_tags_to_ko_subgenres(raw_names)
    except requests.exceptions.RequestException:
        return []


def lookup_musicbrainz_artist_subgenres(artist_name):
    """공식 MusicBrainz API로 아티스트의 세부 장르(발라드, 싱어송라이터, 댄스 팝, R&B 등)를 캐시 조회합니다."""
    clean_artist = (artist_name or "").strip()
    if not clean_artist or clean_artist.lower() in ("unknown artist", "various artists"):
        return []
    primary_artist = re.split(r"\s*(?:&|,|feat\.?|ft\.?|×|x)\s*", clean_artist, maxsplit=1, flags=re.IGNORECASE)[0].strip()
    cache_key = primary_artist.lower()
    if cache_key in _ARTIST_SUBGENRE_CACHE:
        return _ARTIST_SUBGENRE_CACHE[cache_key]

    headers = {"User-Agent": "MovieRecommendationsApp/1.0 (https://jackfink.github.io/Movie-recommendations/)"}
    try:
        r = requests.get(
            MUSICBRAINZ_ARTIST_URL,
            params={"query": f'artist:"{primary_artist}"', "fmt": "json", "limit": 1},
            headers=headers,
            timeout=3.5,
        )
        if r.status_code != 200:
            return []
        artists = r.json().get("artists") or []
        if not artists:
            _ARTIST_SUBGENRE_CACHE[cache_key] = []
            return []
        tags = [t.get("name") for t in (artists[0].get("tags") or []) if t.get("name")]
        subs = map_raw_tags_to_ko_subgenres(tags)
        _ARTIST_SUBGENRE_CACHE[cache_key] = subs
        return subs
    except requests.exceptions.RequestException:
        return []


def enrich_subgenres_for_track(primary_genre, title, artist_name, yt_topics=None, use_musicbrainz=False):
    subs = map_raw_tags_to_ko_subgenres(yt_topics or [])
    non_pop_subs = [s for s in subs if s != "팝"]
    if not non_pop_subs and (not primary_genre or primary_genre.lower() in ("k-pop", "music", "pop", "j-pop")):
        dz = lookup_deezer_subgenres(title, artist_name)
        for s in dz:
            if s not in subs:
                subs.insert(0, s)
        non_pop_subs = [s for s in subs if s != "팝"]
        if use_musicbrainz and not non_pop_subs:
            mb = lookup_musicbrainz_artist_subgenres(artist_name)
            for s in mb:
                if s not in subs:
                    subs.insert(0, s)
    if len(subs) > 1 and "팝" in subs:
        subs = [x for x in subs if x != "팝"] + ["팝"]
    return subs[:3]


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
    quoted_match = re.match(r"^(.{1,45}?)\s+['\"‘“『「]([^'\"’”』」]{1,85})['\"’”』」](.*)$", cleaned)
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


def _upgrade_itunes_artwork(url, size=300):
    val = (url or "").strip()
    if not val:
        return ""
    dim = int(size or 300)
    return re.sub(r"/\d+x\d+bb\.(jpg|png|webp)", rf"/{dim}x{dim}bb.\1", val, flags=re.IGNORECASE)


def format_duration_ms(duration_ms):
    try:
        ms = int(duration_ms or 0)
    except (TypeError, ValueError):
        return ""
    if ms <= 0:
        return ""
    total_sec = ms // 1000
    mins = total_sec // 60
    secs = total_sec % 60
    return f"{mins}:{secs:02d}"


def format_album_total_duration(total_ms):
    try:
        ms = int(total_ms or 0)
    except (TypeError, ValueError):
        return ""
    if ms <= 0:
        return ""
    total_min = max(1, round(ms / 60000))
    if total_min >= 60:
        hrs = total_min // 60
        rem = total_min % 60
        return f"{hrs}시간 {rem}분" if rem else f"{hrs}시간"
    return f"{total_min}분"


ALBUM_TYPE_LABELS = {
    "single": "싱글",
    "ep": "EP · 미니앨범",
    "studio": "정규앨범",
    "ost": "OST",
    "live": "라이브 앨범",
    "compilation": "컴필레이션",
}


def classify_album_release_type(
    album_name="",
    track_count=None,
    total_duration_ms=None,
    genre="",
    artist_name="",
    album_key="",
    movie_id=None,
    stored_type=None,
):
    """Apple Music / 국내외 음원 유통 표준(앨범명 접미사 · 트랙 수 · 총 재생시간 · OST 여부)에 따라 음반 유형을 분류합니다."""
    clean_stored = str(stored_type or "").strip().lower()
    if clean_stored in ALBUM_TYPE_LABELS:
        return clean_stored, ALBUM_TYPE_LABELS[clean_stored]

    name = str(album_name or "").strip()
    akey = str(album_key or "").strip().lower()
    g_lower = str(genre or "").strip().lower()
    artist_lower = str(artist_name or "").strip().lower()
    try:
        tc = int(track_count or 0)
    except (TypeError, ValueError):
        tc = 0
    try:
        dur = int(total_duration_ms or 0)
    except (TypeError, ValueError):
        dur = 0

    if (
        movie_id
        or akey.startswith("ost_alb_")
        or g_lower in ("soundtrack", "사운드트랙", "original score")
        or re.search(r"(?:\bost\b|o\.s\.t\.?|soundtrack|original\s+motion\s+picture|original\s+score|사운드트랙)", name, re.IGNORECASE)
    ):
        return "ost", ALBUM_TYPE_LABELS["ost"]

    if akey.startswith("single_") or re.search(
        r"(?:-\s*single\s*$|\(\s*single(?:\s*/\s*mv)?\s*\)|\bsingle\s+album\b|\bdigital\s+single\b|디지털\s*싱글)",
        name,
        re.IGNORECASE,
    ):
        return "single", ALBUM_TYPE_LABELS["single"]

    if re.search(
        r"(?:-\s*ep\s*$|\(\s*ep\s*\)|\bmini\s+album\b|\b\d+(?:st|nd|rd|th)\s+ep\b|미니\s*\d*\s*집|미니\s*앨범)",
        name,
        re.IGNORECASE,
    ):
        return "ep", ALBUM_TYPE_LABELS["ep"]

    if (tc == 0 or tc >= 4) and re.search(
        r"(?:\blive\s+album\b|\blive\s+at\b|\blive\s+in\b|\(\s*live\s*\)|라이브\s*앨범)",
        name,
        re.IGNORECASE,
    ):
        return "live", ALBUM_TYPE_LABELS["live"]

    if artist_lower == "various artists" or re.search(
        r"(?:\bgreatest\s+hits\b|\bbest\s+of\b|\banthology\b|\bcompilation\b|베스트\s*앨범|컴필레이션)",
        name,
        re.IGNORECASE,
    ):
        return "compilation", ALBUM_TYPE_LABELS["compilation"]

    if re.search(
        r"(?:\bthe\s+\d+(?:st|nd|rd|th)\s+album\b|\bfull\s+album\b|\bstudio\s+album\b|정규\s*\d*\s*집|정규\s*앨범)",
        name,
        re.IGNORECASE,
    ):
        return "studio", ALBUM_TYPE_LABELS["studio"]

    if 1 <= tc <= 3 and (dur == 0 or dur <= 30 * 60 * 1000):
        return "single", ALBUM_TYPE_LABELS["single"]
    if 4 <= tc <= 6 and (dur == 0 or dur <= 30 * 60 * 1000):
        return "ep", ALBUM_TYPE_LABELS["ep"]
    return "studio", ALBUM_TYPE_LABELS["studio"]


def _extract_year(date_str):
    s = str(date_str or "").strip()
    if len(s) >= 4 and s[:4].isdigit():
        yr = int(s[:4])
        if 1900 <= yr <= 2100:
            return yr
    return None


def _normalize_token(text):
    return re.sub(r"[^0-9a-z가-힣]+", "", str(text or "").lower())


def lookup_itunes_song_metadata(title, artist_name="", country="US", record_metric=True):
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
        if record_metric:
            db.record_api_metric("music", hit=False)
        resp = requests.get(ITUNES_SEARCH_URL, params=params, timeout=4.5)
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
    collection_id = str(chosen.get("collectionId") or "").strip()
    rel_date = str(chosen.get("releaseDate") or "").strip()[:10]
    artwork_url = _upgrade_itunes_artwork(chosen.get("artworkUrl100"), size=300)
    return {
        "itunes_track_id": track_id or None,
        "itunes_collection_id": collection_id or None,
        "album_key": f"itunes_alb_{collection_id}" if collection_id else None,
        "track_number": chosen.get("trackNumber"),
        "disc_number": chosen.get("discNumber"),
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


def _batch_fetch_youtube_video_details(video_ids):
    """YouTube Data API v3 videos.list(part=contentDetails,topicDetails)를 50곡 단위 일괄 조회(1유닛/50곡)합니다."""
    yt_key = get_youtube_api_key()
    if not yt_key or not video_ids or not is_youtube_quota_available():
        return {}
    out = {}
    unique_ids = [v for v in dict.fromkeys(video_ids) if v]
    endpoint = f"{YOUTUBE_BASE_URL}/videos"
    for i in range(0, len(unique_ids), 50):
        chunk = unique_ids[i : i + 50]
        params = {
            "key": yt_key,
            "part": "contentDetails,topicDetails",
            "id": ",".join(chunk),
        }
        try:
            db.record_api_metric("youtube", hit=False)
            r = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
            if r.status_code != 200:
                continue
            for item in r.json().get("items") or []:
                vid = item.get("id")
                if vid:
                    out[vid] = {
                        "duration_ms": parse_iso8601_duration_ms(item.get("contentDetails", {}).get("duration")),
                        "topics": item.get("topicDetails", {}).get("topicCategories") or [],
                    }
        except requests.exceptions.RequestException:
            continue
    return out


def fetch_youtube_music_playlist_chart(playlist_id, region_code="KR", limit=None, enrich_metadata=True):
    """Google 공식 YouTube Music Global Charts 재생목록의 전체 곡(유동 곡수)과 세부 장르·앨범 정보를 수집합니다."""
    yt_key = get_youtube_api_key()
    if not yt_key or not playlist_id or not is_youtube_quota_available():
        return []

    max_cap = int(limit) if (limit is not None and int(limit) > 0) else 200
    raw_items = []
    page_token = None
    endpoint = f"{YOUTUBE_BASE_URL}/playlistItems"

    while len(raw_items) < max_cap:
        batch_size = min(50, max_cap - len(raw_items))
        params = {
            "key": yt_key,
            "part": "snippet",
            "playlistId": playlist_id,
            "maxResults": batch_size,
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            db.record_api_metric("youtube", hit=False)
            resp = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            payload = resp.json()
        except requests.exceptions.RequestException as exc:
            logger.warning("YouTube Music 공식 차트 조회 오류 (playlist=%s, err=%s)", playlist_id, exc)
            break

        page_items = payload.get("items") or []
        raw_items.extend(page_items)
        page_token = payload.get("nextPageToken")
        if not page_token or not page_items:
            break

    if not raw_items:
        return []

    parsed_candidates = []
    video_ids = []
    for item in raw_items:
        sn = item.get("snippet") or {}
        vid = str(sn.get("resourceId", {}).get("videoId") or "").strip()
        raw_title = (sn.get("title") or "").strip()
        if not vid or not raw_title or raw_title.lower() in ("deleted video", "private video"):
            continue
        owner_ch = (sn.get("videoOwnerChannelTitle") or sn.get("channelTitle") or "").strip()
        published_at = str(sn.get("publishedAt") or "").strip()
        thumbs = sn.get("thumbnails") or {}
        yt_thumb = (
            thumbs.get("high", {}).get("url")
            or thumbs.get("medium", {}).get("url")
            or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        )
        video_ids.append(vid)
        parsed_candidates.append(
            {
                "vid": vid,
                "raw_title": raw_title,
                "owner_ch": owner_ch,
                "is_topic": owner_ch.lower().endswith("- topic"),
                "pub_date": published_at[:10] if len(published_at) >= 10 else None,
                "pub_year": _extract_year(published_at),
                "yt_thumb": yt_thumb,
            }
        )

    yt_details_map = _batch_fetch_youtube_video_details(video_ids)
    search_country = "JP" if str(region_code).upper() == "JP" else "US"

    # 1단계: 기존 DB 보유 여부 확인 (메인 스레드)
    existing_by_vid = {}
    to_enrich_indices = []
    for idx, cand in enumerate(parsed_candidates):
        vid = cand["vid"]
        existing = db.find_existing_music_track(youtube_video_id=vid)
        existing_subs = parse_subgenres_field(existing) if existing else []
        yt_topics = yt_details_map.get(vid, {}).get("topics") or []
        cand["topic_subgenres"] = map_raw_tags_to_ko_subgenres(yt_topics)
        cand["yt_duration_ms"] = yt_details_map.get(vid, {}).get("duration_ms")
        cand["parsed_artist"], cand["parsed_title"] = parse_video_music_title(cand["raw_title"], channel_title=cand["owner_ch"])

        if existing and existing.get("metadata_enriched"):
            if not existing_subs and cand["topic_subgenres"]:
                existing["subgenres"] = cand["topic_subgenres"]
            if not existing.get("duration_ms") and cand["yt_duration_ms"]:
                existing["duration_ms"] = cand["yt_duration_ms"]
            if cand["is_topic"] and not existing.get("audio_youtube_id"):
                existing["audio_youtube_id"] = vid
            existing_by_vid[vid] = existing
        else:
            if existing:
                existing_by_vid[vid] = existing
            if enrich_metadata:
                to_enrich_indices.append(idx)

    # 2단계: 신규 곡 병렬 메타데이터(iTunes 앨범 + Deezer 세부장르) 보강 (DB 커넥션 미사용 순수 HTTP 병렬화)
    enriched_results = {}
    if to_enrich_indices:
        def _worker(c_idx):
            c = parsed_candidates[c_idx]
            it_meta = lookup_itunes_song_metadata(
                c["parsed_title"],
                artist_name=c["parsed_artist"],
                country=search_country,
                record_metric=False,
            )
            prim_genre = (it_meta or {}).get("genre") or ("K-Pop" if str(region_code).upper() == "KR" else "Music")
            t_name = (it_meta or {}).get("title") or c["parsed_title"]
            a_name = (it_meta or {}).get("artist_name") or c["parsed_artist"]
            subs = list(c["topic_subgenres"])
            non_pop = [s for s in subs if s != "팝"]
            if not non_pop and prim_genre.lower() in ("k-pop", "music", "pop", "j-pop"):
                for ds in lookup_deezer_subgenres(t_name, a_name):
                    if ds not in subs:
                        subs.insert(0, ds)
            if len(subs) > 1 and "팝" in subs:
                subs = [x for x in subs if x != "팝"] + ["팝"]
            return c_idx, it_meta, subs[:3]

        with ThreadPoolExecutor(max_workers=6) as pool:
            for c_idx, it_meta, subs in pool.map(_worker, to_enrich_indices):
                enriched_results[c_idx] = (it_meta, subs)

    # 3단계: 정규화 트랙 조합 (메인 스레드)
    tracks = []
    prov_tag = f"ytmusic_{str(region_code).lower()}"
    for idx, cand in enumerate(parsed_candidates):
        vid = cand["vid"]
        existing = existing_by_vid.get(vid)
        if existing and existing.get("metadata_enriched") and idx not in enriched_results:
            db.record_api_metric("music", hit=True)
            tracks.append(existing)
            continue

        it_meta, subs = enriched_results.get(idx, (None, cand["topic_subgenres"]))
        audio_vid = vid if cand["is_topic"] else (existing.get("audio_youtube_id") if existing else None)

        if it_meta:
            matched_existing = db.find_existing_music_track(
                itunes_track_id=it_meta.get("itunes_track_id"),
                youtube_video_id=vid,
            )
            tkey = (
                matched_existing["track_key"]
                if matched_existing
                else _build_track_key(
                    itunes_track_id=it_meta.get("itunes_track_id"),
                    youtube_video_id=vid,
                    title=it_meta["title"],
                    artist_name=it_meta["artist_name"],
                )
            )
            merged_subs = subs or (parse_subgenres_field(matched_existing) if matched_existing else [])
            tracks.append(
                {
                    "track_key": tkey,
                    "title": it_meta["title"],
                    "artist_name": it_meta["artist_name"],
                    "album_name": it_meta.get("album_name") or f"{it_meta['title']} - Single",
                    "album_key": it_meta.get("album_key"),
                    "itunes_collection_id": it_meta.get("itunes_collection_id"),
                    "track_number": it_meta.get("track_number"),
                    "disc_number": it_meta.get("disc_number"),
                    "release_year": it_meta.get("release_year") or cand["pub_year"],
                    "release_date": it_meta.get("release_date") or cand["pub_date"],
                    "genre": it_meta.get("genre") or "Music",
                    "subgenres": merged_subs,
                    "duration_ms": it_meta.get("duration_ms") or cand["yt_duration_ms"],
                    "itunes_track_id": it_meta.get("itunes_track_id"),
                    "youtube_video_id": vid,
                    "audio_youtube_id": audio_vid or (matched_existing.get("audio_youtube_id") if matched_existing else None),
                    "movie_id": matched_existing.get("movie_id") if matched_existing else None,
                    "artwork_remote_url": it_meta.get("artwork_remote_url") or cand["yt_thumb"],
                    "artwork_filename": it_meta.get("artwork_filename") or f"yt_{vid}.jpg",
                    "preview_url": it_meta.get("preview_url"),
                    "source_provider": prov_tag,
                    "metadata_enriched": 1,
                }
            )
        else:
            tkey = existing["track_key"] if existing else _build_track_key(
                youtube_video_id=vid,
                title=cand["parsed_title"],
                artist_name=cand["parsed_artist"],
            )
            default_genre = "K-Pop" if str(region_code).upper() == "KR" else "Music"
            tracks.append(
                {
                    "track_key": tkey,
                    "title": cand["parsed_title"],
                    "artist_name": cand["parsed_artist"],
                    "album_name": f"{cand['parsed_title']} - Single",
                    "release_year": cand["pub_year"],
                    "release_date": cand["pub_date"],
                    "genre": default_genre if subs else ("Music" if str(region_code).upper() != "KR" else "K-Pop"),
                    "subgenres": subs,
                    "duration_ms": cand["yt_duration_ms"],
                    "itunes_track_id": None,
                    "youtube_video_id": vid,
                    "audio_youtube_id": audio_vid,
                    "movie_id": None,
                    "artwork_remote_url": cand["yt_thumb"],
                    "artwork_filename": f"yt_{vid}.jpg",
                    "preview_url": None,
                    "source_provider": prov_tag,
                    "metadata_enriched": 1 if enrich_metadata else 0,
                }
            )
    return tracks


def build_movie_ost_chart(limit=None, allow_youtube_lookup=True, enrich_metadata=True):
    """DB에 저장된 인기·개봉예정 영화의 공식 OST를 기반으로 유동 곡수 영화 OST 차트를 구축합니다."""
    fetch_cap = int(limit) if (limit is not None and int(limit) > 0) else 40
    seed_movies = db.fetch_ost_seed_movies(limit=max(fetch_cap + 8, 30))
    tracks = []
    yt_lookups_done = 0

    for mv in seed_movies:
        if len(tracks) >= fetch_cap:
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
            subs = enrich_subgenres_for_track(
                enriched.get("genre") or "Soundtrack",
                enriched["title"],
                enriched["artist_name"],
            )
            tracks.append(
                {
                    "track_key": tkey,
                    "title": enriched["title"],
                    "artist_name": enriched["artist_name"],
                    "album_name": enriched.get("album_name") or f"{m_title} (Original Motion Picture Soundtrack)",
                    "album_key": enriched.get("album_key"),
                    "itunes_collection_id": enriched.get("itunes_collection_id"),
                    "track_number": enriched.get("track_number"),
                    "disc_number": enriched.get("disc_number"),
                    "release_year": enriched.get("release_year") or rel_year,
                    "release_date": enriched.get("release_date") or rel_date,
                    "genre": enriched.get("genre") or "Soundtrack",
                    "subgenres": subs,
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
                    "subgenres": ["사운드트랙"],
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
    audio_yt_id = (row.get("audio_youtube_id") or "").strip() or None
    play_yt_id = audio_yt_id or yt_id
    artwork_cache_url = media_store.build_music_artwork_cache_url(artwork_filename)
    if not artwork_cache_url and play_yt_id:
        artwork_cache_url = media_store.build_yt_thumb_cache_url(play_yt_id)

    title = (row.get("title") or "").strip()
    artist = (row.get("artist_name") or "Unknown Artist").strip()
    album_name_val = row.get("album_name") or f"{title} - Single"
    dur_ms = row.get("duration_ms")
    primary_genre = (row.get("genre") or "").strip() or "Music"
    subgenres = parse_subgenres_field(row)
    genre_display = build_genre_display(primary_genre, subgenres)
    alb_type_code, alb_type_label = classify_album_release_type(
        album_name=album_name_val,
        genre=primary_genre,
        artist_name=artist,
        album_key=row.get("album_key"),
        movie_id=row.get("movie_id"),
    )

    return {
        "rank": rank_order if rank_order is not None else row.get("rank_order"),
        "track_key": row.get("track_key"),
        "title": title,
        "artist_name": artist,
        "album_name": album_name_val,
        "album_key": row.get("album_key"),
        "album_type": alb_type_code,
        "album_type_label": alb_type_label,
        "itunes_collection_id": row.get("itunes_collection_id"),
        "track_number": row.get("track_number"),
        "disc_number": row.get("disc_number") or 1,
        "release_year": row.get("release_year"),
        "release_date": row.get("release_date"),
        "genre": primary_genre,
        "subgenres": subgenres,
        "genre_display": genre_display,
        "duration_ms": dur_ms,
        "duration_label": format_duration_ms(dur_ms),
        "itunes_track_id": row.get("itunes_track_id"),
        "youtube_video_id": yt_id,
        "audio_youtube_id": audio_yt_id,
        "play_youtube_id": play_yt_id,
        "youtube_link": f"https://www.youtube.com/watch?v={play_yt_id}" if play_yt_id else None,
        "youtube_music_url": (
            f"https://music.youtube.com/watch?v={play_yt_id}"
            if play_yt_id
            else f"https://music.youtube.com/search?q={quote(f'{artist} {title}'.strip())}"
        ),
        "movie_id": row.get("movie_id"),
        "movie_title": row.get("movie_title"),
        "artwork_cache_url": artwork_cache_url,
        "artwork_remote_url": row.get("artwork_remote_url"),
        "preview_url": row.get("preview_url"),
        "source_provider": row.get("source_provider"),
        "platform_links": build_platform_links(title, artist),
    }


def resolve_chart_code(chart_code):
    raw = (chart_code or "").strip()
    if raw in MUSIC_CHART_MAP:
        return raw
    if raw in LEGACY_CHART_ALIASES:
        # 레거시 코드에 이미 저장된 캐시가 있으면 호환 반환, 없으면 신규 YouTube Music 차트로 매핑
        existing = db.fetch_music_chart(raw, limit=1)
        if existing["items"] and _is_chart_fresh(existing["updated_at"]):
            return raw
        return LEGACY_CHART_ALIASES[raw]
    return "kr_ytm_songs"


def sync_music_chart(chart_code, limit=None, enrich_metadata=True):
    meta = MUSIC_CHART_MAP.get(chart_code)
    if not meta:
        return []

    source = meta["source"]
    region = meta["region"]
    if source == "ytm_playlist":
        tracks = fetch_youtube_music_playlist_chart(
            playlist_id=meta["playlist_id"],
            region_code=region,
            limit=limit,
            enrich_metadata=enrich_metadata,
        )
    elif source == "movie_ost":
        tracks = build_movie_ost_chart(limit=limit, allow_youtube_lookup=True, enrich_metadata=enrich_metadata)
    else:
        tracks = []

    if tracks:
        db.upsert_music_tracks(tracks)
        ordered_keys = list(dict.fromkeys(t["track_key"] for t in tracks if t.get("track_key")))
        if limit is not None and int(limit) > 0:
            ordered_keys = ordered_keys[: int(limit)]
        db.replace_music_chart_entries(chart_code, ordered_keys)
    return tracks


def get_or_sync_music_chart(chart_code, limit=None, force_refresh=False):
    resolved_code = resolve_chart_code(chart_code)
    meta = MUSIC_CHART_MAP.get(resolved_code) or {
        "code": resolved_code,
        "label": resolved_code,
        "region": "KR",
        "source": "ytm_playlist",
        "badge": "YouTube Music",
        "description": "공식 음악 순위",
    }

    cached = db.fetch_music_chart(resolved_code, limit=limit)
    if cached["items"] and not force_refresh and _is_chart_fresh(cached["updated_at"]):
        db.record_api_metric("music", hit=True)
        return {
            "chart": meta,
            "updated_at": cached["updated_at"],
            "cached": True,
            "items": [serialize_music_track(r) for r in cached["items"]],
        }

    if resolved_code in MUSIC_CHART_MAP:
        sync_music_chart(resolved_code, limit=limit, enrich_metadata=True)
    refreshed = db.fetch_music_chart(resolved_code, limit=limit)
    return {
        "chart": meta,
        "updated_at": refreshed["updated_at"],
        "cached": False,
        "items": [serialize_music_track(r) for r in refreshed["items"]],
    }


def search_youtube_music_audio_track(artist_name, title):
    """YouTube Music 공식 스튜디오 원음('[가수] - Topic' Art Track / Official Audio)을 최우선 검색합니다."""
    yt_key = get_youtube_api_key()
    if not yt_key or not is_youtube_quota_available():
        return None

    query = f"{artist_name} {title} Topic official audio".strip()
    endpoint = f"{YOUTUBE_BASE_URL}/search"
    params = {
        "key": yt_key,
        "q": query,
        "part": "snippet",
        "type": "video",
        "maxResults": 5,
        "videoEmbeddable": "true",
    }
    try:
        db.record_api_metric("youtube", hit=False)
        resp = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
        if resp.status_code != 200:
            return None
        items = resp.json().get("items") or []
    except requests.exceptions.RequestException:
        return None

    best_item = None
    best_score = -999
    norm_title = _normalize_token(title)
    norm_artist = _normalize_token(artist_name)

    for it in items:
        vid = (it.get("id") or {}).get("videoId")
        if not vid:
            continue
        sn = it.get("snippet") or {}
        ch = (sn.get("channelTitle") or "").strip()
        vtitle = html.unescape(sn.get("title") or "").strip()
        l_ch = ch.lower()
        l_vt = vtitle.lower()

        score = 0
        if l_ch.endswith("- topic") or " - topic" in l_ch:
            score += 14
        if "official audio" in l_vt or "(audio)" in l_vt or "[audio]" in l_vt:
            score += 7
        if norm_title and norm_title in _normalize_token(vtitle):
            score += 4
        if norm_artist and (norm_artist in _normalize_token(ch) or norm_artist in _normalize_token(vtitle)):
            score += 4
        if any(bad in l_vt for bad in ("teaser", "reaction", "cover", "karaoke", "1 hour", "sped up")):
            score -= 12

        if score > best_score:
            best_score = score
            best_item = {"id": vid, "title": vtitle, "is_topic": l_ch.endswith("- topic")}

    return best_item


def resolve_track_youtube_video(track_key, prefer_audio=True):
    """유튜브 뮤직형 플레이어 구동용 스튜디오 원음(Art Track) 또는 공식 영상을 탐색·영구 저장합니다."""
    track = db.get_music_track(track_key)
    if not track:
        return None

    existing_audio = (track.get("audio_youtube_id") or "").strip()
    existing_mv = (track.get("youtube_video_id") or "").strip()
    chosen_existing = (existing_audio or existing_mv) if prefer_audio else (existing_mv or existing_audio)

    if chosen_existing:
        db.record_api_metric("youtube", hit=True)
        return {
            "track_key": track_key,
            "youtube_video_id": chosen_existing,
            "audio_youtube_id": existing_audio or None,
            "mv_youtube_id": existing_mv or None,
            "youtube_link": f"https://www.youtube.com/watch?v={chosen_existing}",
            "youtube_music_url": f"https://music.youtube.com/watch?v={chosen_existing}",
            "title": f"{track['artist_name']} - {track['title']}",
            "cached": True,
        }

    found_item = None
    if prefer_audio:
        found_item = search_youtube_music_audio_track(track["artist_name"], track["title"])
    if not found_item:
        fallback = search_youtube(
            f"{track['artist_name']} {track['title']} official audio MV",
            max_results=1,
            official_only=False,
        )
        if fallback:
            found_item = {"id": fallback[0]["id"], "title": fallback[0].get("title"), "is_topic": False}

    if found_item:
        vid = found_item["id"]
        audio_id = vid if (prefer_audio or found_item.get("is_topic")) else None
        db.update_music_track_youtube_id(track_key, vid, audio_youtube_id=audio_id)
        return {
            "track_key": track_key,
            "youtube_video_id": vid,
            "audio_youtube_id": audio_id,
            "mv_youtube_id": existing_mv or vid,
            "youtube_link": f"https://www.youtube.com/watch?v={vid}",
            "youtube_music_url": f"https://music.youtube.com/watch?v={vid}",
            "title": found_item.get("title") or f"{track['artist_name']} - {track['title']}",
            "cached": False,
        }
    return {
        "track_key": track_key,
        "youtube_video_id": None,
        "audio_youtube_id": None,
        "mv_youtube_id": None,
        "youtube_music_url": f"https://music.youtube.com/search?q={quote(f'{track['artist_name']} {track['title']}')}",
        "preview_url": track.get("preview_url"),
        "title": f"{track['artist_name']} - {track['title']}",
        "cached": False,
    }


def sync_all_music_charts(limit=None, prefetch_artworks=True):
    total_synced = 0
    for chart in MUSIC_CHARTS:
        code = chart["code"]
        tracks = sync_music_chart(code, limit=limit, enrich_metadata=True)
        total_synced += len(tracks)
        if prefetch_artworks:
            for t in tracks[:12]:
                fname = t.get("artwork_filename")
                rurl = t.get("artwork_remote_url")
                if fname and rurl:
                    media_store.get_or_cache_music_artwork(fname, remote_url=rurl)
        time.sleep(0.1)
    return total_synced


def _infer_preferred_country(source_provider):
    sp = str(source_provider or "").lower()
    if "jp" in sp:
        return "JP"
    if "gb" in sp:
        return "GB"
    return "US"


def resolve_itunes_collection_id_by_track_id(itunes_track_id, preferred_country="US"):
    tid = str(itunes_track_id or "").strip()
    if not tid:
        return None
    countries = list(dict.fromkeys([(preferred_country or "US").upper(), "US", "JP", "GB"]))
    for cc in countries:
        params = {"id": tid, "country": cc}
        if cc == "US":
            params["lang"] = "ko_kr"
        try:
            db.record_api_metric("music", hit=False)
            resp = requests.get(ITUNES_LOOKUP_URL, params=params, timeout=6)
            if resp.status_code != 200:
                continue
            results = resp.json().get("results") or []
            if results:
                cid = str(results[0].get("collectionId") or "").strip()
                if cid:
                    return cid
        except requests.exceptions.RequestException:
            continue
    return None


def fetch_itunes_album_by_collection_id(collection_id, preferred_country="US", clicked_track=None):
    """공식 Apple iTunes Lookup API(entity=song)로 앨범 마스터 정보·세부 장르와 1~N번 전체 수록곡을 수집합니다."""
    cid = str(collection_id or "").strip()
    if not cid:
        return None, []

    countries = list(dict.fromkeys([(preferred_country or "US").upper(), "US", "JP", "GB"]))
    results = []
    used_country = "US"
    for cc in countries:
        params = {"id": cid, "entity": "song", "country": cc, "limit": 200}
        if cc == "US":
            params["lang"] = "ko_kr"
        try:
            db.record_api_metric("music", hit=False)
            resp = requests.get(ITUNES_LOOKUP_URL, params=params, timeout=8)
            if resp.status_code != 200:
                continue
            cand = resp.json().get("results") or []
            if any(x.get("wrapperType") == "track" for x in cand):
                results = cand
                used_country = cc
                break
        except requests.exceptions.RequestException as exc:
            logger.debug("iTunes 앨범 수록곡 조회 실패 (cid=%s, cc=%s, err=%s)", cid, cc, type(exc).__name__)
            continue

    if not results:
        return None, []

    coll_raw = next((x for x in results if x.get("wrapperType") == "collection"), {})
    track_raws = [x for x in results if x.get("wrapperType") == "track" and x.get("trackName")]
    if not track_raws:
        return None, []

    album_key = f"itunes_alb_{cid}"
    first_t = track_raws[0]
    album_name = (
        coll_raw.get("collectionName")
        or first_t.get("collectionName")
        or (clicked_track or {}).get("album_name")
        or f"{first_t.get('trackName')} - Single"
    ).strip()
    album_artist = (
        coll_raw.get("artistName")
        or first_t.get("collectionArtistName")
        or first_t.get("artistName")
        or "Unknown Artist"
    ).strip()
    rel_date = str(coll_raw.get("releaseDate") or first_t.get("releaseDate") or "").strip()[:10] or None
    rel_year = _extract_year(rel_date)
    genre = (coll_raw.get("primaryGenreName") or first_t.get("primaryGenreName") or "Music").strip()
    art_600 = _upgrade_itunes_artwork(coll_raw.get("artworkUrl100") or first_t.get("artworkUrl100"), size=600)
    art_300 = _upgrade_itunes_artwork(coll_raw.get("artworkUrl100") or first_t.get("artworkUrl100"), size=300)
    alb_art_file = f"alb_{cid}.jpg" if art_600 else None

    # 앨범 세부 장르 교차 조회 (클릭 트랙의 기존 세부 장르 + Deezer + MusicBrainz)
    seed_subs = parse_subgenres_field(clicked_track) if clicked_track else []
    album_subgenres = list(seed_subs)
    if not [s for s in album_subgenres if s != "팝"]:
        for ds in enrich_subgenres_for_track(genre, first_t.get("trackName") or album_name, album_artist, use_musicbrainz=True):
            if ds not in album_subgenres:
                album_subgenres.append(ds)
    album_subgenres = album_subgenres[:3]

    total_dur = 0
    normalized_tracks = []
    clicked_tid = str((clicked_track or {}).get("itunes_track_id") or "").strip()
    clicked_tkey = (clicked_track or {}).get("track_key")
    clicked_norm_title = _normalize_token((clicked_track or {}).get("title"))

    for idx, item in enumerate(track_raws, start=1):
        tid = str(item.get("trackId") or "").strip()
        t_title = (item.get("trackName") or "").strip()
        t_artist = (item.get("artistName") or album_artist).strip()
        t_dur = item.get("trackTimeMillis")
        if isinstance(t_dur, (int, float)) and t_dur > 0:
            total_dur += int(t_dur)
        t_num = item.get("trackNumber") or idx
        d_num = item.get("discNumber") or 1
        t_rel = str(item.get("releaseDate") or rel_date or "").strip()[:10] or None
        t_art = _upgrade_itunes_artwork(item.get("artworkUrl100"), size=300) or art_300

        existing = db.find_existing_music_track(itunes_track_id=tid, title=t_title, artist_name=t_artist)
        if clicked_track and clicked_tkey and (
            (clicked_tid and tid == clicked_tid)
            or (not clicked_tid and clicked_norm_title and _normalize_token(t_title) == clicked_norm_title)
        ):
            tkey = clicked_tkey
            yt_vid = clicked_track.get("youtube_video_id") or (existing.get("youtube_video_id") if existing else None)
            aud_vid = clicked_track.get("audio_youtube_id") or (existing.get("audio_youtube_id") if existing else None)
            mv_id = clicked_track.get("movie_id") or (existing.get("movie_id") if existing else None)
        elif existing:
            tkey = existing["track_key"]
            yt_vid = existing.get("youtube_video_id")
            aud_vid = existing.get("audio_youtube_id")
            mv_id = existing.get("movie_id")
        else:
            tkey = _build_track_key(itunes_track_id=tid, title=t_title, artist_name=t_artist)
            yt_vid = None
            aud_vid = None
            mv_id = None

        trk_subs = parse_subgenres_field(existing) if existing else []
        for asub in album_subgenres:
            if asub not in trk_subs:
                trk_subs.append(asub)

        normalized_tracks.append(
            {
                "track_key": tkey,
                "title": t_title,
                "artist_name": t_artist,
                "album_name": album_name,
                "album_key": album_key,
                "itunes_collection_id": cid,
                "track_number": int(t_num),
                "disc_number": int(d_num),
                "release_year": _extract_year(t_rel) or rel_year,
                "release_date": t_rel,
                "genre": (item.get("primaryGenreName") or genre).strip(),
                "subgenres": trk_subs[:3],
                "duration_ms": int(t_dur) if isinstance(t_dur, (int, float)) else None,
                "itunes_track_id": tid or None,
                "youtube_video_id": yt_vid,
                "audio_youtube_id": aud_vid,
                "movie_id": mv_id,
                "artwork_remote_url": t_art or None,
                "artwork_filename": f"it_{tid}.jpg" if tid and t_art else alb_art_file,
                "preview_url": (item.get("previewUrl") or "").strip() or None,
                "source_provider": f"itunes_album_{used_country.lower()}",
                "metadata_enriched": 1,
            }
        )

    alb_type_code, _ = classify_album_release_type(
        album_name=album_name,
        track_count=len(normalized_tracks),
        total_duration_ms=total_dur or None,
        genre=genre,
        artist_name=album_artist,
        album_key=album_key,
    )
    album_dict = {
        "album_key": album_key,
        "itunes_collection_id": cid,
        "album_name": album_name,
        "artist_name": album_artist,
        "release_year": rel_year,
        "release_date": rel_date,
        "genre": genre,
        "subgenres": album_subgenres,
        "album_type": alb_type_code,
        "track_count": len(normalized_tracks),
        "total_duration_ms": total_dur or None,
        "artwork_remote_url": art_600 or art_300 or None,
        "artwork_filename": alb_art_file,
        "apple_album_url": f"https://music.apple.com/kr/album/{cid}",
        "copyright": (coll_raw.get("copyright") or "").strip() or None,
        "tracks_synced": 1,
    }
    return album_dict, normalized_tracks


def serialize_music_album(album_row, track_rows):
    artwork_filename = album_row.get("artwork_filename")
    artwork_cache_url = media_store.build_music_artwork_cache_url(artwork_filename)
    serialized_tracks = [
        serialize_music_track(r, rank_order=r.get("track_number") or (idx + 1))
        for idx, r in enumerate(track_rows)
    ]
    if not artwork_cache_url and serialized_tracks:
        artwork_cache_url = serialized_tracks[0].get("artwork_cache_url")

    total_ms = album_row.get("total_duration_ms")
    if not total_ms:
        total_ms = sum(int(t.get("duration_ms") or 0) for t in serialized_tracks) or None

    album_name = (album_row.get("album_name") or "").strip()
    artist_name = (album_row.get("artist_name") or "Unknown Artist").strip()
    primary_genre = (album_row.get("genre") or "").strip() or "Music"
    alb_subs = parse_subgenres_field(album_row)
    if not alb_subs:
        for st in serialized_tracks:
            for s in (st.get("subgenres") or []):
                if s not in alb_subs:
                    alb_subs.append(s)

    track_cnt = len(serialized_tracks) or album_row.get("track_count") or 1
    alb_type_code, alb_type_label = classify_album_release_type(
        album_name=album_name,
        track_count=track_cnt,
        total_duration_ms=total_ms,
        genre=primary_genre,
        artist_name=artist_name,
        album_key=album_row.get("album_key"),
        stored_type=album_row.get("album_type"),
    )

    return {
        "album_key": album_row.get("album_key"),
        "itunes_collection_id": album_row.get("itunes_collection_id"),
        "album_name": album_name,
        "artist_name": artist_name,
        "release_year": album_row.get("release_year"),
        "release_date": album_row.get("release_date"),
        "genre": primary_genre,
        "subgenres": alb_subs[:3],
        "genre_display": build_genre_display(primary_genre, alb_subs[:3]),
        "album_type": alb_type_code,
        "album_type_label": alb_type_label,
        "track_count": track_cnt,
        "total_duration_ms": total_ms,
        "total_duration_label": format_album_total_duration(total_ms),
        "artwork_cache_url": artwork_cache_url,
        "artwork_remote_url": album_row.get("artwork_remote_url")
        or (serialized_tracks[0].get("artwork_remote_url") if serialized_tracks else None),
        "apple_album_url": album_row.get("apple_album_url"),
        "copyright": album_row.get("copyright"),
        "youtube_music_search_url": f"https://music.youtube.com/search?q={quote(f'{artist_name} {album_name}'.strip())}",
        "platform_links": build_platform_links(album_name, artist_name),
        "tracks": serialized_tracks,
    }


def _ensure_album_has_subgenres(alb_row, track_rows):
    """기존 캐시된 앨범에 세부 장르나 앨범 유형이 비어 있으면 1회 보강 후 DB에 반영합니다."""
    has_subs = bool(parse_subgenres_field(alb_row)) or any(parse_subgenres_field(t) for t in track_rows)
    has_type = bool((alb_row.get("album_type") or "").strip())
    if has_subs and has_type:
        return alb_row, track_rows

    alb_copy = dict(alb_row)
    if not has_type:
        inferred_code, _ = classify_album_release_type(
            album_name=alb_copy.get("album_name"),
            track_count=len(track_rows) or alb_copy.get("track_count"),
            total_duration_ms=alb_copy.get("total_duration_ms"),
            genre=alb_copy.get("genre"),
            artist_name=alb_copy.get("artist_name"),
            album_key=alb_copy.get("album_key"),
        )
        alb_copy["album_type"] = inferred_code

    if has_subs:
        db.upsert_music_album(alb_copy)
        return alb_copy, track_rows

    subs = enrich_subgenres_for_track(
        alb_copy.get("genre"),
        (track_rows[0].get("title") if track_rows else alb_copy.get("album_name")),
        alb_copy.get("artist_name"),
        use_musicbrainz=True,
    )
    if subs:
        alb_copy["subgenres"] = subs
        db.upsert_music_album(alb_copy)
        patched_tracks = []
        for tr in track_rows:
            ntr = dict(tr)
            ntr["subgenres"] = subs
            patched_tracks.append(ntr)
        db.upsert_music_tracks(patched_tracks)
        return alb_copy, patched_tracks

    db.upsert_music_album(alb_copy)
    return alb_copy, track_rows


def get_or_sync_track_album(track_key):
    """클릭한 곡이 속한 앨범의 전체 수록곡을 DB 캐시 우선으로 조회하거나 공식 API로 수집·축적합니다."""
    track = db.get_music_track(track_key)
    if not track:
        return None

    # 1) DB에 이미 앨범과 전체 수록곡이 동기화된 경우 외부 호출 0회 즉시 반환
    existing_alb_key = (track.get("album_key") or "").strip()
    if existing_alb_key:
        alb_row = db.get_music_album(album_key=existing_alb_key)
        if alb_row and alb_row.get("tracks_synced"):
            alb_tracks = db.fetch_album_tracks(existing_alb_key)
            if alb_tracks:
                db.record_api_metric("music", hit=True)
                alb_row, alb_tracks = _ensure_album_has_subgenres(alb_row, alb_tracks)
                bundle = serialize_music_album(alb_row, alb_tracks)
                return {
                    "album": bundle,
                    "tracks": bundle["tracks"],
                    "selected_track_key": track["track_key"],
                    "cached": True,
                }

    pref_country = _infer_preferred_country(track.get("source_provider"))
    cid = (track.get("itunes_collection_id") or "").strip() or None

    # 2) collectionId가 아직 없으면 trackId lookup 또는 곡명·가수 검색으로 확보
    if not cid and track.get("itunes_track_id"):
        cid = resolve_itunes_collection_id_by_track_id(track["itunes_track_id"], preferred_country=pref_country)

    if not cid:
        meta = lookup_itunes_song_metadata(track["title"], artist_name=track["artist_name"], country=pref_country)
        if meta and meta.get("itunes_collection_id"):
            cid = meta["itunes_collection_id"]

    # 3) 공식 iTunes 앨범 전체 수록곡 수집 및 DB 일괄 적재
    if cid:
        if not track.get("itunes_collection_id"):
            patched_track = dict(track)
            patched_track["itunes_collection_id"] = cid
            db.upsert_music_tracks([patched_track])

        cached_by_cid = db.get_music_album(itunes_collection_id=cid)
        if cached_by_cid and cached_by_cid.get("tracks_synced"):
            alb_tracks = db.fetch_album_tracks(cached_by_cid["album_key"])
            if alb_tracks:
                db.record_api_metric("music", hit=True)
                cached_by_cid, alb_tracks = _ensure_album_has_subgenres(cached_by_cid, alb_tracks)
                matched_sel = next(
                    (
                        r["track_key"]
                        for r in alb_tracks
                        if (track.get("itunes_track_id") and r.get("itunes_track_id") == track.get("itunes_track_id"))
                        or _normalize_token(r.get("title")) == _normalize_token(track.get("title"))
                    ),
                    alb_tracks[0]["track_key"],
                )
                bundle = serialize_music_album(cached_by_cid, alb_tracks)
                return {
                    "album": bundle,
                    "tracks": bundle["tracks"],
                    "selected_track_key": matched_sel,
                    "cached": True,
                }

        album_dict, norm_tracks = fetch_itunes_album_by_collection_id(
            cid,
            preferred_country=pref_country,
            clicked_track=track,
        )
        if album_dict and norm_tracks:
            db.upsert_music_album(album_dict)
            db.upsert_music_tracks(norm_tracks)
            stored_alb = db.get_music_album(album_key=album_dict["album_key"]) or album_dict
            stored_tracks = db.fetch_album_tracks(album_dict["album_key"]) or norm_tracks
            matched_sel = next(
                (
                    r["track_key"]
                    for r in stored_tracks
                    if r["track_key"] == track["track_key"]
                    or (track.get("itunes_track_id") and r.get("itunes_track_id") == track.get("itunes_track_id"))
                    or _normalize_token(r.get("title")) == _normalize_token(track.get("title"))
                ),
                stored_tracks[0]["track_key"],
            )
            bundle = serialize_music_album(stored_alb, stored_tracks)
            return {
                "album": bundle,
                "tracks": bundle["tracks"],
                "selected_track_key": matched_sel,
                "cached": False,
            }

    # 4) iTunes 미등록 YouTube 음원 또는 영화 OST 폴백 앨범 구성
    fallback_subs = parse_subgenres_field(track) or enrich_subgenres_for_track(
        track.get("genre"),
        track.get("title"),
        track.get("artist_name"),
        use_musicbrainz=True,
    )
    if track.get("movie_id"):
        ost_key = f"ost_alb_{track['movie_id']}"
        ost_tracks = db.fetch_movie_ost_tracks(track["movie_id"]) or [track]
        for idx, ot in enumerate(ost_tracks, start=1):
            ot["album_key"] = ost_key
            if not ot.get("track_number"):
                ot["track_number"] = idx
            if not ot.get("disc_number"):
                ot["disc_number"] = 1
            if not parse_subgenres_field(ot):
                ot["subgenres"] = fallback_subs or ["사운드트랙"]
        fallback_alb = {
            "album_key": ost_key,
            "itunes_collection_id": None,
            "album_name": track.get("album_name") or f"{track['title']} OST",
            "artist_name": track.get("artist_name") or "Original Soundtrack",
            "release_year": track.get("release_year"),
            "release_date": track.get("release_date"),
            "genre": track.get("genre") or "Soundtrack",
            "subgenres": fallback_subs or ["사운드트랙"],
            "album_type": "ost",
            "track_count": len(ost_tracks),
            "total_duration_ms": None,
            "artwork_remote_url": track.get("artwork_remote_url"),
            "artwork_filename": track.get("artwork_filename"),
            "apple_album_url": None,
            "copyright": None,
            "tracks_synced": 1,
        }
        db.upsert_music_album(fallback_alb)
        db.upsert_music_tracks(ost_tracks)
        stored_tracks = db.fetch_album_tracks(ost_key) or ost_tracks
        bundle = serialize_music_album(fallback_alb, stored_tracks)
        return {
            "album": bundle,
            "tracks": bundle["tracks"],
            "selected_track_key": track["track_key"],
            "cached": False,
        }

    single_key = f"single_{track['track_key']}"
    single_track = dict(track)
    single_track["album_key"] = single_key
    single_track["track_number"] = 1
    single_track["disc_number"] = 1
    single_track["subgenres"] = fallback_subs
    single_alb = {
        "album_key": single_key,
        "itunes_collection_id": None,
        "album_name": track.get("album_name") or f"{track['title']} - Single",
        "artist_name": track.get("artist_name") or "Unknown Artist",
        "release_year": track.get("release_year"),
        "release_date": track.get("release_date"),
        "genre": track.get("genre") or "Music",
        "subgenres": fallback_subs,
        "album_type": "single",
        "track_count": 1,
        "total_duration_ms": track.get("duration_ms"),
        "artwork_remote_url": track.get("artwork_remote_url"),
        "artwork_filename": track.get("artwork_filename"),
        "apple_album_url": None,
        "copyright": None,
        "tracks_synced": 1,
    }
    db.upsert_music_album(single_alb)
    db.upsert_music_tracks([single_track])
    stored_tracks = db.fetch_album_tracks(single_key) or [single_track]
    bundle = serialize_music_album(single_alb, stored_tracks)
    return {
        "album": bundle,
        "tracks": bundle["tracks"],
        "selected_track_key": track["track_key"],
        "cached": False,
    }
