# 야디지북 메이커

골프장을 고르면 위성사진 위에 홀·벙커·워터·거리를 그린 10×15cm 야디지북 PDF를 자동으로 만들어 주는 웹앱입니다. 휴대폰 브라우저에서 열어 PDF를 저장하거나 공유할 수 있습니다.

- 앱: `index.html` (서버 없이 동작하는 정적 페이지)
- 골프장·홀 데이터: `data/` — `python tools/build_data.py`로 OpenStreetMap에서 다시 받을 수 있습니다.
- 홀 데이터가 없는 골프장은 지도에서 직접 그려서 만들 수 있습니다.

데이터 출처: 홀 데이터 © OpenStreetMap contributors (ODbL), 위성사진 © Esri, Maxar, Earthstar Geographics.
위성사진을 인쇄물·유료 서비스로 쓰려면 별도 라이선스가 필요합니다.
