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


def test_half_star_rating_validation_and_taste_weight_differentiation(client):
    import db

    guest_headers = {"X-Client-Id": "guest-rater-1"}

    # 1) 0.5 단위가 아닌 별점(3.3, 5.5) 거부 검증
    bad1 = client.put("/api/watched/101/review", headers=guest_headers, json={"user_rating": 3.3})
    assert bad1.status_code == 400
    bad2 = client.put("/api/watched/101/review", headers=guest_headers, json={"user_rating": 5.5})
    assert bad2.status_code == 400

    # 2) 별 반개(4.5점) SF(101번, 장르 878) 극호 vs 별 반개(1.5점) 공포(103번, 장르 27) 불호
    ok_high = client.put(
        "/api/watched/101/review",
        headers=guest_headers,
        json={"user_rating": 4.5, "review_comment": "최고의 SF 연출"},
    )
    assert ok_high.status_code == 200
    assert ok_high.get_json()["review"]["user_rating"] == 4.5

    ok_low = client.put(
        "/api/watched/103/review",
        headers=guest_headers,
        json={"user_rating": 1.5, "review_comment": "취향에 안 맞음"},
    )
    assert ok_low.status_code == 200

    weights = db.get_implicit_genre_weights("guest-rater-1")
    assert weights[878] > 0
    assert weights[27] < 0

    pref_resp = client.get("/api/preferences", headers=guest_headers).get_json()
    learned_ids = [g["id"] for g in pref_resp["learned_genres"]]
    assert 878 in learned_ids
    assert 27 not in learned_ids

    # 3) 회원가입 시 게스트 시절 남긴 별 반개(4.5점)와 한줄평 무손실 병합 확인
    reg = client.post(
        "/api/auth/register",
        json={
            "email": "merged_rater@example.com",
            "password": "password1234",
            "client_id": "guest-rater-1",
        },
    ).get_json()
    u_headers = {"Authorization": f"Bearer {reg['token']}"}
    watched = client.get("/api/watched", headers=u_headers).get_json()["items"]
    m101 = next(x for x in watched if x["movie_id"] == 101)
    assert m101["user_rating"] == 4.5
    assert m101["review_comment"] == "최고의 SF 연출"


def test_review_visibility_modes_public_all_per_review_private_all(client):
    reg_a = client.post(
        "/api/auth/register",
        json={"email": "vis_a@example.com", "password": "password1234", "display_name": "리뷰어A"},
    ).get_json()
    hdr_a = {"Authorization": f"Bearer {reg_a['token']}"}

    # 기본 모드는 개별 선택(per_review)
    assert reg_a["user"]["review_visibility_mode"] == "per_review"

    # 1) 개별 선택 모드에서 is_public=False 로 작성 -> 공개 목록에 노출되지 않아야 함
    client.put(
        "/api/watched/101/review",
        headers=hdr_a,
        json={"user_rating": 4.5, "review_comment": "비공개 감상 메모", "is_public": False},
    )
    det1 = client.get("/api/movies/101/detail").get_json()
    assert det1["public_reviews"]["total_count"] == 0

    # 2) 개별 선택 모드에서 is_public=True 로 변경 -> 공개 목록 노출 (닉네임만 노출, 이메일 비노출)
    client.put(
        "/api/watched/101/review",
        headers=hdr_a,
        json={"user_rating": 4.5, "review_comment": "개별 공개 한줄평", "is_public": True},
    )
    det2 = client.get("/api/movies/101/detail").get_json()
    assert det2["public_reviews"]["total_count"] == 1
    assert det2["public_reviews"]["average_rating"] == 4.5
    rev_obj = det2["public_reviews"]["reviews"][0]
    assert rev_obj["display_name"] == "리뷰어A"
    assert "email" not in rev_obj

    # 3) 계정 설정을 '일괄 비공개(private_all)'로 전환 -> 개별 is_public=True 여도 즉시 비공개 처리
    vis_priv = client.put(
        "/api/auth/review-visibility",
        headers=hdr_a,
        json={"review_visibility_mode": "private_all"},
    )
    assert vis_priv.status_code == 200
    det3 = client.get("/api/movies/101/detail").get_json()
    assert det3["public_reviews"]["total_count"] == 0

    # 4) 102번 영화에 is_public=False 리뷰를 추가한 뒤 계정 설정을 '일괄 공개(public_all)'로 전환 -> 둘 다 공개
    client.put(
        "/api/watched/102/review",
        headers=hdr_a,
        json={"user_rating": 3.5, "review_comment": "일괄 공개 전환 테스트", "is_public": False},
    )
    vis_pub = client.put(
        "/api/auth/review-visibility",
        headers=hdr_a,
        json={"review_visibility_mode": "public_all"},
    )
    assert vis_pub.status_code == 200
    assert client.get("/api/movies/101/detail").get_json()["public_reviews"]["total_count"] == 1
    assert client.get("/api/movies/102/detail").get_json()["public_reviews"]["total_count"] == 1


def test_movie_detail_modal_credits_cache_and_profile_disk_cache(client, monkeypatch):
    import app as flask_app
    import media_store

    detail_calls = {"count": 0}

    def fake_full_details(movie_id, language="ko-KR"):
        detail_calls["count"] += 1
        return {
            "movie_base": None,
            "runtime": 206,
            "tagline": "역사를 바꾼 진실",
            "overview_full": "말줄임 없는 전체 상세 줄거리 전문입니다.",
            "directors": [{"id": 1032, "name": "마틴 스콜세지", "profile_path": "/dir1.jpg"}],
            "cast": [
                {"id": i, "name": f"배우 {i}", "character": f"배역 {i}", "profile_path": f"/actor_{i}.jpg"}
                for i in range(1, 9)
            ],
            "countries": ["미국"],
        }

    monkeypatch.setattr(flask_app, "get_tmdb_api_key", lambda: "fake-tmdb-key")
    monkeypatch.setattr(flask_app, "get_movie_full_details", fake_full_details)
    monkeypatch.setattr(flask_app, "get_movie_kr_theatrical_info", lambda mid, today_iso=None: None)

    # 1회차 조회: TMDB 상세 수집 후 cache_schema.movie_details 에 영구 캐싱
    d1 = client.get("/api/movies/101/detail").get_json()
    assert d1["movie"]["runtime"] == 206
    assert "3시간 26분" in d1["movie"]["runtime_label"]
    assert d1["movie"]["directors"][0]["name"] == "마틴 스콜세지"
    assert d1["movie"]["cast_preview_limit"] == 5
    assert d1["movie"]["cast_total_count"] == 8
    assert len(d1["movie"]["cast"]) == 8

    # 2회차 조회: 외부 API 추가 호출 0회 확인
    d2 = client.get("/api/movies/101/detail").get_json()
    assert d2["movie"]["runtime"] == 206
    assert detail_calls["count"] == 1

    # 배우 프로필 이미지 로컬 디스크 캐싱 검증
    dl_calls = {"count": 0}

    def fake_profile_dl(urls, dest_path):
        dl_calls["count"] += 1
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(dest_path, "wb") as f:
            f.write(b"\xff\xd8\xff\xe0ACTORPROFILE")
        return True

    monkeypatch.setattr(media_store, "_atomic_download", fake_profile_dl)
    p1 = client.get("/api/media/profile/actor_1.jpg")
    p2 = client.get("/api/media/profile/actor_1.jpg")
    assert p1.status_code == 200
    assert p2.status_code == 200
    assert dl_calls["count"] == 1


def test_production_companies_official_homepage_and_fallback_cache(client, monkeypatch):
    import app as flask_app

    company_api_calls = {"count": 0}

    def fake_details_with_companies(movie_id, language="ko-KR"):
        return {
            "movie_base": None,
            "runtime": 150,
            "tagline": "",
            "overview_full": "줄거리 전문",
            "directors": [{"id": 1032, "name": "마틴 스콜세지", "profile_path": None}],
            "cast": [],
            "countries": ["미국"],
            "companies": [
                {"id": 81121, "name": "Imperative Entertainment", "logo_path": "/imp.png", "origin_country": "US"},
                {"id": 194232, "name": "Apple Studios", "logo_path": "/apple.png", "origin_country": "US"},
            ],
        }

    def fake_company_details(company_id):
        company_api_calls["count"] += 1
        if int(company_id) == 81121:
            return {
                "id": 81121,
                "name": "Imperative Entertainment",
                "logo_path": "/imp.png",
                "origin_country": "US",
                "homepage": "https://www.imperativeentertainment.com/",
            }
        return {
            "id": 194232,
            "name": "Apple Studios",
            "logo_path": "/apple.png",
            "origin_country": "US",
            "homepage": "",
        }

    monkeypatch.setattr(flask_app, "get_tmdb_api_key", lambda: "fake-tmdb-key")
    monkeypatch.setattr(flask_app, "get_movie_full_details", fake_details_with_companies)
    monkeypatch.setattr(flask_app, "get_company_details", fake_company_details)
    monkeypatch.setattr(flask_app, "get_movie_kr_theatrical_info", lambda mid, today_iso=None: None)

    d1 = client.get("/api/movies/102/detail").get_json()
    pcs = d1["movie"]["production_companies"]
    assert len(pcs) == 2

    imp = next(c for c in pcs if c["id"] == 81121)
    assert imp["has_official_homepage"] is True
    assert imp["official_homepage"] == "https://www.imperativeentertainment.com/"
    assert imp["link_url"] == "https://www.imperativeentertainment.com/"
    assert imp["logo_cache_url"] == "/api/media/logo/imp.png"

    apple = next(c for c in pcs if c["id"] == 194232)
    assert apple["has_official_homepage"] is False
    assert apple["official_homepage"] is None
    assert apple["link_url"] == "https://www.themoviedb.org/company/194232"
    assert company_api_calls["count"] == 2

    # 2회차 조회: 제작사 캐시(cache_schema.production_companies) 적중으로 외부 제작사 API 호출 0회
    client.get("/api/movies/102/detail")
    assert company_api_calls["count"] == 2


def test_person_filmography_director_actor_sorting_and_cache(client, monkeypatch):
    import app as flask_app

    person_calls = {"count": 0}

    def fake_person_filmography(person_id, language="ko-KR"):
        person_calls["count"] += 1
        return {
            "person_id": int(person_id),
            "name": "테스트 감독배우",
            "known_for_department": "Acting",
            "profile_path": "/person_99.jpg",
            "birthday": "1974-11-11",
            "place_of_birth": "Los Angeles, USA",
            "homepage": "https://example-actor.com",
            "directed": [
                {
                    "id": 101,
                    "title": "초기 연출작",
                    "original_title": "Early Film",
                    "release_date": "2010-05-01",
                    "poster_path": "/p101.jpg",
                    "popularity": 80.0,
                    "vote_average": 7.9,
                    "vote_count": 200,
                    "genre_ids": [878],
                    "role": "감독",
                },
                {
                    "id": 102,
                    "title": "최신 연출작",
                    "original_title": "New Film",
                    "release_date": "2026-08-15",
                    "poster_path": "/p102.jpg",
                    "popularity": 45.0,
                    "vote_average": 8.1,
                    "vote_count": 120,
                    "genre_ids": [28],
                    "role": "감독",
                },
            ],
            "acted": [
                {
                    "id": 501,
                    "title": "자료화면 다큐",
                    "original_title": "Docu",
                    "release_date": "2024-01-01",
                    "poster_path": "/p501.jpg",
                    "popularity": 500.0,
                    "vote_average": 7.0,
                    "vote_count": 30,
                    "genre_ids": [],
                    "role": "Self (archive footage)",
                },
                {
                    "id": 103,
                    "title": "대표 주연작",
                    "original_title": "Lead Movie",
                    "release_date": "2018-11-20",
                    "poster_path": "/p103.jpg",
                    "popularity": 120.0,
                    "vote_average": 8.5,
                    "vote_count": 1500,
                    "genre_ids": [27],
                    "role": "주인공 역",
                },
            ],
        }

    monkeypatch.setattr(flask_app, "get_tmdb_api_key", lambda: "fake-tmdb-key")
    monkeypatch.setattr(flask_app, "get_person_filmography", fake_person_filmography)

    guest_hdr = {"X-Client-Id": "filmog-tester"}
    client.put("/api/watched/103/review", headers=guest_hdr, json={"user_rating": 4.5, "review_comment": "명연기"})

    # 1) 감독 칩 클릭 시(role=director): 기본 탭이 directed 이고 대표 인기작순 정렬
    f_dir = client.get("/api/people/99/filmography?role=director&sort=popularity", headers=guest_hdr).get_json()
    assert f_dir["default_tab"] == "directed"
    assert f_dir["directed"][0]["id"] == 101
    # 출연작 인기순에서는 archive footage 가 주연작(103) 뒤로 밀려야 함
    assert f_dir["acted"][0]["id"] == 103
    assert f_dir["acted"][0]["user_rating"] == 4.5

    # 2) 최신 개봉순(sort=latest) 조회: 2026년 최신 연출작(102)이 먼저 나오고 캐시 적중으로 외부 호출 증가 0회
    f_latest = client.get("/api/people/99/filmography?role=director&sort=latest", headers=guest_hdr).get_json()
    assert f_latest["directed"][0]["id"] == 102
    assert person_calls["count"] == 1


def test_transparent_canvas_and_prefs_merged_into_account_modal(client):
    html = client.get("/").data.decode("utf-8")
    css = client.get("/styles.css").data.decode("utf-8")
    js = client.get("/app.js").data.decode("utf-8")

    # 1) 독립 취향 모달/상단 취향 버튼 제거 및 계정 설정창 내부 단일 스크롤 통합 확인
    assert 'id="prefModal"' not in html
    assert 'id="openPrefModalBtn"' not in html
    acc_idx = html.index('id="accountModal"')
    pref_sec_idx = html.index('id="accountPrefSection"')
    pw_form_idx = html.index('id="accountPasswordForm"')
    assert acc_idx < pref_sec_idx < pw_form_idx

    # 2) 웹페이지 전체 바탕 투명(transparent) 적용 확인
    assert "--bg-canvas: transparent;" in css
    assert "background: transparent !important;" in css

    # 3) 비로그인 시 로그인 유도 및 스크롤 포커스 로직 포함 확인
    assert "pendingOpenPrefAfterLogin" in js
    assert "scrollToPrefs" in js

    # 4) 우측 상단 고정(fixed) 원형 계정 아이콘 분리 및 로그아웃 버튼의 계정 모달 내부 이동 확인
    floating_idx = html.index('id="authActionArea" class="floating-account-corner"')
    header_idx = html.index('<header class="top-header">')
    assert floating_idx < header_idx

    acc_logout_idx = html.index('id="accountLogoutBtn"')
    detail_modal_idx = html.index('id="movieDetailModal"')
    assert acc_idx < acc_logout_idx < detail_modal_idx

    assert ".floating-account-corner {" in css
    assert "position: fixed;" in css
    assert ".account-icon-btn {" in css
    assert "border-radius: 50%;" in css

    acc_btn_idx = css.index(".account-icon-btn {")
    acc_btn_block = css[acc_btn_idx : acc_btn_idx + 260]
    assert "background: #000000;" in acc_btn_block
    assert "color: #ffffff;" in acc_btn_block

    acc_logged_idx = css.index(".account-icon-btn.logged-in {")
    acc_logged_block = css[acc_logged_idx : acc_logged_idx + 180]
    assert "background: #000000;" in acc_logged_block
    assert "color: #ffffff;" in acc_logged_block

    person_svg_path = '<path d="M4 20c0-3.87 3.58-7 8-7s8 3.13 8 7H4z"></path>'
    assert person_svg_path in html
    assert person_svg_path in js

    render_auth_idx = js.index("function renderAuthHeader()")
    render_auth_block = js[render_auth_idx : render_auth_idx + 1150]
    assert render_auth_block.count("${USER_SILHOUETTE_SVG}") == 2
    assert "account-icon-initial" not in render_auth_block
    assert "account-icon-avatar" not in render_auth_block

    assert "userChipBtn" not in js
    assert 'id="logoutBtn"' not in js
    assert 'class="account-icon-btn logged-in"' in js
    assert 'class="account-icon-btn guest"' in js
    assert "if (els.serverToggleBtn)" in js
    assert "if (els.bannerOpenPrefBtn)" in js

    # 5) 계정 아이콘 클릭 시 열리는 흰색(#ffffff) 요약 팝업창 확인
    assert 'id="accountSummaryPopover"' in html
    popover_idx = css.index(".account-summary-popover {")
    popover_block = css[popover_idx : popover_idx + 420]
    assert "background: #ffffff !important;" in popover_block
    assert "toggleAccountSummaryPopover" in js
    assert "renderAccountSummaryPopover" in js


def test_light_mode_typography_white_popups_and_zoom_hover(client):
    css = client.get("/styles.css").data.decode("utf-8")
    js = client.get("/app.js").data.decode("utf-8")

    # 1) 라이트모드 본문·보조 타이포그래피 색상 확인
    assert "--text-primary: #0f172a;" in css
    assert "--text-secondary: #334155;" in css
    assert "theme: 'outline'" in js

    # 2) 모달 및 모든 팝업창 테두리 유지 + 바탕색 흰색(#ffffff) 적용(범위 A) 확인
    modal_idx = css.index(".modal-card {")
    modal_block = css[modal_idx : modal_idx + 350]
    assert "background: #ffffff !important;" in modal_block
    assert "border: 1.5px solid var(--border-strong);" in modal_block

    # 3) 위로 올라가는 호버 효과(translateY) 완전 제거 및 부드러운 GPU 합성 scale Zoom 확인
    assert "translateY" not in css
    assert "transition: all" not in css
    assert "--ease-smooth-zoom:" in css
    assert "--dur-card-zoom:" in css
    assert "--dur-poster-zoom:" in css
    assert "--dur-ui-zoom:" in css
    assert "will-change: transform;" in css
    assert "backface-visibility: hidden;" in css
    assert "transform: scale(1.025);" in css
    assert "transform: scale(1.05);" in css


def test_main_horizontal_slider_and_2s_autoplay(client):
    html = client.get("/").data.decode("utf-8")
    css = client.get("/styles.css").data.decode("utf-8")
    js = client.get("/app.js").data.decode("utf-8")

    # 1) [슬라이드 1] 개봉예정작 1장 단독 롤링 -> [슬라이드 2] OTT 인기순위 -> [하단] 맞춤 추천 3단 배치 및 양옆 중앙 화살표 확인
    up_sec_idx = html.index('id="upcomingSingleSliderSection"')
    up_prev_idx = html.index('id="upcomingPrevBtn" class="slider-overlay-arrow prev"')
    up_track_idx = html.index('id="upcomingSingleTrack"')
    up_next_idx = html.index('id="upcomingNextBtn" class="slider-overlay-arrow next"')

    ott_sec_idx = html.index('id="mainSliderSection"')
    ott_prev_idx = html.index('id="sliderPrevBtn" class="slider-overlay-arrow prev"')
    ott_track_idx = html.index('id="mainSliderTrack"')
    ott_next_idx = html.index('id="sliderNextBtn" class="slider-overlay-arrow next"')

    rec_wrap_idx = html.index('id="recommendControlsWrap"')
    movie_grid_idx = html.index('id="movieContainer"')

    assert up_sec_idx < up_prev_idx < up_track_idx < up_next_idx < ott_sec_idx
    assert ott_sec_idx < ott_prev_idx < ott_track_idx < ott_next_idx < rec_wrap_idx < movie_grid_idx
    assert "slider-arrows-pair" not in html

    # 2) 세로로 긴 투명 직사각형 화살표 영역 + 각진(miter/square) 두꺼운 SVG 화살표 + 개봉일/제목 2배 확대 + 무테두리 넓은 자간 1/N 카운터 확인
    assert 'id="upcomingDotsWrap"' not in html
    assert 'id="upcomingIndexCounter" class="hero-overlay-counter"' in html
    assert 'stroke-width="4"' in html
    assert 'stroke-linejoin="miter"' in html
    assert 'stroke-linecap="square"' in html
    assert 'points="14.75 21.53 9.25 12 14.75 2.47"' in html
    assert 'points="9.25 21.53 14.75 12 9.25 2.47"' in html
    assert 'class="arrow-chevron-svg"' in html

    arrow_idx = css.index(".slider-overlay-arrow {")
    arrow_block = css[arrow_idx : arrow_idx + 420]
    assert "height: 100%;" in arrow_block
    assert "border-radius: 0;" in arrow_block
    assert "background: transparent !important;" in arrow_block
    assert ".single-upcoming-slide:hover .hero-slide-img" not in css

    date_idx = css.index(".hero-overlay-date {")
    assert "font-size: 0.88rem;" in css[date_idx : date_idx + 200]
    title_idx = css.index(".hero-overlay-title {")
    title_block = css[title_idx : title_idx + 300]
    assert "font-size: 3.3rem;" in title_block
    assert "white-space: normal;" in title_block
    assert "word-break: keep-all;" in title_block
    assert "white-space: nowrap;" not in title_block

    slider_title_idx = css.index(".slider-movie-title {")
    slider_title_block = css[slider_title_idx : slider_title_idx + 260]
    assert "white-space: normal;" in slider_title_block
    assert "white-space: nowrap;" not in slider_title_block
    counter_idx = css.index(".hero-overlay-counter {")
    counter_block = css[counter_idx : counter_idx + 380]
    assert "border: 0;" in counter_block
    assert "letter-spacing: 0.22em;" in counter_block

    assert ".upcoming-hero-slider {" in css
    assert ".hero-slide-img {" in css
    assert "object-fit: cover;" in css
    assert ".hero-slide-overlay {" in css
    assert ".hero-overlay-title {" in css
    assert ".hero-overlay-date {" in css
    assert ".hero-overlay-counter {" in css
    assert ".single-upcoming-slide {" in css
    assert "flex: 0 0 100%;" in css
    assert ".main-slider-track {" in css
    assert "scroll-snap-type: x mandatory;" in css

    # 4) 최상단 헤더 간소화(보고싶은영화·시청완료 버튼, 아이콘, 테두리 제거) + 슬라이드 무테두리 + 슬라이드 세로폭 40% 확장(602px) 확인
    header_idx = html.index('<header class="top-header">')
    header_end_idx = html.index("</header>", header_idx)
    header_block = html[header_idx:header_end_idx]
    assert 'id="openWishlistModalBtn"' not in header_block
    assert 'id="watchedModalBtn"' not in header_block
    assert "<svg" not in header_block

    top_hdr_css_idx = css.index(".top-header {")
    assert "border: 0;" in css[top_hdr_css_idx : top_hdr_css_idx + 280]

    hero_css_idx = css.index(".upcoming-hero-slider {")
    assert "border: 0;" in css[hero_css_idx : hero_css_idx + 240]
    main_slider_css_idx = css.index(".main-slider-section {")
    assert "border: 0;" in css[main_slider_css_idx : main_slider_css_idx + 220]
    viewport_css_idx = css.index(".single-slider-viewport {")
    assert "height: 602px;" in css[viewport_css_idx : viewport_css_idx + 180]

    # 3) 두 슬라이드 각각 무조건 기본 활성화되는 2초(2000ms) 오토플레이·1/20 숫자 카운터·1장 단위 translate3d 롤링 확인
    assert "const SLIDER_AUTOPLAY_MS = 2000;" in js
    assert "upcomingAutoplayEnabled: true," in js
    assert "sliderAutoplayEnabled: true," in js
    assert "`${state.upcomingIndex + 1}/${total}`" in js
    assert "limit: '20'" in js
    assert "buildUpcomingHeroImageHtml" in js
    assert "hero-overlay-title" in js
    assert "hero-overlay-date" in js
    assert "renderUpcomingSingleSlides" in js
    assert "stepUpcomingSlide" in js
    assert "restartUpcomingAutoplayTimer" in js
    assert "translate3d(-" in js
    assert "renderSliderMovies" in js
    assert "stepMainSlider" in js
    assert "restartSliderAutoplayTimer" in js


def test_music_tracks_db_catalog_and_platform_links(client):
    import db
    import music_client

    artist_a, title_a = music_client.parse_video_music_title(
        "[MV] IU(아이유) - Love wins all (Official Video)",
        channel_title="이지금 [IU Official]",
    )
    assert "IU" in artist_a
    assert title_a == "Love wins all"

    links = music_client.build_platform_links("Love wins all", "아이유")
    platform_ids = [p["id"] for p in links]
    assert platform_ids == [
        "melon",
        "genie",
        "flo",
        "bugs",
        "vibe",
        "youtube_music",
        "spotify",
        "apple_music",
    ]
    url_by_id = {p["id"]: p["url"] for p in links}
    assert url_by_id["melon"].startswith("https://www.melon.com/search/total/index.htm?q=")
    assert url_by_id["genie"].startswith("https://www.genie.co.kr/search/searchMain?query=")
    assert url_by_id["flo"].startswith("https://www.music-flo.com/search/all?keyword=")
    assert url_by_id["bugs"].startswith("https://music.bugs.co.kr/search/integrated?q=")
    assert url_by_id["vibe"].startswith("https://vibe.naver.com/search?query=")
    assert url_by_id["youtube_music"].startswith("https://music.youtube.com/search?q=")
    assert url_by_id["spotify"].startswith("https://open.spotify.com/search/")
    assert url_by_id["apple_music"].startswith("https://music.apple.com/kr/search?term=")
    vibe_entry = next(p for p in links if p["id"] == "vibe")
    assert "2026-12-31" in (vibe_entry["note"] or "")

    sample_tracks = [
        {
            "track_key": "itunes_1001",
            "title": "Love wins all",
            "artist_name": "아이유 (IU)",
            "album_name": "The Winning",
            "release_year": 2024,
            "release_date": "2024-01-24",
            "genre": "K-Pop",
            "duration_ms": 271000,
            "itunes_track_id": "1001",
            "youtube_video_id": "JleoAppaxi0",
            "artwork_remote_url": "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/test/300x300bb.jpg",
            "artwork_filename": "it_1001.jpg",
            "source_provider": "youtube_kr",
            "metadata_enriched": 1,
        },
        {
            "track_key": "itunes_1002",
            "title": "Love is Blind",
            "artist_name": "CODE KUNST & Jung Kook",
            "album_name": "Prankstar",
            "release_year": 2026,
            "release_date": "2026-12-01",
            "genre": "Hip-Hop/Rap",
            "duration_ms": 212000,
            "itunes_track_id": "1002",
            "youtube_video_id": "AbCdEf12345",
            "artwork_remote_url": "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/test2/300x300bb.jpg",
            "artwork_filename": "it_1002.jpg",
            "source_provider": "youtube_kr",
            "metadata_enriched": 1,
        },
    ]
    assert db.upsert_music_tracks(sample_tracks) == 2
    assert db.replace_music_chart_entries("kr_popular", ["itunes_1002", "itunes_1001"]) == 2

    res_chart = client.get("/api/music/charts?chart=kr_popular&limit=20")
    assert res_chart.status_code == 200
    cdata = res_chart.get_json()
    assert cdata["cached"] is True
    assert cdata["count"] == 2
    assert cdata["items"][0]["rank"] == 1
    assert cdata["items"][0]["title"] == "Love is Blind"
    assert cdata["items"][0]["album_name"] == "Prankstar"
    assert cdata["items"][0]["release_year"] == 2026
    assert cdata["items"][0]["artwork_cache_url"] == "/api/media/music/it_1002.jpg"
    assert len(cdata["items"][0]["platform_links"]) == 8
    assert cdata["catalog_stats"]["total_tracks"] == 2
    assert cdata["catalog_stats"]["total_albums"] == 2

    res_cat = client.get("/api/music/tracks?q=아이유&year=2024")
    assert res_cat.status_code == 200
    kdata = res_cat.get_json()
    assert kdata["total"] == 1
    assert kdata["items"][0]["album_name"] == "The Winning"
    assert kdata["items"][0]["release_year"] == 2024


def test_music_track_on_demand_video_resolution(client, monkeypatch):
    import db
    import music_client

    db.upsert_music_tracks(
        [
            {
                "track_key": "itunes_999111",
                "title": "Die With A Smile",
                "artist_name": "Lady Gaga & Bruno Mars",
                "album_name": "Die With A Smile - Single",
                "release_year": 2024,
                "release_date": "2024-08-16",
                "genre": "Pop",
                "itunes_track_id": "999111",
                "youtube_video_id": None,
                "source_provider": "itunes_us",
                "metadata_enriched": 1,
            }
        ]
    )

    calls = {"n": 0}

    def fake_search_yt(query, max_results=1, official_only=False):
        calls["n"] += 1
        return [{"id": "kPa7bsKwL-c", "title": "Lady Gaga, Bruno Mars - Die With A Smile"}]

    monkeypatch.setattr(music_client, "search_youtube", fake_search_yt)

    r1 = client.get("/api/music/tracks/itunes_999111/video")
    assert r1.status_code == 200
    d1 = r1.get_json()
    assert d1["youtube_video_id"] == "kPa7bsKwL-c"
    assert d1["cached"] is False
    assert calls["n"] == 1

    r2 = client.get("/api/music/tracks/itunes_999111/video")
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert d2["youtube_video_id"] == "kPa7bsKwL-c"
    assert d2["cached"] is True
    assert calls["n"] == 1


def test_music_album_full_tracklist_sync_and_db_accumulation(client, monkeypatch):
    import db
    import music_client

    db.upsert_music_tracks(
        [
            {
                "track_key": "itunes_6841269754",
                "title": "Love is Blind",
                "artist_name": "CODE KUNST & Jung Kook",
                "album_name": "Prankstar",
                "itunes_track_id": "6841269754",
                "itunes_collection_id": "6841269747",
                "release_year": 2026,
                "release_date": "2026-12-03",
                "genre": "K-Pop",
                "youtube_video_id": "AbCdEf12345",
                "source_provider": "youtube_kr",
                "metadata_enriched": 1,
            }
        ]
    )

    lookup_calls = {"n": 0}

    def fake_fetch_album(cid, preferred_country="US", clicked_track=None):
        lookup_calls["n"] += 1
        assert cid == "6841269747"
        alb = {
            "album_key": "itunes_alb_6841269747",
            "itunes_collection_id": "6841269747",
            "album_name": "Prankstar",
            "artist_name": "CODE KUNST",
            "release_year": 2026,
            "release_date": "2026-12-03",
            "genre": "K-Pop",
            "track_count": 4,
            "total_duration_ms": 626000,
            "artwork_remote_url": "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/prank/600x600bb.jpg",
            "artwork_filename": "alb_6841269747.jpg",
            "apple_album_url": "https://music.apple.com/kr/album/6841269747",
            "copyright": "℗ 2026 AOMG",
            "tracks_synced": 1,
        }
        trks = [
            {
                "track_key": "itunes_6841269750",
                "title": "Pls",
                "artist_name": "CODE KUNST",
                "album_name": "Prankstar",
                "album_key": "itunes_alb_6841269747",
                "itunes_collection_id": "6841269747",
                "track_number": 1,
                "disc_number": 1,
                "release_year": 2026,
                "release_date": "2026-12-03",
                "genre": "K-Pop",
                "duration_ms": 22000,
                "itunes_track_id": "6841269750",
                "youtube_video_id": None,
                "preview_url": "https://audio-ssl.itunes.apple.com/pls.m4a",
                "source_provider": "itunes_album_us",
                "metadata_enriched": 1,
            },
            {
                "track_key": "itunes_6841269752",
                "title": "Prankstar",
                "artist_name": "CODE KUNST & DPR IAN",
                "album_name": "Prankstar",
                "album_key": "itunes_alb_6841269747",
                "itunes_collection_id": "6841269747",
                "track_number": 2,
                "disc_number": 1,
                "release_year": 2026,
                "release_date": "2026-12-03",
                "genre": "K-Pop",
                "duration_ms": 238000,
                "itunes_track_id": "6841269752",
                "youtube_video_id": None,
                "preview_url": "https://audio-ssl.itunes.apple.com/prankstar.m4a",
                "source_provider": "itunes_album_us",
                "metadata_enriched": 1,
            },
            {
                "track_key": "itunes_6841269754",
                "title": "Love is Blind",
                "artist_name": "CODE KUNST & Jung Kook",
                "album_name": "Prankstar",
                "album_key": "itunes_alb_6841269747",
                "itunes_collection_id": "6841269747",
                "track_number": 3,
                "disc_number": 1,
                "release_year": 2026,
                "release_date": "2026-12-03",
                "genre": "K-Pop",
                "duration_ms": 198000,
                "itunes_track_id": "6841269754",
                "youtube_video_id": clicked_track.get("youtube_video_id") if clicked_track else None,
                "preview_url": "https://audio-ssl.itunes.apple.com/loveisblind.m4a",
                "source_provider": "itunes_album_us",
                "metadata_enriched": 1,
            },
            {
                "track_key": "itunes_6841269756",
                "title": "Kaylee",
                "artist_name": "CODE KUNST & DIMO REX",
                "album_name": "Prankstar",
                "album_key": "itunes_alb_6841269747",
                "itunes_collection_id": "6841269747",
                "track_number": 4,
                "disc_number": 1,
                "release_year": 2026,
                "release_date": "2026-12-03",
                "genre": "K-Pop",
                "duration_ms": 168000,
                "itunes_track_id": "6841269756",
                "youtube_video_id": None,
                "preview_url": "https://audio-ssl.itunes.apple.com/kaylee.m4a",
                "source_provider": "itunes_album_us",
                "metadata_enriched": 1,
            },
        ]
        return alb, trks

    monkeypatch.setattr(music_client, "fetch_itunes_album_by_collection_id", fake_fetch_album)

    r1 = client.get("/api/music/tracks/itunes_6841269754/album")
    assert r1.status_code == 200
    d1 = r1.get_json()
    assert d1["cached"] is False
    assert lookup_calls["n"] == 1
    assert d1["selected_track_key"] == "itunes_6841269754"
    assert d1["album"]["album_name"] == "Prankstar"
    assert d1["album"]["track_count"] == 4
    assert d1["album"]["album_type"] in ("ep", "studio", "single", "ost")
    assert d1["album"]["album_type_label"] in ("EP · 미니앨범", "정규앨범", "싱글", "OST")
    assert len(d1["tracks"]) == 4
    assert [t["track_number"] for t in d1["tracks"]] == [1, 2, 3, 4]
    trk3 = d1["tracks"][2]
    assert trk3["title"] == "Love is Blind"
    assert trk3["youtube_video_id"] == "AbCdEf12345"
    assert trk3["duration_label"] == "3:18"
    assert len(trk3["platform_links"]) == 8
    # 앨범 1회 클릭으로 수록곡 4곡 전체가 music_tracks 데이터셋에 축적됨
    assert d1["catalog_stats"]["total_tracks"] == 4

    # 2회차 클릭 시 외부 API 호출 0회로 DB 캐시 즉시 응답
    r2 = client.get("/api/music/tracks/itunes_6841269754/album")
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert d2["cached"] is True
    assert lookup_calls["n"] == 1
    assert len(d2["tracks"]) == 4


def test_youtube_music_dynamic_chart_count_and_subgenre_display(client):
    import db
    import music_client

    # 1) 상위 장르(K-Pop) + 세부 장르(힙합/랩, 일렉트로닉 등) 함께 표기 및 영문 토픽 매핑 검증
    subs = music_client.map_raw_tags_to_ko_subgenres(
        [
            "https://en.wikipedia.org/wiki/Hip_hop_music",
            "https://en.wikipedia.org/wiki/Electronic_music",
            "https://en.wikipedia.org/wiki/Music_of_Asia",
        ]
    )
    assert subs == ["힙합/랩", "일렉트로닉"]
    assert music_client.build_genre_display("K-Pop", subs) == "K-Pop · 힙합/랩 · 일렉트로닉"
    assert music_client.build_genre_display("Pop", ["일렉트로닉", "팝"]) == "Pop · 일렉트로닉"
    assert music_client.parse_iso8601_duration_ms("PT3M18S") == 198000
    assert music_client.classify_album_release_type("Parallel Night - Single", track_count=1) == ("single", "싱글")
    assert music_client.classify_album_release_type("LOVE CATCHER - EP", track_count=5) == ("ep", "EP · 미니앨범")
    assert music_client.classify_album_release_type("Prankstar", track_count=14, total_duration_ms=2456000) == ("studio", "정규앨범")
    assert music_client.classify_album_release_type("LEMONADE - The 2nd Album", track_count=10) == ("studio", "정규앨범")
    assert music_client.classify_album_release_type("어벤져스: 둠스데이 OST", track_count=12, genre="Soundtrack") == ("ost", "OST")

    # 1-b) 한국곡 한글 우선(미존재 시 영문 폴백) + 한·영 병기('악뮤 - 손님 | (AKMU) - (The Guest)') 및 해외곡 미적용 검증
    bi_kr = music_client.resolve_korean_first_bilingual_fields(
        en_title="The Guest",
        en_artist="AKMU",
        en_album="The Guest - Single",
        en_genre="Korean Rock",
        kr_title="손님",
        kr_artist="악뮤",
        kr_album="손님 - Single",
        kr_genre="한국 록",
    )
    assert bi_kr["is_korean"] == 1
    assert bi_kr["title"] == "손님"
    assert bi_kr["title_en"] == "The Guest"
    assert bi_kr["artist_name"] == "악뮤"
    assert bi_kr["artist_name_en"] == "AKMU"
    assert bi_kr["genre"] == "한국 록"
    disp_kr = music_client.build_bilingual_track_display(
        bi_kr["title"], bi_kr["artist_name"], bi_kr["title_en"], bi_kr["artist_name_en"], is_korean=True
    )
    assert disp_kr["display_headline"] == "악뮤 - 손님 | AKMU - The Guest"

    disp_illit_ep = music_client.build_bilingual_track_display(
        music_client.clean_album_display_name("BREAK EVEN - EP"),
        "아일릿",
        music_client.clean_album_display_name("BREAK EVEN - EP"),
        "ILLIT",
        is_korean=True,
    )
    assert disp_illit_ep["display_headline"] == "아일릿 - BREAK EVEN | ILLIT - BREAK EVEN"
    assert music_client.clean_album_display_name("꿈꾸던 어른이 되었나요? - Single") == "꿈꾸던 어른이 되었나요?"

    # KR 스토어 미등록 한국곡은 영문으로 정상 폴백
    bi_fallback = music_client.resolve_korean_first_bilingual_fields(
        en_title="KISS N TELL",
        en_artist="aespa",
        en_album="KISS N TELL - EP",
        en_genre="K-Pop",
    )
    assert bi_fallback["is_korean"] == 1
    assert bi_fallback["title"] == "KISS N TELL"
    assert bi_fallback["artist_name"] == "aespa"
    disp_fb = music_client.build_bilingual_track_display(
        bi_fallback["title"], bi_fallback["artist_name"], bi_fallback["title_en"], bi_fallback["artist_name_en"], is_korean=True
    )
    assert disp_fb["display_headline"] == "aespa - KISS N TELL"

    # KR 스토어 제목에 영문 괄호가 이미 붙어 있는 경우('백화요란 (Inside Out)') 중복 없이 분리
    bi_embedded = music_client.resolve_korean_first_bilingual_fields(
        en_title="Inside Out",
        en_artist="RESCENE",
        en_genre="K-Pop",
        kr_title="백화요란 (Inside Out)",
        kr_artist="리센느",
    )
    disp_emb = music_client.build_bilingual_track_display(
        bi_embedded["title"], bi_embedded["artist_name"], bi_embedded["title_en"], bi_embedded["artist_name_en"], is_korean=True
    )
    assert disp_emb["display_headline"] == "리센느 - 백화요란 | RESCENE - Inside Out"

    # 해외 팝 및 J-Pop 등 비한국곡은 한글 음차나 병기를 적용하지 않음
    bi_foreign = music_client.resolve_korean_first_bilingual_fields(
        en_title="Melt ice cream",
        en_artist="TRAP CHICK",
        en_genre="J-Pop",
        kr_title="Melt ice cream",
        kr_artist="트랩칙",
        kr_genre="J-Pop",
    )
    assert bi_foreign["is_korean"] == 0
    assert bi_foreign["artist_name"] == "TRAP CHICK"
    disp_for = music_client.build_bilingual_track_display(
        bi_foreign["title"], bi_foreign["artist_name"], bi_foreign["title_en"], bi_foreign["artist_name_en"], is_korean=False
    )
    assert disp_for["display_headline"] == "TRAP CHICK - Melt ice cream"

    # 1-c) 음원 권리(℗)·유통 문구 중복 연도 정리 및 앨범 타이틀 한·영 분리·보강 검증
    cp1 = music_client.normalize_music_copyright_info(
        "℗ 2026 2026 글로리웨이브 사운드 under licence to Vlending Corporation"
    )
    assert cp1["year"] == "2026"
    assert cp1["holder"] == "글로리웨이브 사운드"
    assert cp1["distributor"] == "Vlending Corporation"
    assert cp1["display"] == "음원 권리(℗) 2026 글로리웨이브 사운드 · 유통: Vlending Corporation"

    cp2 = music_client.normalize_music_copyright_info("℗ HNS HQ,under license to Kakao Entertainment")
    assert cp2["display"] == "음원 권리(℗) HNS HQ · 유통: Kakao Entertainment"

    ko_alb, en_alb = music_client.split_bilingual_album_name(
        "Merry Christmas ahead (feat.Chundung) (미리 메리 크리스마스 (feat.천둥 of MBLAQ)) - Single"
    )
    assert ko_alb == "미리 메리 크리스마스 (feat.천둥 of MBLAQ) - Single"
    assert en_alb == "Merry Christmas ahead (feat.Chundung) - Single"

    ser_alb = music_client.serialize_music_album(
        {
            "album_key": "itunes_alb_6781521706",
            "itunes_collection_id": "6781521706",
            "album_name": "The Adult I Dreamed Of - Single",
            "album_name_en": "The Adult I Dreamed Of - Single",
            "artist_name": "머무르",
            "artist_name_en": "MEOMURU",
            "is_korean": 1,
            "genre": "록",
            "track_count": 1,
            "copyright": "℗ 2026 2026 글로리웨이브 사운드 under licence to Vlending Corporation",
        },
        [
            {
                "track_key": "itunes_6781521710",
                "title": "꿈꾸던 어른이 되었나요?",
                "title_en": "The Adult I Dreamed Of",
                "artist_name": "머무르",
                "artist_name_en": "MEOMURU",
                "album_name": "꿈꾸던 어른이 되었나요? - Single",
                "album_name_en": "The Adult I Dreamed Of - Single",
                "is_korean": 1,
                "genre": "록",
                "track_number": 1,
                "source_provider": "ytmusic_kr",
            }
        ],
    )
    assert ser_alb["album_type"] == "single"
    assert ser_alb["album_type_label"] == "싱글"
    assert ser_alb["album_name"] == "꿈꾸던 어른이 되었나요?"
    assert ser_alb["album_name_en"] == "The Adult I Dreamed Of"
    assert ser_alb["display_headline"] == "머무르 - 꿈꾸던 어른이 되었나요? | MEOMURU - The Adult I Dreamed Of"
    assert ser_alb["copyright_display"] == "음원 권리(℗) 2026 글로리웨이브 사운드 · 유통: Vlending Corporation"

    # 2) 고정 20곡이 아니라 차트 원본 곡수(예: 57곡) 그대로 유동 노출되는지 검증
    dynamic_tracks = []
    ordered_keys = []
    for i in range(1, 58):
        tkey = f"yt_dyn_{i:03d}"
        ordered_keys.append(tkey)
        dynamic_tracks.append(
            {
                "track_key": tkey,
                "title": f"Dynamic Track {i}",
                "artist_name": f"Artist {i}",
                "album_name": f"Album {i}",
                "release_year": 2026,
                "genre": "K-Pop",
                "subgenres": ["힙합/랩", "R&B"] if i % 2 == 1 else ["발라드", "싱어송라이터"],
                "duration_ms": 205000,
                "youtube_video_id": f"vid{i:08d}",
                "audio_youtube_id": f"aud{i:08d}",
                "source_provider": "ytmusic_kr",
                "metadata_enriched": 1,
            }
        )
    db.upsert_music_tracks(dynamic_tracks)
    db.replace_music_chart_entries("kr_ytm_songs", ordered_keys)

    # limit 미지정 호출 시 20개로 잘리지 않고 57곡 전체가 그대로 반환됨
    res = client.get("/api/music/charts?chart=kr_ytm_songs")
    assert res.status_code == 200
    payload = res.get_json()
    assert payload["count"] == 57
    assert len(payload["items"]) == 57
    assert payload["items"][0]["genre_display"] == "K-Pop · 힙합/랩 · R&B"
    assert payload["items"][1]["genre_display"] == "K-Pop · 발라드 · 싱어송라이터"
    assert payload["items"][0]["play_youtube_id"] == "aud00000001"
    assert payload["items"][0]["youtube_music_url"] == "https://music.youtube.com/watch?v=aud00000001"

    # 세부 장르 키워드 및 한·영 병기 키워드로도 누적 음원 카탈로그 검색이 동작하는지 검증
    rcat = client.get("/api/music/tracks?q=싱어송라이터")
    assert rcat.status_code == 200
    assert rcat.get_json()["total"] == 28

    db.upsert_music_tracks(
        [
            {
                "track_key": "itunes_6839971217",
                "title": "손님",
                "title_en": "The Guest",
                "artist_name": "악뮤",
                "artist_name_en": "AKMU",
                "album_name": "손님 - Single",
                "album_name_en": "The Guest - Single",
                "is_korean": 1,
                "release_year": 2026,
                "genre": "한국 록",
                "source_provider": "ytmusic_kr",
                "metadata_enriched": 1,
            }
        ]
    )
    for q_kw in ("악뮤", "AKMU", "손님", "The Guest"):
        rq = client.get(f"/api/music/tracks?q={q_kw}")
        assert rq.status_code == 200
        q_items = rq.get_json()["items"]
        assert any(it["track_key"] == "itunes_6839971217" and it["display_headline"] == "악뮤 - 손님 | AKMU - The Guest" for it in q_items)


def test_music_chart_ui_and_icon_only_shortcuts(client):
    # 1) 영화 메인 페이지(index.html): 최상단 헤더 바로 아래(위치 1)에 영화/음악 탭 바가 있고 음악 섹션은 분리되어 제거됨
    res_index = client.get("/")
    assert res_index.status_code == 200
    index_html = res_index.get_data(as_text=True)

    assert "./styles.css?v=34" in index_html
    assert "./app.js?v=34" in index_html
    assert "<h1>제 취미는 영화감상입니다. <small>라고 꺼드럭대기</small></h1>" in index_html
    assert 'id="primaryDomainNav"' in index_html
    assert 'id="navTabMovieLink" href="./index.html" class="domain-tab-link active"' in index_html
    assert 'id="navTabMusicLink" href="./music.html" class="domain-tab-link"' in index_html
    assert 'id="musicChartSection"' not in index_html
    assert 'id="musicCatalogModal"' not in index_html
    assert 'id="musicAlbumModal"' not in index_html

    idx_header_end = index_html.index("</header>")
    idx_domain_nav = index_html.index('id="primaryDomainNav"')
    idx_first_slider = index_html.index('id="upcomingSingleSliderSection"')
    assert idx_header_end < idx_domain_nav < idx_first_slider

    # 2) 별도 음악 전용 페이지(music.html 및 /music): 동일 최상단 타이틀 유지 + 위치 1 탭 바 + 음악 순위/데이터셋/앨범 전곡 모달 구성
    for path in ("/music.html", "/music"):
        res_music = client.get(path)
        assert res_music.status_code == 200
        music_html = res_music.get_data(as_text=True)

        assert "./styles.css?v=34" in music_html
        assert "./app.js?v=34" in music_html
        assert '<path d="M4 20c0-3.87 3.58-7 8-7s8 3.13 8 7H4z"></path>' in music_html
        assert "https://www.youtube.com/iframe_api" not in music_html
        assert "<h1>제 취미는 음악감상입니다. <small>라고 꺼드럭대기</small></h1>" in music_html
        assert 'id="primaryDomainNav"' in music_html
        assert 'id="navTabMovieLink" href="./index.html" class="domain-tab-link"' in music_html
        assert 'id="navTabMusicLink" href="./music.html" class="domain-tab-link active"' in music_html
        assert 'id="musicChartSection"' in music_html
        assert 'id="musicChartTabs"' in music_html
        assert 'id="musicChartGrid"' in music_html
        assert 'id="musicCatalogModal"' in music_html
        assert 'id="musicAlbumModal"' in music_html
        assert 'id="musicAlbumModalBody"' in music_html
        assert 'id="exportMusicCsvBtn"' in music_html
        assert 'id="exportMusicJsonBtn"' in music_html
        assert 'id="upcomingSingleSliderSection"' not in music_html
        assert 'id="mainSliderSection"' not in music_html
        assert 'id="movieContainer"' not in music_html

        m_header_end = music_html.index("</header>")
        m_domain_nav = music_html.index('id="primaryDomainNav"')
        m_music_sec = music_html.index('id="musicChartSection"')
        assert m_header_end < m_domain_nav < m_music_sec

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(base_dir, "docs", "styles.css"), encoding="utf-8") as f:
        css = f.read()
    with open(os.path.join(base_dir, "docs", "app.js"), encoding="utf-8") as f:
        js = f.read()

    assert ".domain-tab-nav {" in css
    assert ".domain-tab-link.active {" in css
    assert ".album-track-item.playing {" in css
    # 방식 B 흰색 세부 모달 유지 + 배치 2 상하 1단 전체 곡 목록 펼침(이중 스크롤 max-height 38vh 제거) 검증
    alb_card_idx = css.index(".modal-card.album-modal-card {")
    alb_card_block = css[alb_card_idx : alb_card_idx + 240]
    assert "max-height: none;" in alb_card_block
    assert "overflow: visible;" in alb_card_block
    trk_list_idx = css.index(".album-tracklist {")
    trk_list_block = css[trk_list_idx : trk_list_idx + 200]
    assert "max-height: none;" in trk_list_block
    assert "overflow: visible;" in trk_list_block
    assert "max-height: 38vh;" not in css
    assert "syncDomainNavLinks" in js
    assert "openMusicAlbumModal" in js
    assert "activateAlbumTrackPlayback" in js
    assert "stepAlbumTrack" in js
    assert ".ytm-player-bar" not in css
    assert ".album-player-topbar {" in css
    assert ".album-mode-switch {" in css
    vid_wrap_idx = css.index(".album-video-wrap {")
    vid_wrap_block = css[vid_wrap_idx : vid_wrap_idx + 260]
    assert "width: 100%;" in vid_wrap_block
    assert "aspect-ratio: 16 / 9;" in vid_wrap_block
    assert "height: auto;" in vid_wrap_block
    assert "max-height: none;" in vid_wrap_block
    assert "max-height: 290px;" not in css
    vid_iframe_idx = css.index(".album-video-wrap iframe {")
    vid_iframe_block = css[vid_iframe_idx : vid_iframe_idx + 180]
    assert "position: absolute;" in vid_iframe_block
    assert "inset: 0;" in vid_iframe_block
    assert "width: 100%;" in vid_iframe_block
    assert "height: 100%;" in vid_iframe_block
    assert "albumPlayMode: 'video'" in js
    assert 'id="albumVideoIframe"' in js
    assert "js-album-play-mode" in js
    assert "prefer_audio=false" in js
    assert "genre_display" in js
    # 곡 목록 1줄에 1곡씩 단일 열 배치 및 세부 페이지 장르 옆 음반 유형(싱글/EP/정규앨범/OST) 배지 검증
    chart_grid_idx = css.index(".music-chart-grid {")
    chart_grid_block = css[chart_grid_idx : chart_grid_idx + 180]
    assert "grid-template-columns: minmax(0, 1fr);" in chart_grid_block
    assert "repeat(2, minmax(0, 1fr))" not in chart_grid_block
    assert "const leftCol =" not in js
    assert ".album-genre-badge {" in css
    assert ".album-release-type-badge {" in css
    assert ".album-release-type-badge.type-single {" in css
    assert ".album-release-type-badge.type-ep {" in css
    assert ".album-release-type-badge.type-studio {" in css
    assert ".album-release-type-badge.type-ost {" in css
    assert "resolveAlbumReleaseTypeBadge" in js
    assert "album-genre-badge" in js
    assert "album-release-type-badge" in js
    assert js.index('class="album-genre-badge"') < js.index('class="album-release-type-badge')
    assert ".music-bilingual-en {" in css
    assert "formatKoreanBilingualHeadlineHtml" in js
    assert "stripAlbumFormatSuffix" in js
    assert "formatMusicCopyrightText" in js
    assert " — 앨범 전체 목록 (" not in js
    assert "els.musicAlbumModalTitle.innerHTML = formatKoreanBilingualHeadlineHtml(alb);" in js
    # 앨범아트 상단 영역 서비스 아이콘 제거 + 수록곡 8대 아이콘 동일 명도(#cbd5e1/#ffffff) 통일 -> 호버 시 원래 색 복원 + 자막 비활성화 + 기본 순환 재생 검증
    assert "album-hero-platforms" not in js
    assert "buildAlbumHeaderPlatformIconsHtml" not in js
    assert ".album-hero-platforms" not in css
    trk_icon_rest_idx = css.index(".album-track-item .music-platform-icon-link:not(:hover):not(:focus-visible) {")
    trk_icon_rest_block = css[trk_icon_rest_idx : trk_icon_rest_idx + 220]
    assert "background-color: #cbd5e1;" in trk_icon_rest_block
    assert "color: #ffffff;" in trk_icon_rest_block
    assert "opacity: 0.72;" in trk_icon_rest_block
    assert "albumLoopEnabled: true" in js
    assert "handleAlbumTrackEnded" in js
    assert 'id="albumLoopToggleBtn"' in js
    assert "enablejsapi=1" in js
    assert "cc_load_policy=0" in js
    assert "iv_load_policy=3" in js
    assert "disableYouTubePlayerCaptions" in js
    assert "unloadModule('captions')" in js
    assert "unloadModule('cc')" in js
    assert "new window.YT.Player('albumVideoIframe'" in js

    for pf in ("melon", "genie", "flo", "bugs", "vibe", "youtube_music", "spotify", "apple_music"):
        assert f".music-platform-icon-link.pf-{pf}" in css
        assert f"{pf}:" in js

    # 바로가기가 텍스트 라벨 없이 순수 SVG 아이콘으로만 렌더링되는지 검증
    assert '>${svg}</a>`' in js
    assert 'aria-label="${escapeHtml(tooltip)}"' in js
