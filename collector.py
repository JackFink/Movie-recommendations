import os
import time
import logging
from dotenv import load_dotenv

import db
from tmdb_api_client import (
    get_tmdb_api_key,
    get_genres,
    get_popular_movies,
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


def run_collection_cycle(seed_pages=5, prefetch_trailers_limit=30):
    if not get_tmdb_api_key():
        logger.warning("TMDB_API_KEY가 설정되지 않아 수집 주기를 건너뜁니다.")
        db.update_collector_status(0, "skipped_missing_tmdb_key")
        return 0

    genres = get_genres()
    if genres:
        db.upsert_genres(genres)
        logger.info("장르 %s건 동기화 완료", len(genres))

    total_movies = 0
    collected_ids = []
    for page in range(1, seed_pages + 1):
        movies = get_popular_movies(page=page)
        if not movies:
            break
        synced = db.upsert_movies(movies)
        total_movies += synced
        collected_ids.extend(m["id"] for m in movies if m.get("id"))
        time.sleep(0.15)

    # 상위 인기 영화에 대해 TMDB 공식 예고편 사전 캐싱 (YouTube 할당량 소모 0)
    prefetched = 0
    for mid in collected_ids[:prefetch_trailers_limit]:
        cached = db.get_media_cache(mid)
        if cached and cached.get("trailer_checked"):
            continue
        trailer = get_movie_trailer(mid)
        db.save_trailer_cache(mid, trailer)
        prefetched += 1
        time.sleep(0.1)

    db.update_collector_status(total_movies, "ok")
    logger.info("수집 완료: 인기 영화 %s건 적재, 신규 예고편 %s건 캐싱", total_movies, prefetched)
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
