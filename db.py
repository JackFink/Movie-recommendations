import os
import json
import time
import sqlite3
import logging
from contextlib import contextmanager
from datetime import datetime, timezone

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

logger = logging.getLogger(__name__)

AUTH_SCHEMA = "auth_schema"
CACHE_SCHEMA = "cache_schema"

AUTH_TABLES = (
    "users",
    "user_preferences",
    "watched_movies",
    "wishlist_movies",
)

CACHE_TABLES = (
    "genres",
    "movies",
    "movie_genres",
    "movie_details",
    "production_companies",
    "person_filmography",
    "media_cache",
    "ott_providers",
    "movie_ott_providers",
    "kr_theatrical_releases",
    "music_albums",
    "music_tracks",
    "music_chart_entries",
    "api_query_cache",
    "api_usage_stats",
    "collector_status",
)

VALID_TASTE_MODES = ("balanced", "popular", "acclaimed", "hidden_gem", "latest")
VALID_VISIBILITY_MODES = ("public_all", "per_review", "private_all")

# TMDB watch_region=KR 실시간 검증 기반 주요 7대 구독형 OTT
KR_MAJOR_OTTS = [
    {"id": 8, "name": "넷플릭스", "logo_path": "/rK1KljqmbvO9HQa1PBFLILWah72.png", "priority": 1},
    {"id": 1883, "name": "티빙", "logo_path": "/w4ov8Zx73eu2TjHsDs5EmiuYKA4.png", "priority": 2},
    {"id": 337, "name": "디즈니+", "logo_path": "/5eZ872CghnHFLB1j8grszbrx0dx.png", "priority": 3},
    {"id": 356, "name": "웨이브", "logo_path": "/mh1vBeclG7Eq15TjRnmyustqp3v.png", "priority": 4},
    {"id": 97, "name": "왓챠", "logo_path": "/ppQIS7UMtBwJSspSoGqDR8wO1Gr.png", "priority": 5},
    {"id": 350, "name": "애플 TV", "logo_path": "/v9SnyvYt0U3KGgBH3Sbh3z4yODe.png", "priority": 6},
    {"id": 119, "name": "프라임 비디오", "logo_path": "/gMZdpavHmxFNnLpMHwVxfqeux2g.png", "priority": 7},
]


def get_database_url():
    return os.getenv(
        "DATABASE_URL",
        "postgresql://movie_user:movie_pass@localhost:5432/movie_db",
    ).strip()


def is_sqlite():
    return get_database_url().startswith("sqlite:///")


def _sqlite_path():
    url = get_database_url()
    return url.replace("sqlite:///", "", 1)


@contextmanager
def get_conn():
    if is_sqlite():
        base_path = _sqlite_path()
        conn = sqlite3.connect(base_path)
        conn.row_factory = sqlite3.Row
        conn.execute(f"ATTACH DATABASE ? AS {AUTH_SCHEMA}", (f"{base_path}.{AUTH_SCHEMA}",))
        conn.execute(f"ATTACH DATABASE ? AS {CACHE_SCHEMA}", (f"{base_path}.{CACHE_SCHEMA}",))
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        if psycopg is None:
            raise RuntimeError("psycopg 패키지가 설치되지 않았습니다.")
        conn = psycopg.connect(
            get_database_url(),
            options=f"-c search_path={AUTH_SCHEMA},{CACHE_SCHEMA},public",
            row_factory=dict_row,
        )
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _ph():
    return "?" if is_sqlite() else "%s"


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _create_index_sql(schema_name, index_name, table_name, columns_expr):
    if is_sqlite():
        return f"CREATE INDEX IF NOT EXISTS {schema_name}.{index_name} ON {table_name} ({columns_expr})"
    return f"CREATE INDEX IF NOT EXISTS {index_name} ON {schema_name}.{table_name} ({columns_expr})"


def _migrate_public_tables_to_schemas(cur):
    """기존 public 스키마 테이블을 데이터 손실 없이 auth_schema / cache_schema로 자동 이관합니다."""
    cur.execute(f"CREATE SCHEMA IF NOT EXISTS {AUTH_SCHEMA}")
    cur.execute(f"CREATE SCHEMA IF NOT EXISTS {CACHE_SCHEMA}")

    migration_plan = [(AUTH_SCHEMA, AUTH_TABLES), (CACHE_SCHEMA, CACHE_TABLES)]
    for target_schema, tables in migration_plan:
        for tbl in tables:
            cur.execute(
                """
                SELECT
                    EXISTS (
                        SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = %s
                    ) AS in_public,
                    EXISTS (
                        SELECT 1 FROM pg_tables WHERE schemaname = %s AND tablename = %s
                    ) AS in_target
                """,
                (tbl, target_schema, tbl),
            )
            row = cur.fetchone()
            if row and row["in_public"] and not row["in_target"]:
                logger.info("기존 public.%s 테이블을 %s.%s 로 무손실 이관합니다.", tbl, target_schema, tbl)
                cur.execute(f"ALTER TABLE public.{tbl} SET SCHEMA {target_schema}")


def _seed_default_otts(cur, now_iso):
    p = _ph()
    ott_seed_sql = f"""
        INSERT INTO {CACHE_SCHEMA}.ott_providers (id, name, logo_path, priority, updated_at)
        VALUES ({p}, {p}, {p}, {p}, {p})
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            logo_path = COALESCE(NULLIF(ott_providers.logo_path, ''), EXCLUDED.logo_path),
            priority = EXCLUDED.priority
    """
    for ott in KR_MAJOR_OTTS:
        cur.execute(ott_seed_sql, (ott["id"], ott["name"], ott["logo_path"], ott["priority"], now_iso))


def init_db():
    """auth_schema(회원·개인화)와 cache_schema(영화·미디어·쿼리 캐시)를 분리 초기화합니다."""
    user_id_col = "INTEGER PRIMARY KEY AUTOINCREMENT" if is_sqlite() else "SERIAL PRIMARY KEY"
    statements = [
        # --- auth_schema: 회원 계정 및 개인화 데이터 ---
        f"""
        CREATE TABLE IF NOT EXISTS {AUTH_SCHEMA}.users (
            id {user_id_col},
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT,
            google_sub TEXT UNIQUE,
            display_name TEXT NOT NULL,
            avatar_url TEXT,
            review_visibility_mode TEXT NOT NULL DEFAULT 'per_review',
            created_at TEXT NOT NULL
        )
        """,
        _create_index_sql(AUTH_SCHEMA, "idx_users_email", "users", "email"),
        f"""
        CREATE TABLE IF NOT EXISTS {AUTH_SCHEMA}.watched_movies (
            client_id TEXT NOT NULL,
            movie_id INTEGER NOT NULL,
            movie_title TEXT,
            poster_path TEXT,
            user_rating REAL,
            review_comment TEXT,
            is_public INTEGER NOT NULL DEFAULT 0,
            reviewed_at TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (client_id, movie_id)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {AUTH_SCHEMA}.wishlist_movies (
            owner_key TEXT NOT NULL,
            movie_id INTEGER NOT NULL,
            movie_title TEXT,
            poster_path TEXT,
            release_date TEXT,
            vote_average REAL DEFAULT 0,
            created_at TEXT NOT NULL,
            PRIMARY KEY (owner_key, movie_id)
        )
        """,
        _create_index_sql(AUTH_SCHEMA, "idx_wishlist_owner", "wishlist_movies", "owner_key"),
        f"""
        CREATE TABLE IF NOT EXISTS {AUTH_SCHEMA}.user_preferences (
            owner_key TEXT PRIMARY KEY,
            preferred_genres_json TEXT NOT NULL DEFAULT '[]',
            excluded_genres_json TEXT NOT NULL DEFAULT '[]',
            preferred_providers_json TEXT NOT NULL DEFAULT '[]',
            taste_mode TEXT NOT NULL DEFAULT 'balanced',
            min_rating REAL NOT NULL DEFAULT 0,
            preferred_languages_json TEXT NOT NULL DEFAULT '[]',
            year_from INTEGER,
            year_to INTEGER,
            exclude_wishlist INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        )
        """,
        # --- cache_schema: 영화 · 개봉일 · OTT · 미디어 · API 캐시 ---
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.genres (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.movies (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            original_title TEXT,
            original_language TEXT,
            overview TEXT,
            poster_path TEXT,
            backdrop_path TEXT,
            release_date TEXT,
            release_year INTEGER,
            popularity REAL DEFAULT 0,
            vote_average REAL DEFAULT 0,
            vote_count INTEGER DEFAULT 0,
            genre_ids_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.movie_genres (
            movie_id INTEGER NOT NULL,
            genre_id INTEGER NOT NULL,
            PRIMARY KEY (movie_id, genre_id)
        )
        """,
        _create_index_sql(CACHE_SCHEMA, "idx_movies_popularity", "movies", "popularity DESC"),
        _create_index_sql(CACHE_SCHEMA, "idx_movies_release_year", "movies", "release_year"),
        _create_index_sql(CACHE_SCHEMA, "idx_movie_genres_genre_id", "movie_genres", "genre_id"),
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.movie_details (
            movie_id INTEGER PRIMARY KEY,
            runtime INTEGER,
            tagline TEXT,
            overview_full TEXT,
            directors_json TEXT NOT NULL DEFAULT '[]',
            cast_json TEXT NOT NULL DEFAULT '[]',
            countries_json TEXT NOT NULL DEFAULT '[]',
            companies_json TEXT,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.production_companies (
            company_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            logo_path TEXT,
            origin_country TEXT,
            homepage TEXT,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.person_filmography (
            person_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            known_for_department TEXT,
            profile_path TEXT,
            birthday TEXT,
            place_of_birth TEXT,
            homepage TEXT,
            directed_json TEXT NOT NULL DEFAULT '[]',
            acted_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.media_cache (
            movie_id INTEGER PRIMARY KEY,
            trailer_id TEXT,
            trailer_title TEXT,
            trailer_thumbnail TEXT,
            trailer_checked INTEGER NOT NULL DEFAULT 0,
            ost_id TEXT,
            ost_title TEXT,
            ost_thumbnail TEXT,
            ost_checked INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.ott_providers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            logo_path TEXT,
            priority INTEGER NOT NULL DEFAULT 99,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.movie_ott_providers (
            movie_id INTEGER NOT NULL,
            provider_id INTEGER NOT NULL,
            monetization_type TEXT NOT NULL DEFAULT 'flatrate',
            rank_order INTEGER NOT NULL DEFAULT 999,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (movie_id, provider_id)
        )
        """,
        _create_index_sql(CACHE_SCHEMA, "idx_movie_ott_provider", "movie_ott_providers", "provider_id, rank_order"),
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.api_query_cache (
            cache_key TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            expires_at REAL NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.api_usage_stats (
            metric_key TEXT PRIMARY KEY,
            api_calls INTEGER NOT NULL DEFAULT 0,
            cache_hits INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.kr_theatrical_releases (
            movie_id INTEGER PRIMARY KEY,
            kr_release_date TEXT,
            release_type INTEGER,
            certification TEXT,
            release_note TEXT,
            checked INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """,
        _create_index_sql(CACHE_SCHEMA, "idx_kr_theatrical_date", "kr_theatrical_releases", "kr_release_date"),
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.music_albums (
            album_key TEXT PRIMARY KEY,
            itunes_collection_id TEXT,
            album_name TEXT NOT NULL,
            album_name_en TEXT,
            artist_name TEXT NOT NULL,
            artist_name_en TEXT,
            is_korean INTEGER NOT NULL DEFAULT 0,
            release_year INTEGER,
            release_date TEXT,
            genre TEXT,
            subgenres_json TEXT NOT NULL DEFAULT '[]',
            album_type TEXT,
            track_count INTEGER,
            total_duration_ms INTEGER,
            artwork_remote_url TEXT,
            artwork_filename TEXT,
            apple_album_url TEXT,
            copyright TEXT,
            tracks_synced INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """,
        _create_index_sql(CACHE_SCHEMA, "idx_music_albums_collection", "music_albums", "itunes_collection_id"),
        _create_index_sql(CACHE_SCHEMA, "idx_music_albums_artwork", "music_albums", "artwork_filename"),
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.music_tracks (
            track_key TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            title_en TEXT,
            artist_name TEXT NOT NULL,
            artist_name_en TEXT,
            album_name TEXT,
            album_name_en TEXT,
            is_korean INTEGER NOT NULL DEFAULT 0,
            album_key TEXT,
            itunes_collection_id TEXT,
            track_number INTEGER,
            disc_number INTEGER,
            release_year INTEGER,
            release_date TEXT,
            genre TEXT,
            subgenres_json TEXT NOT NULL DEFAULT '[]',
            duration_ms INTEGER,
            itunes_track_id TEXT,
            youtube_video_id TEXT,
            audio_youtube_id TEXT,
            movie_id INTEGER,
            artwork_remote_url TEXT,
            artwork_filename TEXT,
            preview_url TEXT,
            source_provider TEXT NOT NULL,
            metadata_enriched INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        _create_index_sql(CACHE_SCHEMA, "idx_music_tracks_year", "music_tracks", "release_year"),
        _create_index_sql(CACHE_SCHEMA, "idx_music_tracks_artist", "music_tracks", "artist_name"),
        _create_index_sql(CACHE_SCHEMA, "idx_music_tracks_yt", "music_tracks", "youtube_video_id"),
        _create_index_sql(CACHE_SCHEMA, "idx_music_tracks_itunes", "music_tracks", "itunes_track_id"),
        _create_index_sql(CACHE_SCHEMA, "idx_music_tracks_artwork", "music_tracks", "artwork_filename"),
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.music_chart_entries (
            chart_code TEXT NOT NULL,
            rank_order INTEGER NOT NULL,
            track_key TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (chart_code, rank_order)
        )
        """,
        _create_index_sql(CACHE_SCHEMA, "idx_music_chart_track", "music_chart_entries", "track_key"),
        f"""
        CREATE TABLE IF NOT EXISTS {CACHE_SCHEMA}.collector_status (
            id INTEGER PRIMARY KEY,
            last_run_at TEXT,
            movies_synced INTEGER NOT NULL DEFAULT 0,
            status TEXT
        )
        """,
    ]

    now = _now_iso()
    with get_conn() as conn:
        cur = conn.cursor()
        if not is_sqlite():
            _migrate_public_tables_to_schemas(cur)

        for stmt in statements:
            cur.execute(stmt)

        # 무중단 컬럼 보강 마이그레이션
        if is_sqlite():
            cur.execute(f"PRAGMA {CACHE_SCHEMA}.table_info(movies)")
            m_cols = {dict(r)["name"] for r in cur.fetchall()}
            if "original_language" not in m_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.movies ADD COLUMN original_language TEXT")

            cur.execute(f"PRAGMA {AUTH_SCHEMA}.table_info(user_preferences)")
            p_cols = {dict(r)["name"] for r in cur.fetchall()}
            if "preferred_providers_json" not in p_cols:
                cur.execute(
                    f"ALTER TABLE {AUTH_SCHEMA}.user_preferences ADD COLUMN preferred_providers_json TEXT NOT NULL DEFAULT '[]'"
                )

            cur.execute(f"PRAGMA {AUTH_SCHEMA}.table_info(users)")
            u_cols = {dict(r)["name"] for r in cur.fetchall()}
            if "review_visibility_mode" not in u_cols:
                cur.execute(
                    f"ALTER TABLE {AUTH_SCHEMA}.users ADD COLUMN review_visibility_mode TEXT NOT NULL DEFAULT 'per_review'"
                )

            cur.execute(f"PRAGMA {AUTH_SCHEMA}.table_info(watched_movies)")
            w_cols = {dict(r)["name"] for r in cur.fetchall()}
            if "user_rating" not in w_cols:
                cur.execute(f"ALTER TABLE {AUTH_SCHEMA}.watched_movies ADD COLUMN user_rating REAL")
            if "review_comment" not in w_cols:
                cur.execute(f"ALTER TABLE {AUTH_SCHEMA}.watched_movies ADD COLUMN review_comment TEXT")
            if "is_public" not in w_cols:
                cur.execute(f"ALTER TABLE {AUTH_SCHEMA}.watched_movies ADD COLUMN is_public INTEGER NOT NULL DEFAULT 0")
            if "reviewed_at" not in w_cols:
                cur.execute(f"ALTER TABLE {AUTH_SCHEMA}.watched_movies ADD COLUMN reviewed_at TEXT")

            cur.execute(f"PRAGMA {CACHE_SCHEMA}.table_info(movie_details)")
            md_cols = {dict(r)["name"] for r in cur.fetchall()}
            if "companies_json" not in md_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.movie_details ADD COLUMN companies_json TEXT")

            cur.execute(f"PRAGMA {CACHE_SCHEMA}.table_info(music_tracks)")
            mt_cols = {dict(r)["name"] for r in cur.fetchall()}
            if "album_key" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN album_key TEXT")
            if "itunes_collection_id" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN itunes_collection_id TEXT")
            if "track_number" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN track_number INTEGER")
            if "disc_number" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN disc_number INTEGER")
            if "subgenres_json" not in mt_cols:
                cur.execute(
                    f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN subgenres_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "audio_youtube_id" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN audio_youtube_id TEXT")
            if "title_en" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN title_en TEXT")
            if "artist_name_en" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN artist_name_en TEXT")
            if "album_name_en" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN album_name_en TEXT")
            if "is_korean" not in mt_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN is_korean INTEGER NOT NULL DEFAULT 0")

            cur.execute(f"PRAGMA {CACHE_SCHEMA}.table_info(music_albums)")
            ma_cols = {dict(r)["name"] for r in cur.fetchall()}
            if "subgenres_json" not in ma_cols:
                cur.execute(
                    f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN subgenres_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "album_type" not in ma_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN album_type TEXT")
            if "album_name_en" not in ma_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN album_name_en TEXT")
            if "artist_name_en" not in ma_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN artist_name_en TEXT")
            if "is_korean" not in ma_cols:
                cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN is_korean INTEGER NOT NULL DEFAULT 0")
        else:
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.movies ADD COLUMN IF NOT EXISTS original_language TEXT")
            cur.execute(
                f"ALTER TABLE {AUTH_SCHEMA}.user_preferences ADD COLUMN IF NOT EXISTS preferred_providers_json TEXT NOT NULL DEFAULT '[]'"
            )
            cur.execute(
                f"ALTER TABLE {AUTH_SCHEMA}.users ADD COLUMN IF NOT EXISTS review_visibility_mode TEXT NOT NULL DEFAULT 'per_review'"
            )
            cur.execute(f"ALTER TABLE {AUTH_SCHEMA}.watched_movies ADD COLUMN IF NOT EXISTS user_rating REAL")
            cur.execute(f"ALTER TABLE {AUTH_SCHEMA}.watched_movies ADD COLUMN IF NOT EXISTS review_comment TEXT")
            cur.execute(
                f"ALTER TABLE {AUTH_SCHEMA}.watched_movies ADD COLUMN IF NOT EXISTS is_public INTEGER NOT NULL DEFAULT 0"
            )
            cur.execute(f"ALTER TABLE {AUTH_SCHEMA}.watched_movies ADD COLUMN IF NOT EXISTS reviewed_at TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.movie_details ADD COLUMN IF NOT EXISTS companies_json TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS album_key TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS itunes_collection_id TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS track_number INTEGER")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS disc_number INTEGER")
            cur.execute(
                f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS subgenres_json TEXT NOT NULL DEFAULT '[]'"
            )
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS audio_youtube_id TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS title_en TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS artist_name_en TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS album_name_en TEXT")
            cur.execute(
                f"ALTER TABLE {CACHE_SCHEMA}.music_tracks ADD COLUMN IF NOT EXISTS is_korean INTEGER NOT NULL DEFAULT 0"
            )
            cur.execute(
                f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN IF NOT EXISTS subgenres_json TEXT NOT NULL DEFAULT '[]'"
            )
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN IF NOT EXISTS album_type TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN IF NOT EXISTS album_name_en TEXT")
            cur.execute(f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN IF NOT EXISTS artist_name_en TEXT")
            cur.execute(
                f"ALTER TABLE {CACHE_SCHEMA}.music_albums ADD COLUMN IF NOT EXISTS is_korean INTEGER NOT NULL DEFAULT 0"
            )

        cur.execute(_create_index_sql(CACHE_SCHEMA, "idx_movies_lang", "movies", "original_language"))
        cur.execute(_create_index_sql(AUTH_SCHEMA, "idx_watched_movie_id", "watched_movies", "movie_id"))
        cur.execute(
            _create_index_sql(
                CACHE_SCHEMA,
                "idx_music_tracks_album",
                "music_tracks",
                "album_key, disc_number, track_number",
            )
        )
        _seed_default_otts(cur, now)


def clear_movie_cache_only():
    """auth_schema의 회원·취향·시청·찜 데이터는 100% 보존하고 cache_schema의 캐시 데이터만 초기화합니다."""
    now = _now_iso()
    wipe_targets = (
        "api_query_cache",
        "person_filmography",
        "production_companies",
        "movie_details",
        "media_cache",
        "kr_theatrical_releases",
        "movie_ott_providers",
        "movie_genres",
        "movies",
        "collector_status",
    )
    with get_conn() as conn:
        cur = conn.cursor()
        for tbl in wipe_targets:
            cur.execute(f"DELETE FROM {CACHE_SCHEMA}.{tbl}")
        _seed_default_otts(cur, now)
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {AUTH_SCHEMA}.users")
        users_preserved = int(cur.fetchone()["cnt"])
    return {
        "cleared_schema": CACHE_SCHEMA,
        "preserved_schema": AUTH_SCHEMA,
        "users_preserved": users_preserved,
    }


# -------------------------
# API 쿼리 TTL 캐시 & 사용량 절감 통계
# -------------------------

def get_query_cache(cache_key):
    p = _ph()
    now_ts = time.time()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT payload_json, expires_at FROM {CACHE_SCHEMA}.api_query_cache WHERE cache_key = {p}",
            (str(cache_key),),
        )
        row = cur.fetchone()
    if not row:
        return None
    if float(row["expires_at"]) < now_ts:
        return None
    try:
        return json.loads(row["payload_json"])
    except (TypeError, ValueError):
        return None


def set_query_cache(cache_key, category, payload, ttl_seconds=43200):
    p = _ph()
    now = _now_iso()
    exp = time.time() + float(ttl_seconds)
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.api_query_cache (cache_key, category, payload_json, expires_at, updated_at)
        VALUES ({p}, {p}, {p}, {p}, {p})
        ON CONFLICT (cache_key) DO UPDATE SET
            category = EXCLUDED.category,
            payload_json = EXCLUDED.payload_json,
            expires_at = EXCLUDED.expires_at,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (str(cache_key), str(category), json.dumps(payload), exp, now))


def record_api_metric(metric_key, hit=False):
    """외부 API 실호출(hit=False) vs 로컬 캐시 재사용(hit=True) 횟수를 누적 기록합니다."""
    try:
        p = _ph()
        now = _now_iso()
        call_inc = 0 if hit else 1
        hit_inc = 1 if hit else 0
        sql = f"""
            INSERT INTO {CACHE_SCHEMA}.api_usage_stats (metric_key, api_calls, cache_hits, updated_at)
            VALUES ({p}, {p}, {p}, {p})
            ON CONFLICT (metric_key) DO UPDATE SET
                api_calls = api_usage_stats.api_calls + {call_inc},
                cache_hits = api_usage_stats.cache_hits + {hit_inc},
                updated_at = EXCLUDED.updated_at
        """
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(sql, (str(metric_key), call_inc, hit_inc, now))
    except Exception as exc:
        logger.debug("메트릭 기록 생략: %s", exc)


def get_api_usage_stats():
    by_key = {
        "tmdb": {"api_calls": 0, "cache_hits": 0},
        "youtube": {"api_calls": 0, "cache_hits": 0},
        "thumb": {"api_calls": 0, "cache_hits": 0},
    }
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT metric_key, api_calls, cache_hits FROM {CACHE_SCHEMA}.api_usage_stats")
        for r in cur.fetchall():
            mk = r["metric_key"]
            by_key[mk] = {
                "api_calls": int(r["api_calls"] or 0),
                "cache_hits": int(r["cache_hits"] or 0),
            }

    total_calls = sum(v["api_calls"] for v in by_key.values())
    total_hits = sum(v["cache_hits"] for v in by_key.values())
    total_reqs = total_calls + total_hits
    savings_pct = round((total_hits / total_reqs) * 100.0, 1) if total_reqs > 0 else 0.0

    return {
        "by_service": by_key,
        "total_external_calls": total_calls,
        "total_cache_hits": total_hits,
        "savings_rate_pct": savings_pct,
    }


# -------------------------
# OTT 제공사 및 영화별 OTT 매핑
# -------------------------

def upsert_ott_provider_logos(tmdb_providers):
    if not tmdb_providers:
        return 0
    known_ids = {o["id"] for o in KR_MAJOR_OTTS}
    p = _ph()
    now = _now_iso()
    updated = 0
    with get_conn() as conn:
        cur = conn.cursor()
        for item in tmdb_providers:
            pid = item.get("provider_id")
            logo = item.get("logo_path")
            if pid in known_ids and logo:
                cur.execute(
                    f"UPDATE {CACHE_SCHEMA}.ott_providers SET logo_path = {p}, updated_at = {p} WHERE id = {p}",
                    (logo, now, int(pid)),
                )
                updated += 1
    return updated


def fetch_ott_providers():
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT
                op.id,
                op.name,
                op.logo_path,
                op.priority,
                COUNT(mop.movie_id) AS cached_movies_count
            FROM {CACHE_SCHEMA}.ott_providers op
            LEFT JOIN {CACHE_SCHEMA}.movie_ott_providers mop ON mop.provider_id = op.id
            GROUP BY op.id, op.name, op.logo_path, op.priority
            ORDER BY op.priority ASC
            """
        )
        return [dict(r) for r in cur.fetchall()]


def upsert_movie_ott_links(provider_id, movies, start_rank=1):
    if not movies:
        return 0
    p = _ph()
    now = _now_iso()
    pid = int(provider_id)
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.movie_ott_providers (movie_id, provider_id, monetization_type, rank_order, updated_at)
        VALUES ({p}, {p}, 'flatrate', {p}, {p})
        ON CONFLICT (movie_id, provider_id) DO UPDATE SET
            rank_order = EXCLUDED.rank_order,
            updated_at = EXCLUDED.updated_at
    """
    linked = 0
    with get_conn() as conn:
        cur = conn.cursor()
        for idx, m in enumerate(movies):
            mid = m.get("id")
            if not mid:
                continue
            cur.execute(sql, (int(mid), pid, int(start_rank + idx), now))
            linked += 1
    return linked


def get_ott_map_for_movies(movie_ids):
    clean_ids = sorted({int(mid) for mid in (movie_ids or []) if str(mid).isdigit()})
    if not clean_ids:
        return {}
    p = _ph()
    placeholders = ", ".join([p] * len(clean_ids))
    sql = f"""
        SELECT
            mop.movie_id,
            op.id,
            op.name,
            op.logo_path,
            op.priority
        FROM {CACHE_SCHEMA}.movie_ott_providers mop
        INNER JOIN {CACHE_SCHEMA}.ott_providers op ON op.id = mop.provider_id
        WHERE mop.movie_id IN ({placeholders})
        ORDER BY op.priority ASC
    """
    result = {}
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, tuple(clean_ids))
        for r in cur.fetchall():
            mid = int(r["movie_id"])
            result.setdefault(mid, []).append(
                {
                    "id": int(r["id"]),
                    "name": r["name"],
                    "logo_path": r["logo_path"],
                }
            )
    return result


def query_ott_popular_movies(provider_id, owner_key=None, exclude_watched=True, limit=10):
    p = _ph()
    wheres = [f"mop.provider_id = {p}"]
    params = [int(provider_id)]

    if exclude_watched and owner_key:
        wheres.append(
            f"m.id NOT IN (SELECT movie_id FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p})"
        )
        params.append(str(owner_key))

    where_sql = " AND ".join(wheres)
    params.append(int(limit))

    sql = f"""
        SELECT
            m.id, m.title, m.original_title, m.original_language, m.overview,
            m.poster_path, m.backdrop_path, m.release_date, m.release_year,
            m.popularity, m.vote_average, m.vote_count, m.genre_ids_json,
            mop.rank_order,
            mc.trailer_id, mc.trailer_title, mc.trailer_thumbnail, mc.trailer_checked,
            mc.ost_id, mc.ost_title, mc.ost_thumbnail, mc.ost_checked
        FROM {CACHE_SCHEMA}.movie_ott_providers mop
        INNER JOIN {CACHE_SCHEMA}.movies m ON m.id = mop.movie_id
        LEFT JOIN {CACHE_SCHEMA}.media_cache mc ON mc.movie_id = m.id
        WHERE {where_sql}
        ORDER BY mop.rank_order ASC, m.popularity DESC
        LIMIT {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, tuple(params))
        rows = [dict(r) for r in cur.fetchall()]

    for r in rows:
        try:
            r["genre_ids"] = json.loads(r.pop("genre_ids_json", "[]"))
        except (TypeError, ValueError):
            r["genre_ids"] = []
    return rows


# -------------------------
# 한국 상영관 개봉예정작 및 극장 개봉일 캐시
# -------------------------

def seed_preliminary_kr_dates(movies):
    """region=KR 목록 응답의 한국 개봉일을 초기 시드(checked=0)로 적재합니다."""
    if not movies:
        return 0
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.kr_theatrical_releases (
            movie_id, kr_release_date, release_type, certification, release_note, checked, updated_at
        )
        VALUES ({p}, {p}, 3, '', '', 0, {p})
        ON CONFLICT (movie_id) DO UPDATE SET
            kr_release_date = CASE
                WHEN kr_theatrical_releases.checked = 0 AND EXCLUDED.kr_release_date <> ''
                THEN EXCLUDED.kr_release_date
                ELSE kr_theatrical_releases.kr_release_date
            END,
            updated_at = EXCLUDED.updated_at
    """
    cnt = 0
    with get_conn() as conn:
        cur = conn.cursor()
        for m in movies:
            mid = m.get("id")
            rdate = (m.get("release_date") or "").strip()[:10]
            if not mid or not rdate:
                continue
            cur.execute(sql, (int(mid), rdate, now))
            cnt += 1
    return cnt


def save_kr_theatrical_release(movie_id, info):
    """상세 조회된 한국 상영관 정식·제한 개봉일(type 2,3)과 관람등급을 영구 캐싱합니다."""
    p = _ph()
    now = _now_iso()
    kr_date = (info or {}).get("kr_release_date")
    rel_type = (info or {}).get("release_type")
    cert = (info or {}).get("certification") or ""
    note = (info or {}).get("release_note") or ""

    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.kr_theatrical_releases (
            movie_id, kr_release_date, release_type, certification, release_note, checked, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, {p}, 1, {p})
        ON CONFLICT (movie_id) DO UPDATE SET
            kr_release_date = COALESCE(EXCLUDED.kr_release_date, kr_theatrical_releases.kr_release_date),
            release_type = COALESCE(EXCLUDED.release_type, kr_theatrical_releases.release_type),
            certification = CASE WHEN EXCLUDED.certification <> '' THEN EXCLUDED.certification ELSE kr_theatrical_releases.certification END,
            release_note = CASE WHEN EXCLUDED.release_note <> '' THEN EXCLUDED.release_note ELSE kr_theatrical_releases.release_note END,
            checked = 1,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (int(movie_id), kr_date, rel_type, cert, note, now))


def get_kr_theatrical_map(movie_ids):
    clean_ids = sorted({int(mid) for mid in (movie_ids or []) if str(mid).isdigit()})
    if not clean_ids:
        return {}
    p = _ph()
    placeholders = ", ".join([p] * len(clean_ids))
    sql = f"""
        SELECT movie_id, kr_release_date, release_type, certification, release_note, checked
        FROM {CACHE_SCHEMA}.kr_theatrical_releases
        WHERE movie_id IN ({placeholders})
    """
    result = {}
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, tuple(clean_ids))
        for r in cur.fetchall():
            result[int(r["movie_id"])] = dict(r)
    return result


def query_upcoming_movies(
    today_iso,
    genre_id=None,
    owner_key=None,
    exclude_watched=True,
    sort_by="date",
    limit=12,
):
    p = _ph()
    joins = [
        f"INNER JOIN {CACHE_SCHEMA}.kr_theatrical_releases kr ON kr.movie_id = m.id",
        f"LEFT JOIN {CACHE_SCHEMA}.media_cache mc ON mc.movie_id = m.id",
    ]
    wheres = [
        "kr.kr_release_date IS NOT NULL",
        f"kr.kr_release_date >= {p}",
    ]
    params = [str(today_iso)]

    if genre_id and str(genre_id) != "all":
        joins.append(f"INNER JOIN {CACHE_SCHEMA}.movie_genres mg ON mg.movie_id = m.id")
        wheres.append(f"mg.genre_id = {p}")
        params.append(int(genre_id))

    if exclude_watched and owner_key:
        wheres.append(
            f"m.id NOT IN (SELECT movie_id FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p})"
        )
        params.append(str(owner_key))

    order_sql = (
        "ORDER BY m.popularity DESC, kr.kr_release_date ASC"
        if sort_by == "popularity"
        else "ORDER BY kr.kr_release_date ASC, m.popularity DESC"
    )
    where_sql = " AND ".join(wheres)
    join_sql = " ".join(joins)
    params.append(int(limit))

    sql = f"""
        SELECT
            m.id, m.title, m.original_title, m.original_language, m.overview,
            m.poster_path, m.backdrop_path, m.release_date, m.release_year,
            m.popularity, m.vote_average, m.vote_count, m.genre_ids_json,
            kr.kr_release_date, kr.release_type AS kr_release_type,
            kr.certification AS kr_certification, kr.release_note AS kr_release_note,
            kr.checked AS kr_checked,
            mc.trailer_id, mc.trailer_title, mc.trailer_thumbnail, mc.trailer_checked,
            mc.ost_id, mc.ost_title, mc.ost_thumbnail, mc.ost_checked
        FROM {CACHE_SCHEMA}.movies m
        {join_sql}
        WHERE {where_sql}
        {order_sql}
        LIMIT {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, tuple(params))
        rows = [dict(r) for r in cur.fetchall()]

    for r in rows:
        try:
            r["genre_ids"] = json.loads(r.pop("genre_ids_json", "[]"))
        except (TypeError, ValueError):
            r["genre_ids"] = []
    return rows


# -------------------------
# 회원(Users) 조회 · 프로필 · 비밀번호 · 탈퇴 관리
# -------------------------

def get_user_by_email(email):
    norm_email = (email or "").strip().lower()
    if not norm_email:
        return None
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {AUTH_SCHEMA}.users WHERE email = {p}", (norm_email,))
        row = cur.fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {AUTH_SCHEMA}.users WHERE id = {p}", (int(user_id),))
        row = cur.fetchone()
        return dict(row) if row else None


def get_user_by_google_sub(google_sub):
    if not google_sub:
        return None
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {AUTH_SCHEMA}.users WHERE google_sub = {p}", (str(google_sub),))
        row = cur.fetchone()
        return dict(row) if row else None


def create_email_user(email, password_hash, display_name=None):
    norm_email = (email or "").strip().lower()
    existing = get_user_by_email(norm_email)
    if existing:
        if existing.get("google_sub") and not existing.get("password_hash"):
            raise ValueError("google_account_exists")
        raise ValueError("email_already_exists")

    name = ((display_name or "").strip() or norm_email.split("@")[0])[:32]
    p = _ph()
    now = _now_iso()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            INSERT INTO {AUTH_SCHEMA}.users (email, password_hash, google_sub, display_name, avatar_url, created_at)
            VALUES ({p}, {p}, NULL, {p}, NULL, {p})
            """,
            (norm_email, password_hash, name, now),
        )
    return get_user_by_email(norm_email)


def upsert_google_user(google_sub, email, display_name=None, avatar_url=None):
    norm_email = (email or "").strip().lower()
    sub = str(google_sub).strip()
    name = ((display_name or "").strip() or norm_email.split("@")[0])[:32]
    p = _ph()
    now = _now_iso()

    by_sub = get_user_by_google_sub(sub)
    if by_sub:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                f"""
                UPDATE {AUTH_SCHEMA}.users
                SET avatar_url = COALESCE({p}, avatar_url)
                WHERE id = {p}
                """,
                (avatar_url, by_sub["id"]),
            )
        return get_user_by_id(by_sub["id"])

    by_email = get_user_by_email(norm_email)
    if by_email:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                f"""
                UPDATE {AUTH_SCHEMA}.users
                SET google_sub = {p}, avatar_url = COALESCE({p}, avatar_url)
                WHERE id = {p}
                """,
                (sub, avatar_url, by_email["id"]),
            )
        return get_user_by_id(by_email["id"])

    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            INSERT INTO {AUTH_SCHEMA}.users (email, password_hash, google_sub, display_name, avatar_url, created_at)
            VALUES ({p}, NULL, {p}, {p}, {p}, {p})
            """,
            (norm_email, sub, name, avatar_url, now),
        )
    return get_user_by_google_sub(sub)


def update_user_display_name(user_id, display_name):
    cleaned = (display_name or "").strip()
    if not cleaned or len(cleaned) > 32:
        raise ValueError("invalid_display_name")
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"UPDATE {AUTH_SCHEMA}.users SET display_name = {p} WHERE id = {p}",
            (cleaned, int(user_id)),
        )
    return get_user_by_id(user_id)


def update_user_password_hash(user_id, password_hash):
    if not password_hash:
        raise ValueError("invalid_password_hash")
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"UPDATE {AUTH_SCHEMA}.users SET password_hash = {p} WHERE id = {p}",
            (str(password_hash), int(user_id)),
        )
    return get_user_by_id(user_id)


def update_user_review_visibility(user_id, mode):
    cleaned = (mode or "").strip()
    if cleaned not in VALID_VISIBILITY_MODES:
        raise ValueError("invalid_visibility_mode")
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"UPDATE {AUTH_SCHEMA}.users SET review_visibility_mode = {p} WHERE id = {p}",
            (cleaned, int(user_id)),
        )
    return get_user_by_id(user_id)


def delete_user_account_cascade(user_id):
    """단일 트랜잭션으로 회원의 시청 완료·보고 싶은 영화·취향 설정·계정을 즉시 완전 삭제합니다."""
    uid = int(user_id)
    owner_key = f"user:{uid}"
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p}", (owner_key,))
        watched_del = max(0, int(cur.rowcount or 0))
        cur.execute(f"DELETE FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p}", (owner_key,))
        wish_del = max(0, int(cur.rowcount or 0))
        cur.execute(f"DELETE FROM {AUTH_SCHEMA}.user_preferences WHERE owner_key = {p}", (owner_key,))
        pref_del = max(0, int(cur.rowcount or 0))
        cur.execute(f"DELETE FROM {AUTH_SCHEMA}.users WHERE id = {p}", (uid,))
        user_del = max(0, int(cur.rowcount or 0))
    return {
        "deleted": user_del > 0,
        "watched_deleted": watched_del,
        "wishlist_deleted": wish_del,
        "preferences_deleted": pref_del,
    }


# -------------------------
# 취향 · 장르 · 구독 OTT 설정 (User Preferences)
# -------------------------

def default_preferences():
    return {
        "preferred_genres": [],
        "excluded_genres": [],
        "preferred_providers": [],
        "taste_mode": "balanced",
        "min_rating": 0.0,
        "preferred_languages": [],
        "year_from": None,
        "year_to": None,
        "exclude_wishlist": True,
        "has_saved": False,
    }


def get_user_preferences(owner_key):
    if not owner_key:
        return default_preferences()
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT * FROM {AUTH_SCHEMA}.user_preferences WHERE owner_key = {p}",
            (str(owner_key),),
        )
        row = cur.fetchone()
    if not row:
        return default_preferences()

    r = dict(row)

    def _int_list(raw):
        try:
            return [int(x) for x in json.loads(raw or "[]") if str(x).isdigit()]
        except (TypeError, ValueError):
            return []

    try:
        pref_langs = [str(x) for x in json.loads(r.get("preferred_languages_json") or "[]") if x]
    except (TypeError, ValueError):
        pref_langs = []

    return {
        "preferred_genres": _int_list(r.get("preferred_genres_json")),
        "excluded_genres": _int_list(r.get("excluded_genres_json")),
        "preferred_providers": _int_list(r.get("preferred_providers_json")),
        "taste_mode": r.get("taste_mode") if r.get("taste_mode") in VALID_TASTE_MODES else "balanced",
        "min_rating": float(r.get("min_rating") or 0.0),
        "preferred_languages": pref_langs,
        "year_from": r.get("year_from"),
        "year_to": r.get("year_to"),
        "exclude_wishlist": bool(r.get("exclude_wishlist", 1)),
        "has_saved": True,
    }


def save_user_preferences(owner_key, prefs):
    pref_genres = sorted({int(x) for x in (prefs.get("preferred_genres") or []) if str(x).isdigit()})
    excl_genres = sorted(
        {int(x) for x in (prefs.get("excluded_genres") or []) if str(x).isdigit() and int(x) not in pref_genres}
    )
    pref_providers = sorted({int(x) for x in (prefs.get("preferred_providers") or []) if str(x).isdigit()})
    taste_mode = prefs.get("taste_mode") if prefs.get("taste_mode") in VALID_TASTE_MODES else "balanced"
    try:
        min_rating = max(0.0, min(9.5, float(prefs.get("min_rating") or 0.0)))
    except (TypeError, ValueError):
        min_rating = 0.0

    raw_langs = prefs.get("preferred_languages") or []
    pref_langs = [str(x).strip().lower()[:5] for x in raw_langs if str(x).strip().isalpha()]

    def _opt_year(v):
        if v in (None, "", "all"):
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    yf = _opt_year(prefs.get("year_from"))
    yt = _opt_year(prefs.get("year_to"))
    if yf and yt and yf > yt:
        yf, yt = yt, yf

    exclude_wishlist = 1 if prefs.get("exclude_wishlist", True) else 0
    now = _now_iso()
    p = _ph()

    sql = f"""
        INSERT INTO {AUTH_SCHEMA}.user_preferences (
            owner_key, preferred_genres_json, excluded_genres_json, preferred_providers_json,
            taste_mode, min_rating, preferred_languages_json, year_from, year_to,
            exclude_wishlist, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
        ON CONFLICT (owner_key) DO UPDATE SET
            preferred_genres_json = EXCLUDED.preferred_genres_json,
            excluded_genres_json = EXCLUDED.excluded_genres_json,
            preferred_providers_json = EXCLUDED.preferred_providers_json,
            taste_mode = EXCLUDED.taste_mode,
            min_rating = EXCLUDED.min_rating,
            preferred_languages_json = EXCLUDED.preferred_languages_json,
            year_from = EXCLUDED.year_from,
            year_to = EXCLUDED.year_to,
            exclude_wishlist = EXCLUDED.exclude_wishlist,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            sql,
            (
                str(owner_key),
                json.dumps(pref_genres),
                json.dumps(excl_genres),
                json.dumps(pref_providers),
                taste_mode,
                min_rating,
                json.dumps(pref_langs),
                yf,
                yt,
                exclude_wishlist,
                now,
            ),
        )
    return get_user_preferences(owner_key)


def merge_user_preferences(anon_client_id, user_id):
    cid = (anon_client_id or "").strip()
    if not cid or cid == "anonymous" or cid.startswith("user:"):
        return False
    user_key = f"user:{int(user_id)}"
    if get_user_preferences(user_key).get("has_saved"):
        return False
    anon_pref = get_user_preferences(cid)
    if not anon_pref.get("has_saved"):
        return False
    save_user_preferences(user_key, anon_pref)
    return True


# -------------------------
# 영화·장르·캐시 관리 함수
# -------------------------

def upsert_genres(genres):
    if not genres:
        return 0
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.genres (id, name, updated_at)
        VALUES ({p}, {p}, {p})
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        for g in genres:
            cur.execute(sql, (int(g["id"]), g["name"], now))
    return len(genres)


def fetch_genres():
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT id, name FROM {CACHE_SCHEMA}.genres ORDER BY name ASC")
        return [dict(row) for row in cur.fetchall()]


def _extract_year(release_date):
    if release_date and len(release_date) >= 4 and release_date[:4].isdigit():
        return int(release_date[:4])
    return None


def upsert_movies(movies):
    if not movies:
        return 0
    p = _ph()
    now = _now_iso()
    movie_sql = f"""
        INSERT INTO {CACHE_SCHEMA}.movies (
            id, title, original_title, original_language, overview, poster_path, backdrop_path,
            release_date, release_year, popularity, vote_average, vote_count,
            genre_ids_json, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
        ON CONFLICT (id) DO UPDATE SET
            title = EXCLUDED.title,
            original_title = EXCLUDED.original_title,
            original_language = CASE
                WHEN EXCLUDED.original_language IS NOT NULL AND EXCLUDED.original_language <> ''
                THEN EXCLUDED.original_language
                ELSE movies.original_language
            END,
            overview = EXCLUDED.overview,
            poster_path = EXCLUDED.poster_path,
            backdrop_path = EXCLUDED.backdrop_path,
            release_date = EXCLUDED.release_date,
            release_year = EXCLUDED.release_year,
            popularity = EXCLUDED.popularity,
            vote_average = EXCLUDED.vote_average,
            vote_count = EXCLUDED.vote_count,
            genre_ids_json = EXCLUDED.genre_ids_json,
            updated_at = EXCLUDED.updated_at
    """
    mg_sql = f"""
        INSERT INTO {CACHE_SCHEMA}.movie_genres (movie_id, genre_id)
        VALUES ({p}, {p})
        ON CONFLICT (movie_id, genre_id) DO NOTHING
    """
    count = 0
    with get_conn() as conn:
        cur = conn.cursor()
        for m in movies:
            mid = m.get("id")
            title = m.get("title") or m.get("original_title")
            if not mid or not title:
                continue
            genre_ids = [int(gid) for gid in (m.get("genre_ids") or []) if str(gid).isdigit()]
            rel_date = m.get("release_date") or ""
            rel_year = _extract_year(rel_date)
            orig_lang = (m.get("original_language") or "").strip().lower()
            cur.execute(
                movie_sql,
                (
                    int(mid),
                    title,
                    m.get("original_title") or "",
                    orig_lang,
                    m.get("overview") or "",
                    m.get("poster_path"),
                    m.get("backdrop_path"),
                    rel_date,
                    rel_year,
                    float(m.get("popularity") or 0.0),
                    float(m.get("vote_average") or 0.0),
                    int(m.get("vote_count") or 0),
                    json.dumps(genre_ids),
                    now,
                ),
            )
            for gid in genre_ids:
                cur.execute(mg_sql, (int(mid), gid))
            count += 1
    return count


def search_movies_local(query, limit=20):
    q = (query or "").strip().lower()
    if not q:
        return []
    p = _ph()
    pattern = f"%{q}%"
    sql = f"""
        SELECT
            id, title, original_title, original_language, overview, poster_path,
            release_date, release_year, popularity, vote_average, vote_count, genre_ids_json
        FROM {CACHE_SCHEMA}.movies
        WHERE LOWER(title) LIKE {p} OR LOWER(original_title) LIKE {p}
        ORDER BY popularity DESC
        LIMIT {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (pattern, pattern, int(limit)))
        rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        try:
            r["genre_ids"] = json.loads(r.pop("genre_ids_json", "[]"))
        except (TypeError, ValueError):
            r["genre_ids"] = []
    return rows


def get_media_cache(movie_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {CACHE_SCHEMA}.media_cache WHERE movie_id = {p}", (int(movie_id),))
        row = cur.fetchone()
        return dict(row) if row else None


def save_trailer_cache(movie_id, trailer):
    p = _ph()
    now = _now_iso()
    t_id = trailer["id"] if trailer else None
    t_title = trailer["title"] if trailer else None
    t_thumb = trailer["thumbnail"] if trailer else None
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.media_cache (
            movie_id, trailer_id, trailer_title, trailer_thumbnail, trailer_checked, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, 1, {p})
        ON CONFLICT (movie_id) DO UPDATE SET
            trailer_id = EXCLUDED.trailer_id,
            trailer_title = EXCLUDED.trailer_title,
            trailer_thumbnail = EXCLUDED.trailer_thumbnail,
            trailer_checked = 1,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (int(movie_id), t_id, t_title, t_thumb, now))


def save_ost_cache(movie_id, ost):
    p = _ph()
    now = _now_iso()
    o_id = ost["id"] if ost else None
    o_title = ost["title"] if ost else None
    o_thumb = ost["thumbnail"] if ost else None
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.media_cache (
            movie_id, ost_id, ost_title, ost_thumbnail, ost_checked, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, 1, {p})
        ON CONFLICT (movie_id) DO UPDATE SET
            ost_id = EXCLUDED.ost_id,
            ost_title = EXCLUDED.ost_title,
            ost_thumbnail = EXCLUDED.ost_thumbnail,
            ost_checked = 1,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (int(movie_id), o_id, o_title, o_thumb, now))


def get_single_movie(movie_id):
    p = _ph()
    sql = f"""
        SELECT
            m.id, m.title, m.original_title, m.original_language, m.overview,
            m.poster_path, m.backdrop_path, m.release_date, m.release_year,
            m.popularity, m.vote_average, m.vote_count, m.genre_ids_json,
            mc.trailer_id, mc.trailer_title, mc.trailer_thumbnail, mc.trailer_checked,
            mc.ost_id, mc.ost_title, mc.ost_thumbnail, mc.ost_checked
        FROM {CACHE_SCHEMA}.movies m
        LEFT JOIN {CACHE_SCHEMA}.media_cache mc ON mc.movie_id = m.id
        WHERE m.id = {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (int(movie_id),))
        row = cur.fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["genre_ids"] = json.loads(d.pop("genre_ids_json", "[]"))
    except (TypeError, ValueError):
        d["genre_ids"] = []
    return d


def get_movie_details_cache(movie_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM {CACHE_SCHEMA}.movie_details WHERE movie_id = {p}", (int(movie_id),))
        row = cur.fetchone()
    if not row:
        return None
    r = dict(row)
    raw_companies = r.get("companies_json")
    return {
        "movie_id": int(r["movie_id"]),
        "runtime": r.get("runtime"),
        "tagline": r.get("tagline") or "",
        "overview_full": r.get("overview_full") or "",
        "directors": json.loads(r.get("directors_json") or "[]"),
        "cast": json.loads(r.get("cast_json") or "[]"),
        "countries": json.loads(r.get("countries_json") or "[]"),
        "companies": json.loads(raw_companies) if raw_companies is not None else [],
        "companies_checked": raw_companies is not None,
        "updated_at": r.get("updated_at"),
    }


def save_movie_details_cache(movie_id, details):
    if not details:
        return
    p = _ph()
    now = _now_iso()
    runtime = details.get("runtime")
    runtime_val = int(runtime) if runtime and str(runtime).isdigit() and int(runtime) > 0 else None
    tagline = (details.get("tagline") or "").strip()
    overview_full = (details.get("overview_full") or details.get("overview") or "").strip()
    directors_json = json.dumps(details.get("directors") or [], ensure_ascii=False)
    cast_json = json.dumps(details.get("cast") or [], ensure_ascii=False)
    countries_json = json.dumps(details.get("countries") or [], ensure_ascii=False)
    companies_json = json.dumps(details.get("companies") or [], ensure_ascii=False)

    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.movie_details (
            movie_id, runtime, tagline, overview_full,
            directors_json, cast_json, countries_json, companies_json, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
        ON CONFLICT (movie_id) DO UPDATE SET
            runtime = COALESCE(EXCLUDED.runtime, movie_details.runtime),
            tagline = CASE WHEN EXCLUDED.tagline <> '' THEN EXCLUDED.tagline ELSE movie_details.tagline END,
            overview_full = CASE WHEN EXCLUDED.overview_full <> '' THEN EXCLUDED.overview_full ELSE movie_details.overview_full END,
            directors_json = EXCLUDED.directors_json,
            cast_json = EXCLUDED.cast_json,
            countries_json = EXCLUDED.countries_json,
            companies_json = EXCLUDED.companies_json,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            sql,
            (
                int(movie_id),
                runtime_val,
                tagline,
                overview_full,
                directors_json,
                cast_json,
                countries_json,
                companies_json,
                now,
            ),
        )


def get_production_companies_map(company_ids):
    clean_ids = sorted({int(cid) for cid in (company_ids or []) if str(cid).isdigit()})
    if not clean_ids:
        return {}
    p = _ph()
    placeholders = ", ".join([p] * len(clean_ids))
    sql = f"""
        SELECT company_id, name, logo_path, origin_country, homepage, updated_at
        FROM {CACHE_SCHEMA}.production_companies
        WHERE company_id IN ({placeholders})
    """
    result = {}
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, tuple(clean_ids))
        for r in cur.fetchall():
            d = dict(r)
            result[int(d["company_id"])] = d
    return result


def save_production_company(company_info):
    if not company_info or not company_info.get("id"):
        return
    p = _ph()
    now = _now_iso()
    cid = int(company_info["id"])
    name = (company_info.get("name") or f"제작사 #{cid}").strip()
    logo_path = company_info.get("logo_path")
    origin_country = (company_info.get("origin_country") or "").strip()
    homepage = (company_info.get("homepage") or "").strip()

    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.production_companies (
            company_id, name, logo_path, origin_country, homepage, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, {p}, {p})
        ON CONFLICT (company_id) DO UPDATE SET
            name = EXCLUDED.name,
            logo_path = COALESCE(EXCLUDED.logo_path, production_companies.logo_path),
            origin_country = CASE WHEN EXCLUDED.origin_country <> '' THEN EXCLUDED.origin_country ELSE production_companies.origin_country END,
            homepage = EXCLUDED.homepage,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (cid, name, logo_path, origin_country, homepage, now))


def get_person_filmography_cache(person_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT * FROM {CACHE_SCHEMA}.person_filmography WHERE person_id = {p}",
            (int(person_id),),
        )
        row = cur.fetchone()
    if not row:
        return None
    r = dict(row)
    return {
        "person_id": int(r["person_id"]),
        "name": r.get("name") or "",
        "known_for_department": r.get("known_for_department") or "",
        "profile_path": r.get("profile_path"),
        "birthday": r.get("birthday") or "",
        "place_of_birth": r.get("place_of_birth") or "",
        "homepage": r.get("homepage") or "",
        "directed": json.loads(r.get("directed_json") or "[]"),
        "acted": json.loads(r.get("acted_json") or "[]"),
        "updated_at": r.get("updated_at"),
    }


def save_person_filmography_cache(person_id, data):
    if not data:
        return
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.person_filmography (
            person_id, name, known_for_department, profile_path,
            birthday, place_of_birth, homepage, directed_json, acted_json, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
        ON CONFLICT (person_id) DO UPDATE SET
            name = EXCLUDED.name,
            known_for_department = EXCLUDED.known_for_department,
            profile_path = COALESCE(EXCLUDED.profile_path, person_filmography.profile_path),
            birthday = EXCLUDED.birthday,
            place_of_birth = EXCLUDED.place_of_birth,
            homepage = EXCLUDED.homepage,
            directed_json = EXCLUDED.directed_json,
            acted_json = EXCLUDED.acted_json,
            updated_at = EXCLUDED.updated_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            sql,
            (
                int(person_id),
                (data.get("name") or f"인물 #{person_id}").strip(),
                (data.get("known_for_department") or "").strip(),
                data.get("profile_path"),
                (data.get("birthday") or "").strip(),
                (data.get("place_of_birth") or "").strip(),
                (data.get("homepage") or "").strip(),
                json.dumps(data.get("directed") or [], ensure_ascii=False),
                json.dumps(data.get("acted") or [], ensure_ascii=False),
                now,
            ),
        )


# -------------------------
# 시청 완료 목록 & 보고 싶은 영화 목록 관리
# -------------------------

def get_watched_id_set(owner_key):
    if not owner_key:
        return set()
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT movie_id FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p}",
            (str(owner_key),),
        )
        return {int(r["movie_id"]) for r in cur.fetchall()}


def get_wishlist_id_set(owner_key):
    if not owner_key:
        return set()
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT movie_id FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p}",
            (str(owner_key),),
        )
        return {int(r["movie_id"]) for r in cur.fetchall()}


def add_watched_movie(client_id, movie_id, movie_title="", poster_path=None):
    return add_watched_movies_batch(
        client_id,
        [{"movie_id": movie_id, "title": movie_title, "poster_path": poster_path}],
    )


def add_watched_movies_batch(owner_key, items):
    if not items:
        return 0
    p = _ph()
    now = _now_iso()
    insert_sql = f"""
        INSERT INTO {AUTH_SCHEMA}.watched_movies (client_id, movie_id, movie_title, poster_path, created_at)
        VALUES ({p}, {p}, {p}, {p}, {p})
        ON CONFLICT (client_id, movie_id) DO UPDATE SET
            movie_title = CASE WHEN EXCLUDED.movie_title <> '' THEN EXCLUDED.movie_title ELSE watched_movies.movie_title END,
            poster_path = COALESCE(EXCLUDED.poster_path, watched_movies.poster_path),
            created_at = EXCLUDED.created_at
    """
    del_wish_sql = f"DELETE FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p} AND movie_id = {p}"
    added = 0
    with get_conn() as conn:
        cur = conn.cursor()
        for item in items:
            mid = item.get("movie_id") or item.get("id")
            if not mid:
                continue
            mid_int = int(mid)
            title = (item.get("title") or item.get("movie_title") or "").strip()
            poster = item.get("poster_path")
            cur.execute(insert_sql, (str(owner_key), mid_int, title, poster, now))
            cur.execute(del_wish_sql, (str(owner_key), mid_int))
            added += 1
    return added


def remove_watched_movie(client_id, movie_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"DELETE FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p} AND movie_id = {p}",
            (str(client_id), int(movie_id)),
        )


def clear_watched_movies(client_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p}", (str(client_id),))


def normalize_half_star_rating(raw_rating):
    """0.5점 단위(0.5 ~ 5.0) 별 반개 규격을 검증·정규화합니다. 미입력/0은 None(별점 해제)으로 처리합니다."""
    if raw_rating in (None, "", "null", 0, "0", 0.0, "0.0"):
        return None
    try:
        val = float(raw_rating)
    except (TypeError, ValueError):
        raise ValueError("invalid_rating")
    if val < 0.5 or val > 5.0:
        raise ValueError("invalid_rating")
    doubled = val * 2.0
    if abs(doubled - round(doubled)) > 1e-6:
        raise ValueError("invalid_rating")
    return round(doubled) / 2.0


def get_user_movie_review(owner_key, movie_id):
    if not owner_key:
        return None
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT movie_id, movie_title, poster_path, user_rating, review_comment, is_public, reviewed_at, created_at
            FROM {AUTH_SCHEMA}.watched_movies
            WHERE client_id = {p} AND movie_id = {p}
            """,
            (str(owner_key), int(movie_id)),
        )
        row = cur.fetchone()
    if not row:
        return None
    r = dict(row)
    return {
        "is_watched": True,
        "movie_id": int(r["movie_id"]),
        "user_rating": float(r["user_rating"]) if r.get("user_rating") is not None else None,
        "review_comment": r.get("review_comment") or "",
        "is_public": bool(r.get("is_public")),
        "reviewed_at": r.get("reviewed_at"),
        "created_at": r.get("created_at"),
    }


def get_user_ratings_map(owner_key):
    if not owner_key:
        return {}
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT movie_id, user_rating, review_comment, is_public
            FROM {AUTH_SCHEMA}.watched_movies
            WHERE client_id = {p}
            """,
            (str(owner_key),),
        )
        rows = cur.fetchall()
    result = {}
    for r in rows:
        d = dict(r)
        result[int(d["movie_id"])] = {
            "user_rating": float(d["user_rating"]) if d.get("user_rating") is not None else None,
            "review_comment": d.get("review_comment") or "",
            "is_public": bool(d.get("is_public")),
        }
    return result


def upsert_watched_review(
    owner_key,
    movie_id,
    user_rating=None,
    review_comment="",
    is_public=False,
    movie_title="",
    poster_path=None,
):
    rating_val = normalize_half_star_rating(user_rating)
    comment_val = (review_comment or "").strip()[:300]
    pub_val = 1 if bool(is_public) else 0
    mid = int(movie_id)
    now = _now_iso()
    p = _ph()

    with get_conn() as conn:
        cur = conn.cursor()
        title_clean = (movie_title or "").strip()
        poster_clean = poster_path
        if not title_clean or not poster_clean:
            cur.execute(
                f"SELECT title, poster_path FROM {CACHE_SCHEMA}.movies WHERE id = {p}",
                (mid,),
            )
            mrow = cur.fetchone()
            if mrow:
                title_clean = title_clean or (mrow["title"] or "")
                poster_clean = poster_clean or mrow["poster_path"]

        cur.execute(
            f"""
            INSERT INTO {AUTH_SCHEMA}.watched_movies (
                client_id, movie_id, movie_title, poster_path,
                user_rating, review_comment, is_public, reviewed_at, created_at
            )
            VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
            ON CONFLICT (client_id, movie_id) DO UPDATE SET
                movie_title = CASE WHEN EXCLUDED.movie_title <> '' THEN EXCLUDED.movie_title ELSE watched_movies.movie_title END,
                poster_path = COALESCE(EXCLUDED.poster_path, watched_movies.poster_path),
                user_rating = EXCLUDED.user_rating,
                review_comment = EXCLUDED.review_comment,
                is_public = EXCLUDED.is_public,
                reviewed_at = EXCLUDED.reviewed_at
            """,
            (str(owner_key), mid, title_clean, poster_clean, rating_val, comment_val, pub_val, now, now),
        )
        cur.execute(
            f"DELETE FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p} AND movie_id = {p}",
            (str(owner_key), mid),
        )
    return get_user_movie_review(owner_key, mid)


def get_public_movie_reviews(movie_id, current_user_id=None, limit=30):
    """계정 공개 정책(public_all 또는 per_review & is_public=1)을 만족하는 회원 별점·한줄평 목록을 반환합니다."""
    p = _ph()
    mid = int(movie_id)
    sql = f"""
        SELECT
            u.id AS user_id,
            u.display_name,
            u.avatar_url,
            wm.user_rating,
            wm.review_comment,
            COALESCE(wm.reviewed_at, wm.created_at) AS reviewed_at
        FROM {AUTH_SCHEMA}.watched_movies wm
        INNER JOIN {AUTH_SCHEMA}.users u ON wm.client_id = ('user:' || CAST(u.id AS TEXT))
        WHERE wm.movie_id = {p}
          AND (wm.user_rating IS NOT NULL OR TRIM(COALESCE(wm.review_comment, '')) <> '')
          AND (
              u.review_visibility_mode = 'public_all'
              OR (u.review_visibility_mode = 'per_review' AND wm.is_public = 1)
          )
        ORDER BY COALESCE(wm.reviewed_at, wm.created_at) DESC
        LIMIT {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (mid, int(limit)))
        rows = [dict(r) for r in cur.fetchall()]

    items = []
    ratings = []
    for r in rows:
        rating_val = float(r["user_rating"]) if r.get("user_rating") is not None else None
        if rating_val is not None:
            ratings.append(rating_val)
        items.append(
            {
                "display_name": r["display_name"],
                "avatar_url": r.get("avatar_url"),
                "user_rating": rating_val,
                "review_comment": r.get("review_comment") or "",
                "reviewed_at": r.get("reviewed_at"),
                "is_mine": current_user_id is not None and int(r["user_id"]) == int(current_user_id),
            }
        )

    avg_rating = round(sum(ratings) / len(ratings), 2) if ratings else None
    return {
        "average_rating": avg_rating,
        "rated_count": len(ratings),
        "total_count": len(items),
        "reviews": items,
    }


def list_watched_movies(client_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT
                wm.movie_id,
                COALESCE(NULLIF(wm.movie_title, ''), m.title, '') AS movie_title,
                COALESCE(wm.poster_path, m.poster_path) AS poster_path,
                m.release_date,
                m.vote_average,
                wm.user_rating,
                wm.review_comment,
                wm.is_public,
                wm.reviewed_at,
                wm.created_at
            FROM {AUTH_SCHEMA}.watched_movies wm
            LEFT JOIN {CACHE_SCHEMA}.movies m ON m.id = wm.movie_id
            WHERE wm.client_id = {p}
            ORDER BY COALESCE(wm.reviewed_at, wm.created_at) DESC
            """,
            (str(client_id),),
        )
        rows = []
        for r in cur.fetchall():
            d = dict(r)
            d["user_rating"] = float(d["user_rating"]) if d.get("user_rating") is not None else None
            d["review_comment"] = d.get("review_comment") or ""
            d["is_public"] = bool(d.get("is_public"))
            rows.append(d)
        return rows


def add_wishlist_movie(owner_key, movie_id, movie_title="", poster_path=None, release_date="", vote_average=0.0):
    return add_wishlist_movies_batch(
        owner_key,
        [
            {
                "movie_id": movie_id,
                "title": movie_title,
                "poster_path": poster_path,
                "release_date": release_date,
                "vote_average": vote_average,
            }
        ],
    )


def add_wishlist_movies_batch(owner_key, items):
    if not items:
        return 0
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO {AUTH_SCHEMA}.wishlist_movies (
            owner_key, movie_id, movie_title, poster_path, release_date, vote_average, created_at
        )
        VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p})
        ON CONFLICT (owner_key, movie_id) DO UPDATE SET
            movie_title = CASE WHEN EXCLUDED.movie_title <> '' THEN EXCLUDED.movie_title ELSE wishlist_movies.movie_title END,
            poster_path = COALESCE(EXCLUDED.poster_path, wishlist_movies.poster_path),
            release_date = CASE WHEN EXCLUDED.release_date <> '' THEN EXCLUDED.release_date ELSE wishlist_movies.release_date END,
            vote_average = CASE WHEN EXCLUDED.vote_average > 0 THEN EXCLUDED.vote_average ELSE wishlist_movies.vote_average END,
            created_at = EXCLUDED.created_at
    """
    added = 0
    with get_conn() as conn:
        cur = conn.cursor()
        for item in items:
            mid = item.get("movie_id") or item.get("id")
            if not mid:
                continue
            cur.execute(
                sql,
                (
                    str(owner_key),
                    int(mid),
                    (item.get("title") or item.get("movie_title") or "").strip(),
                    item.get("poster_path"),
                    item.get("release_date") or "",
                    float(item.get("vote_average") or 0.0),
                    now,
                ),
            )
            added += 1
    return added


def remove_wishlist_movie(owner_key, movie_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"DELETE FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p} AND movie_id = {p}",
            (str(owner_key), int(movie_id)),
        )


def clear_wishlist_movies(owner_key):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p}", (str(owner_key),))


def list_wishlist_movies(owner_key):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT
                w.movie_id,
                COALESCE(NULLIF(w.movie_title, ''), m.title, '') AS movie_title,
                COALESCE(w.poster_path, m.poster_path) AS poster_path,
                COALESCE(NULLIF(w.release_date, ''), m.release_date, '') AS release_date,
                CASE WHEN w.vote_average > 0 THEN w.vote_average ELSE COALESCE(m.vote_average, 0) END AS vote_average,
                m.overview,
                mc.trailer_id,
                mc.trailer_title,
                mc.trailer_thumbnail,
                w.created_at
            FROM {AUTH_SCHEMA}.wishlist_movies w
            LEFT JOIN {CACHE_SCHEMA}.movies m ON m.id = w.movie_id
            LEFT JOIN {CACHE_SCHEMA}.media_cache mc ON mc.movie_id = w.movie_id
            WHERE w.owner_key = {p}
            ORDER BY w.created_at DESC
            """,
            (str(owner_key),),
        )
        return [dict(r) for r in cur.fetchall()]


def move_wishlist_to_watched(owner_key, movie_id):
    p = _ph()
    now = _now_iso()
    mid = int(movie_id)
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT
                COALESCE(NULLIF(w.movie_title, ''), m.title, '') AS title,
                COALESCE(w.poster_path, m.poster_path) AS poster_path
            FROM {AUTH_SCHEMA}.wishlist_movies w
            LEFT JOIN {CACHE_SCHEMA}.movies m ON m.id = w.movie_id
            WHERE w.owner_key = {p} AND w.movie_id = {p}
            """,
            (str(owner_key), mid),
        )
        row = cur.fetchone()
        title = row["title"] if row else ""
        poster = row["poster_path"] if row else None

        cur.execute(
            f"""
            INSERT INTO {AUTH_SCHEMA}.watched_movies (client_id, movie_id, movie_title, poster_path, created_at)
            VALUES ({p}, {p}, {p}, {p}, {p})
            ON CONFLICT (client_id, movie_id) DO UPDATE SET
                movie_title = CASE WHEN EXCLUDED.movie_title <> '' THEN EXCLUDED.movie_title ELSE watched_movies.movie_title END,
                poster_path = COALESCE(EXCLUDED.poster_path, watched_movies.poster_path),
                created_at = EXCLUDED.created_at
            """,
            (str(owner_key), mid, title, poster, now),
        )
        cur.execute(
            f"DELETE FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p} AND movie_id = {p}",
            (str(owner_key), mid),
        )
    return True


def merge_watched_movies(anon_client_id, user_id):
    cid = (anon_client_id or "").strip()
    if not cid or cid == "anonymous" or cid.startswith("user:"):
        return 0

    user_key = f"user:{int(user_id)}"
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT movie_id, movie_title, poster_path, user_rating, review_comment, is_public, reviewed_at, created_at
            FROM {AUTH_SCHEMA}.watched_movies
            WHERE client_id = {p}
            """,
            (cid,),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if not rows:
            return 0

        insert_sql = f"""
            INSERT INTO {AUTH_SCHEMA}.watched_movies (
                client_id, movie_id, movie_title, poster_path,
                user_rating, review_comment, is_public, reviewed_at, created_at
            )
            VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
            ON CONFLICT (client_id, movie_id) DO UPDATE SET
                user_rating = COALESCE(watched_movies.user_rating, EXCLUDED.user_rating),
                review_comment = CASE
                    WHEN COALESCE(watched_movies.review_comment, '') <> '' THEN watched_movies.review_comment
                    ELSE EXCLUDED.review_comment
                END,
                reviewed_at = COALESCE(watched_movies.reviewed_at, EXCLUDED.reviewed_at)
        """
        for r in rows:
            cur.execute(
                insert_sql,
                (
                    user_key,
                    int(r["movie_id"]),
                    r["movie_title"],
                    r["poster_path"],
                    r.get("user_rating"),
                    r.get("review_comment") or "",
                    int(r.get("is_public") or 0),
                    r.get("reviewed_at"),
                    r["created_at"],
                ),
            )
        cur.execute(f"DELETE FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p}", (cid,))
    return len(rows)


def merge_wishlist_movies(anon_client_id, user_id):
    cid = (anon_client_id or "").strip()
    if not cid or cid == "anonymous" or cid.startswith("user:"):
        return 0

    user_key = f"user:{int(user_id)}"
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT movie_id, movie_title, poster_path, release_date, vote_average, created_at
            FROM {AUTH_SCHEMA}.wishlist_movies
            WHERE owner_key = {p}
            """,
            (cid,),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if not rows:
            return 0

        cur.execute(f"SELECT movie_id FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p}", (user_key,))
        already_watched = {int(r["movie_id"]) for r in cur.fetchall()}

        insert_sql = f"""
            INSERT INTO {AUTH_SCHEMA}.wishlist_movies (
                owner_key, movie_id, movie_title, poster_path, release_date, vote_average, created_at
            )
            VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p})
            ON CONFLICT (owner_key, movie_id) DO NOTHING
        """
        merged = 0
        for r in rows:
            mid = int(r["movie_id"])
            if mid in already_watched:
                continue
            cur.execute(
                insert_sql,
                (
                    user_key,
                    mid,
                    r["movie_title"],
                    r["poster_path"],
                    r["release_date"],
                    float(r["vote_average"] or 0.0),
                    r["created_at"],
                ),
            )
            merged += 1
        cur.execute(f"DELETE FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p}", (cid,))
    return merged


# -------------------------
# 개인화 추천 후보 조회 및 암묵적 취향 가중치
# -------------------------

def _rating_to_taste_weight(user_rating):
    """사용자 별점(0.5~5.0)을 장르 학습 가중치(+2.2 ~ -1.0)로 변환합니다."""
    if user_rating is None:
        return 1.0
    r = float(user_rating)
    if r >= 4.5:
        return 2.2
    if r >= 3.5:
        return 1.4
    if r >= 2.5:
        return 0.4
    return -1.0


def get_implicit_genre_weights(owner_key):
    if not owner_key:
        return {}
    p = _ph()
    counts = {}
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT mg.genre_id, wm.user_rating
            FROM {AUTH_SCHEMA}.watched_movies wm
            INNER JOIN {CACHE_SCHEMA}.movie_genres mg ON mg.movie_id = wm.movie_id
            WHERE wm.client_id = {p}
            """,
            (str(owner_key),),
        )
        for r in cur.fetchall():
            gid = int(r["genre_id"])
            w = _rating_to_taste_weight(r["user_rating"])
            counts[gid] = counts.get(gid, 0.0) + w

        cur.execute(
            f"""
            SELECT mg.genre_id, COUNT(*) AS cnt
            FROM {AUTH_SCHEMA}.wishlist_movies w
            INNER JOIN {CACHE_SCHEMA}.movie_genres mg ON mg.movie_id = w.movie_id
            WHERE w.owner_key = {p}
            GROUP BY mg.genre_id
            """,
            (str(owner_key),),
        )
        for r in cur.fetchall():
            gid = int(r["genre_id"])
            counts[gid] = counts.get(gid, 0.0) + float(r["cnt"]) * 1.25

    if not counts:
        return {}
    max_abs = max(abs(val) for val in counts.values())
    if max_abs <= 0:
        return {}
    return {gid: round(val / max_abs, 3) for gid, val in counts.items()}


def query_personalized_candidates(
    owner_key=None,
    genre_id=None,
    excluded_genres=None,
    preferred_providers=None,
    min_rating=0.0,
    preferred_languages=None,
    year_from=None,
    year_to=None,
    exclude_wishlist=True,
    pool_limit=150,
):
    p = _ph()
    joins = [f"LEFT JOIN {CACHE_SCHEMA}.media_cache mc ON mc.movie_id = m.id"]
    wheres = []
    params = []

    if genre_id and str(genre_id) != "all":
        joins.append(f"INNER JOIN {CACHE_SCHEMA}.movie_genres mg ON mg.movie_id = m.id")
        wheres.append(f"mg.genre_id = {p}")
        params.append(int(genre_id))

    if preferred_providers:
        clean_prov = [int(pid) for pid in preferred_providers if str(pid).isdigit()]
        if clean_prov:
            placeholders = ", ".join([p] * len(clean_prov))
            wheres.append(
                f"m.id IN (SELECT movie_id FROM {CACHE_SCHEMA}.movie_ott_providers WHERE provider_id IN ({placeholders}))"
            )
            params.extend(clean_prov)

    if excluded_genres:
        clean_excl = [int(g) for g in excluded_genres if str(g).isdigit()]
        if clean_excl:
            placeholders = ", ".join([p] * len(clean_excl))
            wheres.append(
                f"m.id NOT IN (SELECT movie_id FROM {CACHE_SCHEMA}.movie_genres WHERE genre_id IN ({placeholders}))"
            )
            params.extend(clean_excl)

    if min_rating and float(min_rating) > 0:
        wheres.append(f"m.vote_average >= {p}")
        params.append(float(min_rating))

    if preferred_languages:
        clean_langs = [str(x).strip().lower() for x in preferred_languages if str(x).strip()]
        if clean_langs:
            placeholders = ", ".join([p] * len(clean_langs))
            wheres.append(f"m.original_language IN ({placeholders})")
            params.extend(clean_langs)

    if year_from:
        wheres.append(f"m.release_year >= {p}")
        params.append(int(year_from))

    if year_to:
        wheres.append(f"m.release_year <= {p}")
        params.append(int(year_to))

    if owner_key:
        wheres.append(
            f"m.id NOT IN (SELECT movie_id FROM {AUTH_SCHEMA}.watched_movies WHERE client_id = {p})"
        )
        params.append(str(owner_key))
        if exclude_wishlist:
            wheres.append(
                f"m.id NOT IN (SELECT movie_id FROM {AUTH_SCHEMA}.wishlist_movies WHERE owner_key = {p})"
            )
            params.append(str(owner_key))

    where_sql = ("WHERE " + " AND ".join(wheres)) if wheres else ""
    join_sql = " ".join(joins)
    params.append(int(pool_limit))

    sql = f"""
        SELECT
            m.id, m.title, m.original_title, m.original_language, m.overview,
            m.poster_path, m.backdrop_path, m.release_date, m.release_year,
            m.popularity, m.vote_average, m.vote_count, m.genre_ids_json,
            mc.trailer_id, mc.trailer_title, mc.trailer_thumbnail, mc.trailer_checked,
            mc.ost_id, mc.ost_title, mc.ost_thumbnail, mc.ost_checked
        FROM {CACHE_SCHEMA}.movies m
        {join_sql}
        {where_sql}
        ORDER BY m.popularity DESC, m.vote_average DESC
        LIMIT {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, tuple(params))
        rows = [dict(r) for r in cur.fetchall()]

    for r in rows:
        try:
            r["genre_ids"] = json.loads(r.pop("genre_ids_json", "[]"))
        except (TypeError, ValueError):
            r["genre_ids"] = []
    return rows


def query_recommendations(genre_id=None, year_from=None, year_to=None, client_id=None, limit=10):
    return query_personalized_candidates(
        owner_key=client_id,
        genre_id=genre_id,
        year_from=year_from,
        year_to=year_to,
        exclude_wishlist=False,
        pool_limit=limit,
    )


def update_collector_status(movies_synced, status_text):
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.collector_status (id, last_run_at, movies_synced, status)
        VALUES (1, {p}, {p}, {p})
        ON CONFLICT (id) DO UPDATE SET
            last_run_at = EXCLUDED.last_run_at,
            movies_synced = EXCLUDED.movies_synced,
            status = EXCLUDED.status
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (now, int(movies_synced), status_text))


def get_datacenter_stats():
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.movies")
        movies_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.genres")
        genres_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {AUTH_SCHEMA}.users")
        users_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {AUTH_SCHEMA}.wishlist_movies")
        wish_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.movie_ott_providers")
        ott_links_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.kr_theatrical_releases WHERE kr_release_date IS NOT NULL")
        theatrical_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.api_query_cache")
        query_cache_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.media_cache WHERE trailer_checked = 1")
        trailer_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.media_cache WHERE ost_checked = 1")
        ost_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.music_tracks")
        music_tracks_cnt = cur.fetchone()["cnt"]
        cur.execute(f"SELECT last_run_at, movies_synced, status FROM {CACHE_SCHEMA}.collector_status WHERE id = 1")
        c_row = cur.fetchone()
    return {
        "engine": "sqlite" if is_sqlite() else "postgresql",
        "schemas": {
            "auth": AUTH_SCHEMA,
            "cache": CACHE_SCHEMA,
        },
        "movies_count": int(movies_cnt),
        "genres_count": int(genres_cnt),
        "users_count": int(users_cnt),
        "wishlist_total": int(wish_cnt),
        "ott_movie_links": int(ott_links_cnt),
        "kr_theatrical_cached": int(theatrical_cnt),
        "cached_queries": int(query_cache_cnt),
        "cached_trailers": int(trailer_cnt),
        "cached_osts": int(ost_cnt),
        "music_tracks_count": int(music_tracks_cnt),
        "api_usage": get_api_usage_stats(),
        "collector": dict(c_row) if c_row else None,
    }


def get_music_track(track_key):
    if not track_key:
        return None
    p = _ph()
    sql = f"SELECT * FROM {CACHE_SCHEMA}.music_tracks WHERE track_key = {p}"
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (str(track_key),))
        row = cur.fetchone()
    return dict(row) if row else None


def find_existing_music_track(itunes_track_id=None, youtube_video_id=None, title=None, artist_name=None):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        if itunes_track_id:
            cur.execute(
                f"SELECT * FROM {CACHE_SCHEMA}.music_tracks WHERE itunes_track_id = {p} LIMIT 1",
                (str(itunes_track_id),),
            )
            row = cur.fetchone()
            if row:
                return dict(row)
        if youtube_video_id:
            cur.execute(
                f"SELECT * FROM {CACHE_SCHEMA}.music_tracks WHERE youtube_video_id = {p} LIMIT 1",
                (str(youtube_video_id),),
            )
            row = cur.fetchone()
            if row:
                return dict(row)
        if title and artist_name:
            cur.execute(
                f"""
                SELECT * FROM {CACHE_SCHEMA}.music_tracks
                WHERE LOWER(title) = LOWER({p}) AND LOWER(artist_name) = LOWER({p})
                LIMIT 1
                """,
                (str(title).strip(), str(artist_name).strip()),
            )
            row = cur.fetchone()
            if row:
                return dict(row)
    return None


def get_music_artwork_remote_url(artwork_filename):
    if not artwork_filename:
        return None
    p = _ph()
    sql_track = f"""
        SELECT artwork_remote_url
        FROM {CACHE_SCHEMA}.music_tracks
        WHERE artwork_filename = {p} AND artwork_remote_url IS NOT NULL AND artwork_remote_url != ''
        LIMIT 1
    """
    sql_album = f"""
        SELECT artwork_remote_url
        FROM {CACHE_SCHEMA}.music_albums
        WHERE artwork_filename = {p} AND artwork_remote_url IS NOT NULL AND artwork_remote_url != ''
        LIMIT 1
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql_track, (str(artwork_filename),))
        row = cur.fetchone()
        if row:
            return row["artwork_remote_url"]
        cur.execute(sql_album, (str(artwork_filename),))
        arow = cur.fetchone()
        return arow["artwork_remote_url"] if arow else None


def _serialize_subgenres_json(val):
    if isinstance(val, list):
        cleaned = [str(x).strip() for x in val if str(x).strip()]
        return json.dumps(list(dict.fromkeys(cleaned)), ensure_ascii=False)
    if isinstance(val, str) and val.strip().startswith("["):
        return val.strip()
    return "[]"


def upsert_music_tracks(tracks):
    if not tracks:
        return 0
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.music_tracks (
            track_key, title, title_en, artist_name, artist_name_en, album_name, album_name_en, is_korean,
            album_key, itunes_collection_id,
            track_number, disc_number, release_year, release_date,
            genre, subgenres_json, duration_ms, itunes_track_id, youtube_video_id, audio_youtube_id,
            movie_id, artwork_remote_url, artwork_filename, preview_url, source_provider,
            metadata_enriched, created_at, updated_at
        )
        VALUES (
            {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p},
            {p}, {p},
            {p}, {p}, {p}, {p},
            {p}, {p}, {p}, {p}, {p}, {p},
            {p}, {p}, {p}, {p}, {p},
            {p}, {p}, {p}
        )
        ON CONFLICT (track_key) DO UPDATE SET
            title = COALESCE(NULLIF(EXCLUDED.title, ''), music_tracks.title),
            title_en = CASE
                WHEN EXCLUDED.is_korean = 0 THEN NULL
                ELSE COALESCE(NULLIF(EXCLUDED.title_en, ''), music_tracks.title_en)
            END,
            artist_name = COALESCE(NULLIF(EXCLUDED.artist_name, ''), music_tracks.artist_name),
            artist_name_en = CASE
                WHEN EXCLUDED.is_korean = 0 THEN NULL
                ELSE COALESCE(NULLIF(EXCLUDED.artist_name_en, ''), music_tracks.artist_name_en)
            END,
            album_name = COALESCE(NULLIF(EXCLUDED.album_name, ''), music_tracks.album_name),
            album_name_en = CASE
                WHEN EXCLUDED.is_korean = 0 THEN NULL
                ELSE COALESCE(NULLIF(EXCLUDED.album_name_en, ''), music_tracks.album_name_en)
            END,
            is_korean = EXCLUDED.is_korean,
            album_key = COALESCE(NULLIF(EXCLUDED.album_key, ''), music_tracks.album_key),
            itunes_collection_id = COALESCE(NULLIF(EXCLUDED.itunes_collection_id, ''), music_tracks.itunes_collection_id),
            track_number = COALESCE(EXCLUDED.track_number, music_tracks.track_number),
            disc_number = COALESCE(EXCLUDED.disc_number, music_tracks.disc_number),
            release_year = COALESCE(EXCLUDED.release_year, music_tracks.release_year),
            release_date = COALESCE(NULLIF(EXCLUDED.release_date, ''), music_tracks.release_date),
            genre = COALESCE(NULLIF(EXCLUDED.genre, ''), music_tracks.genre),
            subgenres_json = CASE
                WHEN EXCLUDED.subgenres_json IS NOT NULL AND EXCLUDED.subgenres_json != '[]' THEN EXCLUDED.subgenres_json
                ELSE COALESCE(music_tracks.subgenres_json, '[]')
            END,
            duration_ms = COALESCE(EXCLUDED.duration_ms, music_tracks.duration_ms),
            itunes_track_id = COALESCE(NULLIF(EXCLUDED.itunes_track_id, ''), music_tracks.itunes_track_id),
            youtube_video_id = COALESCE(NULLIF(EXCLUDED.youtube_video_id, ''), music_tracks.youtube_video_id),
            audio_youtube_id = COALESCE(NULLIF(EXCLUDED.audio_youtube_id, ''), music_tracks.audio_youtube_id),
            movie_id = COALESCE(EXCLUDED.movie_id, music_tracks.movie_id),
            artwork_remote_url = COALESCE(NULLIF(EXCLUDED.artwork_remote_url, ''), music_tracks.artwork_remote_url),
            artwork_filename = COALESCE(NULLIF(EXCLUDED.artwork_filename, ''), music_tracks.artwork_filename),
            preview_url = COALESCE(NULLIF(EXCLUDED.preview_url, ''), music_tracks.preview_url),
            metadata_enriched = CASE
                WHEN EXCLUDED.metadata_enriched = 1 OR music_tracks.metadata_enriched = 1 THEN 1
                ELSE 0
            END,
            updated_at = EXCLUDED.updated_at
    """
    count = 0
    with get_conn() as conn:
        cur = conn.cursor()
        for t in tracks:
            tkey = (t.get("track_key") or "").strip()
            title = (t.get("title") or "").strip()
            artist = (t.get("artist_name") or "").strip() or "Unknown Artist"
            if not tkey or not title:
                continue

            def _opt_int(val):
                try:
                    return int(val) if val is not None and val != "" else None
                except (TypeError, ValueError):
                    return None

            sub_json = _serialize_subgenres_json(
                t.get("subgenres") if t.get("subgenres") is not None else t.get("subgenres_json")
            )
            cur.execute(
                sql,
                (
                    tkey,
                    title,
                    (t.get("title_en") or "").strip() or None,
                    artist,
                    (t.get("artist_name_en") or "").strip() or None,
                    (t.get("album_name") or "").strip() or None,
                    (t.get("album_name_en") or "").strip() or None,
                    1 if t.get("is_korean") else 0,
                    (t.get("album_key") or "").strip() or None,
                    (str(t["itunes_collection_id"]).strip() if t.get("itunes_collection_id") else None),
                    _opt_int(t.get("track_number")),
                    _opt_int(t.get("disc_number")),
                    _opt_int(t.get("release_year")),
                    (t.get("release_date") or "").strip() or None,
                    (t.get("genre") or "").strip() or None,
                    sub_json,
                    _opt_int(t.get("duration_ms")),
                    (str(t["itunes_track_id"]).strip() if t.get("itunes_track_id") else None),
                    (str(t["youtube_video_id"]).strip() if t.get("youtube_video_id") else None),
                    (str(t["audio_youtube_id"]).strip() if t.get("audio_youtube_id") else None),
                    _opt_int(t.get("movie_id")),
                    (t.get("artwork_remote_url") or "").strip() or None,
                    (t.get("artwork_filename") or "").strip() or None,
                    (t.get("preview_url") or "").strip() or None,
                    (t.get("source_provider") or "official").strip(),
                    1 if t.get("metadata_enriched") else 0,
                    now,
                    now,
                ),
            )
            count += 1
    return count


def replace_music_chart_entries(chart_code, track_keys_ordered):
    if not chart_code:
        return 0
    p = _ph()
    now = _now_iso()
    clean_keys = [str(k).strip() for k in (track_keys_ordered or []) if str(k).strip()]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"DELETE FROM {CACHE_SCHEMA}.music_chart_entries WHERE chart_code = {p}",
            (str(chart_code),),
        )
        insert_sql = f"""
            INSERT INTO {CACHE_SCHEMA}.music_chart_entries (chart_code, rank_order, track_key, updated_at)
            VALUES ({p}, {p}, {p}, {p})
        """
        for idx, tkey in enumerate(clean_keys, start=1):
            cur.execute(insert_sql, (str(chart_code), idx, tkey, now))
    return len(clean_keys)


def fetch_music_chart(chart_code, limit=None):
    p = _ph()
    limit_sql = f"LIMIT {p}" if (limit is not None and int(limit) > 0) else ""
    sql = f"""
        SELECT
            ce.chart_code,
            ce.rank_order,
            ce.updated_at AS chart_updated_at,
            mt.track_key,
            mt.title,
            mt.title_en,
            mt.artist_name,
            mt.artist_name_en,
            mt.album_name,
            mt.album_name_en,
            mt.is_korean,
            mt.album_key,
            mt.itunes_collection_id,
            mt.track_number,
            mt.disc_number,
            mt.release_year,
            mt.release_date,
            mt.genre,
            mt.subgenres_json,
            mt.duration_ms,
            mt.itunes_track_id,
            mt.youtube_video_id,
            mt.audio_youtube_id,
            mt.movie_id,
            mt.artwork_remote_url,
            mt.artwork_filename,
            mt.preview_url,
            mt.source_provider,
            mt.metadata_enriched,
            mv.title AS movie_title
        FROM {CACHE_SCHEMA}.music_chart_entries ce
        JOIN {CACHE_SCHEMA}.music_tracks mt ON mt.track_key = ce.track_key
        LEFT JOIN {CACHE_SCHEMA}.movies mv ON mv.id = mt.movie_id
        WHERE ce.chart_code = {p}
        ORDER BY ce.rank_order ASC
        {limit_sql}
    """
    params = (str(chart_code), int(limit)) if limit_sql else (str(chart_code),)
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
    updated_at = rows[0]["chart_updated_at"] if rows else None
    return {
        "chart_code": str(chart_code),
        "updated_at": updated_at,
        "items": rows,
    }


def update_music_track_youtube_id(track_key, youtube_video_id, audio_youtube_id=None):
    if not track_key or (not youtube_video_id and not audio_youtube_id):
        return False
    p = _ph()
    now = _now_iso()
    sql = f"""
        UPDATE {CACHE_SCHEMA}.music_tracks
        SET
            youtube_video_id = COALESCE(NULLIF({p}, ''), youtube_video_id),
            audio_youtube_id = COALESCE(NULLIF({p}, ''), audio_youtube_id),
            updated_at = {p}
        WHERE track_key = {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            sql,
            (
                str(youtube_video_id or "").strip(),
                str(audio_youtube_id or "").strip(),
                now,
                str(track_key).strip(),
            ),
        )
        return cur.rowcount > 0


def fetch_music_tracks_catalog(query=None, year=None, genre=None, limit=100, offset=0):
    p = _ph()
    wheres = []
    params = []
    if query and str(query).strip():
        q_like = f"%{str(query).strip().lower()}%"
        wheres.append(
            f"(LOWER(mt.title) LIKE {p} OR LOWER(COALESCE(mt.title_en, '')) LIKE {p} OR LOWER(mt.artist_name) LIKE {p} OR LOWER(COALESCE(mt.artist_name_en, '')) LIKE {p} OR LOWER(COALESCE(mt.album_name, '')) LIKE {p} OR LOWER(COALESCE(mt.album_name_en, '')) LIKE {p} OR LOWER(COALESCE(mt.subgenres_json, '')) LIKE {p})"
        )
        params.extend([q_like, q_like, q_like, q_like, q_like, q_like, q_like])
    if year:
        try:
            wheres.append(f"mt.release_year = {p}")
            params.append(int(year))
        except (TypeError, ValueError):
            pass
    if genre and str(genre).strip():
        g_clean = str(genre).strip().lower()
        wheres.append(f"(LOWER(COALESCE(mt.genre, '')) = {p} OR LOWER(COALESCE(mt.subgenres_json, '')) LIKE {p})")
        params.extend([g_clean, f"%{g_clean}%"])

    where_sql = ("WHERE " + " AND ".join(wheres)) if wheres else ""
    count_sql = f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.music_tracks mt {where_sql}"
    list_sql = f"""
        SELECT
            mt.*,
            mv.title AS movie_title
        FROM {CACHE_SCHEMA}.music_tracks mt
        LEFT JOIN {CACHE_SCHEMA}.movies mv ON mv.id = mt.movie_id
        {where_sql}
        ORDER BY
            CASE WHEN mt.release_year IS NULL THEN 1 ELSE 0 END ASC,
            mt.release_year DESC,
            mt.updated_at DESC,
            mt.title ASC
        LIMIT {p} OFFSET {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(count_sql, tuple(params))
        total = int(cur.fetchone()["cnt"])
        cur.execute(list_sql, tuple(params + [int(limit), int(offset)]))
        items = [dict(r) for r in cur.fetchall()]
    return {"total": total, "items": items}


def get_music_catalog_stats():
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT COUNT(*) AS cnt FROM {CACHE_SCHEMA}.music_tracks")
        total_tracks = int(cur.fetchone()["cnt"])
        cur.execute(
            f"SELECT COUNT(DISTINCT artist_name) AS cnt FROM {CACHE_SCHEMA}.music_tracks WHERE artist_name IS NOT NULL AND artist_name != ''"
        )
        total_artists = int(cur.fetchone()["cnt"])
        cur.execute(
            f"SELECT COUNT(DISTINCT album_name) AS cnt FROM {CACHE_SCHEMA}.music_tracks WHERE album_name IS NOT NULL AND album_name != ''"
        )
        total_albums = int(cur.fetchone()["cnt"])
        cur.execute(
            f"""
            SELECT DISTINCT release_year
            FROM {CACHE_SCHEMA}.music_tracks
            WHERE release_year IS NOT NULL
            ORDER BY release_year DESC
            LIMIT 30
            """
        )
        years = [int(r["release_year"]) for r in cur.fetchall() if r["release_year"] is not None]
    return {
        "total_tracks": total_tracks,
        "total_artists": total_artists,
        "total_albums": total_albums,
        "years": years,
    }


def fetch_ost_seed_movies(limit=25):
    p = _ph()
    sql = f"""
        SELECT
            m.id, m.title, m.original_title, m.release_date, m.release_year,
            m.poster_path, m.popularity,
            mc.ost_id, mc.ost_title, mc.ost_thumbnail, mc.ost_checked
        FROM {CACHE_SCHEMA}.movies m
        LEFT JOIN {CACHE_SCHEMA}.media_cache mc ON mc.movie_id = m.id
        ORDER BY
            CASE WHEN mc.ost_id IS NOT NULL AND mc.ost_id != '' THEN 0 ELSE 1 END ASC,
            m.popularity DESC
        LIMIT {p}
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (int(limit),))
        return [dict(r) for r in cur.fetchall()]


def upsert_music_album(album):
    if not album or not album.get("album_key") or not album.get("album_name"):
        return False
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO {CACHE_SCHEMA}.music_albums (
            album_key, itunes_collection_id, album_name, album_name_en, artist_name, artist_name_en, is_korean,
            release_year, release_date, genre, subgenres_json, album_type, track_count, total_duration_ms,
            artwork_remote_url, artwork_filename, apple_album_url, copyright,
            tracks_synced, updated_at
        )
        VALUES (
            {p}, {p}, {p}, {p}, {p}, {p}, {p},
            {p}, {p}, {p}, {p}, {p}, {p}, {p},
            {p}, {p}, {p}, {p},
            {p}, {p}
        )
        ON CONFLICT (album_key) DO UPDATE SET
            itunes_collection_id = COALESCE(NULLIF(EXCLUDED.itunes_collection_id, ''), music_albums.itunes_collection_id),
            album_name = COALESCE(NULLIF(EXCLUDED.album_name, ''), music_albums.album_name),
            album_name_en = CASE
                WHEN EXCLUDED.is_korean = 0 THEN NULL
                ELSE COALESCE(NULLIF(EXCLUDED.album_name_en, ''), music_albums.album_name_en)
            END,
            artist_name = COALESCE(NULLIF(EXCLUDED.artist_name, ''), music_albums.artist_name),
            artist_name_en = CASE
                WHEN EXCLUDED.is_korean = 0 THEN NULL
                ELSE COALESCE(NULLIF(EXCLUDED.artist_name_en, ''), music_albums.artist_name_en)
            END,
            is_korean = EXCLUDED.is_korean,
            release_year = COALESCE(EXCLUDED.release_year, music_albums.release_year),
            release_date = COALESCE(NULLIF(EXCLUDED.release_date, ''), music_albums.release_date),
            genre = COALESCE(NULLIF(EXCLUDED.genre, ''), music_albums.genre),
            subgenres_json = CASE
                WHEN EXCLUDED.subgenres_json IS NOT NULL AND EXCLUDED.subgenres_json != '[]' THEN EXCLUDED.subgenres_json
                ELSE COALESCE(music_albums.subgenres_json, '[]')
            END,
            album_type = COALESCE(NULLIF(EXCLUDED.album_type, ''), music_albums.album_type),
            track_count = COALESCE(EXCLUDED.track_count, music_albums.track_count),
            total_duration_ms = COALESCE(EXCLUDED.total_duration_ms, music_albums.total_duration_ms),
            artwork_remote_url = COALESCE(NULLIF(EXCLUDED.artwork_remote_url, ''), music_albums.artwork_remote_url),
            artwork_filename = COALESCE(NULLIF(EXCLUDED.artwork_filename, ''), music_albums.artwork_filename),
            apple_album_url = COALESCE(NULLIF(EXCLUDED.apple_album_url, ''), music_albums.apple_album_url),
            copyright = COALESCE(NULLIF(EXCLUDED.copyright, ''), music_albums.copyright),
            tracks_synced = CASE
                WHEN EXCLUDED.tracks_synced = 1 OR music_albums.tracks_synced = 1 THEN 1
                ELSE 0
            END,
            updated_at = EXCLUDED.updated_at
    """

    def _opt_int(val):
        try:
            return int(val) if val is not None and val != "" else None
        except (TypeError, ValueError):
            return None

    sub_json = _serialize_subgenres_json(
        album.get("subgenres") if album.get("subgenres") is not None else album.get("subgenres_json")
    )
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            sql,
            (
                str(album["album_key"]).strip(),
                (str(album["itunes_collection_id"]).strip() if album.get("itunes_collection_id") else None),
                str(album["album_name"]).strip(),
                (album.get("album_name_en") or "").strip() or None,
                (str(album.get("artist_name") or "Unknown Artist").strip()),
                (album.get("artist_name_en") or "").strip() or None,
                1 if album.get("is_korean") else 0,
                _opt_int(album.get("release_year")),
                (album.get("release_date") or "").strip() or None,
                (album.get("genre") or "").strip() or None,
                sub_json,
                (album.get("album_type") or "").strip() or None,
                _opt_int(album.get("track_count")),
                _opt_int(album.get("total_duration_ms")),
                (album.get("artwork_remote_url") or "").strip() or None,
                (album.get("artwork_filename") or "").strip() or None,
                (album.get("apple_album_url") or "").strip() or None,
                (album.get("copyright") or "").strip() or None,
                1 if album.get("tracks_synced") else 0,
                now,
            ),
        )
    return True


def get_music_album(album_key=None, itunes_collection_id=None):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        if album_key:
            cur.execute(
                f"SELECT * FROM {CACHE_SCHEMA}.music_albums WHERE album_key = {p} LIMIT 1",
                (str(album_key).strip(),),
            )
            row = cur.fetchone()
            if row:
                return dict(row)
        if itunes_collection_id:
            cur.execute(
                f"SELECT * FROM {CACHE_SCHEMA}.music_albums WHERE itunes_collection_id = {p} LIMIT 1",
                (str(itunes_collection_id).strip(),),
            )
            row = cur.fetchone()
            if row:
                return dict(row)
    return None


def fetch_album_tracks(album_key):
    if not album_key:
        return []
    p = _ph()
    sql = f"""
        SELECT
            mt.*,
            mv.title AS movie_title
        FROM {CACHE_SCHEMA}.music_tracks mt
        LEFT JOIN {CACHE_SCHEMA}.movies mv ON mv.id = mt.movie_id
        WHERE mt.album_key = {p}
        ORDER BY
            COALESCE(mt.disc_number, 1) ASC,
            COALESCE(mt.track_number, 999) ASC,
            mt.title ASC
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (str(album_key).strip(),))
        return [dict(r) for r in cur.fetchall()]


def fetch_movie_ost_tracks(movie_id):
    if not movie_id:
        return []
    p = _ph()
    sql = f"""
        SELECT
            mt.*,
            mv.title AS movie_title
        FROM {CACHE_SCHEMA}.music_tracks mt
        LEFT JOIN {CACHE_SCHEMA}.movies mv ON mv.id = mt.movie_id
        WHERE mt.movie_id = {p}
        ORDER BY
            COALESCE(mt.disc_number, 1) ASC,
            COALESCE(mt.track_number, 999) ASC,
            mt.title ASC
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (int(movie_id),))
        return [dict(r) for r in cur.fetchall()]
