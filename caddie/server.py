"""까탈스라 야디지북 · 신입 캐디 교육 봇 서버 (로컬 Qwen / Ollama)

실행:  python caddie/server.py            # 이 PC에서만 (http://127.0.0.1:8790)
       python caddie/server.py --lan      # 같은 와이파이의 휴대폰에서도 접속 (http://<PC IP>:8790)

- 골프장 교육 자료: caddie/manuals/<골프장 id>.md  (양식: caddie/manual_template.md, git 제외)
- 설정: caddie/config.json (처음 실행 때 자동 생성, git 제외)
    model  : Ollama 모델 이름
    modes  : 쓸 기능 (없으면 모두). 예: ["ask", "quiz"] 로 적으면 손님 응대 연습이 화면과 서버에서 꺼진다
    codes  : {"접속코드": ["골프장 id", ...] 또는 ["*"]}  ← 캐디에게 나눠 줄 코드
- 봇이 지어내지 못하게 하는 방법
    질문   : AI는 자료 항목의 번호만 고르고, 답은 그 항목의 원문을 그대로 보여 준다
    퀴즈   : 문제, 보기, 정답, 채점, 점수를 모두 코드가 자료에서 만든다 (AI 없이 돌아간다)
    응대   : 상황과 모범 답안은 자료 원문이고, AI는 캐디의 답이 원문과 맞는지만 판정한다
- 시험: python caddie/test_bot.py
"""
import json, math, os, random, re, secrets, sys, threading, time, urllib.error, urllib.request, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MANUALS = os.path.join(HERE, "manuals")
CFG_PATH = os.path.join(HERE, "config.json")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
PORT = 8790
MAX_BODY = 200_000           # 대화 기록보다 큰 요청은 읽지 않는다
TRY_MAX, TRY_SEC = 10, 900   # 접속 코드를 15분에 10번 넘게 틀리면 잠시 막는다
ALLOWED = ("https://leganja77-sketch.github.io",)


def load_cfg():
    if not os.path.exists(CFG_PATH):
        cfg = {"model": "qwen3:14b", "num_ctx": 16384, "codes": {secrets.token_hex(3).upper(): ["*"]}}
        json.dump(cfg, open(CFG_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return json.load(open(CFG_PATH, encoding="utf-8"))


CFG = load_cfg()
MODES = [m for m in ("ask", "sim", "quiz") if m in CFG.get("modes", ["ask", "sim", "quiz"])]  # config.json에 "modes": ["ask", "quiz"]처럼 적으면 나머지는 꺼진다
COURSES = {c["id"]: c for c in json.load(open(os.path.join(ROOT, "data", "courses.json"), encoding="utf-8"))["courses"]}


def manual_ids():
    return sorted(f[:-3] for f in os.listdir(MANUALS) if f.endswith(".md")) if os.path.isdir(MANUALS) else []


def allowed(code):
    ids = CFG["codes"].get(code.strip().upper()) if isinstance(code, str) else None
    if ids is None:
        return None
    return manual_ids() if "*" in ids else [i for i in ids if i in manual_ids()]


_bad, _lock = {}, threading.Lock()


def blocked(ip):
    with _lock:
        n, t = _bad.get(ip, (0, 0))
        if time.time() - t > TRY_SEC:
            _bad.pop(ip, None)
            return False
        return n >= TRY_MAX


def missed(ip):
    with _lock:
        n, t = _bad.get(ip, (0, 0))
        now = time.time()
        _bad[ip] = (1, now) if now - t > TRY_SEC else (n + 1, t)


# ---------- 코스 데이터 요약 (앱 데이터에서 자동) ----------
def _m(p, o):
    return ((p[1] - o[1]) * 111320 * math.cos(math.radians(o[0])), (p[0] - o[0]) * 110540)


def _seg(c, a, b):
    P, B = _m(c, a), _m(b, a)
    L = B[0] ** 2 + B[1] ** 2
    t = max(0, min(1, (P[0] * B[0] + P[1] * B[1]) / L)) if L else 0
    return math.hypot(P[0] - t * B[0], P[1] - t * B[1])


def course_holes(cid):
    """앱 코스 데이터에서 홀별 파, 거리, 벙커, 워터, 그린 면적. 데이터가 없으면 빈 목록"""
    p = os.path.join(ROOT, "data", "c", cid + ".json")
    if not os.path.exists(p):
        return []
    d = json.load(open(p, encoding="utf-8"))
    out = []
    for h in d["f"]:
        # 27홀 이상은 번호가 '메이플1'처럼 코스 이름과 함께 온다
        m = re.fullmatch(r"\s*(\D*?)\s*(\d{1,2})\s*", str(h.get("ref") or ""))
        if h["t"] == "hole" and len(h["p"]) > 1 and m:
            out.append({"hole": (m[1], int(m[2])), "par": str(h.get("par") or ""), "p": h["p"], "bunker": 0, "water": 0, "green": 0.0,
                        "len": round(sum(math.hypot(*_m(b, a)) for a, b in zip(h["p"], h["p"][1:])))})
    for f in d["f"]:
        if not out or f["t"] not in ("bunker", "water", "green") or len(f["p"]) < 3:
            continue
        c = (sum(q[0] for q in f["p"]) / len(f["p"]), sum(q[1] for q in f["p"]) / len(f["p"]))
        best, k = min(((min(_seg(c, a, b) for a, b in zip(h["p"], h["p"][1:])), i) for i, h in enumerate(out)))
        if best > 120:
            continue
        if f["t"] == "green":
            P = [_m(q, f["p"][0]) for q in f["p"]]
            out[k]["green"] += abs(sum(P[i][0] * P[i - 1][1] - P[i - 1][0] * P[i][1] for i in range(len(P)))) / 2
        else:
            out[k][f["t"]] += 1
    return sorted(out, key=lambda h: h["hole"])


# ---------- 교육 자료를 항목으로 나누기 ----------
NONE = "교육 자료에 없는 내용입니다. 선배 캐디나 경기과에 확인하세요."
NEAR = "딱 맞는 답은 찾지 못했습니다. 관련 있을 수 있는 자료입니다. 확실하지 않으면 선배 캐디나 경기과에 확인하세요."
EMPTY = "이 골프장은 교육 자료가 아직 비어 있습니다. 담당자가 교육 자료를 채우면 쓸 수 있습니다."
CLUB = r"(?!\s*(?:아이언|우드|클럽|채|유틸|하이브리드|웨지|째))"


def squash(t):
    return re.sub(r"[^0-9a-z가-힣]", "", t.lower())


def hole_name(hole):
    return (hole[0] + " " if hole[0] else "") + f"{hole[1]}번 홀"


def read_manual(cid):
    b = open(os.path.join(MANUALS, cid + ".md"), "rb").read()
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return b.decode("cp949", "replace")  # 메모장에서 예전 방식으로 저장한 파일


def parse_manual(text):
    """[{sec, key, val, hole, par, src}]. 빈 칸과 양식의 [안내문]은 버린다"""
    items, sec, hole, hlevel, par, parent, faq, last = [], "", None, 0, None, None, None, None
    for raw in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines():
        line = raw.replace("**", "").rstrip()
        m = re.match(r"(#{1,6})\s*(.+)", line)
        if m:
            lv, head = len(m[1]), m[2].strip()
            h = re.search(r"(?:([가-힣A-Za-z]+)(?:\s*코스)?\s+|([가-힣A-Za-z]*))(\d{1,2})\s*번\s*홀", head)
            if h:
                hole, hlevel = ((h[1] or h[2] or ""), int(h[3])), lv
                q = re.search(r"파\s*(\d)", head)
                par = q and q[1]
            else:
                if lv <= hlevel or not hlevel:
                    hole, hlevel, par = None, 0, None
                sec = head
            parent = faq = last = None
            continue
        if not line.strip() or line.lstrip().startswith(">") or re.fullmatch(r"[\s|:\-=_*]+", line):
            last = None if not line.strip() else last
            continue
        ind = len(line) - len(line.lstrip())
        b = re.match(r"\s*(?:[-*•·]|\d{1,2}[.)])\s+(.*)", line)
        t = (b[1] if b else line).strip()
        if t.startswith("|"):
            t, b = " · ".join(x.strip() for x in t.strip("|").split("|") if x.strip()), True
        if re.fullmatch(r"\[[^\]]*\]", t):  # 양식의 안내문이 그대로 남은 줄
            continue
        q = re.match(r"(?:Q|질문)\s*[:.：]\s*(.*)", t)
        a = re.match(r"(?:A|답변?)\s*[:.：]\s*(.*)", t)
        if q:
            faq, last = q[1].strip(), None
            continue
        if a and faq is not None:
            last = {"sec": sec, "key": faq, "val": a[1].strip(), "hole": hole, "par": par, "src": "faq"}
            items.append(last)
            faq = None
            continue
        if not b and ind and last:  # 들여 쓴 줄은 앞 항목에 이어진다
            last["val"] = (last["val"] + " " + t).strip()
            continue
        k = re.match(r"([^:：]{1,30})[:：](?!\d)\s*(.*)", t)
        key, val = (k[1].strip(), k[2].strip()) if k else ("", t)
        if parent and ind <= parent[0]:
            parent = None
        if k and not val:
            parent, last = (ind, key), None
            continue
        if parent:
            key = parent[1] + (" · " + key if key else "")
        last = {"sec": sec, "key": key, "val": val, "hole": hole, "par": par, "src": "manual"}
        items.append(last)
    real = lambda v: len(squash(re.sub(r"\[[^\]]*\]", "", v))) >= 2
    return [i for i in items if real(i["val"]) and (i["src"] != "faq" or real(i["key"]))]


def map_items(holes):
    """지도에서 계산한 홀별 한 줄과, 코스 전체를 세어 만든 줄"""
    out = []
    add = lambda key, val, hole=None: out.append({"sec": "앱 지도", "key": key, "val": val, "hole": hole, "par": None, "src": "map"})
    for h in holes:
        add("", (f"파{h['par']}, " if h["par"] else "") + f"티~그린 약 {h['len']}m, 벙커 {h['bunker']}개, 워터(물) {'있음 ' + str(h['water']) + '곳' if h['water'] else '없음'}"
            + (f", 그린 면적 약 {round(h['green'])}㎡" if h["green"] else ""), h["hole"])
    if len(holes) >= 9 and len({h["hole"] for h in holes}) == len(holes):
        names = lambda hs: ", ".join(hole_name(h["hole"]) for h in hs) or "없음"
        pars = all(h["par"] for h in holes)
        add("홀 수", f"{len(holes)}홀" + (f", 파 합계 {sum(int(h['par']) for h in holes)}" if pars else ""))
        if pars:
            for p in "345":
                add(f"파{p} 홀", names([h for h in holes if h["par"] == p]))
        for word, pick in (("가장 긴 홀", max), ("가장 짧은 홀", min)):
            h = pick(holes, key=lambda h: h["len"])
            add(word, f"{hole_name(h['hole'])}, 약 {h['len']}m")
        add("워터(물)가 있는 홀", names([h for h in holes if h["water"]]))
        top = max(h["bunker"] for h in holes)
        add("벙커가 가장 많은 홀", f"{names([h for h in holes if h['bunker'] == top])}, {top}개")
        add("벙커가 없는 홀", names([h for h in holes if not h["bunker"]]))
    return out


def load_items(cid):
    holes = course_holes(cid)
    return parse_manual(read_manual(cid)), map_items(holes), holes


def label(i):
    return " ".join(x for x in (i["hole"] and hole_name(i["hole"]), i["key"]) if x) or i["sec"]


# ---------- 질문 모드: AI는 항목을 고르기만 한다 ----------
# 손님이 자주 묻지만 자료에 없으면 비슷한 항목을 고르기 쉬운 것. 같은 줄의 말은 같은 뜻으로 본다
TOPICS = ("화장실 변기 세면장", "주차 발렛", "식당 레스토랑 조식 메뉴", "흡연 담배", "락커 라커 로커", "샤워 사우나 목욕", "자판기 편의점",
          "프로샵 매장", "연습장 연습그린", "병원 약국 응급실", "택시 버스 셔틀", "그린피 요금 가격 캐디피 카트비", "예약 취소", "전화번호 연락처", "와이파이 wifi", "충전")
PLAY = re.compile(r"공략|경사|브레이크|멘트|티샷|두 번째|세 번째|세컨|어떻게 (치|쳐|칠)|어디로 (치|쳐|칠)|어디를 (보|봐)")


def llm(prompt, schema, n=200):
    body = {"model": CFG["model"], "stream": False, "think": False, "keep_alive": "30m", "format": schema,
            "options": {"num_ctx": CFG.get("num_ctx", 16384), "temperature": 0, "num_predict": n}, "messages": [{"role": "user", "content": prompt}]}
    r = urllib.request.urlopen(urllib.request.Request(OLLAMA + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=180)
    try:
        return json.loads(json.loads(r.read())["message"]["content"])
    except (ValueError, KeyError, TypeError):
        return {}


def asked_holes(text, courses):
    """질문에 나온 홀 번호와 코스 이름"""
    nums = re.findall(r"(?<!\d)(\d{1,2})\s*번\s*홀", text) or re.findall(r"(?<!\d)(\d{1,2})\s*번" + CLUB, text)
    low, found = squash(text), set()
    for c in courses:
        found |= {int(x) for x in re.findall(re.escape(squash(c)) + r"(?:코스)?(\d{1,2})(?!\d)", low)}
    return {int(x) for x in nums} | found, {c for c in courses if squash(c) in low}


def near(question, items, limit=9000):
    """자료가 길면 질문과 글자가 많이 겹치는 항목만 남긴다 (순서는 그대로)"""
    if sum(len(i["val"]) + len(label(i)) for i in items) <= limit:
        return items
    two = lambda t: {t[k:k + 2] for k in range(len(t) - 1)}
    q, room, keep = two(squash(question)), limit, set()
    for k in sorted(range(len(items)), key=lambda k: -len(q & two(squash(items[k]["sec"] + label(items[k]) + items[k]["val"])))):
        room -= len(items[k]["val"]) + len(label(items[k]))
        if room < 0:
            break
        keep.add(k)
    return [i for k, i in enumerate(items) if k in keep]


def overlap(question, pool, n=3):
    """질문과 두 글자씩 겹치는 항목. 여러 항목에 흔한 말(손님, 그린)은 낮게, 드문 말은 높게 친다"""
    two = lambda t: {t[k:k + 2] for k in range(len(t) - 1)}
    grams, q = [two(squash(label(i) + i["val"])) for i in pool], two(squash(question))
    score = [sum(1 / sum(g in x for x in grams) for g in q & x) for x in grams]
    return [pool[k] for k in sorted(range(len(pool)), key=lambda k: -score[k])[:n] if score[k] >= .2]


WATER, FILL = r"(?:물|연못|워터|해저드)", r"(?:이|가|은|는|을|를|와|과|랑|하고|도|에|의|야|요|이야|이에요|예요|인가|인가요|이지|지|좀|다|전부|모두|어디|어디어디|몇|번|번이|몇번|번호|알려|줘|주세요|알려줘|뭐|뭐뭐|있어|있나|있나요|있지|있니|없어|없나|돼|되|총|개|개야|얼마|얼마나|홀)*"
TOTALS = ((WATER + r"(?:이|가)?있는홀", "워터(물)가 있는 홀"), (r"벙커(?:가|이)?(?:하나도)?없는홀", "벙커가 없는 홀"), (r"벙커(?:가|이)?(?:제일|가장)많은홀", "벙커가 가장 많은 홀"),
          (r"(?:제일|가장)긴홀", "가장 긴 홀"), (r"(?:제일|가장)짧은홀", "가장 짧은 홀"), (r"파3홀", "파3 홀"), (r"파4홀", "파4 홀"), (r"파5홀", "파5 홀"))


def map_fact(question, mp, on_map):
    """파, 거리, 벙커 수, 물이 있는지만 묻는 말은 AI 없이 지도 자료로 답한다. 다른 말이 섞이면 None"""
    t = squash(question)
    for pat, key in TOTALS:
        if re.fullmatch(FILL + pat + FILL, t):
            return [i for i in mp if i["key"] == key]
    rest = re.sub(r"\d{1,2}번홀?", "", t)
    for i in on_map:
        rest = rest.replace(squash(i["hole"][0]), "") if i["hole"][0] else rest
    if on_map and rest and re.fullmatch(FILL + r"(?:(?:몇파|파|거리|길이|몇미터|벙커|개수|갯수|" + WATER + r")" + FILL + r")+", rest):
        return on_map
    return None


COMMON = "오비 하얀 하양 흰색 아침 오전 오후 저녁 전체 외국인 손님 고객 캐디 클럽하우스 그늘집 컨시드 오케이 티샷 세컨샷 카트 그린 벙커 연못 티오프 골프장"


def strange_name(question, own):
    """이 골프장 자료에 없는 이름(목록에 없는 다른 골프장일 수 있다)이 질문에 붙어 있는지"""
    got = llm(f"[질문]\n{question}\n\n이 질문에 골프장이나 리조트의 이름(고유명사)이 나오면 name에 질문에 적힌 글자 그대로 옮긴다."
              " 시설(그늘집, 클럽하우스), 골프 용어, 사람을 부르는 말은 이름이 아니다. 없으면 빈 글자로 둔다.",
              {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}, 30)
    word = (str(got.get("name") or "").split() or [""])[0]
    stem = squash(re.sub(r"(에서는|에서|에는|은|는|이|가|의|에|을|를|도)$", "", word))
    return len(stem) >= 2 and not re.search(r"\d", stem) and stem in squash(question) and stem not in squash(own + COMMON)


def other_course(cid, question, own):
    """질문에 다른 골프장 이름이 나오는지. own은 이 골프장 자료에 나오는 글 전부"""
    low = squash(question)
    if re.search(r"(다른|딴|옆|근처)골프장", low):
        return True
    tail = r"(cc|gc|씨씨|컨트리클럽|골프클럽|골프앤리조트|골프리조트|골프장|리조트|골프|클럽)"
    mine = squash(COURSES.get(cid, {}).get("n") or "") + squash(own)
    if any(squash(w) not in mine for w in re.findall(r"[가-힣A-Za-z]{2,}\d{2,}", question)):  # '스카이72'처럼 숫자가 붙은 이름
        return True
    for c in COURSES.values():
        name = squash(c.get("n") or "")
        base = re.sub(tail + "+$", "", name)
        if len(base) < 2 or base in mine:
            continue
        if len(base) >= 3 and any(squash(w).startswith(base) for w in question.split()) or re.search(re.escape(base) + r"(" + tail + r"|\d{1,2}번)", low):
            return True
    return False


def answer(cid, msgs):
    man, mp, holes = load_items(cid)
    if not man and not mp:
        return EMPTY
    question = msgs[-1]["content"]
    low = question.lower()
    everything = " ".join(i["sec"] + " " + i["key"] + " " + i["val"] for i in man).lower()
    for words in TOPICS:
        w = words.split()
        if any(x in low for x in w) and not any(x in everything for x in w):
            return NONE
    courses = {i["hole"][0] for i in man + mp if i["hole"] and i["hole"][0]}
    if other_course(cid, question, everything + " ".join(courses)):
        return NONE
    nums, names = asked_holes(question, courses)
    if not nums and len(question) <= 15 and not names:  # "그린 경사는?"처럼 이어서 묻는 말
        for m in reversed(msgs[:-1]):
            if m["role"] == "user":
                nums, names = asked_holes(m["content"], courses)
                if len(nums) == 1 and re.search(r"경사|공략|티샷|샷|멘트|거리|길이|파|벙커|물|연못|그린", question):
                    question = f"{' '.join(names)} {min(nums)}번 홀 {question}".strip()
                break
    fits = lambda i: not i["hole"] or not nums or (i["hole"][1] in nums and (not names or not i["hole"][0] or i["hole"][0] in names))
    of_hole = [i for i in man + mp if i["hole"] and nums and fits(i)]
    on_map = [i for i in of_hole if i["src"] == "map"]
    if nums and not of_hole:
        return f"{'·'.join(map(str, sorted(nums)))}번 홀은 교육 자료와 지도 자료에 없습니다. 홀 번호를 확인해 주세요."
    extra = "\n지도 자료에 있는 것:\n" + "\n".join(f"· {label(i)}: {i['val']}" for i in on_map) if on_map else ""
    if nums and PLAY.search(question) and not any(i["src"] != "map" for i in of_hole):
        return f"교육 자료에 {hole_name(('', min(nums)))} 공략은 없습니다. 선배 캐디나 경기과에 확인하세요." + extra
    fact = map_fact(question, mp, on_map)
    if fact:
        return "\n".join(f"· {label(i)}: {i['val']}" for i in fact) + f"\n\n[근거: {COURSES.get(cid, {}).get('n') or cid} 앱 지도에서 계산(현장 측량 아님)]"
    pool = near(question, [i for i in man + mp if fits(i)])
    talk = "\n".join(("캐디: " if m["role"] == "user" else "도우미: ") + m["content"][:300] for m in msgs[-3:-1])
    got = llm("골프장 교육 자료의 항목 목록이다.\n" + "\n".join(f"{k}. [{i['sec']}] {label(i)}: {i['val']}" for k, i in enumerate(pool, 1))
              + "\n\n신입 캐디의 질문에 답이 적혀 있는 항목의 번호를 고른다. 가장 잘 맞는 것부터 최대 3개. 질문한 바로 그것이 적혀 있지 않으면 빈 목록으로 둔다."
              + " 이름이 비슷하거나 분야만 같은 항목은 고르지 않는다. 홀에서 조심할 것을 물으면 그 홀의 벙커와 워터가 적힌 항목도 답이다."
              + f" other에는 질문에 이 골프장({COURSES.get(cid, {}).get('n') or cid})이 아닌 다른 골프장의 이름이 나오면 그 이름을 그대로 적고, 없으면 빈 글자로 둔다."
              + (f"\n\n[앞 대화]\n{talk}" if talk else "") + f"\n\n[질문]\n{question}",
              {"type": "object", "properties": {"other": {"type": "string"}, "ids": {"type": "array", "items": {"type": "integer"}, "maxItems": 3}}, "required": ["other", "ids"]}, 80)
    other = squash(str(got.get("other") or ""))
    if len(other) >= 2 and other in squash(question) and other not in squash(everything) and other not in squash(COURSES.get(cid, {}).get("n") or ""):
        return NONE
    ids = got.get("ids") if isinstance(got.get("ids"), list) else []
    pick = [pool[k - 1] for k in dict.fromkeys(ids) if isinstance(k, int) and 1 <= k <= len(pool)]
    tried, sure = pick, {}
    def check(i):
        sure[id(i)] = confirm(question, talk, i)
        if i["hole"] and not nums:  # 홀을 묻지 않았으면 특정 홀의 글은 관련 자료로만 보여 준다
            sure[id(i)] = min(sure[id(i)], 1)
        return sure[id(i)]
    pick = [i for i in tried if check(i)]
    if not pick:  # 고르기에서 놓쳤을 수 있으니, 드문 낱말이 겹치는 항목을 같은 확인에 한 번 더 부친다
        pick = [i for i in overlap(question, [i for i in pool if i["src"] != "map"]) if i not in tried and check(i)]
    if not pick:
        return NONE + extra
    best = [i for i in pick if sure[id(i)] == 2]
    if best and strange_name(msgs[-1]["content"], everything + (COURSES.get(cid, {}).get("n") or "") + " ".join(courses)):
        best = []
    pick, head = (best, "") if best else (pick[:2], NEAR + "\n")
    mine = (COURSES.get(cid, {}).get("n") or cid) + " "
    src = list(dict.fromkeys(mine + ("앱 지도에서 계산(현장 측량 아님)" if i["src"] == "map" else "교육 자료 > " + i["sec"]) for i in pick))
    return head + "\n".join((f"· {label(i)}: " if head or len(pick) > 1 or i["src"] != "faq" else "") + i["val"] for i in pick) + f"\n\n[근거: {', '.join(src)}]"


def confirm(question, talk, i):
    """고른 항목 하나만 보여 주고, 물어본 그것이 정말 적혀 있는지 다시 확인한다. 2 확실, 1 비슷함, 0 아님"""
    got = llm(f"[항목]\n{label(i)}: {i['val']}\n" + (f"\n[앞 대화]\n{talk}\n" if talk else "") + f"\n[질문]\n{question}\n\n"
              "질문이 무엇을 묻는지 asked에 짧게 적는다. 항목의 글에서 그것에 답이 되는 부분을 quote에 글자 그대로 옮긴다. 없으면 빈 글자로 둔다."
              " 항목만 읽고 질문에 답할 수 있으면 ok를 true, 짐작해야 하거나 다른 시설·다른 상황·다른 골프장의 이야기이면 false로 한다.",
              {"type": "object", "properties": {"asked": {"type": "string"}, "quote": {"type": "string"}, "ok": {"type": "boolean"}}, "required": ["asked", "quote", "ok"]}, 200)
    q = squash(str(got.get("quote") or ""))
    if got.get("ok") is not True or len(q) < 2 or q not in squash(label(i) + i["val"]):
        return 0
    # 비슷한 것을 같은 것으로 보는 실수를 막는다: 무엇에 대한 질문이고 무엇에 대한 글인지 나란히 적고 견준다
    got = llm((f"[앞 대화]\n{talk}\n\n" if talk else "") + f"[질문]\n{question}\n\n[글]\n{label(i)}: {i['val']}\n\n"
              "want: 질문한 사람이 알고 싶은 것(무엇의 무엇)을 짧게.\nhas: 글에 적힌 것 가운데 그것에 가장 가까운 것을 짧게.\n"
              "same: 글이 want를 바로 알려 주면 yes. 물건, 장소, 색, 사람, 성질(종류·가격·시간·개수·위치) 가운데 하나라도 다르거나 글에 없는 것을 짐작해야 하면 no."
              " 말만 다르고 뜻이 같은 것(오비와 OB, 오케이와 컨시드, 연못과 워터, 흰색과 하얀색)은 yes.",
              {"type": "object", "properties": {"want": {"type": "string"}, "has": {"type": "string"}, "same": {"type": "string", "enum": ["yes", "no"]}}, "required": ["want", "has", "same"]}, 160)
    return 2 if got.get("same") == "yes" else 1


# ---------- 퀴즈: 문제와 채점을 모두 코드가 한다 ----------
MARK = "가나다라"


def sentences(t):
    return [x.strip() for x in re.split(r"(?<=[.!?。])\s+", t) if len(squash(x)) >= 2]


def alike(a, b):
    """두 글에 거의 같은 문장이 있으면 보기로 함께 쓰지 않는다"""
    two = lambda t: {t[k:k + 2] for k in range(len(t) - 1)}
    for x in sentences(a):
        for y in sentences(b):
            p, q = two(squash(x)), two(squash(y))
            if p and q and len(p & q) / min(len(p), len(q)) > .45:
                return True
    return False


def short(t, n=90):
    out = ""
    for x in sentences(t):
        if out and len(out) + len(x) > n:
            break
        out += (" " if out else "") + x
    return out or t


def quiz_bank(cid):
    """{문제: {choices, answer, src, kind}}. 같은 자료면 언제나 같은 문제와 보기 순서가 나온다"""
    man, _, holes = load_items(cid)
    bank = {}

    def add(kind, q, right, wrong, src, keep_order=False):
        rnd = random.Random(zlib.crc32(q.encode()))
        wrong = list(dict.fromkeys(w for w in wrong if w != right))
        if not wrong or q in bank:
            return
        ch = [right] + (wrong if keep_order else rnd.sample(wrong, min(3, len(wrong))))
        ch = sorted(ch) if keep_order else rnd.sample(ch, len(ch))
        bank[q] = {"choices": ch, "answer": ch.index(right), "src": src, "kind": kind}

    said = {i["hole"]: i["par"] for i in man if i["hole"] and i["par"]}
    seen = [h["hole"] for h in holes]
    for h in holes:
        if seen.count(h["hole"]) > 1:
            continue
        n, src = hole_name(h["hole"]), "앱 지도에서 계산(현장 측량 아님)"
        if h["par"] in ("3", "4", "5") and said.get(h["hole"], h["par"]) == h["par"]:
            add("파", f"{n}은 파 몇인가요?", f"파{h['par']}", ["파3", "파4", "파5"], src, True)
        add("거리", f"{n}의 티에서 그린까지 거리는 약 몇 m인가요?", f"약 {h['len']}m", [f"약 {h['len'] + d}m" for d in (-120, -60, 60, 120) if h["len"] + d > 60], src)
        add("벙커", f"{n}의 벙커는 지도에서 몇 개인가요?", f"{h['bunker']}개", [f"{h['bunker'] + d}개" for d in (-4, -2, 2, 4) if h["bunker"] + d >= 0], src)
    words = lambda k: {w for w in re.findall(r"[0-9A-Za-z가-힣]{2,}", k)}
    for i in man:
        if not i["key"] or "○○" in i["val"]:
            continue
        if i["hole"]:
            others = [j for j in man if j["hole"] and j["hole"] != i["hole"] and j["key"] == i["key"]]
            q = f"{hole_name(i['hole'])}의 '{i['key']}' 항목에 적힌 내용은 무엇인가요?"
        else:
            others = [j for j in man if not j["hole"] and j["key"] and (j["src"] == i["src"]) and j["sec"] == i["sec"] and not words(j["key"]) & words(i["key"])]
            q = (f"손님이 \"{i['key']}\" 하고 물으면 교육 자료의 답변은 무엇인가요?" if i["src"] == "faq" else f"[{i['sec']}] '{i['key']}' 항목에 적힌 내용은 무엇인가요?")
        right, wrong = short(i["val"]), []
        rnd = random.Random(zlib.crc32(("o" + q).encode()))
        for j in rnd.sample(others, len(others)):
            w = short(j["val"])
            if "○○" not in w and not any(alike(w, x) for x in [right, i["val"]] + wrong):
                wrong.append(w)
        if len(wrong) >= 2 and sum(1 for j in man if (j["sec"], j["hole"], j["key"]) == (i["sec"], i["hole"], i["key"])) == 1:
            add("공략" if i["hole"] else "응대·룰", q, right, wrong, "교육 자료 > " + i["sec"])
    return bank


def quiz_pick(b, text):
    """캐디의 답이 몇 번째 보기인지. 모른다고 하면 -1, 알아볼 수 없으면 None"""
    t, low = text.strip(), squash(text)
    m = re.fullmatch(r"\(?([가나다라])\)?\s*(?:번|[.)])?(?:\s*(?:이요|요|입니다))?\s*[.!]?", t)
    if m:
        k = MARK.index(m[1])
        return k if k < len(b["choices"]) else None
    if re.search(r"모르|몰라|패스|넘어", t):
        return -1
    same = [k for k, c in enumerate(b["choices"]) if squash(c) == low]
    if same:
        return same[0]
    m = re.match(r"\(?([가나다라])\)?\s*[.)]\s*(.+)", t)  # "나. 파4"처럼 보기를 통째로 적은 답
    if m and MARK.index(m[1]) < len(b["choices"]) and squash(m[2]) in squash(b["choices"][MARK.index(m[1])]):
        return MARK.index(m[1])
    num = re.findall(r"\d+", t)
    if b["kind"] in ("파", "거리", "벙커"):  # 숫자로 답하면 보기 번호가 아니라 값으로 본다
        same = [k for k, c in enumerate(b["choices"]) if len(num) == 1 and re.findall(r"\d+", c) == num]
        return same[0] if same else None
    m = re.fullmatch(r"([1-4])\s*번?", t)
    if m and int(m[1]) <= len(b["choices"]):
        return int(m[1]) - 1
    same = [k for k, c in enumerate(b["choices"]) if len(low) >= 5 and low in squash(c)]
    return same[0] if len(same) == 1 else None


def quiz_show(q, b):
    return f"【문제】{q}\n" + "\n".join(f"{MARK[k]}. {c}" for k, c in enumerate(b["choices"]))


def quiz(cid, msgs, rnd=random):
    bank = quiz_bank(cid)
    if not bank:
        return EMPTY
    right = total = 0
    used, now, head = [], None, ""
    for m in msgs:
        if m["role"] == "assistant":
            q = re.search(r"【문제】(.+)", m["content"])
            now = q[1].strip() if q else None
            if now and now not in used:
                used.append(now)
        elif now:
            b = bank.get(now)
            if not b:
                head, now = "교육 자료가 바뀌어 앞 문제는 채점하지 않습니다.\n\n", None
                continue
            k = quiz_pick(b, m["content"])
            if k is None:
                head = "가, 나, 다, 라 가운데 하나로 답해 주세요. 모르면 '모름'이라고 적으세요.\n\n"
                continue
            total += 1
            right += k == b["answer"]
            head = (f"【채점】{'정답입니다.' if k == b['answer'] else '오답입니다.' if k >= 0 else '정답을 알려 드립니다.'}\n정답: {MARK[b['answer']]}. {b['choices'][b['answer']]}\n"
                    f"근거: {b['src']}\n점수: {right}/{total}\n\n")
            now = None
    if now and now in bank:  # 알아볼 수 없는 답이었으면 같은 문제를 다시 보여 준다
        return head + quiz_show(now, bank[now])
    left = [q for q in bank if q not in used]
    if not left:
        return head + f"준비된 {len(bank)}문제를 모두 풀었습니다. '새로 시작'을 누르면 처음부터 다시 풉니다."
    kind = rnd.choice(sorted({bank[q]["kind"] for q in left}))
    q = rnd.choice([q for q in left if bank[q]["kind"] == kind])
    return head + quiz_show(q, bank[q])


# ---------- 손님 응대 연습: 상황과 모범 답안은 자료 원문, AI는 판정만 ----------
def sim_bank(cid):
    """{상황 글: {points, ment, src}}"""
    man = load_items(cid)[0]
    bank = {}
    ment = {i["hole"]: i["val"] for i in man if i["hole"] and "멘트" in i["key"]}
    for i in man:
        k, guest, place = i["key"], None, ""
        if not k or "멘트" in k:
            continue
        if i["src"] == "faq":
            place, guest = "손님이 묻습니다.", k
        elif i["hole"]:
            place = f"{hole_name(i['hole'])}입니다."
            guest = ("이 홀 티샷은 어디를 보고 치면 될까요?" if "티샷" in k else "그린이 어느 쪽으로 흐르나요?" if re.search("경사|브레이크", k)
                     else f"{k}은 어떻게 치는 게 좋을까요?" if "샷" in k else None)
        elif re.search("응대|VIP|서비스|매뉴얼", i["sec"]):
            place = f"[{i['sec']}] '{k}' 상황입니다. 어떻게 하실지 말해 보세요."
        else:
            place, guest = f"손님이 '{k}'에 대해 묻습니다.", f"여기 '{k}'에 대해 알려 주세요."
        if place and (guest or not i["hole"]):
            text = f"【상황】{place}" + (f"\n【손님】\"{guest}\"" if guest else "")
            bank.setdefault(text, {"points": sentences(i["val"]), "val": i["val"], "src": i["sec"],
                                   "ment": ment.get(i["hole"]) if i["hole"] and "티샷" in k else None})
    return bank


def judge(text, b, reply):
    """('맞음'|'부족'|'다름', 말한 문장 번호들, 자료에 없는 숫자들)"""
    nums = lambda t: set(re.findall(r"\d+(?:\.\d+)?", t))
    odd = sorted(nums(reply) - nums(text + b["val"] + (b["ment"] or "")))
    unit = lambda t: set(re.findall(r"\d+(?:벌타|클럽|타째)", re.sub(r"\s", "", t)))  # '무벌타'를 '1벌타'라고 하는 실수는 글자로 잡는다
    odd += sorted(unit(reply) - unit(text + b["val"] + (b["ment"] or "")))
    n = len(b["points"])
    got = llm("골프장 교육 자료와 신입 캐디의 답을 문장마다 견준다.\n\n" + text + "\n\n[교육 자료]\n"
              + "\n".join(f"{k}. {p}" for k, p in enumerate(b["points"], 1)) + (f"\n(참고 안내 문장: {b['ment']})" if b["ment"] else "") + f"\n\n[캐디의 답]\n{reply[:1000]}\n\n"
              "자료의 문장 번호 순서대로 하나씩 적는다.\nguide: 자료 문장이 정한 것(방향, 장소, 숫자, 누가, 무엇을 한다/하지 않는다)을 짧게.\ncaddie: 캐디의 답에서 같은 것에 대해 말한 부분. 말하지 않았으면 '없음'.\n"
              "verdict: 말투가 달라도 뜻이 같으면 same, 캐디가 그것에 대해 말하지 않았으면 none, 방향·장소·숫자·누가·하는지 마는지 가운데 하나라도 다르면 different."
              "\n마지막 conflict는 캐디가 자료에서 하지 말라는 일을 하거나 자료와 반대로 말한 것이 있으면 true.",
              {"type": "object", "properties": {"points": {"type": "array", "minItems": n, "maxItems": n, "items": {"type": "object", "properties": {
                  "guide": {"type": "string"}, "caddie": {"type": "string"}, "verdict": {"type": "string", "enum": ["same", "none", "different"]}}, "required": ["guide", "caddie", "verdict"]}},
                                                "conflict": {"type": "boolean"}}, "required": ["points", "conflict"]}, 60 + 160 * n)
    st = got.get("points") if isinstance(got.get("points"), list) else []
    if len(st) != n or not all(isinstance(x, dict) for x in st):
        return None, [], odd
    st = ["none" if squash(str(x.get("caddie"))) in ("", "없음") else x.get("verdict") for x in st]  # 말하지 않은 것은 틀린 것이 아니다
    said = [k for k, x in enumerate(st) if x == "same"]
    return ("다름" if got.get("conflict") or "different" in st or odd else "맞음" if said else "부족"), said, odd


def sim(cid, msgs, rnd=random):
    bank = sim_bank(cid)
    if not bank:
        return EMPTY
    used, head = [], ""
    for m in msgs:
        if m["role"] == "assistant":
            used += [t for t in bank if m["content"].endswith(t)]
    now = next((t for t in bank if len(msgs) > 1 and msgs[-2]["role"] == "assistant" and msgs[-2]["content"].endswith(t)), None)
    if now and msgs[-1]["role"] == "user":
        b = bank[now]
        verdict, said, odd = judge(now, b, msgs[-1]["content"])
        if verdict is None:
            head = "【평가】이번 답은 판정하지 못했습니다. 아래 교육 자료와 직접 견주어 보세요.\n"
        else:
            head = "【평가】" + {"맞음": "교육 자료와 맞습니다.", "부족": "교육 자료의 핵심이 빠졌습니다.", "다름": "교육 자료와 다른 내용이 있습니다. 다시 확인하세요."}[verdict] + "\n"
            if odd:
                head += f"· 자료에 없는 숫자: {', '.join(odd)}\n"
            miss = [p for k, p in enumerate(b["points"]) if k not in said]
            if verdict == "맞음" and miss:
                head += "· 더 말하면 좋은 것: " + " ".join(miss) + "\n"
        head += f"【교육 자료】{b['val']}\n" + (f"【안내 멘트】{b['ment']}\n" if b["ment"] else "") + f"[근거: 교육 자료 > {b['src']}]\n\n"
    left = [t for t in bank if t not in used] or [t for t in bank if t != now] or list(bank)
    return head + rnd.choice(left)


def chips(cid):
    """화면의 질문 예시. 그 골프장 자료에 실제로 있는 것만"""
    man, mp, _ = load_items(cid)
    out = [i["key"] for i in man if i["src"] == "faq"][:2]
    out += [f"{hole_name(i['hole'])} {i['key']} 알려줘" for i in man if i["hole"] and i["key"] and "멘트" not in i["key"]][:2]
    out += [f"{hole_name(i['hole'])} 파와 거리 알려줘" for i in mp if i["hole"]][:1]
    return out


def model_error(e):
    if isinstance(e, urllib.error.HTTPError) and e.code == 404:
        return f"설정된 AI 모델({CFG['model']})이 이 PC에 없습니다. caddie/config.json의 model을 설치된 이름으로 바꿔 주세요."
    return f"로컬 AI(Ollama)에 연결하지 못했습니다: {e}"


# ---------- HTTP ----------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        sys.stderr.write("[caddie] " + re.sub(r"code=[^&\s]*", "code=***", fmt % a) + "\n")  # 접속 코드는 남기지 않는다

    def cors(self):
        o = self.headers.get("Origin", "")
        if o in ALLOWED or o.startswith(("http://localhost", "http://127.0.0.1")):
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Vary", "Origin")

    def send_json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def send_text(self, t):
        b = t.encode()
        self.send_response(200)
        self.cors()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/caddie.html"):
            b = open(os.path.join(ROOT, "caddie.html"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif u.path == "/api/info":
            ip = self.client_address[0]
            if blocked(ip):
                return self.send_json(429, {"error": "접속 코드를 여러 번 틀렸습니다. 15분 뒤에 다시 해 주세요."})
            ids = allowed(parse_qs(u.query).get("code", [""])[0])
            if ids is None:
                missed(ip)
                return self.send_json(403, {"error": "접속 코드가 맞지 않습니다."})
            out = []
            for i in ids:
                head = read_manual(i)[:400]
                out.append({"id": i, "n": COURSES.get(i, {}).get("n") or i, "example": "(예시)" in head or "가상 자료" in head, "chips": chips(i)})
            self.send_json(200, {"courses": out, "model": CFG["model"], "modes": MODES})
        else:
            self.send_json(404, {"error": "없는 주소입니다."})

    def do_POST(self):
        if urlparse(self.path).path != "/api/chat":
            return self.send_json(404, {"error": "없는 주소입니다."})
        ip = self.client_address[0]
        if blocked(ip):
            self.close_connection = True
            return self.send_json(429, {"error": "접속 코드를 여러 번 틀렸습니다. 15분 뒤에 다시 해 주세요."})
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 <= n <= MAX_BODY:
                self.close_connection = True
                return self.send_json(413, {"error": "내용이 너무 깁니다."})
            req = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(req, dict) or not isinstance(req.get("messages", []), list):
                raise ValueError
        except Exception:
            return self.send_json(400, {"error": "요청 형식이 잘못되었습니다."})
        ids = allowed(req.get("code"))
        cid, mode = req.get("course"), req.get("mode", "ask")
        if mode not in ("ask", "sim", "quiz"):
            mode = "ask"
        if ids is None:
            missed(ip)
        if ids is None or cid not in ids:
            return self.send_json(403, {"error": "접속 코드가 맞지 않거나 이 골프장 자료가 없습니다."})
        if mode not in MODES:
            return self.send_json(403, {"error": "이 기능은 꺼져 있습니다."})
        msgs = [{"role": m["role"], "content": m["content"][:2000]} for m in req.get("messages", [])
                if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)]
        try:
            if mode == "quiz":
                out = quiz(cid, msgs)
            elif mode == "sim":
                out = sim(cid, msgs)
            elif msgs and msgs[-1]["role"] == "user" and msgs[-1]["content"].strip():
                out = answer(cid, msgs)
            else:
                out = "궁금한 것을 적어 주세요. 교육 자료와 앱 지도에 있는 내용으로 답합니다."
        except (urllib.error.URLError, OSError) as e:
            return self.send_json(502, {"error": model_error(e)})
        self.send_text(out)


if __name__ == "__main__":
    host = "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1"
    print(f"캐디 교육 봇 서버: http://{'<이 PC의 IP>' if host == '0.0.0.0' else '127.0.0.1'}:{PORT}  · 모델 {CFG['model']}")
    print(f"교육 자료: {len(manual_ids())}곳 · 접속 코드는 caddie/config.json 에 있습니다")
    ThreadingHTTPServer((host, PORT), H).serve_forever()
