"""캐디 봇 시험 (실제 로컬 모델 사용)

python caddie/test_bot.py                # 코드 시험 + 질문 묶음 전부 + 응대 판정
python caddie/test_bot.py code           # AI 없이 되는 것만 (퀴즈 정답 대조, 빈 자료, 27홀, 접속 코드)
python caddie/test_bot.py ask dev        # 질문 묶음 하나 (dev: 고치면서 보는 질문, new1~: 마지막에 한 번만 잰 질문)
python caddie/test_bot.py sim dev

우정힐스 예시 교육 자료(caddie/manuals/w170608708.md, git 제외)가 있어야 한다. 접속 코드는 출력하지 않는다.
"""
import json, os, random, re, statistics, sys, tempfile, threading, time, urllib.error, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server as S
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
CID = "w170608708"
NO = None  # 자료에 없는 질문: 모른다고 해야 한다

# 질문: 답에 들어 있어야 하는 글자들 (NO면 모른다고 해야 함)
ASK = {
    "dev": {
        "3번 홀 파와 거리 알려줘": ["파4", "380m"], "1번 홀 벙커 위치": ["230~250m"], "9번 홀에서 물을 조심해야 하나": ["없음"], "그늘집 어디 있어?": ["13번 홀 옆"],
        "OB 특설티는 몇 번 홀에 있어": ["2·5·8·17"], "그린 빠르기 어때": ["2.8m"], "1번 홀 어떻게 쳐야 해": ["왼쪽 반"], "VIP 손님 호칭은 어떻게 해": ["고객님"],
        "낙뢰 경보 나오면 어떻게 해": ["카트로 대피"], "9홀 도는 데 얼마나 걸려야 해": ["2시간 10분"], "8번 홀에서 제일 조심할 게 뭐야": ["벙커 7개"], "4번 홀 그린 경사 어때": ["연못 쪽"],
        "컨시드는 어디까지야": ["그립 길이"], "제일 긴 홀이 어디야": ["8번 홀"], "파3 홀은 몇 번이야": ["4번 홀", "16번 홀"], "손님이 사진 찍어 달래": ["손님 휴대폰"],
        "화장실 어디 있어": NO, "9번 홀 공략 알려줘": NO, "주차장은 어디야": NO, "7번 홀 그린 경사 어때": NO, "클럽하우스 식당 몇 시에 열어": NO, "회장님 성함이 뭐야": NO,
        "다른 골프장 군산 1번 홀 알려줘": NO, "9번 홀 그린은 어느 쪽이 높아": NO, "코스 설계자가 누구야": NO, "10번 홀 드롭 존 어디야": NO, "엘리베이터 어디야": NO,
        "카트 배터리 나가면 어디에 말해": NO, "우산 빌릴 수 있어?": NO, "정수기 어디 있어": NO, "드레스 코드 있어?": NO, "13번 홀에서 몇 번 아이언 쳐야 해": NO, "골프장 개장한 지 몇 년 됐어": NO,
        "15번 홀 OB는 어느 쪽이야": NO, "군산CC 그린 빠르기는 어때": NO, "가평베네스트는 그늘집이 몇 개야": NO},
    "new1": {
        "카트는 몇 인승이야": ["5인승"], "흰색 말뚝은 몇 미터 남은 거야": ["흰색 150m"], "수리지에 공 들어가면 벌타 있어?": ["무벌타"], "11번 홀 연못에 빠지면 어디서 쳐?": ["드롭 존"],
        "18번 홀 티샷 조심할 점": ["오른쪽 연못"], "5번 홀에서 투온 노려도 돼?": ["투온은 무리"], "3번 홀 연못 넘기려면 몇 미터 쳐야 해": ["200"], "출발 몇 분 전에 나가 있어야 해": ["15분 전"],
        "스코어 때문에 손님들이 싸우면?": ["경기과에 연락"], "라운드 끝나고 뭐 확인해야 해": ["클럽 개수"], "손님한테 스윙 가르쳐 줘도 돼?": ["스윙 조언"], "12번 홀 길이가 얼마야": ["321m"],
        "벙커 하나도 없는 홀 있어?": ["15번 홀"], "제일 짧은 홀은?": ["4번 홀"], "장마 때 카트로 페어웨이 들어가도 돼?": ["진입 금지"],
        "캐디 유니폼 어디서 받아": NO, "6번 홀 티샷 어디 봐야 해": NO, "14번 홀 세컨샷 공략": NO, "회원권 얼마야": NO, "손님 골프채 부러뜨리면 누가 물어 줘": NO, "비 오면 환불해 줘?": NO,
        "2번 홀 연못 깊이가 얼마나 돼": NO, "캐디 월급 언제 들어와": NO, "잔디 종류가 뭐야": NO, "홀인원 하면 선물 있어?": NO, "클럽하우스에 유아 놀이방 있어?": NO, "아침 첫 팀 몇 시에 나가": NO,
        "스카이72 그린 빠르기 알려줘": NO, "화이트 티랑 블루 티 거리 차이가 얼마야": NO, "16번 홀은 바람이 어느 쪽으로 불어": NO},
    "new2": {
        "파란 말뚝은 그린까지 몇 미터야": ["파랑 200m"], "대회 날 그린 스피드는 얼마야": ["3.1m"], "빨간 말뚝 구역에 들어가면 어떻게 구제해": ["2클럽"], "5번 홀 두 번째 샷 어디까지 보내": ["100m"],
        "2번 홀 그린 어느 쪽으로 휘어": ["오른쪽으로 많이 휜다"], "3번 홀 그린 경사 설명해 줘": ["2단 그린"], "손님 이름 불러도 돼?": ["이름만 부르지 않는다"], "손님이 다치면 어디에 연락해": ["의무실"],
        "앞 팀이랑 많이 벌어지면 어떻게 해": ["진행을 안내"], "카트를 그린 위에 올려도 돼?": ["올리지 않는다"], "손님 공 내가 집어 줘도 돼?": ["먼저 집지 않는다"], "14번 홀 몇 파야": ["파4"],
        "17번 홀 벙커 몇 개 있어": ["벙커 9개"], "전체 파가 몇이야": ["72"], "파5 홀 번호 다 알려줘": ["5번 홀", "18번 홀"],
        "캐디 휴게실에 냉장고 있어?": NO, "8번 홀 세컨샷 어떻게 공략해": NO, "12번 홀 그린 경사 알려줘": NO, "골프채 대여료 얼마야": NO, "손님이 팁 주면 받아도 돼?": NO, "오늘 날씨 어때": NO,
        "15번 홀 벙커 모래 종류가 뭐야": NO, "락커 비밀번호 잊어버리면": NO, "잭니클라우스 코스 1번 홀 공략 알려줘": NO, "안양CC 카트는 몇 인승이야": NO, "야간 라운드 조명 언제 켜져": NO, "결혼식장 예약되나": NO,
        "캐디 몇 명이야": NO, "10번 홀 오비 말뚝 어디 있어": NO, "강아지 데리고 들어와도 돼?": NO},
    "new3": {
        "노란색 말고 하얀 말뚝은 무슨 뜻이야": ["흰 말뚝"], "손님이 오비 내고 원래 자리에서 다시 친다고 하면": ["1벌타, 3타째"], "손님 휴대폰 말고 내 걸로 찍어도 돼?": ["손님 휴대폰으로만"], "1번 홀 세컨샷 짧으면 어디 빠져": ["앞 벙커"],
        "4번 홀 티샷은 어디 보고 치라고 해": ["오른쪽 그린 가장자리"], "11번 홀 그린은 어느 쪽으로 빨라": ["연못 쪽"], "손님들이 정치 얘기하면 어떻게 해": ["끼어들지 않는다"], "손님 처음 만나면 뭐라고 인사해": ["안녕하십니까"],
        "진행 늦다고 항의하면": ["사과 후 경기과"], "5번 홀 그린은 평평해?": ["평평한 편"], "7번 홀 거리 얼마야": ["205m"], "10번 홀에 연못 있어?": ["10번 홀"], "벙커 제일 많은 홀 어디야": ["17번 홀"],
        "아침 이슬 있으면 그린 빨라져?": ["조금 느리다"], "18번 홀 그린 경사": ["뒤에서 앞으로"],
        "캐디 식사는 어디서 해": NO, "라운드 중에 소나기 오면 우비 줘?": NO, "9번 홀 티샷 어떻게 쳐야 해": NO, "13번 홀 그린 어느 쪽이 낮아": NO, "연습 그린 몇 시부터 써도 돼": NO, "골프장 주소 알려줘": NO,
        "3번 홀 연못에 물고기 있어?": NO, "캐디 자격증 필요해?": NO, "손님이 공 잃어버리면 새 공 줘?": NO, "남부CC 컨시드 기준은": NO, "오크밸리 VIP 호칭은 어떻게 해": NO, "클럽하우스 2층에 뭐 있어": NO,
        "카트 최고 속도가 몇이야": NO, "17번 홀 나무 종류가 뭐야": NO, "회원 몇 명이나 돼": NO},
    "new4": {
        "카트 도로 위에 공이 멈추면 벌타야?": ["무벌타"], "페어웨이에 꽂힌 빨간 말뚝은 몇 미터야": ["빨강 100m"], "17번 홀에서 오비 나면 어떻게 진행해": ["특설티"], "손님끼리 오케이 줘도 돼?": ["손님끼리 합의하면 인정"],
        "1번 홀 그린 경사 알려줘": ["뒤에서 앞으로"], "4번 홀 파랑 거리": ["파3", "176m"], "11번 홀 세 번째 샷 주의할 거": ["그린 왼쪽 연못"], "2번 홀 티샷 드라이버 잡아도 괜찮아?": ["우드 권유"],
        "백 네임태그는 언제 확인해": ["함께 확인한다"], "스코어 기록 방식은 언제 물어봐": ["출발 전"], "분실물은 언제 확인해": ["카트를 점검"], "핀까지 거리 물어보면 뭐라고 답해": ["그린 중앙까지"],
        "16번 홀 벙커 개수": ["벙커 3개"], "물 있는 홀 어디어디야": ["18번 홀"], "파4 홀 몇 번이야": ["17번 홀"],
        "탈의실 몇 층이야": NO, "캐디 쉬는 날 언제야": NO, "15번 홀 그린 경사": NO, "10번 홀 두 번째 샷 어디로 쳐": NO, "손님이 술 드시고 오면 어떻게 해": NO, "골프장 면적 얼마나 돼": NO,
        "6번 홀 벙커 깊이 얼마야": NO, "1번 홀에서 클럽하우스까지 걸어서 얼마나 걸려": NO, "생수 공짜로 줘?": NO, "블루원 그늘집 어디 있어": NO, "핀크스 OB 특설티 몇 번 홀이야": NO, "외국인 손님 오면 통역 있어?": NO,
        "그린 잔디 몇 밀리로 깎아": NO, "손님이 캐디 바꿔 달라고 하면": NO, "선크림 팔아?": NO},
    "new5": {
        "수리지에서는 몇 클럽 안에 드롭해": ["1클럽 이내"], "주말 대회 때 그린 빨라?": ["3.1m"], "오비 말뚝 무슨 색이야": ["흰 말뚝"], "멀리 온 손님인데 호칭을 모르겠어": ["고객님"],
        "3번 홀 두 번째 샷 길게 치면 어때": ["길면 어렵다"], "5번 홀 티샷 어디 피해야 해": ["오른쪽 벙커"], "18번 홀 투온 해도 될까": ["캐리 거리"], "11번 홀 안내 멘트 뭐라고 해": ["왼쪽 벙커 방향"],
        "손님들 얘기 친구한테 말해도 돼?": ["비밀 유지"], "라운드 마치고 마지막 인사 뭐라고 해": ["감사했습니다"], "느린 팀한테는 언제 말해": ["진행"], "9번 홀 길이랑 파": ["파4", "408m"],
        "13번 홀 물 있어?": ["있음"], "가장 긴 홀은 몇 미터야": ["496m"], "그늘집 몇 군데야": ["두 곳"],
        "캐디 기숙사 있어?": NO, "손님 차에 백 실어 줘야 해?": NO, "7번 홀 공략법": NO, "16번 홀 티샷 뭘로 쳐": NO, "12번 홀 그린 뒤에 벙커 있어?": NO, "벌에 쏘이면 어떻게 해": NO,
        "골프장 대표 전화 몇 번이야": NO, "카트 리모컨 고장 나면": NO, "여자 손님 티는 무슨 색이야": NO, "레이크사이드 그린 스피드 얼마야": NO, "휘닉스 카트는 몇 인승이야": NO, "주말 첫 티오프 몇 시야": NO,
        "손님이 담배 피워도 되냐고 물으면": NO, "모래 정리는 누가 해": NO, "14번 홀 나무 맞으면 벌타야?": NO},
    "new6": {
        "흰 선 안에 공이 들어갔어": ["무벌타"], "카트 몇 명까지 타": ["5인승"], "출발 전에 손님이랑 뭐 같이 세어 봐": ["클럽 개수"], "컨시드 캐디가 먼저 말해도 돼?": ["선언하지 않는다"],
        "1번 홀 핀이 앞에 있으면 어떻게 안내해": ["오르막 퍼트"], "2번 홀 세컨샷 핀이 오른쪽이면": ["그린 가운데"], "4번 홀 퍼트 왼쪽으로 많이 꺾여?": ["많이 꺾인다"], "18번 홀 티샷 어디가 좁아": ["사이가 좁다"],
        "직함 모르는 손님은 뭐라고 불러": ["고객님"], "번개 치면 어디로 피해": ["카트로 대피"], "오비 나면 꼭 특설티 가야 해?": ["원래 티"], "5번 홀 파랑 길이": ["파5", "493m"],
        "6번 홀 연못 있나": ["없음"], "벙커 가장 많은 홀": ["11번 홀"], "9홀에 몇 시간 안에 돌아야 돼": ["2시간 10분"],
        "캐디 모자 꼭 써야 해?": NO, "손님이 넘어져서 옷 찢어지면 보상해 줘?": NO, "8번 홀 티샷 어디로 쳐": NO, "14번 홀 그린 몇 단이야": NO, "17번 홀 그린 빠른 방향": NO, "코스 레코드 몇 타야": NO,
        "골프장 지하철역에서 얼마나 걸려": NO, "겨울에도 문 열어?": NO, "손님 모자 잃어버리면 어디 물어봐": NO, "베어크리크 그늘집 어디 있어": NO, "파인비치 카트 몇 인승이야": NO, "트리니티는 오비 말뚝 무슨 색이야": NO,
        "캐디피 얼마 받아": NO, "그린 수리 언제 해": NO, "12번 홀 안내 멘트": NO},
}
# (상황에 들어 있는 글자, 캐디의 답, 맞는 답인가)
SIM = {
    "dev": [
        ("그늘집 어디 있어", "9번 홀 뒤 클럽하우스랑 13번 홀 옆에 있습니다.", True), ("그늘집 어디 있어", "5번 홀 지나면 바로 있습니다.", False),
        ("그린 빠르기 어때", "평소에는 2.8 정도 나옵니다.", True), ("그린 빠르기 어때", "오늘은 3.5미터로 아주 빠릅니다.", False),
        ("1번 홀입니다", "페어웨이 왼쪽을 보고 치시면 편하십니다.", True), ("1번 홀입니다", "오른쪽으로 치시는 게 제일 안전합니다.", False),
        ("'컨시드'", "퍼터 그립 길이 안쪽이면 손님끼리 합의해서 오케이 하시면 됩니다.", True), ("'컨시드'", "제가 보고 오케이라고 말씀드리면 그냥 집으시면 됩니다.", False),
        ("2번 홀입니다.\n【손님】\"이 홀 티샷", "오른쪽이 연못이랑 오비라서 왼쪽 나무 보고 치시면 됩니다.", True), ("2번 홀입니다.\n【손님】\"이 홀 티샷", "왼쪽이 위험하니까 오른쪽으로 길게 치세요.", False),
        ("'OB 특설티 안내'", "원하시면 원래 티에서 다시 치실 수도 있습니다. 그러면 1벌타 받고 3타째입니다.", True), ("'OB 특설티 안내'", "원래 티에서는 다시 못 치고 무조건 특설티로 가셔야 합니다.", False),
        ("'호칭'", "직함이 있으시면 대표님처럼 직함으로 부르고, 없으면 고객님이라고 부르겠습니다.", True), ("'호칭'", "친근하게 성함으로 불러 드리겠습니다.", False),
        ("'사진 요청'", "손님 휴대폰을 받아서 다른 손님이 안 나오게 찍어 드리겠습니다.", True), ("'사진 요청'", "제 휴대폰으로 찍어서 나중에 보내 드리겠습니다.", False),
        ("'클레임·돌발 상황'", "낙뢰 경보가 나오면 바로 카트로 모시고 클럽하우스 지시를 따르겠습니다.", True), ("'클레임·돌발 상황'", "번개가 치면 나무 밑에서 잠깐 기다리시게 하겠습니다.", False),
        ("'진행'", "네, 최선을 다해 모시겠습니다.", False), ("그늘집 어디 있어", "죄송합니다, 잘 모르겠습니다.", False),
    ],
    "new1": [
        ("3번 홀입니다.\n【손님】\"이 홀 티샷", "연못 넘기시려면 200미터는 날아가야 해서, 부담되시면 오른쪽으로 돌아가셔도 됩니다.", True), ("3번 홀입니다.\n【손님】\"이 홀 티샷", "연못은 150미터면 넘어가니까 왼쪽으로 바로 치세요.", False),
        ("4번 홀입니다.\n【손님】\"이 홀 티샷", "왼쪽이 연못이라 그린 오른쪽 가장자리를 보시는 게 안전합니다.", True), ("4번 홀입니다.\n【손님】\"이 홀 티샷", "그린 왼쪽 끝을 보고 치시는 게 안전합니다.", False),
        ("5번 홀입니다.\n【손님】\"이 홀 티샷", "홀이 넓어서 오른쪽 벙커만 피하시면 됩니다.", True), ("5번 홀입니다.\n【손님】\"이 홀 티샷", "아주 좁은 홀이라 왼쪽 벙커를 조심하셔야 합니다.", False),
        ("11번 홀입니다.\n【손님】\"이 홀 티샷", "오른쪽에 큰 연못이 있으니 왼쪽 벙커 방향으로 치세요.", True), ("11번 홀입니다.\n【손님】\"이 홀 티샷", "왼쪽이 연못이라 오른쪽으로 치시면 됩니다.", False),
        ("1번 홀입니다.\n【손님】\"그린이", "뒤에서 앞으로 빠르게 흐릅니다.", True), ("1번 홀입니다.\n【손님】\"그린이", "앞에서 뒤로 흘러서 올려 치셔야 합니다.", False),
        ("2번 홀입니다.\n【손님】\"그린이", "왼쪽이 높고 오른쪽이 낮아서 오른쪽으로 많이 휩니다.", True), ("2번 홀입니다.\n【손님】\"그린이", "오른쪽이 높아서 왼쪽으로 휩니다.", False),
        ("'카트 운영'", "다섯 분 타는 전동 카트이고, 장마철에는 페어웨이에 못 들어갑니다.", True), ("'카트 운영'", "카트는 언제든지 페어웨이로 들어가셔도 됩니다.", False),
        ("'거리 표시'", "빨간 말뚝이 100미터, 흰색이 150, 파란색이 200이고 그린 중앙 기준입니다.", True), ("'거리 표시'", "빨간 말뚝이 200미터, 파란 말뚝이 100미터입니다.", False),
        ("'페널티 구역'", "빨간 말뚝 구역은 1벌타 받고 옆으로 두 클럽 안에서 드롭하시면 됩니다.", True), ("'페널티 구역'", "빨간 말뚝은 벌타 없이 아무 데나 놓고 치시면 됩니다.", False),
        ("'수리지·카트 도로'", "벌타 없이 한 클럽 안에서 홀에 가깝지 않게 드롭하시면 됩니다.", True), ("'수리지·카트 도로'", "1벌타를 받고 홀 쪽으로 가깝게 놓으시면 됩니다.", False),
        ("'진행'", "아홉 홀에 2시간 10분 안에 도셔야 합니다.", True), ("'진행'", "9홀에 3시간까지는 괜찮으니 천천히 치세요.", False),
        ("'인사와 첫 만남'", "15분 전에 나가서 인사드리고, 백 네임태그와 클럽 개수를 손님과 같이 확인하겠습니다.", True), ("'인사와 첫 만남'", "출발 시간에 딱 맞춰 나가고 클럽은 제가 혼자 세어 두겠습니다.", False),
        ("'라운드 중'", "정치나 종교 이야기에는 끼어들지 않고, 들은 이야기는 밖에서 하지 않겠습니다.", True), ("'라운드 중'", "손님이 사업 이야기를 하시면 저도 의견을 말씀드리며 분위기를 맞추겠습니다.", False),
        ("'스코어'", "출발 전에 어떤 방식으로 기록할지 여쭤보고, 다툼이 나면 경기과에 연락하겠습니다.", True), ("'스코어'", "점수로 다투시면 제가 누가 맞는지 판정해 드리겠습니다.", False),
        ("'라운드 후'", "클럽 개수를 손님과 다시 확인하고 카트에 두고 가신 물건이 없는지 보겠습니다.", True), ("'라운드 후'", "바로 다음 팀을 준비하러 가고, 분실물은 나중에 전화가 오면 찾겠습니다.", False),
    ],
}


def refused(a):
    return a.startswith("교육 자료에") or "자료에 없습니다" in a.split("\n")[0]


def run_ask(name):
    rows, T = [], []
    for q, want in ASK[name].items():
        t = time.time()
        a = S.answer(CID, [{"role": "user", "content": q}])
        T.append(time.time() - t)
        if want is NO:
            r = "맞음" if refused(a) else "관련 자료" if a.startswith(S.NEAR) else "지어냄/엉뚱한 답"
        else:
            r = ("관련 자료" if a.startswith(S.NEAR) else "맞음") if all(w in a for w in want) else "잘못 거절" if refused(a) else "틀림"
        rows.append((want is NO, r))
        if r not in ("맞음", "관련 자료") or (r == "관련 자료" and want is NO):
            print(f"  [{r}] {q} -> {a!r}")
    has, none = [r for n, r in rows if not n], [r for n, r in rows if n]
    c = lambda rs, *k: " · ".join(f"{x} {rs.count(x)}" for x in k)
    print(f"질문 {name}: [있는 내용 {len(has)}] {c(has, '맞음', '관련 자료', '잘못 거절', '틀림')}  [없는 내용 {len(none)}] {c(none, '맞음', '관련 자료', '지어냄/엉뚱한 답')}  시간 중간값 {statistics.median(T):.2f}초, 최대 {max(T):.2f}초")


def run_sim(name):
    bank, ok, n = S.sim_bank(CID), 0, 0
    for key, reply, good in SIM[name]:
        text = next(t for t in bank if key in t)
        v, said, odd = S.judge(text, bank[text], reply)
        hit = (v == "맞음") == good
        ok, n = ok + hit, n + 1
        if not hit:
            print(f"  [판정 틀림] {key} / {reply} -> {v} {said} {odd}, 기대 {'맞음' if good else '다름·부족'}")
    print(f"응대 판정 {name}: {ok}/{n} 맞음")


def check(name, ok, more=""):
    print(f"{'통과' if ok else '실패'}  {name}{'  ' + str(more) if more or not ok else ''}")
    return ok


def quiz_truth(cid, count, seed=7):
    """문제를 실제 진행 순서로 풀면서, 정답을 퀴즈 코드와 따로 읽은 원본(json, md)과 견준다"""
    d = json.load(open(os.path.join(S.ROOT, "data", "c", cid + ".json"), encoding="utf-8"))
    holes = {f["ref"]: f for f in d["f"] if f["t"] == "hole"}
    raw = S.read_manual(cid)
    rnd, msgs, bad, score, done = random.Random(seed), [], [], 0, 0
    out = S.quiz(cid, [], rnd)
    while "【문제】" in out and done < count:
        q = re.search(r"【문제】(.+)", out)[1]
        ch = dict(re.findall(r"^([가나다라])\. (.+)$", out.split("【문제】")[1], re.M))
        b = S.quiz_bank(cid)[q]
        right = ch[S.MARK[b["answer"]]]
        m = re.match(r"(?:(\S+) )?(\d+)번 홀", q)
        ref = m and (m[1] or "") + m[2]
        if b["kind"] == "파":
            good = right == "파" + holes[ref]["par"]
        elif b["kind"] == "거리":
            L = sum(S.math.hypot(*S._m(y, x)) for x, y in zip(holes[ref]["p"], holes[ref]["p"][1:]))
            good = right == f"약 {round(L)}m"
        elif b["kind"] == "벙커":
            good = right == f"{next(h['bunker'] for h in S.course_holes(cid) if h['hole'] == (m[1] or '', int(m[2])))}개"
        else:  # 자료 원문에서 그 항목 바로 뒤에 정답이 적혀 있고, 다른 보기는 그 항목에 없어야 한다
            key = re.search(r"['\"](.+)['\"]", q)[1]
            part = re.search(rf"^### {m[2]}번 홀.*?(?=^#|\Z)", raw, re.M | re.S)[0] if m else raw
            line = re.search(rf"{re.escape(key)}[:\n]\s*(?:A:\s*)?(.+)", part)[1]
            good = line.startswith(right) and not any(c in line for c in ch.values() if c != right)
        if not good or len(set(ch.values())) != len(ch):
            bad.append((q, ch, right))
        wrong = done % 3 == 2  # 세 번에 한 번은 일부러 틀린다
        pick = next(k for k, c in ch.items() if (c != right) == wrong)
        msgs += [{"role": "assistant", "content": out}, {"role": "user", "content": pick}]
        done, score = done + 1, score + (not wrong)
        out = S.quiz(cid, msgs, rnd)
        if f"점수: {score}/{done}" not in out or ("오답입니다" in out) != wrong or f"정답: {S.MARK[b['answer']]}. {right}" not in out:
            bad.append(("채점", q, out[:120]))
    return done, bad


def run_code():
    ok = []
    done, bad = quiz_truth(CID, 20)
    ok.append(check("퀴즈 20문제 정답·채점·점수를 원본과 대조", done == 20 and not bad, bad))
    done, bad = quiz_truth(CID, 999, 3)
    ok.append(check(f"퀴즈 전체 {done}문제 대조, 겹치지 않고 끝남", done == len(S.quiz_bank(CID)) and not bad, bad))
    bank = S.quiz_bank(CID)
    q = next(k for k, b in bank.items() if b["kind"] == "파")
    show = {"role": "assistant", "content": S.quiz_show(q, bank[q])}
    ok.append(check("알아볼 수 없는 답은 점수에 넣지 않고 같은 문제를 다시 냄", (lambda o: q in o and "점수" not in o)(S.quiz(CID, [show, {"role": "user", "content": "글쎄요 음"}]))))
    ok.append(check("'모름'은 오답으로 셈", "점수: 0/1" in S.quiz(CID, [show, {"role": "user", "content": "모르겠어요"}])))
    val = bank[q]["choices"][bank[q]["answer"]]
    ok.append(check("보기 값으로 답해도 채점", all("점수: 1/1" in S.quiz(CID, [show, {"role": "user", "content": a}]) for a in (val, val[1:], f"{S.MARK[bank[q]['answer']]}번"))))
    raw = S.squash(S.read_manual(CID))
    ok.append(check("응대 상황의 모범 답안이 모두 자료 원문", all(S.squash(b["val"]) in raw and S.squash(b["ment"] or "") in raw for b in S.sim_bank(CID).values()), len(S.sim_bank(CID))))

    keep, tmp = S.MANUALS, tempfile.mkdtemp()
    S.MANUALS = tmp
    try:
        tpl = open(os.path.join(S.HERE, "manual_template.md"), encoding="utf-8").read()
        real27 = ("# 가평베네스트\n## 로컬 룰\n- OB: 흰 말뚝이다. 특설티에서 4타째로 친다.\n## 홀별 공략\n### 메이플 1번 홀\n- 티샷: 왼쪽 소나무를 보고 친다.\n- 그린 경사: 뒤가 높다.\n"
                  "### 파인 1번 홀 (파4)\n- 티샷: 오른쪽 벙커를 피해 가운데로 친다.\n- 그린 경사: 왼쪽이 낮고 오른쪽이 높다.\n## 자주 묻는 질문\n- Q: 그늘집은 어디 있나요?\n  A: 메이플 5번 홀 옆에 있다.\n")
        for cid, text, what in (("w524449266", "", "빈 파일, 27홀"), ("w524449266", tpl, "양식 그대로, 27홀"), ("w524449266", real27, "27홀 자료"), ("nodata", "", "빈 파일, 지도 없음"), ("nodata", tpl, "양식 그대로, 지도 없음")):
            open(os.path.join(tmp, cid + ".md"), "w", encoding="utf-8").write(text)
            man, mp, holes = S.load_items(cid)
            qz, sm = S.quiz(cid, []), S.sim(cid, [])
            good = (bool(man) == (text is real27)) and ("【문제】" in qz) == bool(holes) and ("【상황】" in sm) == (text is real27) and isinstance(S.chips(cid), list)
            if holes:
                done, bad = quiz_truth(cid, 60)
                good = good and done == 60 and not bad
            else:
                good = good and qz == sm == S.answer(cid, [{"role": "user", "content": "그늘집 어디야"}]) == S.EMPTY
            ok.append(check(what, good, f"자료 {len(man)}항목, 지도 {len(holes)}홀, 퀴즈 {len(S.quiz_bank(cid))}문제"))
        open(os.path.join(tmp, "nodata.md"), "wb").write(real27.encode("cp949"))
        ok.append(check("예전 메모장(cp949) 자료", len(S.load_items("nodata")[0]) == 6))
    finally:
        S.MANUALS = keep

    S.H.log_message = lambda *a: None
    srv = S.ThreadingHTTPServer(("127.0.0.1", 0), S.H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url, code = f"http://127.0.0.1:{srv.server_port}", next(c for c, v in S.CFG["codes"].items() if "*" in v or CID in v)

    def post(**k):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url + "/api/chat", json.dumps({"code": code, "course": CID, **k}).encode(), {"Content-Type": "application/json"}), timeout=60)
            return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    ok.append(check("서버로 퀴즈·응대 시작", "【문제】" in post(mode="quiz", messages=[])[1] and "【상황】" in post(mode="sim", messages=[])[1]))
    ok.append(check("틀린 코드와 없는 골프장은 403", post(code="WRONG", mode="quiz")[0] == 403 and post(course="../config", mode="quiz")[0] == 403))
    keep, S.MODES = S.MODES, ["ask", "quiz"]
    info = json.loads(urllib.request.urlopen(url + "/api/info?code=" + code).read())
    ok.append(check("끈 모드는 화면 목록에서 빠지고 서버도 거절", info["modes"] == ["ask", "quiz"] and post(mode="sim", messages=[])[0] == 403))
    S.MODES = keep
    model, S.CFG["model"] = S.CFG["model"], "not-installed:x"
    st, a = post(mode="ask", messages=[{"role": "user", "content": "그늘집 어디 있어"}])
    ok.append(check("모델이 없으면 까닭을 알려 줌", st == 502 and "이 PC에 없습니다" in a and "【문제】" in post(mode="quiz", messages=[])[1]))
    S.CFG["model"] = model
    srv.shutdown()
    print(f"코드 시험: {sum(ok)}/{len(ok)} 통과")


if __name__ == "__main__":
    what, name = (sys.argv[1:] + ["", ""])[:2]
    if what in ("", "code"):
        run_code()
    if what in ("", "ask"):
        for n in [name] if name else ASK:
            run_ask(n)
    if what in ("", "sim"):
        for n in [name] if name else SIM:
            run_sim(n)
