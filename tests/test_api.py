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

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def test_index_serves_docs_html_with_new_features(client):
    res = client.get("/")
    assert res.status_code == 200
    html = res.data.decode("utf-8")
    assert "취향 · 장르 설정" in html
    assert "보고 싶은 영화" in html
    assert "시청 완료 · 추가" in html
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
    data = res.get_json()
    assert data["status"] == "ok"
    assert data["datacenter"]["movies_count"] == 17


def test_preferences_scoring_and_excluded_genres(client):
    cid = "pref-tester"
    # SF(878) 선호, 공포(27) 제외, 최소 평점 7.5 설정
    p_res = client.post(
        "/api/preferences",
        headers={"X-Client-Id": cid},
        json={
            "preferred_genres": [878],
            "excluded_genres": [27],
            "taste_mode": "acclaimed",
            "min_rating": 7.5,
            "preferred_languages": ["en"],
            "exclude_wishlist": True,
        },
    )
    assert p_res.status_code == 200
    saved = p_res.get_json()
    assert saved["preferred_genres"] == [878]
    assert saved["excluded_genres"] == [27]

    rec = client.get(f"/api/recommendations?client_id={cid}&limit=10").get_json()
    assert rec["count"] > 0
    for m in rec["movies"]:
        assert 27 not in m["genre_ids"]
        assert m["vote_average"] >= 7.5
        assert m["original_language"] == "en"
    assert any("선호 장르" in r for r in rec["movies"][0]["match_reasons"])


def test_search_and_batch_watched_addition(client):
    cid = "batch-watcher"
    s_res = client.get(f"/api/movies/search?q=테스트&client_id={cid}")
    assert s_res.status_code == 200
    hits = s_res.get_json()["results"]
    assert len(hits) >= 3

    chosen = [
        {"movie_id": hits[0]["id"], "title": hits[0]["title"]},
        {"movie_id": hits[1]["id"], "title": hits[1]["title"]},
    ]
    b_res = client.post(
        "/api/watched/batch",
        headers={"X-Client-Id": cid},
        json={"items": chosen},
    )
    assert b_res.status_code == 200
    assert b_res.get_json()["watched_count"] == 2

    # 다시 검색 시 is_watched 플래그가 True여야 함
    s_res2 = client.get(f"/api/movies/search?q=테스트&client_id={cid}").get_json()
    by_id = {m["id"]: m for m in s_res2["results"]}
    assert by_id[hits[0]["id"]]["is_watched"] is True
    assert by_id[hits[1]["id"]]["is_watched"] is True


def test_wishlist_lifecycle_and_move_to_watched(client):
    cid = "wish-tester"
    # 보고 싶은 영화 담기
    w_add = client.post(
        "/api/wishlist",
        headers={"X-Client-Id": cid},
        json={"movie_id": 101, "title": "테스트 영화 1", "vote_average": 8.2},
    )
    assert w_add.status_code == 200
    assert w_add.get_json()["wishlist_count"] == 1

    # exclude_wishlist 기본값(True)에 의해 추천 10선에서 101번이 제외되어야 함
    rec1 = client.get(f"/api/recommendations?client_id={cid}&limit=10").get_json()
    assert 101 not in [m["id"] for m in rec1["movies"]]

    # 보고 싶은 영화 -> 시청 완료로 이동
    comp = client.post(
        "/api/wishlist/101/complete",
        headers={"X-Client-Id": cid},
    )
    assert comp.status_code == 200
    comp_data = comp.get_json()
    assert comp_data["wishlist_count"] == 0
    assert comp_data["watched_count"] == 1


def test_login_syncs_watched_wishlist_and_preferences(client):
    anon_cid = "anon-full-sync"
    client.post(
        "/api/watched",
        json={"client_id": anon_cid, "movie_id": 101, "title": "테스트 영화 1"},
    )
    client.post(
        "/api/wishlist",
        headers={"X-Client-Id": anon_cid},
        json={"movie_id": 102, "title": "테스트 영화 2"},
    )
    client.post(
        "/api/preferences",
        headers={"X-Client-Id": anon_cid},
        json={"preferred_genres": [28, 878], "taste_mode": "popular"},
    )

    reg = client.post(
        "/api/auth/register",
        json={
            "email": "syncuser@example.com",
            "password": "securepassword123",
            "display_name": "동기화유저",
            "client_id": anon_cid,
        },
    )
    assert reg.status_code == 201
    reg_data = reg.get_json()
    assert reg_data["merged_watched"] == 1
    assert reg_data["merged_wishlist"] == 1
    assert reg_data["merged_preferences"] is True
    token = reg_data["token"]

    # 다른 기기에서 로그인 토큰으로 조회해도 취향·보고싶은영화·시청완료가 모두 동기화되어야 함
    pref = client.get(
        "/api/preferences",
        headers={"Authorization": f"Bearer {token}", "X-Client-Id": "other-device"},
    ).get_json()
    assert pref["preferred_genres"] == [28, 878]
    assert pref["taste_mode"] == "popular"

    wish = client.get(
        "/api/wishlist",
        headers={"Authorization": f"Bearer {token}", "X-Client-Id": "other-device"},
    ).get_json()
    assert wish["count"] == 1
    assert wish["items"][0]["movie_id"] == 102
