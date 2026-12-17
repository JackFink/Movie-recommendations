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


_HANGUL_RE = re.compile(r"[가-힣]")
_JP_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_PAREN_META_PREFIX_RE = re.compile(
    r"^\s*(?:feat\.?|ft\.?|prod\.?|narr\.?|with\b|ver\.?|version\b|inst\.?|instrumental\b|remix\b|live\b|ost\b|part\.?\s*\d|deluxe\b|remaster|acoustic\b|from\s+|eng\b|jpn\b|chn\b|kor\b|full\b|single\b|ep\b|mv\b|m/v\b)",
    re.IGNORECASE,
)
_NON_KOREAN_GENRES = {
    "j-pop",
    "jpop",
    "anime",
    "enka",
    "kayokyoku",
    "country",
    "latin",
    "música mexicana",
    "musica mexicana",
    "reggaeton",
    "bollywood",
    "indian",
    "punjabi",
    "french pop",
    "mandopop",
    "cantopop",
    "brazilian",
    "afrobeats",
}


def _has_hangul(text):
    return bool(_HANGUL_RE.search(str(text or "")))


def _has_japanese_kana(text):
    return bool(_JP_KANA_RE.search(str(text or "")))


def normalize_music_copyright_info(raw_copyright):
    """원본 음원 권리(℗)·유통 라이선스 문구의 중복 연도('2026 2026')·공백·영문 구문을 정돈된 한글 표기로 변환합니다."""
    raw = re.sub(r"\s+", " ", str(raw_copyright or "")).strip()
    if not raw:
        return {"raw": None, "year": None, "holder": None, "distributor": None, "display": None}

    cleaned = re.sub(r"\b((?:19|20)\d{2})(?:[\s,/]+\1)+\b", r"\1", raw)
    cleaned = re.sub(r"\s*,\s*", ", ", cleaned)

    body = re.sub(r"^(?:[℗©]|\(p\)|\(c\))\s*", "", cleaned, flags=re.IGNORECASE).strip()
    year = None
    m_yr = re.match(r"^((?:19|20)\d{2})[\s,.\-·]*(.*)$", body)
    if m_yr:
        year = m_yr.group(1)
        body = m_yr.group(2).strip()
        while body.startswith(year):
            body = body[len(year) :].lstrip(" ,.-·")

    distributor = None
    m_lic = re.split(
        r"(?:,\s*|\s+)(?:exclusively\s+)?(?:under\s+licen[cs]e\s+to|licensed\s+to|distributed\s+by)\s+",
        body,
        maxsplit=1,
        flags=re.IGNORECASE,
    )
    holder = m_lic[0].strip(" ,.-·")
    if len(m_lic) > 1 and m_lic[1].strip(" ,.-·"):
        distributor = m_lic[1].strip(" ,.-·")

    holder_part = " ".join([x for x in (year, holder) if x]).strip()
    if holder_part and distributor:
        display = f"음원 권리(℗) {holder_part} · 유통: {distributor}"
    elif holder_part:
        display = f"음원 권리(℗) {holder_part}"
    elif distributor:
        display = f"음원 유통: {distributor}"
    else:
        display = cleaned

    return {
        "raw": raw,
        "year": year,
        "holder": holder or None,
        "distributor": distributor,
        "display": display,
    }


_ALBUM_FORMAT_SUFFIX_RE = re.compile(r"\s+-\s+(?:Single|EP)\s*$", re.IGNORECASE)


def clean_album_display_name(album_name):
    """음반 유형 배지(싱글 / EP · 미니앨범)와 중복되는 앨범명 끝 '- Single', '- EP' 접미사를 표시용 문자열에서 제거합니다."""
    s = str(album_name or "").strip()
    if not s:
        return ""
    cleaned = _ALBUM_FORMAT_SUFFIX_RE.sub("", s).strip()
    return cleaned or s


def split_bilingual_album_name(raw_album, known_en_album=""):
    """앨범명('기립 (GiiiRIP) - Single', 'Merry Christmas ahead (...) (미리 메리 크리스마스 (...)) - Single')에서 한글 우선 앨범명과 영문 앨범명을 분리합니다."""
    raw = re.sub(r"\s+", " ", str(raw_album or "")).strip()
    en_ref = re.sub(r"\s+", " ", str(known_en_album or "")).strip()
    if not raw:
        return en_ref, en_ref

    suf_re = re.compile(r"(\s+-\s+(?:Single|EP))\s*$", re.IGNORECASE)
    m_suf = suf_re.search(raw)
    suf = m_suf.group(1) if m_suf else ""
    base = raw[: m_suf.start()].strip() if m_suf else raw

    m_en_suf = suf_re.search(en_ref)
    en_suf = m_en_suf.group(1) if m_en_suf else suf
    en_base = en_ref[: m_en_suf.start()].strip() if m_en_suf else en_ref

    # 중첩 괄호(예: 'Merry Christmas ahead (feat.Chundung) (미리 메리 크리스마스 (feat.천둥 of MBLAQ))') 분리
    if base.endswith(")") and _has_hangul(base):
        depth = 0
        open_idx = -1
        for i in range(len(base) - 1, -1, -1):
            if base[i] == ")":
                depth += 1
            elif base[i] == "(":
                depth -= 1
                if depth == 0:
                    open_idx = i
                    break
        if open_idx > 0:
            outer_part = base[:open_idx].strip()
            inner_part = base[open_idx + 1 : -1].strip()
            if not _PAREN_META_PREFIX_RE.match(inner_part):
                if _has_hangul(inner_part) and not _has_hangul(outer_part) and _ASCII_LETTER_RE.search(outer_part):
                    ko_out = f"{inner_part}{suf}".strip()
                    en_out = en_ref if (en_ref and not _has_hangul(en_ref)) else f"{outer_part}{en_suf}".strip()
                    return ko_out, en_out
                if _has_hangul(outer_part) and not _has_hangul(inner_part) and _ASCII_LETTER_RE.search(inner_part):
                    ko_out = f"{outer_part}{suf}".strip()
                    en_out = en_ref if (en_ref and not _has_hangul(en_ref)) else f"{inner_part}{en_suf}".strip()
                    return ko_out, en_out

    ko_b, en_b = split_bilingual_ko_en_token(base, known_en=en_base)
    ko_full = f"{ko_b}{suf}".strip() if ko_b else raw
    en_full = ""
    if en_ref and not _has_hangul(en_ref):
        en_full = en_ref
    elif en_b and not _has_hangul(en_b):
        en_full = f"{en_b}{en_suf}".strip()
    return ko_full, en_full


def split_bilingual_ko_en_token(text, known_en=""):
    """'손님 (The Guest)', 'ATEEZ(에이티즈)', 'aespa 에스파' 등 한·영 혼합 문자열에서 한글 우선명과 영문명을 분리합니다."""
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    en_ref = re.sub(r"\s+", " ", str(known_en or "")).strip()
    if not raw:
        return (en_ref, en_ref)

    if en_ref and _has_hangul(raw) and not _has_hangul(en_ref):
        suffix_pat = re.compile(rf"^(.+?)\s*[\(\[]\s*{re.escape(en_ref)}\s*[\)\]]\s*$", re.IGNORECASE)
        m_suf = suffix_pat.match(raw)
        if m_suf and _has_hangul(m_suf.group(1)):
            return m_suf.group(1).strip(), en_ref

    m_paren = re.match(r"^(.+?)\s*\(([^()]{1,70})\)\s*$", raw)
    if m_paren:
        outer = m_paren.group(1).strip()
        inner = m_paren.group(2).strip()
        if not _PAREN_META_PREFIX_RE.match(inner):
            if _has_hangul(outer) and not _has_hangul(inner) and _ASCII_LETTER_RE.search(inner):
                return outer, (en_ref or inner)
            if _has_hangul(inner) and not _has_hangul(outer) and _ASCII_LETTER_RE.search(outer):
                return inner, (en_ref or outer)

    m_en_ko = re.match(r"^([A-Za-z0-9&.'!+\- ]{2,35}?)\s+([가-힣][가-힣0-9\s]{0,25})$", raw)
    if m_en_ko and _ASCII_LETTER_RE.search(m_en_ko.group(1)):
        return m_en_ko.group(2).strip(), (en_ref or m_en_ko.group(1).strip())

    m_ko_en = re.match(r"^([가-힣][가-힣0-9\s]{0,25}?)\s+([A-Za-z][A-Za-z0-9&.'!+\- ]{1,35})$", raw)
    if m_ko_en:
        return m_ko_en.group(1).strip(), (en_ref or m_ko_en.group(2).strip())

    if _has_hangul(raw):
        clean_en = en_ref if (en_ref and not _has_hangul(en_ref)) else ""
        return raw, clean_en
    return raw, (en_ref if (en_ref and not _has_hangul(en_ref)) else raw)


def detect_is_korean_song(
    genre="",
    kr_genre="",
    title="",
    artist_name="",
    kr_title="",
    kr_artist="",
    yt_raw_title="",
):
    """한국곡 여부를 판별합니다 (K-Pop/한국 장르 또는 한글 원제·가수 보유 곡만 True, J-Pop/일본어 가나/해외 팝 등은 False)."""
    g_en = str(genre or "").strip().lower()
    g_kr = str(kr_genre or "").strip().lower()
    g_combined = f"{g_en} {g_kr}"

    # 일본어 히라가나·가타카나가 포함되고 한글이 전혀 없는 곡(예: back number - ヒロイン)은 한국곡에서 제외
    if _has_japanese_kana(f"{title} {artist_name} {yt_raw_title}") and not _has_hangul(
        f"{title} {artist_name} {kr_title} {kr_artist} {yt_raw_title}"
    ):
        return False

    if g_en in _NON_KOREAN_GENRES or g_kr in _NON_KOREAN_GENRES:
        if _has_hangul(yt_raw_title) and not _has_japanese_kana(yt_raw_title):
            return True
        return False

    if any(k in g_combined for k in ("k-pop", "kpop", "korean", "한국", "케이팝", "트로트", "trot", "국악")):
        return True

    if _has_hangul(f"{title} {artist_name} {kr_title} {kr_artist} {yt_raw_title}"):
        return True

    return False


def resolve_korean_first_bilingual_fields(
    en_title="",
    en_artist="",
    en_album="",
    en_genre="",
    kr_title="",
    kr_artist="",
    kr_album="",
    kr_genre="",
    yt_ko_title="",
    yt_owner_ch="",
):
    """한국곡인 경우 한국어 표기를 최우선으로 선택하고(없으면 영문 폴백) 영문 병기용 필드를 함께 반환합니다."""
    base_en_title = str(en_title or "").strip()
    base_en_artist = str(en_artist or "").strip()
    base_en_album = str(en_album or "").strip()
    base_en_genre = str(en_genre or "").strip()

    raw_kr_title = str(kr_title or "").strip()
    raw_kr_artist = str(kr_artist or "").strip()
    raw_kr_album = str(kr_album or "").strip()
    raw_kr_genre = str(kr_genre or "").strip()

    is_kr = detect_is_korean_song(
        genre=base_en_genre,
        kr_genre=raw_kr_genre,
        title=base_en_title,
        artist_name=base_en_artist,
        kr_title=raw_kr_title,
        kr_artist=raw_kr_artist,
        yt_raw_title=f"{yt_ko_title or ''} {yt_owner_ch or ''}",
    )

    if not is_kr:
        final_t = base_en_title or raw_kr_title or "Untitled"
        final_a = base_en_artist or raw_kr_artist or "Unknown Artist"
        final_alb = base_en_album or raw_kr_album or f"{final_t} - Single"
        return {
            "is_korean": 0,
            "title": final_t,
            "title_en": None,
            "artist_name": final_a,
            "artist_name_en": None,
            "album_name": final_alb,
            "album_name_en": None,
            "genre": base_en_genre or raw_kr_genre or "Music",
        }

    yt_parsed_artist, yt_parsed_title = (
        parse_video_music_title(yt_ko_title, channel_title=yt_owner_ch)
        if yt_ko_title
        else ("", "")
    )
    yt_a_ko, yt_a_en = split_bilingual_ko_en_token(yt_parsed_artist)
    yt_t_ko, yt_t_en = split_bilingual_ko_en_token(yt_parsed_title)

    clean_en_t = base_en_title if (base_en_title and not _has_hangul(base_en_title)) else yt_t_en
    clean_en_a = base_en_artist if (base_en_artist and not _has_hangul(base_en_artist)) else yt_a_en

    seed_ko_t = raw_kr_title or (yt_t_ko if _has_hangul(yt_t_ko) else "") or base_en_title or yt_parsed_title
    seed_ko_a = raw_kr_artist or (yt_a_ko if _has_hangul(yt_a_ko) else "") or base_en_artist or yt_parsed_artist

    ko_t, derived_en_t = split_bilingual_ko_en_token(seed_ko_t, known_en=clean_en_t)
    ko_a, derived_en_a = split_bilingual_ko_en_token(seed_ko_a, known_en=clean_en_a)

    final_en_t = (clean_en_t or derived_en_t or "").strip() or None
    final_en_a = (clean_en_a or derived_en_a or "").strip() or None
    if final_en_t and _has_hangul(final_en_t):
        final_en_t = None
    if final_en_a and _has_hangul(final_en_a):
        final_en_a = None

    seed_raw_alb = raw_kr_album or base_en_album or f"{ko_t} - Single"
    ko_alb_clean, derived_en_alb = split_bilingual_album_name(
        seed_raw_alb,
        known_en_album=(base_en_album if not _has_hangul(base_en_album) else ""),
    )
    final_ko_alb = ko_alb_clean or seed_raw_alb
    final_en_alb = (
        base_en_album
        if (base_en_album and not _has_hangul(base_en_album))
        else (derived_en_alb if (derived_en_alb and not _has_hangul(derived_en_alb)) else None)
    )

    return {
        "is_korean": 1,
        "title": ko_t or base_en_title or "Untitled",
        "title_en": final_en_t,
        "artist_name": ko_a or base_en_artist or "Unknown Artist",
        "artist_name_en": final_en_a,
        "album_name": final_ko_alb,
        "album_name_en": final_en_alb,
        "genre": raw_kr_genre or base_en_genre or "K-Pop",
    }


def build_bilingual_track_display(title, artist_name, title_en=None, artist_name_en=None, is_korean=False):
    """한국곡에 한해 '한글가수 - 한글곡명 | 영문가수 - 영문곡명' 병기 문자열을 괄호 없이 생성합니다."""
    ko_t = str(title or "").strip() or "Untitled"
    ko_a = str(artist_name or "").strip() or "Unknown Artist"
    ko_part = f"{ko_a} - {ko_t}"

    if not is_korean:
        return {
            "display_ko_part": ko_part,
            "display_en_part": "",
            "display_headline": ko_part,
        }

    en_t = str(title_en or "").strip()
    en_a = str(artist_name_en or "").strip()
    if en_t and _has_hangul(en_t):
        en_t = ""
    if en_a and _has_hangul(en_a):
        en_a = ""

    eff_en_a = en_a or (ko_a if not _has_hangul(ko_a) else "")
    eff_en_t = en_t or (ko_t if not _has_hangul(ko_t) else "")

    artist_diff = bool(eff_en_a and eff_en_a.lower() != ko_a.lower())
    title_diff = bool(eff_en_t and eff_en_t.lower() != ko_t.lower())

    if not artist_diff and not title_diff:
        return {
            "display_ko_part": ko_part,
            "display_en_part": "",
            "display_headline": ko_part,
        }

    if eff_en_a and eff_en_t:
        en_part = f"{eff_en_a} - {eff_en_t}"
    elif eff_en_a and artist_diff:
        en_part = eff_en_a
    elif eff_en_t and title_diff:
        en_part = eff_en_t
    else:
        en_part = ""

    return {
        "display_ko_part": ko_part,
        "display_en_part": en_part,
        "display_headline": f"{ko_part} | {en_part}" if en_part else ko_part,
    }


def batch_lookup_itunes_kr(itunes_ids, record_metric=True):
    """Apple iTunes Lookup API(country=KR&lang=ko_kr)로 트랙·앨범 ID의 한국 스토어 공식 한글 메타데이터를 일괄 조회합니다."""
    clean_ids = [str(x).strip() for x in dict.fromkeys(itunes_ids or []) if str(x or "").strip().isdigit()]
    tracks_map = {}
    collections_map = {}
    if not clean_ids:
        return {"tracks": tracks_map, "collections": collections_map}

    for i in range(0, len(clean_ids), 50):
        chunk = clean_ids[i : i + 50]
        params = {
            "id": ",".join(chunk),
            "country": "KR",
            "lang": "ko_kr",
            "limit": 200,
        }
        for attempt in range(2):
            try:
                if record_metric and attempt == 0:
                    db.record_api_metric("music", hit=False)
                resp = requests.get(ITUNES_LOOKUP_URL, params=params, timeout=7)
                if resp.status_code != 200:
                    time.sleep(0.15)
                    continue
                for item in resp.json().get("results") or []:
                    wtype = item.get("wrapperType")
                    if wtype == "track" and item.get("trackId"):
                        tracks_map[str(item["trackId"])] = item
                    elif wtype == "collection" and item.get("collectionId"):
                        collections_map[str(item["collectionId"])] = item
                break
            except requests.exceptions.RequestException as exc:
                logger.debug("iTunes KR 일괄 lookup 재시도/생략 (err=%s)", type(exc).__name__)
                time.sleep(0.15)
        if i + 50 < len(clean_ids):
            time.sleep(0.06)
    return {"tracks": tracks_map, "collections": collections_map}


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
    """YouTube Data API v3 videos.list(part=snippet,contentDetails,topicDetails,localizations, hl=ko)를 50곡 단위 일괄 조회합니다."""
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
            "part": "snippet,contentDetails,topicDetails,localizations",
            "id": ",".join(chunk),
            "hl": "ko",
        }
        try:
            db.record_api_metric("youtube", hit=False)
            r = requests.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
            if r.status_code != 200:
                continue
            for item in r.json().get("items") or []:
                vid = item.get("id")
                if vid:
                    sn = item.get("snippet") or {}
                    locs = item.get("localizations") or {}
                    ko_loc_title = (
                        (locs.get("ko") or {}).get("title")
                        or (sn.get("localized") or {}).get("title")
                        or sn.get("title")
                        or ""
                    ).strip()
                    en_loc_title = ((locs.get("en") or {}).get("title") or "").strip()
                    out[vid] = {
                        "duration_ms": parse_iso8601_duration_ms(item.get("contentDetails", {}).get("duration")),
                        "topics": item.get("topicDetails", {}).get("topicCategories") or [],
                        "ko_title": ko_loc_title,
                        "en_title": en_loc_title,
                        "channel_title": (sn.get("channelTitle") or "").strip(),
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
        yt_info = yt_details_map.get(vid, {})
        yt_topics = yt_info.get("topics") or []
        cand["topic_subgenres"] = map_raw_tags_to_ko_subgenres(yt_topics)
        cand["yt_duration_ms"] = yt_info.get("duration_ms")
        cand["yt_ko_title"] = yt_info.get("ko_title") or cand["raw_title"]
        cand["parsed_artist"], cand["parsed_title"] = parse_video_music_title(
            cand["yt_ko_title"], channel_title=cand["owner_ch"]
        )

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

    # 2.5단계: iTunes trackId가 확보된 신규 곡에 대해 한국 스토어(country=KR&lang=ko_kr) 공식 한글 메타데이터 일괄 조회
    found_tids = [
        it_meta["itunes_track_id"]
        for (it_meta, _) in enriched_results.values()
        if it_meta and it_meta.get("itunes_track_id")
    ]
    kr_lookup_map = batch_lookup_itunes_kr(found_tids, record_metric=True)["tracks"] if found_tids else {}

    # 3단계: 정규화 트랙 조합 (메인 스레드 · 한국곡 한글 우선 + 영문 병기 필드 적재)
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
            kr_item = kr_lookup_map.get(str(it_meta.get("itunes_track_id") or "")) or {}
            bi = resolve_korean_first_bilingual_fields(
                en_title=it_meta.get("title"),
                en_artist=it_meta.get("artist_name"),
                en_album=it_meta.get("album_name") or f"{it_meta['title']} - Single",
                en_genre=it_meta.get("genre") or "Music",
                kr_title=kr_item.get("trackName"),
                kr_artist=kr_item.get("artistName"),
                kr_album=kr_item.get("collectionName"),
                kr_genre=kr_item.get("primaryGenreName"),
                yt_ko_title=cand.get("yt_ko_title") or cand["raw_title"],
                yt_owner_ch=cand["owner_ch"],
            )
            tracks.append(
                {
                    "track_key": tkey,
                    "title": bi["title"],
                    "title_en": bi["title_en"],
                    "artist_name": bi["artist_name"],
                    "artist_name_en": bi["artist_name_en"],
                    "album_name": bi["album_name"],
                    "album_name_en": bi["album_name_en"],
                    "is_korean": bi["is_korean"],
                    "album_key": it_meta.get("album_key"),
                    "itunes_collection_id": it_meta.get("itunes_collection_id"),
                    "track_number": it_meta.get("track_number"),
                    "disc_number": it_meta.get("disc_number"),
                    "release_year": it_meta.get("release_year") or cand["pub_year"],
                    "release_date": it_meta.get("release_date") or cand["pub_date"],
                    "genre": bi["genre"],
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
            raw_combined = f"{cand.get('yt_ko_title') or cand['raw_title']} {cand['owner_ch']}"
            if _has_japanese_kana(raw_combined) and not _has_hangul(raw_combined):
                default_genre = "J-Pop"
            elif str(region_code).upper() == "KR" and _has_hangul(raw_combined):
                default_genre = "K-Pop"
            else:
                default_genre = "Music"
            bi = resolve_korean_first_bilingual_fields(
                en_title="" if _has_hangul(cand["parsed_title"]) else cand["parsed_title"],
                en_artist="" if _has_hangul(cand["parsed_artist"]) else cand["parsed_artist"],
                en_album=f"{cand['parsed_title']} - Single",
                en_genre=default_genre,
                yt_ko_title=cand.get("yt_ko_title") or cand["raw_title"],
                yt_owner_ch=cand["owner_ch"],
            )
            tracks.append(
                {
                    "track_key": tkey,
                    "title": bi["title"],
                    "title_en": bi["title_en"],
                    "artist_name": bi["artist_name"],
                    "artist_name_en": bi["artist_name_en"],
                    "album_name": bi["album_name"],
                    "album_name_en": bi["album_name_en"],
                    "is_korean": bi["is_korean"],
                    "release_year": cand["pub_year"],
                    "release_date": cand["pub_date"],
                    "genre": bi["genre"],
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

    raw_title = (row.get("title") or "").strip()
    raw_artist = (row.get("artist_name") or "Unknown Artist").strip()
    raw_title_en = (row.get("title_en") or "").strip() or None
    raw_artist_en = (row.get("artist_name_en") or "").strip() or None
    raw_album_name_val = row.get("album_name") or f"{raw_title} - Single"
    raw_album_name_en_val = (row.get("album_name_en") or "").strip() or None
    dur_ms = row.get("duration_ms")
    primary_genre = (row.get("genre") or "").strip() or "Music"
    subgenres = parse_subgenres_field(row)
    genre_display = build_genre_display(primary_genre, subgenres)

    is_kr = bool(row.get("is_korean")) or detect_is_korean_song(
        genre=primary_genre,
        title=raw_title,
        artist_name=raw_artist,
    )
    if is_kr:
        title, sp_t_en = split_bilingual_ko_en_token(raw_title, known_en=raw_title_en or "")
        artist, sp_a_en = split_bilingual_ko_en_token(raw_artist, known_en=raw_artist_en or "")
        title_en = raw_title_en or (sp_t_en if sp_t_en and not _has_hangul(sp_t_en) else None)
        artist_en = raw_artist_en or (sp_a_en if sp_a_en and not _has_hangul(sp_a_en) else None)
    else:
        title = raw_title
        artist = raw_artist
        title_en = None
        artist_en = None
        raw_album_name_en_val = None

    bi_disp = build_bilingual_track_display(
        title=title,
        artist_name=artist,
        title_en=title_en,
        artist_name_en=artist_en,
        is_korean=is_kr,
    )
    alb_type_code, alb_type_label = classify_album_release_type(
        album_name=raw_album_name_val,
        genre=primary_genre,
        artist_name=artist,
        album_key=row.get("album_key"),
        movie_id=row.get("movie_id"),
    )
    album_name_val = clean_album_display_name(raw_album_name_val)
    album_name_en_val = clean_album_display_name(raw_album_name_en_val) or None if raw_album_name_en_val else None

    return {
        "rank": rank_order if rank_order is not None else row.get("rank_order"),
        "track_key": row.get("track_key"),
        "title": title,
        "title_en": title_en,
        "artist_name": artist,
        "artist_name_en": artist_en,
        "album_name": album_name_val,
        "album_name_en": album_name_en_val,
        "is_korean": is_kr,
        "display_ko_part": bi_disp["display_ko_part"],
        "display_en_part": bi_disp["display_en_part"],
        "display_headline": bi_disp["display_headline"],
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
    en_album_name = (
        coll_raw.get("collectionName")
        or first_t.get("collectionName")
        or (clicked_track or {}).get("album_name_en")
        or (clicked_track or {}).get("album_name")
        or f"{first_t.get('trackName')} - Single"
    ).strip()
    en_album_artist = (
        coll_raw.get("artistName")
        or first_t.get("collectionArtistName")
        or first_t.get("artistName")
        or "Unknown Artist"
    ).strip()
    rel_date = str(coll_raw.get("releaseDate") or first_t.get("releaseDate") or "").strip()[:10] or None
    rel_year = _extract_year(rel_date)
    en_genre = (coll_raw.get("primaryGenreName") or first_t.get("primaryGenreName") or "Music").strip()
    art_600 = _upgrade_itunes_artwork(coll_raw.get("artworkUrl100") or first_t.get("artworkUrl100"), size=600)
    art_300 = _upgrade_itunes_artwork(coll_raw.get("artworkUrl100") or first_t.get("artworkUrl100"), size=300)
    alb_art_file = f"alb_{cid}.jpg" if art_600 else None

    # 한국 스토어(country=KR&lang=ko_kr) 공식 한글 앨범·전 트랙 메타데이터 1회 일괄 조회
    # (Apple KR Lookup에서 collection 객체의 collectionName은 영문 그대로이고 track 객체의 collectionName에만 한글 앨범명이 들어있는 경우를 보강)
    all_tids = [str(x.get("trackId") or "").strip() for x in track_raws if x.get("trackId")]
    kr_bundle = batch_lookup_itunes_kr([cid] + all_tids, record_metric=True)
    kr_coll = kr_bundle["collections"].get(cid) or {}
    kr_tracks_by_id = kr_bundle["tracks"]

    kr_track_alb_name = next(
        (
            str(kt.get("collectionName") or "").strip()
            for kt in kr_tracks_by_id.values()
            if _has_hangul(kt.get("collectionName"))
        ),
        "",
    )
    kr_track_artist_name = next(
        (
            str(kt.get("collectionArtistName") or kt.get("artistName") or "").strip()
            for kt in kr_tracks_by_id.values()
            if _has_hangul(kt.get("collectionArtistName") or kt.get("artistName"))
        ),
        "",
    )
    best_kr_alb_name = (
        kr_coll.get("collectionName")
        if _has_hangul(kr_coll.get("collectionName"))
        else (
            kr_track_alb_name
            or ((clicked_track or {}).get("album_name") if _has_hangul((clicked_track or {}).get("album_name")) else "")
            or kr_coll.get("collectionName")
        )
    )
    best_kr_alb_artist = (
        kr_coll.get("artistName")
        if _has_hangul(kr_coll.get("artistName"))
        else (kr_track_artist_name or kr_coll.get("artistName"))
    )

    alb_bi = resolve_korean_first_bilingual_fields(
        en_title=en_album_name,
        en_artist=en_album_artist,
        en_album=en_album_name,
        en_genre=en_genre,
        kr_title=best_kr_alb_name,
        kr_artist=best_kr_alb_artist,
        kr_album=best_kr_alb_name,
        kr_genre=kr_coll.get("primaryGenreName"),
    )
    album_name = alb_bi["album_name"]
    album_name_en = alb_bi["album_name_en"]
    album_artist = alb_bi["artist_name"]
    album_artist_en = alb_bi["artist_name_en"]
    genre = alb_bi["genre"]
    album_is_korean = alb_bi["is_korean"]

    # 앨범 세부 장르 교차 조회 (클릭 트랙의 기존 세부 장르 + Deezer + MusicBrainz)
    seed_subs = parse_subgenres_field(clicked_track) if clicked_track else []
    album_subgenres = list(seed_subs)
    if not [s for s in album_subgenres if s != "팝"]:
        for ds in enrich_subgenres_for_track(en_genre, first_t.get("trackName") or en_album_name, en_album_artist, use_musicbrainz=True):
            if ds not in album_subgenres:
                album_subgenres.append(ds)
    album_subgenres = album_subgenres[:3]

    total_dur = 0
    normalized_tracks = []
    clicked_tid = str((clicked_track or {}).get("itunes_track_id") or "").strip()
    clicked_tkey = (clicked_track or {}).get("track_key")
    clicked_norm_title = _normalize_token((clicked_track or {}).get("title"))
    clicked_norm_title_en = _normalize_token((clicked_track or {}).get("title_en"))

    for idx, item in enumerate(track_raws, start=1):
        tid = str(item.get("trackId") or "").strip()
        en_t_title = (item.get("trackName") or "").strip()
        en_t_artist = (item.get("artistName") or en_album_artist).strip()
        kr_t_item = kr_tracks_by_id.get(tid) or {}
        trk_bi = resolve_korean_first_bilingual_fields(
            en_title=en_t_title,
            en_artist=en_t_artist,
            en_album=en_album_name,
            en_genre=(item.get("primaryGenreName") or en_genre).strip(),
            kr_title=kr_t_item.get("trackName"),
            kr_artist=kr_t_item.get("artistName") or kr_coll.get("artistName"),
            kr_album=kr_t_item.get("collectionName") or kr_coll.get("collectionName"),
            kr_genre=kr_t_item.get("primaryGenreName") or kr_coll.get("primaryGenreName"),
        )
        if album_is_korean and not trk_bi["is_korean"]:
            trk_bi["is_korean"] = 1
            trk_bi["title_en"] = en_t_title if not _has_hangul(en_t_title) else None
            trk_bi["artist_name_en"] = en_t_artist if not _has_hangul(en_t_artist) else None

        t_dur = item.get("trackTimeMillis")
        if isinstance(t_dur, (int, float)) and t_dur > 0:
            total_dur += int(t_dur)
        t_num = item.get("trackNumber") or idx
        d_num = item.get("discNumber") or 1
        t_rel = str(item.get("releaseDate") or rel_date or "").strip()[:10] or None
        t_art = _upgrade_itunes_artwork(item.get("artworkUrl100"), size=300) or art_300

        existing = db.find_existing_music_track(itunes_track_id=tid, title=trk_bi["title"], artist_name=trk_bi["artist_name"])
        norm_en_t = _normalize_token(en_t_title)
        norm_ko_t = _normalize_token(trk_bi["title"])
        if clicked_track and clicked_tkey and (
            (clicked_tid and tid == clicked_tid)
            or (not clicked_tid and clicked_norm_title and clicked_norm_title in (norm_en_t, norm_ko_t))
            or (not clicked_tid and clicked_norm_title_en and clicked_norm_title_en in (norm_en_t, norm_ko_t))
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
            tkey = _build_track_key(itunes_track_id=tid, title=trk_bi["title"], artist_name=trk_bi["artist_name"])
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
                "title": trk_bi["title"],
                "title_en": trk_bi["title_en"],
                "artist_name": trk_bi["artist_name"],
                "artist_name_en": trk_bi["artist_name_en"],
                "album_name": album_name,
                "album_name_en": album_name_en,
                "is_korean": trk_bi["is_korean"],
                "album_key": album_key,
                "itunes_collection_id": cid,
                "track_number": int(t_num),
                "disc_number": int(d_num),
                "release_year": _extract_year(t_rel) or rel_year,
                "release_date": t_rel,
                "genre": trk_bi["genre"],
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

    if any(t.get("is_korean") for t in normalized_tracks):
        album_is_korean = 1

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
        "album_name_en": album_name_en if album_is_korean else None,
        "artist_name": album_artist,
        "artist_name_en": album_artist_en if album_is_korean else None,
        "is_korean": album_is_korean,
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

    raw_album_name = (album_row.get("album_name") or "").strip()
    album_name = raw_album_name
    album_name_en = (album_row.get("album_name_en") or "").strip() or None
    artist_name = (album_row.get("artist_name") or "Unknown Artist").strip()
    artist_name_en = (album_row.get("artist_name_en") or "").strip() or None
    primary_genre = (album_row.get("genre") or "").strip() or "Music"
    alb_is_korean = (
        bool(album_row.get("is_korean"))
        or any(st.get("is_korean") for st in serialized_tracks)
        or detect_is_korean_song(genre=primary_genre, title=album_name, artist_name=artist_name)
    )
    if alb_is_korean:
        album_name, sp_alb_en = split_bilingual_album_name(album_name, known_en_album=album_name_en or "")
        if sp_alb_en and not album_name_en:
            album_name_en = sp_alb_en
        if not _has_hangul(album_name):
            trk_ko_alb = next(
                (st["album_name"] for st in serialized_tracks if _has_hangul(st.get("album_name"))),
                "",
            )
            if trk_ko_alb:
                if not album_name_en and not _has_hangul(album_name):
                    album_name_en = album_name
                album_name, _ = split_bilingual_album_name(trk_ko_alb, known_en_album=album_name_en or "")
            elif len(serialized_tracks) == 1 and _has_hangul(serialized_tracks[0].get("title")):
                if not album_name_en and not _has_hangul(album_name):
                    album_name_en = album_name
                album_name = serialized_tracks[0]["title"]
        if not _has_hangul(artist_name) and len(serialized_tracks) == 1 and _has_hangul(serialized_tracks[0].get("artist_name")):
            if not artist_name_en:
                artist_name_en = artist_name
            artist_name = serialized_tracks[0]["artist_name"]
    else:
        album_name_en = None
        artist_name_en = None

    track_cnt = len(serialized_tracks) or album_row.get("track_count") or 1
    alb_type_code, alb_type_label = classify_album_release_type(
        album_name=raw_album_name or album_name,
        track_count=track_cnt,
        total_duration_ms=total_ms,
        genre=primary_genre,
        artist_name=artist_name,
        album_key=album_row.get("album_key"),
        stored_type=album_row.get("album_type"),
    )

    album_name = clean_album_display_name(album_name)
    album_name_en = (clean_album_display_name(album_name_en) or None) if album_name_en else None

    c_info = normalize_music_copyright_info(album_row.get("copyright"))

    alb_bi_disp = build_bilingual_track_display(
        title=album_name,
        artist_name=artist_name,
        title_en=album_name_en,
        artist_name_en=artist_name_en,
        is_korean=alb_is_korean,
    )
    alb_subs = parse_subgenres_field(album_row)
    if not alb_subs:
        for st in serialized_tracks:
            for s in (st.get("subgenres") or []):
                if s not in alb_subs:
                    alb_subs.append(s)

    return {
        "album_key": album_row.get("album_key"),
        "itunes_collection_id": album_row.get("itunes_collection_id"),
        "album_name": album_name,
        "album_name_en": album_name_en,
        "artist_name": artist_name,
        "artist_name_en": artist_name_en,
        "is_korean": alb_is_korean,
        "display_ko_part": alb_bi_disp["display_ko_part"],
        "display_en_part": alb_bi_disp["display_en_part"],
        "display_headline": alb_bi_disp["display_headline"],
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
        "copyright_display": c_info["display"],
        "copyright_year": c_info["year"],
        "copyright_holder": c_info["holder"],
        "copyright_distributor": c_info["distributor"],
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
        "album_name_en": track.get("album_name_en"),
        "artist_name": track.get("artist_name") or "Unknown Artist",
        "artist_name_en": track.get("artist_name_en"),
        "is_korean": 1 if track.get("is_korean") else 0,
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


def backfill_korean_bilingual_metadata():
    """DB에 이미 캐시된 한국곡 트랙·앨범을 한국어 우선 + 영문 병기 메타데이터로 일괄 갱신합니다."""
    with db.get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {db.CACHE_SCHEMA}.music_tracks")
        all_tracks = [dict(r) for r in cur.fetchall()]
        cur.execute(f"SELECT * FROM {db.CACHE_SCHEMA}.music_albums")
        all_albums = [dict(r) for r in cur.fetchall()]

    tids = [str(r["itunes_track_id"]).strip() for r in all_tracks if r.get("itunes_track_id")]
    cids = [str(a["itunes_collection_id"]).strip() for a in all_albums if a.get("itunes_collection_id")]
    kr_bundle = batch_lookup_itunes_kr(cids + tids, record_metric=False)
    kr_tracks_map = kr_bundle["tracks"]
    kr_colls_map = kr_bundle["collections"]

    yt_ids_needing_ko = [
        str(r["youtube_video_id"]).strip()
        for r in all_tracks
        if r.get("youtube_video_id") and not kr_tracks_map.get(str(r.get("itunes_track_id") or "").strip())
    ]
    yt_details = _batch_fetch_youtube_video_details(yt_ids_needing_ko) if yt_ids_needing_ko else {}

    updated_tracks = []
    for r in all_tracks:
        tid = str(r.get("itunes_track_id") or "").strip()
        vid = str(r.get("youtube_video_id") or "").strip()
        kr_item = kr_tracks_map.get(tid) or {}
        yt_info = yt_details.get(vid) or {}

        cur_title = (r.get("title") or "").strip()
        cur_artist = (r.get("artist_name") or "").strip()
        cur_album = (r.get("album_name") or "").strip()
        cur_genre = (r.get("genre") or "").strip()
        if not tid and cur_genre.lower() == "k-pop":
            probe = f"{cur_title} {cur_artist} {yt_info.get('ko_title') or ''} {yt_info.get('channel_title') or ''}"
            if _has_japanese_kana(probe) and not _has_hangul(probe):
                cur_genre = "J-Pop"
            elif not _has_hangul(probe):
                cur_genre = "Pop"

        en_t = (r.get("title_en") or "").strip() or (cur_title if not _has_hangul(cur_title) else "")
        en_a = (r.get("artist_name_en") or "").strip() or (cur_artist if not _has_hangul(cur_artist) else "")
        en_alb = (r.get("album_name_en") or "").strip() or (cur_album if not _has_hangul(cur_album) else "")

        bi = resolve_korean_first_bilingual_fields(
            en_title=en_t,
            en_artist=en_a,
            en_album=en_alb,
            en_genre=cur_genre,
            kr_title=kr_item.get("trackName") or (cur_title if _has_hangul(cur_title) else ""),
            kr_artist=kr_item.get("artistName") or (cur_artist if _has_hangul(cur_artist) else ""),
            kr_album=kr_item.get("collectionName") or (cur_album if _has_hangul(cur_album) else ""),
            kr_genre=kr_item.get("primaryGenreName"),
            yt_ko_title=yt_info.get("ko_title") or "",
            yt_owner_ch=yt_info.get("channel_title") or "",
        )
        patched = dict(r)
        patched["title"] = bi["title"]
        patched["title_en"] = bi["title_en"]
        patched["artist_name"] = bi["artist_name"]
        patched["artist_name_en"] = bi["artist_name_en"]
        patched["album_name"] = bi["album_name"]
        patched["album_name_en"] = bi["album_name_en"]
        patched["is_korean"] = bi["is_korean"]
        patched["genre"] = bi["genre"]
        updated_tracks.append(patched)

    if updated_tracks:
        db.upsert_music_tracks(updated_tracks)

    tracks_by_alb = {}
    for tr in updated_tracks:
        ak = tr.get("album_key")
        if ak:
            tracks_by_alb.setdefault(ak, []).append(tr)

    updated_albums = 0
    for a in all_albums:
        cid = str(a.get("itunes_collection_id") or "").strip()
        kr_coll = kr_colls_map.get(cid) or {}
        alb_trks = tracks_by_alb.get(a["album_key"], [])
        cur_name = (a.get("album_name") or "").strip()
        cur_artist = (a.get("artist_name") or "").strip()
        _, sp_cur_en = split_bilingual_album_name(cur_name, known_en_album=a.get("album_name_en") or "")
        en_alb = (
            (a.get("album_name_en") or "").strip()
            or sp_cur_en
            or next((t.get("album_name_en") for t in alb_trks if t.get("album_name_en")), "")
            or (cur_name if not _has_hangul(cur_name) else "")
        )
        en_art = (
            (a.get("artist_name_en") or "").strip()
            or (cur_artist if not _has_hangul(cur_artist) else "")
            or next((t.get("artist_name_en") for t in alb_trks if t.get("artist_name_en")), "")
        )
        kr_trk_alb = next((t["album_name"] for t in alb_trks if _has_hangul(t.get("album_name"))), "")
        kr_trk_art = next((t["artist_name"] for t in alb_trks if _has_hangul(t.get("artist_name"))), "")
        best_kr_alb = (
            kr_coll.get("collectionName")
            if _has_hangul(kr_coll.get("collectionName"))
            else (kr_trk_alb or (cur_name if _has_hangul(cur_name) else "") or kr_coll.get("collectionName"))
        )
        best_kr_art = (
            kr_coll.get("artistName")
            if _has_hangul(kr_coll.get("artistName"))
            else (
                (cur_artist if _has_hangul(cur_artist) else "")
                or (kr_trk_art if len(alb_trks) == 1 else "")
                or kr_coll.get("artistName")
            )
        )
        alb_bi = resolve_korean_first_bilingual_fields(
            en_title=en_alb,
            en_artist=en_art,
            en_album=en_alb,
            en_genre=a.get("genre") or "",
            kr_title=best_kr_alb,
            kr_artist=best_kr_art,
            kr_album=best_kr_alb,
            kr_genre=kr_coll.get("primaryGenreName"),
        )
        is_kr_alb = alb_bi["is_korean"] or (1 if any(t.get("is_korean") for t in alb_trks) else 0)
        patched_a = dict(a)
        patched_a["album_name"] = alb_bi["album_name"]
        patched_a["album_name_en"] = alb_bi["album_name_en"] if is_kr_alb else None
        patched_a["artist_name"] = alb_bi["artist_name"]
        patched_a["artist_name_en"] = alb_bi["artist_name_en"] if is_kr_alb else None
        patched_a["is_korean"] = is_kr_alb
        patched_a["genre"] = alb_bi["genre"]
        db.upsert_music_album(patched_a)
        updated_albums += 1

    return {
        "tracks_processed": len(updated_tracks),
        "korean_tracks": sum(1 for t in updated_tracks if t.get("is_korean")),
        "albums_processed": updated_albums,
    }
