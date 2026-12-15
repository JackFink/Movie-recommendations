import os
import sys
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
    # 넷플릭스(8)에 상위 5편, 티빙(1883)에 다음 5편 매핑
    db.upsert_movie_ott_links(8, sample_movies[:5], start_rank=1)
    db.upsert_movie_ott_links(1883, sample_movies[5:10], start_rank=1)

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def test_index_serves_ott_and_cache_ui(client):
    res = client.get("/")
    assert res.status_code == 200
    html = res.data.decode("utf-8")
    assert "OTT 인기 차트" in html
    assert "취향 · 장르 설정" in html
    assert "{%" not in html


def test_ott_providers_and_popular_catalog(client):
    provs = client.get("/api/ott/providers").get_json()
    prov_ids = [p["id"] for p in provs]
    assert 8 in prov_ids
    assert 1883 in prov_ids

    nf = client.get("/api/ott/popular?provider_id=8&limit=10").get_json()
    assert nf["provider_name"] == "넷플릭스"
    assert nf["count"] == 5
    assert any(o["id"] == 8 for o in nf["movies"][0]["ott_providers"])
    assert nf["movies"][0]["poster_cache_url"].startswith("/api/media/poster/w500/")


def test_subscribed_ott_preference_filtering(client):
    cid = "ott-sub-user"
    client.post(
        "/api/preferences",
        headers={"X-Client-Id": cid},
        json={"preferred_providers": [1883]},
    )
    rec = client.get(f"/api/recommendations?client_id={cid}&limit=10").get_json()
    assert rec["count"] == 5
    for m in rec["movies"]:
        assert any(o["id"] == 1883 for o in m["ott_providers"])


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

    # 1차 요청: 외부 다운로드 1회 수행 후 디스크 저장
    r1 = client.get("/api/media/poster/w500/poster_1.jpg")
    assert r1.status_code == 200
    assert "immutable" in r1.headers.get("Cache-Control", "")
    assert download_calls["count"] == 1

    # 2차 요청: 외부 다운로드 없이(count 여전히 1) 로컬 디스크에서 즉시 반환 및 캐시 히트 증가
    r2 = client.get("/api/media/poster/w500/poster_1.jpg")
    assert r2.status_code == 200
    assert download_calls["count"] == 1

    stats = client.get("/api/cache/stats").get_json()
    assert stats["media_storage"]["files_count"] == 1
    assert stats["api_usage"]["by_service"]["thumb"]["api_calls"] == 1
    assert stats["api_usage"]["by_service"]["thumb"]["cache_hits"] == 1


def test_query_ttl_cache_prevents_duplicate_api_calls(client):
    import db

    db.set_query_cache("search:testkey", "search", [{"id": 999, "title": "캐시된 영화"}], ttl_seconds=3600)
    cached = db.get_query_cache("search:testkey")
    assert cached is not None
    assert cached[0]["title"] == "캐시된 영화"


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
