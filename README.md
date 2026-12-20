# 까탈스라 야디지북

골프장을 고르면 위성사진 위에 홀·벙커·워터·거리를 그린 10×15cm 야디지북 PDF를 자동으로 만들어 주는 웹앱입니다. 휴대폰 브라우저에서 열어 PDF를 저장하거나 공유할 수 있습니다.

- 앱: `index.html` (서버 없이 동작하는 정적 페이지)
- 골프장·홀 데이터: `data/` — `python tools/build_data.py`로 OpenStreetMap에서 다시 받을 수 있습니다.
- 홀 데이터가 없는 골프장은 지도에서 직접 그려서 만들 수 있습니다.

데이터 출처: 홀 데이터 © OpenStreetMap contributors (ODbL), 위성사진 © Esri, Maxar, Earthstar Geographics.
위성사진을 인쇄물·유료 서비스로 쓰려면 별도 라이선스가 필요합니다.

## 홀 데이터가 없는 골프장 채우기

1. 앱에서 골프장을 고르고 **지도에서 수정**을 누릅니다. 홀 데이터가 없으면 **홀 선 긋기** 도구가 켜진 채로 열립니다.
2. 홀마다 티 → (꺾이는 곳) → 그린 순서로 클릭하고 Enter를 누르면 다음 홀로 넘어갑니다. 그린 윤곽과 주변 벙커·워터·페어웨이는 OpenStreetMap 데이터에서 자동으로 붙습니다.
3. **서비스 등록용 홀 파일 내보내기**로 `<id>.json`을 받습니다.
4. `python tools/import_course.py 받은파일.json`을 실행한 뒤 커밋·푸시하면 배포됩니다. 사람이 그린 홀은 `data/manual/`에 보관되어 `tools/build_data.py`로 OSM 데이터를 다시 받아도 유지됩니다.

## 검수 모드 (운영자용)

주소 뒤에 `?review=1`을 붙이면 검수 모드가 열립니다. 예: `https://leganja77-sketch.github.io/yardage-book/?review=1`

1. 목록에서 홀 데이터가 없는 골프장을 고릅니다. 지도에는 AI·OSM이 찾은 그린(분홍)·벙커·워터 윤곽이 깔려 있습니다.
2. 홀마다 티를 클릭한 뒤 그린 윤곽 안을 클릭합니다. 그러면 바로 저장되고 다음 홀로 넘어갑니다.
   - 꺾이는 홀은 중간 지점을 먼저 찍습니다.
   - 하늘색 원은 다음 티를 찾을 범위입니다.
3. **검수 완료 · 파일 내보내기**를 누르면 `<id>.json`이 내려받아집니다. 9홀 이상 그려야 누를 수 있고, 작업 시간도 기록됩니다.
   - 사진 문제나 골프장이 아닌 곳은 이유를 골라 **건너뛰기**를 누릅니다.
4. 모은 파일을 `python tools/import_course.py 폴더/*.json`으로 등록하고 커밋·푸시합니다. 평균 검수 시간도 출력됩니다.
   - 진행 상황은 검수자 브라우저에 저장됩니다.

## 제휴 골프장 로고

골프장 목록에는 이름 첫 글자 배지가 기본으로 나옵니다. 로고 사용 허락을 받은 제휴 골프장만 실제 로고와 "공식 제휴" 표시로 바꿉니다.

```
python tools/add_logo.py <골프장 id 또는 이름> <로고 파일>   # 등록 (png·jpg·webp·svg)
python tools/add_logo.py <골프장 id 또는 이름> --remove        # 삭제
```

로고는 `data/logo/<id>.png`로 저장되며, 데이터를 새로 만들어도(`build_data.py`) 유지됩니다.

## 코스 관리 면적 리포트

앱에서 골프장을 고른 뒤 **코스 관리 면적 리포트 (A4 PDF)** 버튼을 누르면 그린·페어웨이·티·벙커·워터 면적(㎡·평)과 홀별 면적표가 담긴 A4 2쪽 PDF가 만들어집니다. 영업 자료를 한꺼번에 만들 때는 `ml/.venv/Scripts/python tools/turf_report.py <골프장 id>`를 쓰면 `sales/`에 같은 형식의 PDF가 저장됩니다.

## 신입 캐디 교육 봇 (로컬 Qwen)

골프장 교육 자료(로컬 룰, 홀별 공략·그린 경사, VIP 응대 매뉴얼)와 앱 코스 데이터로만 답하는 챗봇입니다. 질문하기, 손님 응대 연습(봇이 손님 역할), 퀴즈 세 가지 모드가 있습니다.

1. Ollama에 Qwen 모델이 있어야 합니다 (기본 `qwen4-unsloth:iq4-xs-32k`, `caddie/config.json`에서 변경).
2. 교육 자료: `caddie/manual_template.md` 양식을 채워 `caddie/manuals/<골프장 id>.md`로 저장합니다. 골프장 내부 자료라 git에 올라가지 않습니다.
3. 서버 실행: `python caddie/server.py` (이 PC만) 또는 `python caddie/server.py --lan` (같은 와이파이의 휴대폰).
4. 접속: PC는 `http://127.0.0.1:8790`, 휴대폰은 `http://<PC IP>:8790`. 접속 코드는 `caddie/config.json`의 `codes`에 있습니다 (처음 실행 때 자동 생성).
