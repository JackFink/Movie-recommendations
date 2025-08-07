from flask import Flask, render_template, request, jsonify
from tmdb_api_client import get_genres, get_popular_movies, search_youtube # search_youtube 임포트

app = Flask(__name__)

@app.route('/', methods=['GET', 'POST'])
def index():
    genres_list = get_genres()
    all_popular_movies = get_popular_movies()
    
    # 장르 ID를 이름으로 매핑하기 위한 딕셔너리 생성
    genre_map = {genre['id']: genre['name'] for genre in genres_list} if genres_list else {}

    selected_genre_id = request.form.get('genre_id') # POST 요청에서 선택된 장르 ID 가져오기
    
    filtered_movies = []
    if all_popular_movies:
        if selected_genre_id and selected_genre_id != 'all':
            # 선택된 장르 ID에 해당하는 영화만 필터링
            try:
                selected_genre_id = int(selected_genre_id)
                for movie in all_popular_movies:
                    if selected_genre_id in movie.get('genre_ids', []):
                        filtered_movies.append(movie)
            except ValueError:
                # 유효하지 않은 장르 ID인 경우 무시
                filtered_movies = all_popular_movies
        else:
            # 장르가 선택되지 않았거나 '전체' 선택 시 모든 인기 영화 표시
            filtered_movies = all_popular_movies

    # 영화 객체에 장르 이름을 추가 (표시용) 및 YouTube 링크 추가
    for movie in filtered_movies:
        movie['genre_names'] = [genre_map.get(gid, '알 수 없음') for gid in movie.get('genre_ids', [])]
        
        # YouTube 검색 쿼리 생성 (영화 제목 + '예고편' 또는 'trailer')
        youtube_query = f"{movie['title']} 예고편" # 또는 "{movie['title']} trailer"
        youtube_results = search_youtube(youtube_query, max_results=1) # 첫 번째 결과만 가져옴
        if youtube_results:
            movie['youtube_link'] = f"https://www.youtube.com/watch?v={youtube_results[0]['id']}"
            movie['youtube_title'] = youtube_results[0]['title']
            movie['youtube_thumbnail'] = youtube_results[0]['thumbnail']
        else:
            movie['youtube_link'] = None
            movie['youtube_title'] = None
            movie['youtube_thumbnail'] = None

        # # YouTube OST 검색 쿼리 생성 (영화 제목 + 'OST' 또는 'soundtrack')
        # ost_query = f"{movie['title']} OST" # 또는 "{movie['title']} soundtrack"
        # ost_results = search_youtube(ost_query, max_results=1, official_only=True) # official_only=True 추가
        # if ost_results:
        #     movie['ost_youtube_link'] = f"https://www.youtube.com/watch?v={ost_results[0]['id']}"
        #     movie['ost_youtube_title'] = ost_results[0]['title']
        #     movie['ost_youtube_thumbnail'] = ost_results[0]['thumbnail']
        # else:
        #     movie['ost_youtube_link'] = None
        #     movie['ost_youtube_title'] = None
        #     movie['ost_youtube_thumbnail'] = None

    # 최종적으로 10개까지만 표시하도록 제한
    display_movies = filtered_movies[:10]

    return render_template('index.html', 
                           genres=genres_list, 
                           movies=display_movies, 
                           selected_genre_id=selected_genre_id)

# 기존 API 엔드포인트는 유지합니다.
@app.route('/api/genres')
def api_genres():
    """영화 장르 목록을 JSON 형태로 반환합니다."""
    genres_list = get_genres()
    if genres_list:
        return jsonify(genres_list)
    else:
        return jsonify({"error": "장르 목록을 가져오지 못했습니다."}), 500

@app.route('/api/popular_movies')
def api_popular_movies():
    """인기 영화 목록을 JSON 형태로 반환합니다."""
    movies_list = get_popular_movies()
    if movies_list:
        return jsonify(movies_list)
    else:
        return jsonify({"error": "인기 영화 목록을 가져오지 못했습니다."}), 500

if __name__ == '__main__':
    app.run(debug=True)
