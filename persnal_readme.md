---
title: 
author: 
date: '20250807'
output: 
---
vscord
win11
gpu rtx3060
cpu 10900k-es
ram 128gb

설치한 부분
```bash
    pip install requests
    pip install requests python-dotenv
```

.env 파일 작성시 스페이스를 주면 코드를 인식하지 못한다는걸 까먹고 왜안되는지 잠깐 삐짐
```
    TMDB_API_KEY=aaabbbccc1122334455
```
검색에 성공 했지만 텍스트로만 보는것은 매우 불편하다
<p style="text-align: center;">
<img src="image.png" alt="alt text">
</p>
중간에 샛길로 빠지겠지만 먼저 브라우저 페이지를 한번 만들어 봐야겠음
포스터 이미지와 레이아웃등을 미리 확인해보기위함
```bash
pip install Flask
python "app.py"
```
<p style="text-align: center;">
<img src="image-1.png" alt="alt text">
</p>
정상적으로 브라우저에서 확인이 되었다.
하지만 부족하지? 내가 보고싶은건 목록과 포스터 선택할 수 있는 장르가 있었으면 좋겠으니까

index 페이지를 만들고 목록을 불러와보자
<p style="text-align: center;">
<img src="image-2.png" alt="alt text">
</p>
잘 불러와서 나열되는게 신기하군...

그럼 복잡한건 정리하고 추가할 영역은 유투브 니까 연결을 한번 해봅니다.
https://console.cloud.google.com/
에서 유두부의 API를 일단 추가해 줍니다. 이건 구글 검색으로 쉽게 생성했습니다.
<p style="text-align: center;">
<img src="image-4.png" alt="alt text">
</p>
텍스트로 나오는 짜치는데 썸네일같은걸로 안되나?
<p style="text-align: center;">
<img src="image-5.png" alt="alt text">
</p>
썸네일이 잘 나오는걸 확인함 그럼 OST도 해야겠지?
<p style="text-align: center;">
<img src="image-6.png" alt="alt text">
</p>
그래도 OST 는 공식 채널에서 공개된거만 보는게 깔끔하고 좋겠지?
제약을 걸어보자
<p style="text-align: center;">
<img src="image-7.png" alt="alt text">
</p>
```
keyword in channel_title for keyword in ["Official", "OST", "Soundtrack", "VEVO", "Records", "Music"]
```
제약을 건다고 추가한 키워드는 생각보다 효과가 좋았고 빵꾸가 뚤리기 시작함;;
일단 지금까지 작성된 모든 코드는 정상적으로 작동하는것을 확인함.

```
YouTube 검색 중 오류 발생: 403 Client Error: Forbidden for url: https://www.googleapis.com/youtube/v3/search?key=[]&q=%[]&part=snippet&type=video&maxResults=1&videoEmbeddable=true
```
몇번 시도를 하고 이것저것 수정해보는 과정에서 끊임없이 반복되는 오류가 나왔고 결국 API의 트래픽 초과라는 상황이 가장 유력한것으로 검색되어서 하루는 지나고 나머지 작업을 진행해야 할 것 같다.
<p style="text-align: center;">
<img src="image-8.png" alt="alt text">
</p>

쪼잔한 할당량이었다는것을 눈으로 확인했으니 
오늘은 여기까지!!