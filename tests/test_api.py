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
    assert data["datacenter"]["movies_count"] == 15


def test_recommendations_watched_exclusion_refills_to_10(client):
    cid = "test-user-1"
    res1 = client.get(f"/api/recommendations?client_id={cid}&limit=10")
    assert res1.status_code == 200
    data1 = res1.get_json()
    assert data1["count"] == 10
    first_movie_id = data1["movies"][0]["id"]

    # 첫 번째 영화를 시청 완료 처리하면 제외되고 다음 순위 영화가 채워져 10개가 유지되어야 함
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
