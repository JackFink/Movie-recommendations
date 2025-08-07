import os
import requests
import json
from dotenv import load_dotenv # .env 파일에서 환경 변수 로드

load_dotenv() # 이 줄을 추가합니다.

# TMDB API 기본 URL
BASE_URL = "https://api.themoviedb.org/3"

# 환경 변수에서 API 키 가져오기
API_KEY = os.getenv("TMDB_API_KEY")

if not API_KEY:
    print("오류: 환경 변수 'TMDB_API_KEY'가 설정되지 않았습니다.")
    print("스크립트 실행 전에 '.env' 파일에 TMDB_API_KEY를 설정하거나, 환경 변수를 직접 설정해주세요.")
    exit()

def get_genres():
    """TMDB에서 영화 장르 목록을 가져옵니다."""
    endpoint = f"{BASE_URL}/genre/movie/list"
    params = {
        "api_key": API_KEY,
        "language": "ko-KR" # 한국어 장르명
    }
    try:
        response = requests.get(endpoint, params=params)
        response.raise_for_status() # HTTP 오류 발생 시 예외 발생
        data = response.json()
        return data.get("genres", [])
    except requests.exceptions.RequestException as e:
        print(f"장르 목록을 가져오는 중 오류 발생: {e}")
        return None

def get_popular_movies(page=1, language="ko-KR"):
    """TMDB에서 인기 영화 목록을 가져옵니다."""
    endpoint = f"{BASE_URL}/movie/popular"
    params = {
        "api_key": API_KEY,
        "language": language,
        "page": page
    }
    try:
        response = requests.get(endpoint, params=params)
        response.raise_for_status() # HTTP 오류 발생 시 예외 발생
        data = response.json()
        return data.get("results", [])
    except requests.exceptions.RequestException as e:
        print(f"인기 영화 목록을 가져오는 중 오류 발생: {e}")
        return None

# YouTube API 기본 URL
YOUTUBE_BASE_URL = "https://www.googleapis.com/youtube/v3"

# 환경 변수에서 YouTube API 키 가져오기
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY")

if not YOUTUBE_API_KEY:
    print("경고: 환경 변수 'YOUTUBE_API_KEY'가 설정되지 않았습니다. YouTube 기능이 제한될 수 있습니다.")

def search_youtube(query, max_results=1, official_only=False):
    """YouTube에서 비디오를 검색하고 비디오 ID를 반환합니다."""
    if not YOUTUBE_API_KEY:
        return []

    endpoint = f"{YOUTUBE_BASE_URL}/search"
    params = {
        "key": YOUTUBE_API_KEY,
        "q": query,
        "part": "snippet",
        "type": "video",
        "maxResults": max_results,
        "videoEmbeddable": "true" # 임베드 가능한 영상만 검색
    }
    try:
        response = requests.get(endpoint, params=params)
        response.raise_for_status()
        data = response.json()
        video_ids = []
        for item in data.get("items", []):
            channel_title = item["snippet"]["channelTitle"]
            # official_only가 True일 경우, 채널 이름에 특정 키워드가 포함된 경우만 추가
            if official_only:
                if any(keyword in channel_title for keyword in ["Official", "OST", "Soundtrack", "VEVO", "Records", "Music"]):
                    video_ids.append({
                        "id": item["id"]["videoId"],
                        "title": item["snippet"]["title"],
                        "thumbnail": item["snippet"]["thumbnails"]["medium"]["url"]
                    })
            else: # official_only가 False일 경우, 모든 결과 추가
                video_ids.append({
                    "id": item["id"]["videoId"],
                    "title": item["snippet"]["title"],
                    "thumbnail": item["snippet"]["thumbnails"]["medium"]["url"]
                })
        return video_ids
    except requests.exceptions.RequestException as e:
        print(f"YouTube 검색 중 오류 발생: {e}")
        return []

if __name__ == "__main__":
    print("--- 영화 장르 목록 ---")
    genres = get_genres()
    if genres:
        for genre in genres:
            print(f"- {genre['name']} (ID: {genre['id']})")
    else:
        print("장르 목록을 가져오지 못했습니다.")

    print("\n--- 인기 영화 목록 (첫 10개) ---")
    popular_movies = get_popular_movies()
    if popular_movies:
        for i, movie in enumerate(popular_movies[:10]): # 상위 10개만 출력
            print(f"{i+1}. {movie['title']} (평점: {movie['vote_average']})")
            print(f"   개봉일: {movie['release_date']}")
            print(f"   개요: {movie['overview'][:100]}...") # 개요는 100자까지만
            print("-" * 20)
    else:
        print("인기 영화 목록을 가져오지 못했습니다.")

    print("\n--- YouTube 검색 테스트 (예: '어벤져스 예고편') ---")
    youtube_results = search_youtube("어벤져스 예고편", max_results=1)
    if youtube_results:
        for video in youtube_results:
            print(f"제목: {video['title']}")
            print(f"링크: https://www.youtube.com/watch?v={video['id']}")
    else:
        print("YouTube 검색 결과를 가져오지 못했습니다.")
