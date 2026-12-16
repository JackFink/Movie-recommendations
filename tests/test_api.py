import os
import sys
from datetime import date, timedelta
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = tmp_path / "test_movies.sqlite3"
    media_dir = tmp_path / "media_cache"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{test_db.as_posix()}")
    monkeypatch.setenv("MEDIA_CACHE_DIR", media_dir.as_posix())
    monkeypatch.setenv("TMDB_API_KEY", "")
    monkeypatch.setenv("YOUTUBE_API_KEY", "")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "123456-testclient.apps.googleusercontent.com")
    monkeypatch.setenv("JWT_SECRET_KEY", "unit-test-jwt-secret-key-with-at-least-32-chars")

    import db
    import media_store
    import app as flask_app

    media_store.MEDIA_CACHE_DIR = media_dir.as_posix()
    flask_app._db_initialized = False
    db.init_db()
    db.upsert_genres(
        [
            {"id": 28, "name": "액션"},
            {"id": 878, "name": "SF"},
            {"id": 27, "name": "공포"},
        ]
    )

    sample_movies = []
    for i in range(1, 18):
        if i % 3 == 0:
            gids = [27]
            lang = "ja"
        elif i % 2 == 0:
            gids = [28]
            lang = "ko"
        else:
            gids = [878]
            lang = "en"
        sample_movies.append(
            {
                "id": 100 + i,
                "title": f"테스트 영화 {i}",
                "original_title": f"Test Movie {i}",
                "original_language": lang,
                "overview": f"줄거리 {i}",
                "poster_path": f"/poster_{i}.jpg",
                "release_date": f"{2015 + (i % 12):04d}-05-10",
                "popularity": float(500 - i * 10),
                "vote_average": 8.2 if i % 2 == 1 else 6.8,
                "vote_count": 300,
                "genre_ids": gids,
            }
        )
    db.upsert_movies(sample_movies)
    db.upsert_movie_ott_links(8, sample_movies[:5], start_rank=1)
    db.upsert_movie_ott_links(1883, sample_movies[5:10], start_rank=1)

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def test_separated_static_assets_and_upcoming_tab(client):
    res_html = client.get("/")
    assert res_html.status_code == 200
    html = res_html.data.decode("utf-8")
    assert './styles.css' in html
    assert './app.js' in html
    assert '<style>' not in html
    assert '상영관 개봉예정작' in html

    res_css = client.get("/styles.css")
    assert res_css.status_code == 200
    assert "--bg-canvas" in res_css.data.decode("utf-8")

    res_js = client.get("/app.js")
    assert res_js.status_code == 200
    assert "loadUpcomingMovies" in res_js.data.decode("utf-8")


def test_parse_kr_theatrical_separates_festival_and_detects_rerelease():
    from tmdb_api_client import parse_kr_theatrical_from_release_dates

    # 부산국제영화제(type=1, 등급 15) + 정식 상영관 개봉(type=3, 등급 공란) + 1985년 원작 재개봉 시나리오
    sample_payload = [
        {
            "iso_3166_1": "JP",
            "release_dates": [{"type": 3, "release_date": "1985-12-15T00:00:00.000Z", "certification": ""}],
        },
        {
            "iso_3166_1": "KR",
            "release_dates": [
                {
                    "type": 1,
                    "release_date": "2026-10-08T00:00:00.000Z",
                    "certification": "15",
                    "note": "Busan International Film Festival",
                },
                {
                    "type": 3,
                    "release_date": "2026-12-24T00:00:00.000Z",
                    "certification": "",
                    "note": "",
                },
            ],
        },
    ]
    parsed = parse_kr_theatrical_from_release_dates(sample_payload, today_iso="2026-12-16")
    assert parsed is not None
    assert parsed["kr_release_date"] == "2026-12-24"
    assert parsed["release_type"] == 3
    assert parsed["certification"] == "15"
    assert "극장 재개봉" in parsed["release_note"]


def test_upcoming_endpoint_dday_and_sorting(client):
    import db

    today = date.today()
    d_today = today.isoformat()
    d_plus_7 = (today + timedelta(days=7)).isoformat()

    # 105번(인기도 낮음, 오늘 개봉) vs 101번(인기도 높음, 7일 뒤 개봉)
    db.save_kr_theatrical_release(
        105,
        {"kr_release_date": d_today, "release_type": 3, "certification": "12", "release_note": ""},
    )
    db.save_kr_theatrical_release(
        101,
        {"kr_release_date": d_plus_7, "release_type": 2, "certification": "15", "release_note": "제한 상영관 개봉"},
    )

    # 1) 기본 개봉일 임박순(sort=date): 오늘 개봉(105번)이 먼저 나와야 함
    by_date = client.get("/api/upcoming?sort=date").get_json()
    assert by_date["count"] == 2
    assert by_date["movies"][0]["id"] == 105
    assert "D-Day" in by_date["movies"][0]["d_day_label"]
    assert by_date["movies"][0]["certification_label"] == "12세 관람가"
    assert by_date["movies"][0]["theater_booking_url"] is not None

    assert by_date["movies"][1]["id"] == 101
    assert by_date["movies"][1]["d_day_label"] == "개봉 D-7"
    assert by_date["movies"][1]["kr_release_type_label"] == "제한 상영관 개봉"

    # 2) 인기도순(sort=popularity): 인기도가 더 높은 101번이 먼저 나와야 함
    by_pop = client.get("/api/upcoming?sort=popularity").get_json()
    assert by_pop["movies"][0]["id"] == 101


def test_ott_providers_and_popular_catalog(client):
    provs = client.get("/api/ott/providers").get_json()
    prov_ids = [p["id"] for p in provs]
    assert 8 in prov_ids
    assert 1883 in prov_ids

    nf = client.get("/api/ott/popular?provider_id=8&limit=10").get_json()
    assert nf["provider_name"] == "넷플릭스"
    assert nf["count"] == 5
    assert any(o["id"] == 8 for o in nf["movies"][0]["ott_providers"])


def test_local_thumbnail_disk_cache_eliminates_repeat_downloads(client, monkeypatch):
    import media_store

    download_calls = {"count": 0}

    def fake_download(urls, dest_path):
        download_calls["count"] += 1
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(dest_path, "wb") as f:
            f.write(b"\xff\xd8\xff\xe0FAKEJPEGDATA")
        return True

    monkeypatch.setattr(media_store, "_atomic_download", fake_download)

    r1 = client.get("/api/media/poster/w500/poster_1.jpg")
    assert r1.status_code == 200
    r2 = client.get("/api/media/poster/w500/poster_1.jpg")
    assert r2.status_code == 200
    assert download_calls["count"] == 1


def test_wishlist_and_login_sync(client):
    anon_cid = "anon-sync-ott"
    client.post(
        "/api/preferences",
        headers={"X-Client-Id": anon_cid},
        json={"preferred_providers": [8, 1883], "preferred_genres": [878]},
    )
    reg = client.post(
        "/api/auth/register",
        json={
            "email": "ottuser@example.com",
            "password": "securepassword123",
            "client_id": anon_cid,
        },
    ).get_json()
    token = reg["token"]

    pref = client.get(
        "/api/preferences",
        headers={"Authorization": f"Bearer {token}", "X-Client-Id": "new-phone"},
    ).get_json()
    assert pref["preferred_providers"] == [8, 1883]


def test_logical_schema_separation_preserves_auth_when_cache_cleared(client):
    import db

    health = client.get("/api/health").get_json()
    assert health["datacenter"]["schemas"] == {"auth": "auth_schema", "cache": "cache_schema"}
    assert health["datacenter"]["movies_count"] > 0

    reg = client.post(
        "/api/auth/register",
        json={
            "email": "schema_safe@example.com",
            "password": "password1234",
            "display_name": "스키마보존유저",
        },
    ).get_json()
    headers = {"Authorization": f"Bearer {reg['token']}"}

    client.post("/api/preferences", headers=headers, json={"preferred_genres": [28]})
    client.post("/api/watched", headers=headers, json={"movie_id": 101, "title": "테스트 영화 1"})
    client.post("/api/wishlist", headers=headers, json={"movie_id": 102, "title": "테스트 영화 2"})

    # cache_schema 캐시만 단독 초기화
    res = db.clear_movie_cache_only()
    assert res["cleared_schema"] == "cache_schema"
    assert res["preserved_schema"] == "auth_schema"
    assert res["users_preserved"] == 1

    # 영화 캐시는 비워졌으나 회원 계정·취향·시청·보고싶은 영화는 100% 보존되어야 함
    health_after = client.get("/api/health").get_json()
    assert health_after["datacenter"]["movies_count"] == 0
    assert health_after["datacenter"]["users_count"] == 1

    me = client.get("/api/auth/me", headers=headers).get_json()
    assert me["authenticated"] is True
    assert me["user"]["display_name"] == "스키마보존유저"
    assert client.get("/api/preferences", headers=headers).get_json()["preferred_genres"] == [28]
    assert len(client.get("/api/watched", headers=headers).get_json()["items"]) == 1
    assert len(client.get("/api/wishlist", headers=headers).get_json()["items"]) == 1


def test_account_profile_password_change_and_deletion_cascade(client):
    import db

    reg = client.post(
        "/api/auth/register",
        json={
            "email": "account_mgr@example.com",
            "password": "oldpassword123",
            "display_name": "기존닉네임",
        },
    )
    assert reg.status_code == 201
    reg_data = reg.get_json()
    uid = reg_data["user"]["id"]
    headers = {"Authorization": f"Bearer {reg_data['token']}"}

    # 개인 데이터 적재
    client.post("/api/preferences", headers=headers, json={"preferred_genres": [878]})
    client.post("/api/watched", headers=headers, json={"movie_id": 101, "title": "본 영화"})
    client.post("/api/wishlist", headers=headers, json={"movie_id": 103, "title": "볼 영화"})

    # 1) 닉네임 변경
    bad_prof = client.put("/api/auth/profile", headers=headers, json={"display_name": "   "})
    assert bad_prof.status_code == 400

    prof = client.put("/api/auth/profile", headers=headers, json={"display_name": "새닉네임"})
    assert prof.status_code == 200
    prof_data = prof.get_json()
    assert prof_data["user"]["display_name"] == "새닉네임"
    headers = {"Authorization": f"Bearer {prof_data['token']}"}

    # 2) 비밀번호 변경 (오답 거부 -> 정상 변경 -> 새 비밀번호 로그인 검증)
    wrong_pw = client.put(
        "/api/auth/password",
        headers=headers,
        json={"current_password": "wrongpassword", "new_password": "newpassword456"},
    )
    assert wrong_pw.status_code == 401

    ok_pw = client.put(
        "/api/auth/password",
        headers=headers,
        json={"current_password": "oldpassword123", "new_password": "newpassword456"},
    )
    assert ok_pw.status_code == 200

    old_login = client.post(
        "/api/auth/login",
        json={"email": "account_mgr@example.com", "password": "oldpassword123"},
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/api/auth/login",
        json={"email": "account_mgr@example.com", "password": "newpassword456"},
    )
    assert new_login.status_code == 200

    # 3) 회원 탈퇴 (틀린 비밀번호 거부 -> 정상 비밀번호로 auth_schema 4개 테이블 일괄 삭제)
    fail_del = client.delete("/api/auth/account", headers=headers, json={"password": "wrong"})
    assert fail_del.status_code == 401

    ok_del = client.delete("/api/auth/account", headers=headers, json={"password": "newpassword456"})
    assert ok_del.status_code == 200
    del_data = ok_del.get_json()
    assert del_data["deleted"] is True
    assert del_data["watched_deleted"] == 1
    assert del_data["wishlist_deleted"] == 1
    assert del_data["preferences_deleted"] == 1

    # 탈퇴 후 기존 JWT 토큰 즉시 무효(401) 및 DB 레코드 0건 확인
    me_after = client.get("/api/auth/me", headers=headers)
    assert me_after.status_code == 401
    assert db.get_user_by_id(uid) is None
    assert db.get_watched_id_set(f"user:{uid}") == set()
    assert db.get_wishlist_id_set(f"user:{uid}") == set()
    assert db.get_user_preferences(f"user:{uid}")["has_saved"] is False


def test_google_only_account_set_password_and_email_confirm_delete(client):
    import db
    import auth

    # 1) Google 전용 가입 계정: 이메일 확인 기반 회원 탈퇴 검증
    g_user = db.upsert_google_user("google-sub-100", "gonly@example.com", "구글전용")
    g_token = auth.create_access_token(g_user)
    g_headers = {"Authorization": f"Bearer {g_token}"}

    bad_del = client.delete("/api/auth/account", headers=g_headers, json={"confirm_email": "other@example.com"})
    assert bad_del.status_code == 400

    ok_del = client.delete("/api/auth/account", headers=g_headers, json={"confirm_email": "gonly@example.com"})
    assert ok_del.status_code == 200
    assert db.get_user_by_id(g_user["id"]) is None

    # 2) Google 전용 가입 계정: 현재 비밀번호 없이 이메일 로그인용 신규 비밀번호 설정
    g_user2 = db.upsert_google_user("google-sub-200", "gboth@example.com", "구글병행")
    g_token2 = auth.create_access_token(g_user2)
    g_headers2 = {"Authorization": f"Bearer {g_token2}"}

    set_pw = client.put("/api/auth/password", headers=g_headers2, json={"new_password": "addedpassword88"})
    assert set_pw.status_code == 200
    assert set_pw.get_json()["user"]["has_password"] is True

    email_login = client.post(
        "/api/auth/login",
        json={"email": "gboth@example.com", "password": "addedpassword88"},
    )
    assert email_login.status_code == 200
