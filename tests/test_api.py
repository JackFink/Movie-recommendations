import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = tmp_path / "test_movies.sqlite3"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{test_db.as_posix()}")
    monkeypatch.setenv("TMDB_API_KEY", "")
    monkeypatch.setenv("YOUTUBE_API_KEY", "")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "123456-testclient.apps.googleusercontent.com")
    monkeypatch.setenv("JWT_SECRET_KEY", "unit-test-jwt-secret-key-with-at-least-32-chars")

    import db
    import app as flask_app

    flask_app._db_initialized = False
    db.init_db()
    db.upsert_genres([{"id": 28, "name": "액션"}, {"id": 878, "name": "SF"}])

    sample_movies = [
        {
            "id": 100 + i,
            "title": f"테스트 영화 {i}",
            "original_title": f"Test Movie {i}",
            "overview": f"줄거리 {i}",
            "poster_path": f"/poster_{i}.jpg",
            "release_date": f"{2015 + (i % 12):04d}-05-10",
            "popularity": float(500 - i * 10),
            "vote_average": 7.5,
            "vote_count": 200,
            "genre_ids": [28] if i % 2 == 0 else [878],
        }
        for i in range(1, 16)
    ]
    db.upsert_movies(sample_movies)

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def test_index_serves_docs_html(client):
    res = client.get("/")
    assert res.status_code == 200
    html = res.data.decode("utf-8")
    assert "TMDB 맞춤 영화 추천 10선" in html
    assert "로그인 / 회원가입" in html
    assert "{%" not in html


def test_health_and_pna_cors_headers(client):
    res = client.get(
        "/api/health",
        headers={
            "Origin": "https://jackfink.github.io",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert res.status_code == 200
    assert res.headers.get("Access-Control-Allow-Origin") == "https://jackfink.github.io"
    assert res.headers.get("Access-Control-Allow-Private-Network") == "true"
    assert "Authorization" in res.headers.get("Access-Control-Allow-Headers", "")
    data = res.get_json()
    assert data["status"] == "ok"
    assert data["google_auth_configured"] is True
    assert data["datacenter"]["movies_count"] == 15


def test_recommendations_watched_exclusion_refills_to_10(client):
    cid = "test-user-1"
    res1 = client.get(f"/api/recommendations?client_id={cid}&limit=10")
    assert res1.status_code == 200
    data1 = res1.get_json()
    assert data1["count"] == 10
    first_movie_id = data1["movies"][0]["id"]

    w_res = client.post(
        "/api/watched",
        json={"client_id": cid, "movie_id": first_movie_id, "title": "테스트 영화 1"},
    )
    assert w_res.status_code == 200
    assert w_res.get_json()["watched_count"] == 1

    res2 = client.get(f"/api/recommendations?client_id={cid}&limit=10")
    data2 = res2.get_json()
    assert data2["count"] == 10
    returned_ids = [m["id"] for m in data2["movies"]]
    assert first_movie_id not in returned_ids


def test_genre_and_year_filtering(client):
    res = client.get("/api/recommendations?genre_id=28&year_from=2020&year_to=2025")
    assert res.status_code == 200
    movies = res.get_json()["movies"]
    assert len(movies) > 0
    for m in movies:
        assert 28 in m["genre_ids"]
        assert 2020 <= m["release_year"] <= 2025


def test_email_register_login_and_watched_merge(client):
    anon_cid = "anon-guest-browser-1"
    # 비로그인 상태에서 영화 101번 시청 완료 처리
    client.post(
        "/api/watched",
        json={"client_id": anon_cid, "movie_id": 101, "title": "테스트 영화 1"},
    )

    # 이메일 회원가입 시 비로그인 시청 목록이 계정으로 병합되어야 함
    reg = client.post(
        "/api/auth/register",
        json={
            "email": "user@example.com",
            "password": "securepassword123",
            "display_name": "테스터",
            "client_id": anon_cid,
        },
    )
    assert reg.status_code == 201
    reg_data = reg.get_json()
    assert reg_data["user"]["email"] == "user@example.com"
    assert reg_data["merged_watched"] == 1
    token = reg_data["token"]

    # 중복 가입 차단 확인
    dup = client.post(
        "/api/auth/register",
        json={"email": "user@example.com", "password": "securepassword123"},
    )
    assert dup.status_code == 409

    # 잘못된 비밀번호 거부 확인
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "user@example.com", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401

    # 정상 로그인 확인
    ok_login = client.post(
        "/api/auth/login",
        json={"email": "user@example.com", "password": "securepassword123"},
    )
    assert ok_login.status_code == 200

    # 다른 기기(새 client_id)에서 JWT만으로 접속해도 병합된 시청 완료(101번 제외)가 유지되어야 함
    rec = client.get(
        "/api/recommendations?client_id=different-device-id&limit=10",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert rec.status_code == 200
    rec_data = rec.get_json()
    assert rec_data["owner_type"] == "user"
    assert rec_data["watched_count"] == 1
    assert 101 not in [m["id"] for m in rec_data["movies"]]


def test_google_login_links_existing_email_account(client, monkeypatch):
    import auth

    # 먼저 이메일로 가입
    client.post(
        "/api/auth/register",
        json={
            "email": "linked@example.com",
            "password": "securepassword123",
            "display_name": "기존회원",
        },
    )

    # 동일 이메일의 Google 토큰 검증 모킹
    monkeypatch.setattr(
        auth,
        "verify_google_credential",
        lambda cred: {
            "google_sub": "google-sub-999",
            "email": "linked@example.com",
            "display_name": "구글연동회원",
            "avatar_url": "https://example.com/avatar.png",
        },
    )

    g_res = client.post("/api/auth/google", json={"credential": "fake-google-id-token"})
    assert g_res.status_code == 200
    g_data = g_res.get_json()
    assert g_data["user"]["email"] == "linked@example.com"
    assert g_data["user"]["has_google"] is True
    assert g_data["user"]["has_password"] is True
