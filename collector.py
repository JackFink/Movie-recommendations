import os
import time
import logging
from datetime import date
from dotenv import load_dotenv

import db
import media_store
import music_client
from tmdb_api_client import (
    get_tmdb_api_key,
    get_genres,
    get_kr_ott_providers,
    get_popular_movies,
    get_kr_upcoming_movies,
    discover_kr_upcoming_theatrical,
    get_movie_kr_theatrical_info,
    discover_movies,
    get_movie_trailer,
)

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("data-collector")


def wait_for_db(max_retries=20, delay=2):
    for attempt in range(1, max_retries + 1):
        try:
            db.init_db()
            logger.info("데이터센터 DB 연결 및 스키마 초기화 완료")
            return True
        except Exception as exc:
            logger.warning("DB 연결 대기 중 (%s/%s): %s", attempt, max_retries, exc)
            time.sleep(delay)
    return False


def run_collection_cycle(seed_pages=5, prefetch_trailers_limit=55):
    if not get_tmdb_api_key():
        logger.warning("TMDB_API_KEY가 설정되지 않아 수집 주기를 건너뜁니다.")
        db.update_collector_status(0, "skipped_missing_tmdb_key")
        return 0

    today_iso = date.today().isoformat()

    genres = get_genres()
    if genres:
        db.upsert_genres(genres)
        logger.info("장르 %s건 동기화 완료", len(genres))

    # 1. 한국 주요 OTT 로고 동기화 및 로컬 파일 캐싱
    kr_providers = get_kr_ott_providers()
    if kr_providers:
        db.upsert_ott_provider_logos(kr_providers)
    for ott in db.fetch_ott_providers():
        if ott.get("logo_path"):
            media_store.get_or_cache_logo(ott["logo_path"].lstrip("/"))

    # 2. 전체 인기 영화 시드 수집
    total_movies = 0
    collected_ids = []
    for page in range(1, seed_pages + 1):
        movies = get_popular_movies(page=page)
        if not movies:
            break
        synced = db.upsert_movies(movies)
        total_movies += synced
        collected_ids.extend(m["id"] for m in movies if m.get("id"))
        time.sleep(0.1)

    # 3. 한국 7대 OTT 플랫폼별 실시간 인기 TOP 20 수집
    ott_synced_links = 0
    for ott in db.KR_MAJOR_OTTS:
        pid = ott["id"]
        discovered = discover_movies(
            with_watch_providers=[pid],
            watch_region="KR",
            watch_monetization="flatrate",
            taste_mode="popular",
            page=1,
        )
        results = discovered.get("results", [])
        if results:
            db.upsert_movies(results)
            linked = db.upsert_movie_ott_links(pid, results, start_rank=1)
            ott_synced_links += linked
            collected_ids.extend(m["id"] for m in results[:6] if m.get("id"))
        time.sleep(0.1)

    # 4. 대한민국 상영관 개봉예정작 수집 및 상세 극장 개봉일·관람등급 사전 캐싱
    upcoming_ids = []
    up_basic = get_kr_upcoming_movies(page=1)
    if up_basic:
        db.upsert_movies(up_basic)
        db.seed_preliminary_kr_dates(up_basic)
        upcoming_ids.extend(m["id"] for m in up_basic if m.get("id"))

    for smode in ("date", "popularity"):
        up_disc = discover_kr_upcoming_theatrical(sort_mode=smode, page=1).get("results", [])
        if up_disc:
            db.upsert_movies(up_disc)
            db.seed_preliminary_kr_dates(up_disc)
            upcoming_ids.extend(m["id"] for m in up_disc if m.get("id"))

    unique_upcoming = list(dict.fromkeys(upcoming_ids))
    existing_kr_map = db.get_kr_theatrical_map(unique_upcoming)
    kr_detail_fetched = 0
    for mid in unique_upcoming[:30]:
        if existing_kr_map.get(mid, {}).get("checked"):
            continue
        info = get_movie_kr_theatrical_info(mid, today_iso=today_iso)
        db.save_kr_theatrical_release(mid, info)
        kr_detail_fetched += 1
        time.sleep(0.08)

    # 개봉예정작도 예고편 사전 캐싱 우선순위에 포함
    priority_ids = list(dict.fromkeys(unique_upcoming[:20] + collected_ids))
    prefetched = 0
    for mid in priority_ids[:prefetch_trailers_limit]:
        cached = db.get_media_cache(mid)
        if cached and cached.get("trailer_checked"):
            continue
        trailer = get_movie_trailer(mid)
        db.save_trailer_cache(mid, trailer)
        prefetched += 1
        time.sleep(0.08)

    # 5. 국내·해외 공식 음악 순위 6종 수집 및 음원 메타데이터(곡·앨범·가수·연도) 축적
    music_synced = 0
    try:
        music_synced = music_client.sync_all_music_charts(limit=None, prefetch_artworks=True)
    except Exception as exc:
        logger.warning("음악 차트 동기화 중 예외 발생(무시하고 계속 진행): %s", exc)

    db.update_collector_status(total_movies, "ok")
    logger.info(
        "수집 완료: 인기 %s건, OTT 매핑 %s건, 한국 상영관 개봉일 신규 %s건, 예고편 신규 %s건, 음원 차트 %s건",
        total_movies,
        ott_synced_links,
        kr_detail_fetched,
        prefetched,
        music_synced,
    )
    return total_movies


def main():
    interval = int(os.getenv("COLLECT_INTERVAL_SECONDS", "21600"))
    seed_pages = int(os.getenv("INITIAL_SEED_PAGES", "5"))
    run_once = os.getenv("COLLECTOR_RUN_ONCE", "false").lower() == "true"

    if not wait_for_db():
        raise SystemExit("데이터센터 DB에 연결할 수 없어 수집기를 종료합니다.")

    while True:
        try:
            run_collection_cycle(seed_pages=seed_pages)
        except Exception as exc:
            logger.exception("수집 주기 실행 중 예외 발생: %s", exc)
            try:
                db.update_collector_status(0, f"error: {exc}")
            except Exception:
                pass
        if run_once:
            break
        logger.info("다음 데이터 수집까지 %s초 대기합니다.", interval)
        time.sleep(interval)


if __name__ == "__main__":
    main()
