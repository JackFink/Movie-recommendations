import os
import json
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
        conn = sqlite3.connect(_sqlite_path())
        conn.row_factory = sqlite3.Row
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
        conn = psycopg.connect(get_database_url(), row_factory=dict_row)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _ph():
    """드라이버별 SQL 바인딩 플레이스홀더를 반환합니다."""
    return "?" if is_sqlite() else "%s"


def init_db():
    """데이터센터 테이블 스키마와 인덱스를 초기화합니다."""
    user_id_col = "INTEGER PRIMARY KEY AUTOINCREMENT" if is_sqlite() else "SERIAL PRIMARY KEY"
    statements = [
        f"""
        CREATE TABLE IF NOT EXISTS users (
            id {user_id_col},
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT,
            google_sub TEXT UNIQUE,
            display_name TEXT NOT NULL,
            avatar_url TEXT,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_users_email ON users (email)
        """,
        """
        CREATE TABLE IF NOT EXISTS genres (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS movies (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            original_title TEXT,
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
        """
        CREATE TABLE IF NOT EXISTS movie_genres (
            movie_id INTEGER NOT NULL,
            genre_id INTEGER NOT NULL,
            PRIMARY KEY (movie_id, genre_id)
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_movies_popularity ON movies (popularity DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_movies_release_year ON movies (release_year)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_movie_genres_genre_id ON movie_genres (genre_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS media_cache (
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
        """
        CREATE TABLE IF NOT EXISTS watched_movies (
            client_id TEXT NOT NULL,
            movie_id INTEGER NOT NULL,
            movie_title TEXT,
            poster_path TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (client_id, movie_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS collector_status (
            id INTEGER PRIMARY KEY,
            last_run_at TEXT,
            movies_synced INTEGER NOT NULL DEFAULT 0,
            status TEXT
        )
        """,
    ]
    with get_conn() as conn:
        cur = conn.cursor()
        for stmt in statements:
            cur.execute(stmt)


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


# -------------------------
# 회원(Users) 관리 함수
# -------------------------

def get_user_by_email(email):
    norm_email = (email or "").strip().lower()
    if not norm_email:
        return None
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM users WHERE email = {p}", (norm_email,))
        row = cur.fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM users WHERE id = {p}", (int(user_id),))
        row = cur.fetchone()
        return dict(row) if row else None


def get_user_by_google_sub(google_sub):
    if not google_sub:
        return None
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM users WHERE google_sub = {p}", (str(google_sub),))
        row = cur.fetchone()
        return dict(row) if row else None


def create_email_user(email, password_hash, display_name=None):
    norm_email = (email or "").strip().lower()
    existing = get_user_by_email(norm_email)
    if existing:
        if existing.get("google_sub") and not existing.get("password_hash"):
            raise ValueError("google_account_exists")
        raise ValueError("email_already_exists")

    name = (display_name or "").strip() or norm_email.split("@")[0]
    p = _ph()
    now = _now_iso()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            INSERT INTO users (email, password_hash, google_sub, display_name, avatar_url, created_at)
            VALUES ({p}, {p}, NULL, {p}, NULL, {p})
            """,
            (norm_email, password_hash, name, now),
        )
    return get_user_by_email(norm_email)


def upsert_google_user(google_sub, email, display_name=None, avatar_url=None):
    norm_email = (email or "").strip().lower()
    sub = str(google_sub).strip()
    name = (display_name or "").strip() or norm_email.split("@")[0]
    p = _ph()
    now = _now_iso()

    by_sub = get_user_by_google_sub(sub)
    if by_sub:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                f"""
                UPDATE users
                SET display_name = {p}, avatar_url = COALESCE({p}, avatar_url)
                WHERE id = {p}
                """,
                (name or by_sub["display_name"], avatar_url, by_sub["id"]),
            )
        return get_user_by_id(by_sub["id"])

    by_email = get_user_by_email(norm_email)
    if by_email:
        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                f"""
                UPDATE users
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
            INSERT INTO users (email, password_hash, google_sub, display_name, avatar_url, created_at)
            VALUES ({p}, NULL, {p}, {p}, {p}, {p})
            """,
            (norm_email, sub, name, avatar_url, now),
        )
    return get_user_by_google_sub(sub)


def merge_watched_movies(anon_client_id, user_id):
    """비로그인 브라우저 client_id에 저장된 시청 완료 영화를 로그인 계정(user:ID)으로 병합합니다."""
    cid = (anon_client_id or "").strip()
    if not cid or cid == "anonymous" or cid.startswith("user:"):
        return 0

    user_key = f"user:{int(user_id)}"
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT movie_id, movie_title, poster_path, created_at FROM watched_movies WHERE client_id = {p}",
            (cid,),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if not rows:
            return 0

        insert_sql = f"""
            INSERT INTO watched_movies (client_id, movie_id, movie_title, poster_path, created_at)
            VALUES ({p}, {p}, {p}, {p}, {p})
            ON CONFLICT (client_id, movie_id) DO NOTHING
        """
        for r in rows:
            cur.execute(
                insert_sql,
                (user_key, int(r["movie_id"]), r["movie_title"], r["poster_path"], r["created_at"]),
            )
        cur.execute(f"DELETE FROM watched_movies WHERE client_id = {p}", (cid,))
    return len(rows)


# -------------------------
# 영화·장르·캐시 관리 함수
# -------------------------

def upsert_genres(genres):
    if not genres:
        return 0
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO genres (id, name, updated_at)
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
        cur.execute("SELECT id, name FROM genres ORDER BY name ASC")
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
        INSERT INTO movies (
            id, title, original_title, overview, poster_path, backdrop_path,
            release_date, release_year, popularity, vote_average, vote_count,
            genre_ids_json, updated_at
        )
        VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
        ON CONFLICT (id) DO UPDATE SET
            title = EXCLUDED.title,
            original_title = EXCLUDED.original_title,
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
        INSERT INTO movie_genres (movie_id, genre_id)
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
            cur.execute(
                movie_sql,
                (
                    int(mid),
                    title,
                    m.get("original_title") or "",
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


def get_media_cache(movie_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT * FROM media_cache WHERE movie_id = {p}", (int(movie_id),))
        row = cur.fetchone()
        return dict(row) if row else None


def save_trailer_cache(movie_id, trailer):
    p = _ph()
    now = _now_iso()
    t_id = trailer["id"] if trailer else None
    t_title = trailer["title"] if trailer else None
    t_thumb = trailer["thumbnail"] if trailer else None
    sql = f"""
        INSERT INTO media_cache (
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
        INSERT INTO media_cache (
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


def query_recommendations(genre_id=None, year_from=None, year_to=None, client_id=None, limit=10):
    p = _ph()
    joins = ["LEFT JOIN media_cache mc ON mc.movie_id = m.id"]
    wheres = []
    params = []

    if genre_id and str(genre_id) != "all":
        joins.append("INNER JOIN movie_genres mg ON mg.movie_id = m.id")
        wheres.append(f"mg.genre_id = {p}")
        params.append(int(genre_id))

    if year_from:
        wheres.append(f"m.release_year >= {p}")
        params.append(int(year_from))

    if year_to:
        wheres.append(f"m.release_year <= {p}")
        params.append(int(year_to))

    if client_id:
        wheres.append(
            f"m.id NOT IN (SELECT movie_id FROM watched_movies WHERE client_id = {p})"
        )
        params.append(str(client_id))

    where_sql = ("WHERE " + " AND ".join(wheres)) if wheres else ""
    join_sql = " ".join(joins)
    params.append(int(limit))

    sql = f"""
        SELECT
            m.id, m.title, m.original_title, m.overview, m.poster_path, m.backdrop_path,
            m.release_date, m.release_year, m.popularity, m.vote_average, m.vote_count,
            m.genre_ids_json,
            mc.trailer_id, mc.trailer_title, mc.trailer_thumbnail, mc.trailer_checked,
            mc.ost_id, mc.ost_title, mc.ost_thumbnail, mc.ost_checked
        FROM movies m
        {join_sql}
        {where_sql}
        ORDER BY m.popularity DESC, m.vote_count DESC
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


def add_watched_movie(client_id, movie_id, movie_title="", poster_path=None):
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO watched_movies (client_id, movie_id, movie_title, poster_path, created_at)
        VALUES ({p}, {p}, {p}, {p}, {p})
        ON CONFLICT (client_id, movie_id) DO UPDATE SET
            movie_title = EXCLUDED.movie_title,
            poster_path = EXCLUDED.poster_path,
            created_at = EXCLUDED.created_at
    """
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(sql, (str(client_id), int(movie_id), movie_title or "", poster_path, now))


def remove_watched_movie(client_id, movie_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"DELETE FROM watched_movies WHERE client_id = {p} AND movie_id = {p}",
            (str(client_id), int(movie_id)),
        )


def clear_watched_movies(client_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM watched_movies WHERE client_id = {p}", (str(client_id),))


def list_watched_movies(client_id):
    p = _ph()
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT movie_id, movie_title, poster_path, created_at
            FROM watched_movies
            WHERE client_id = {p}
            ORDER BY created_at DESC
            """,
            (str(client_id),),
        )
        return [dict(r) for r in cur.fetchall()]


def update_collector_status(movies_synced, status_text):
    p = _ph()
    now = _now_iso()
    sql = f"""
        INSERT INTO collector_status (id, last_run_at, movies_synced, status)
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
        cur.execute("SELECT COUNT(*) AS cnt FROM movies")
        movies_cnt = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) AS cnt FROM genres")
        genres_cnt = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) AS cnt FROM users")
        users_cnt = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) AS cnt FROM media_cache WHERE trailer_checked = 1")
        trailer_cnt = cur.fetchone()["cnt"]
        cur.execute("SELECT COUNT(*) AS cnt FROM media_cache WHERE ost_checked = 1")
        ost_cnt = cur.fetchone()["cnt"]
        cur.execute("SELECT last_run_at, movies_synced, status FROM collector_status WHERE id = 1")
        c_row = cur.fetchone()
    return {
        "engine": "sqlite" if is_sqlite() else "postgresql",
        "movies_count": int(movies_cnt),
        "genres_count": int(genres_cnt),
        "users_count": int(users_cnt),
        "cached_trailers": int(trailer_cnt),
        "cached_osts": int(ost_cnt),
        "collector": dict(c_row) if c_row else None,
    }
