"""까탈스라 야디지북 · 신입 캐디 교육 봇 서버 (로컬 Qwen / Ollama)

실행:  python caddie/server.py            # 이 PC에서만 (http://127.0.0.1:8790)
       python caddie/server.py --lan      # 같은 와이파이의 휴대폰에서도 접속 (http://<PC IP>:8790)

- 골프장 교육 자료: caddie/manuals/<골프장 id>.md  (양식: caddie/manual_template.md, git 제외)
- 설정: caddie/config.json (처음 실행 때 자동 생성, git 제외)
    model  : Ollama 모델 이름
    codes  : {"접속코드": ["골프장 id", ...] 또는 ["*"]}  ← 캐디에게 나눠 줄 코드
- 봇은 교육 자료 + 앱 코스 데이터(홀별 파·거리·벙커·워터)에 있는 내용으로만 답하게 되어 있다.
"""
import json, math, os, re, secrets, sys, threading, time, urllib.error, urllib.request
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
        cfg = {"model": "qwen4-unsloth:iq4-xs-32k", "num_ctx": 16384, "codes": {secrets.token_hex(3).upper(): ["*"]}}
        json.dump(cfg, open(CFG_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return json.load(open(CFG_PATH, encoding="utf-8"))


CFG = load_cfg()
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


def course_facts(cid):
    p = os.path.join(ROOT, "data", "c", cid + ".json")
    if not os.path.exists(p):
        return "코스 데이터 없음"
    d = json.load(open(p, encoding="utf-8"))
    # 27홀 이상은 번호가 '메이플1'처럼 코스 이름과 함께 온다
    def order(h):
        m = re.match(r"\s*(\D*)(\d*)", str(h.get("ref") or ""))
        return (m[1], int(m[2] or 0))
    holes = sorted([f for f in d["f"] if f["t"] == "hole" and len(f["p"]) > 1], key=order)
    if not holes:
        return "홀별 코스 데이터 없음"
    info = [{"bunker": 0, "water": 0, "green": 0.0} for _ in holes]
    for f in d["f"]:
        if f["t"] not in ("bunker", "water", "green") or len(f["p"]) < 3:
            continue
        c = (sum(q[0] for q in f["p"]) / len(f["p"]), sum(q[1] for q in f["p"]) / len(f["p"]))
        best, bi = min((min(_seg(c, h["p"][j], h["p"][j + 1]) for j in range(len(h["p"]) - 1)), i) for i, h in enumerate(holes))
        if best > 120:
            continue
        if f["t"] == "green":
            P = [_m(q, f["p"][0]) for q in f["p"]]
            info[bi]["green"] += abs(sum(P[i][0] * P[i - 1][1] - P[i - 1][0] * P[i][1] for i in range(len(P)))) / 2
        else:
            info[bi][f["t"]] += 1
    lines = []
    for h, k in zip(holes, info):
        length = sum(math.hypot(*_m(h["p"][j + 1], h["p"][j])) for j in range(len(h["p"]) - 1))
        lines.append(f"- {str(h['ref']) + '번 홀' if h.get('ref') else '번호를 모르는 홀'}: 파{h.get('par', '?')}, 티~그린 약 {round(length)}m, 벙커 {k['bunker']}개, "
                     f"워터 {'있음(' + str(k['water']) + '곳)' if k['water'] else '없음'}, 그린 면적 약 {round(k['green'])}㎡")
    return "\n".join(lines)


# ---------- 프롬프트 ----------
RULES = """너는 '{name}'의 신입 캐디 교육 도우미다. 사용자는 이 골프장의 신입 캐디다.
반드시 지킬 것:
1. 아래 [교육 자료]와 [코스 데이터]에 있는 내용으로만 답한다. 거기에 없는 내용은 "교육 자료에 없는 내용입니다. 선배 캐디나 경기과에 확인하세요."라고 답하고 지어내지 않는다.
2. 골프 규칙도 교육 자료에 없으면 단정하지 않는다.
3. 한국어로, 현장에서 바로 쓸 수 있게 짧게 답한다. 손님께 하는 말은 따옴표로 쓴다.
4. 마크다운 표나 제목은 쓰지 않는다. 필요하면 짧은 줄바꿈과 '·' 목록만 쓴다.
5. 교육 자료가 예시(가상) 자료라고 적혀 있으면 그 사실을 숨기지 않는다.
"""
MODES = {
    "ask": "지금은 질문 모드다. 캐디의 질문에 답하고, 답 끝에 근거 항목을 [근거: 로컬 룰] 처럼 한 줄로 적는다.",
    "sim": ("지금은 손님 응대 시뮬레이션 모드다. 너는 손님 역할을 한다.\n"
            "· 처음에는 상황(홀 번호, 손님 유형: 일반 또는 VIP, 상황 한 줄)을 【상황】으로 적고, 이어서 손님 대사를 【손님】으로 한 가지만 말한다.\n"
            "· 캐디가 답하면 【평가】에서 교육 자료 기준으로 잘한 점·고칠 점과 모범 답안을 짧게 주고, 이어서 새 【상황】과 【손님】 대사를 낸다.\n"
            "· 상황은 교육 자료와 코스 데이터에 근거한 것만 만든다. 손님 대사는 실제 손님처럼 자연스럽게."),
    "quiz": ("지금은 퀴즈 모드다.\n"
             "· 교육 자료와 코스 데이터에서 문제를 한 번에 하나만 낸다(객관식 4지선다 또는 짧은 답). 【문제】로 시작한다.\n"
             "· 캐디가 답하면 【채점】에서 정답/오답, 정답과 근거를 짧게 설명하고, 지금까지의 점수를 '점수: 맞힌 수/푼 수'로 적은 뒤 다음 【문제】를 낸다.\n"
             "· 로컬 룰, 홀별 공략·그린 경사, 응대 매뉴얼, 홀별 파·거리에서 골고루 낸다."),
}


def system_prompt(cid, mode):
    name = COURSES.get(cid, {}).get("n") or cid
    manual = open(os.path.join(MANUALS, cid + ".md"), encoding="utf-8").read()
    return (RULES.format(name=name) + "\n" + MODES.get(mode, MODES["ask"]) +
            f"\n\n[교육 자료]\n{manual}\n\n[코스 데이터] (앱의 위성사진·지도 데이터에서 자동 계산, 현장 측량 아님)\n{course_facts(cid)}\n")


# ---------- 지어내기 막기 (질문 모드) ----------
NONE = "교육 자료에 없는 내용입니다. 선배 캐디나 경기과에 확인하세요."
# 손님이 자주 묻지만 자료에 없으면 AI가 위치나 값을 지어내기 쉬운 것. 같은 줄의 말은 같은 뜻으로 본다
TOPICS = ("화장실 변기 세면장", "주차 발렛", "식당 레스토랑 조식 메뉴", "흡연 담배", "락커 라커 로커", "샤워 사우나 목욕", "자판기 편의점",
          "프로샵 매장", "연습장 연습그린", "병원 약국 응급실", "택시 버스 셔틀", "그린피 요금 가격 캐디피 카트비", "예약 취소", "전화번호 연락처", "와이파이 wifi", "충전")
PLAY = re.compile(r"공략|경사|브레이크|멘트|티샷|두 번째|세 번째|세컨|어떻게 (치|쳐|칠)|어디로 (치|쳐|칠)|어디를 (보|봐)|안내")


def squash(t):
    return re.sub(r"[^0-9a-z가-힣]", "", t.lower())


def hole_no(text):
    m = re.search(r"(?:([가-힣A-Za-z]+)\s*)?(?<!\d)(\d{1,2})\s*번\s*홀", text)
    return m and m[2]


def manual_sections(manual):
    """### N번 홀 아래 글을 번호별로. 27홀처럼 같은 번호가 여럿이면 모두 잇는다"""
    out = {}
    for head, body in re.findall(r"^###[ \t]*(.+)\n((?:(?!^#).*\n?)*)", re.sub(r"<!--.*?-->", "", manual, flags=re.S), re.M):
        n = hole_no(head)
        if n and re.search(r":[ \t]*[^\s\[]", body):
            out[n] = out.get(n, "") + head + "\n" + body
    return out


def refuse(question, manual, facts):
    """AI를 부르기 전에 자료에 없는 것이 분명한 질문을 거른다. 통과면 None"""
    low = question.lower()
    for words in TOPICS:
        w = words.split()
        if any(x in low for x in w) and not any(x in manual.lower() for x in w):
            return NONE
    n = hole_no(question)
    if n and PLAY.search(question) and n not in manual_sections(manual):
        known = [x for x in facts.splitlines() if hole_no(x) == n]
        return f"교육 자료에 {n}번 홀 공략은 없습니다. 선배 캐디나 경기과에 확인하세요." + ("\n지도 자료에 있는 것:\n" + "\n".join(known) if known else "")
    return None


def grounded(msgs, manual, facts):
    """답의 근거 문장을 먼저 그대로 옮기게 하고, 그 문장이 자료에 실제로 있는지 글자로 확인한다"""
    ask = ("아래 자료에서 마지막 질문에 답이 되는 문장을 한 줄만 글자 그대로 옮겨라. 질문한 바로 그것에 대한 답이 없으면 빈 글자로 둔다. 비슷한 다른 시설, 다른 홀, 다른 골프장의 내용은 답이 아니다.\n\n"
           f"[교육 자료]\n{manual}\n\n[코스 데이터]\n{facts}\n\n[대화]\n" + "\n".join(("캐디: " if m["role"] == "user" else "도우미: ") + m["content"][:500] for m in msgs[-4:]))
    body = {"model": CFG["model"], "stream": False, "think": False, "keep_alive": "30m", "options": {"num_ctx": CFG.get("num_ctx", 16384), "temperature": 0, "num_predict": 300},
            "format": {"type": "object", "properties": {"quote": {"type": "string"}}, "required": ["quote"]}, "messages": [{"role": "user", "content": ask}]}
    r = urllib.request.urlopen(urllib.request.Request(OLLAMA + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=600)
    try:
        q = str(json.loads(json.loads(r.read())["message"]["content"])["quote"])
    except (ValueError, KeyError, TypeError):
        return None
    key = squash(q)
    if len(key) < 5:
        return None
    n = hole_no(msgs[-1]["content"])
    for no, text in manual_sections(manual).items():
        if key in squash(text) and key not in squash(manual.replace(text, "")) and n and no != n:
            return None                       # 다른 홀의 내용
    line = next((x for x in (manual + "\n" + facts).splitlines() if key in squash(x)), None)
    if line is None and key not in squash(manual + facts):
        return None                           # 자료에 없는 문장
    if line and n and line in facts and hole_no(line) != n:
        return None
    return q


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
                head = open(os.path.join(MANUALS, i + ".md"), encoding="utf-8").read(400)
                out.append({"id": i, "n": COURSES.get(i, {}).get("n") or i, "example": "(예시)" in head or "가상 자료" in head})
            self.send_json(200, {"courses": out, "model": CFG["model"]})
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
        msgs = [m for m in req.get("messages", []) if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)][-12:]
        if not msgs:
            msgs = [{"role": "user", "content": "시작해 주세요."}]
        note = ""
        if mode == "ask" and msgs[-1]["role"] == "user" and req.get("messages"):
            manual, facts = open(os.path.join(MANUALS, cid + ".md"), encoding="utf-8").read(), course_facts(cid)
            no = refuse(msgs[-1]["content"], manual, facts)
            if not no:
                try:
                    q = grounded(msgs, manual, facts)
                except Exception as e:
                    return self.send_json(502, {"error": model_error(e)})
                no = None if q else NONE
                note = f"\n\n[이 질문의 근거 문장]\n{q}\n이 근거 문장과 그 항목에 적힌 것만 써서 답한다. 적혀 있지 않은 위치, 숫자, 이름은 덧붙이지 않는다."
            if no:
                return self.send_text(no)
        elif mode != "ask":
            have = "·".join(manual_sections(open(os.path.join(MANUALS, cid + ".md"), encoding="utf-8").read())) or "없음"
            note = f"\n\n공략, 그린 경사, 안내 멘트가 교육 자료에 적힌 홀 번호: {have}. 다른 홀은 [코스 데이터]의 파, 거리, 벙커, 워터만 다룬다."
        body = {"model": CFG["model"], "stream": True, "think": False, "keep_alive": "30m",
                "options": {"num_ctx": CFG.get("num_ctx", 16384), "temperature": 0.1 if mode == "ask" else 0.7},
                "messages": [{"role": "system", "content": system_prompt(cid, mode) + note}] + [{"role": m["role"], "content": m["content"][:2000]} for m in msgs]}
        try:
            r = urllib.request.urlopen(urllib.request.Request(OLLAMA + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=600)
        except Exception as e:
            return self.send_json(502, {"error": model_error(e)})
        self.send_response(200)
        self.cors()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            for line in r:
                if not line.strip():
                    continue
                t = json.loads(line).get("message", {}).get("content", "")
                if t:
                    b = t.encode()
                    self.wfile.write(f"{len(b):X}\r\n".encode() + b + b"\r\n")
                    self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass


if __name__ == "__main__":
    host = "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1"
    print(f"캐디 교육 봇 서버: http://{'<이 PC의 IP>' if host == '0.0.0.0' else '127.0.0.1'}:{PORT}  · 모델 {CFG['model']}")
    print(f"교육 자료: {len(manual_ids())}곳 · 접속 코드는 caddie/config.json 에 있습니다")
    ThreadingHTTPServer((host, PORT), H).serve_forever()
