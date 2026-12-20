"""골프장 한 곳의 홀별 잔디(관리 구역) 면적 리포트를 A4 2쪽 PDF로 만든다.

사용: ml/.venv/Scripts/python tools/turf_report.py <골프장 id> [출력 폴더(기본 sales)]
  - data/c/<id>.json의 그린·페어웨이·티·벙커·워터 윤곽으로 면적(㎡)을 계산한다
  - 각 윤곽은 중심점에서 가장 가까운 홀 경로(티→그린 선)에 배정한다
  - 위성사진(브이월드)이 들어가므로 결과물은 공개 저장소에 올리지 않는다 (sales/는 git 제외)
"""
import datetime, json, math, os, sys

from PIL import Image, ImageDraw, ImageFont, ImageEnhance

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "ml"))
from prepare import wpx, fetch  # noqa: E402  (타일 캐시와 키 읽기를 같이 쓴다)

KINDS = ["green", "fairway", "tee", "bunker", "water"]
KO = {"green": "그린", "fairway": "페어웨이", "tee": "티", "bunker": "벙커", "water": "워터"}
COL = {"green": (88, 214, 141), "fairway": (190, 230, 120), "tee": (120, 200, 255),
       "bunker": (245, 222, 160), "water": (70, 140, 235)}
FONT = "C:/Windows/Fonts/malgun.ttf"
FONTB = "C:/Windows/Fonts/malgunbd.ttf"
W, H = 1240, 1754  # A4, 150dpi
M = 90
INK, SOFT, LINE, DARK, ACC = (20, 38, 31), (80, 96, 88), (214, 210, 196), (15, 59, 46), (255, 210, 63)


def f(size, bold=False):
    return ImageFont.truetype(FONTB if bold else FONT, size)


def local(ring, o):
    c = math.cos(math.radians(o[0]))
    return [((p[1] - o[1]) * 111320 * c, (p[0] - o[0]) * 110540) for p in ring]


def area(ring, o):
    P = local(ring, o)
    return abs(sum(P[i][0] * P[i - 1][1] - P[i - 1][0] * P[i][1] for i in range(len(P)))) / 2


def centroid(ring, o):
    P = local(ring, o)
    return sum(p[0] for p in P) / len(P), sum(p[1] for p in P) / len(P)


def seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L)) if L else 0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def compute(d):
    o = d["o"][0][0] if d.get("o") else d["f"][0]["p"][0]
    holes = sorted([x for x in d["f"] if x["t"] == "hole"], key=lambda h: int(h.get("ref") or 0))
    hl = [local(h["p"], o) for h in holes]
    rows = {i: {k: 0.0 for k in KINDS} | {"bunker_n": 0} for i in range(len(holes))}
    tot = {k: 0.0 for k in KINDS}
    far = {k: 0.0 for k in KINDS}
    n_ai = 0
    for x in d["f"]:
        if x["t"] not in KINDS:
            continue
        a = area(x["p"], o)
        tot[x["t"]] += a
        n_ai += 1 if x.get("ai") else 0
        if not hl:
            continue
        c = centroid(x["p"], o)
        dist, i = min((min(seg_dist(c, L[j], L[j + 1]) for j in range(len(L) - 1)), i) for i, L in enumerate(hl))
        if dist > 120:  # 어느 홀에도 가깝지 않은 것(연습장 등)은 공용으로
            far[x["t"]] += a
            continue
        rows[i][x["t"]] += a
        if x["t"] == "bunker":
            rows[i]["bunker_n"] += 1
    outline = sum(area(r, o) for r in d.get("o", []))
    return holes, rows, tot, far, outline, n_ai


def course_map(d, box_w, box_h):
    pts = [p for r in d.get("o", []) for p in r] or [p for x in d["f"] for p in x["p"]]
    la = [p[0] for p in pts]; lo = [p[1] for p in pts]
    for z in range(18, 12, -1):
        x0, y0 = wpx(max(la), min(lo), z); x1, y1 = wpx(min(la), max(lo), z)
        if x1 - x0 <= box_w * 1.6 and y1 - y0 <= box_h * 1.6:
            break
    pad = 0.04 * max(x1 - x0, y1 - y0)
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    tx0, ty0, tx1, ty1 = int(x0 // 256), int(y0 // 256), int(x1 // 256), int(y1 // 256)
    mosaic = Image.new("RGB", ((tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256), (30, 40, 35))
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            p = fetch(z, tx, ty)
            if p:
                mosaic.paste(Image.open(p).convert("RGB"), ((tx - tx0) * 256, (ty - ty0) * 256))
    ox, oy = tx0 * 256, ty0 * 256
    img = mosaic.crop((int(x0 - ox), int(y0 - oy), int(x1 - ox), int(y1 - oy)))
    img = ImageEnhance.Brightness(ImageEnhance.Color(img).enhance(0.55)).enhance(0.7)
    s = min(box_w / img.width, box_h / img.height)
    img = img.resize((int(img.width * s), int(img.height * s)), Image.LANCZOS).convert("RGBA")
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dr = ImageDraw.Draw(over)
    to = lambda p: ((wpx(p[0], p[1], z)[0] - x0) * s, (wpx(p[0], p[1], z)[1] - y0) * s)
    for r in d.get("o", []):
        dr.line([to(p) for p in r] + [to(r[0])], fill=(255, 255, 255, 160), width=2)
    for k in ["fairway", "tee", "green", "water", "bunker"]:
        for x in d["f"]:
            if x["t"] == k and len(x["p"]) > 2:
                dr.polygon([to(p) for p in x["p"]], fill=COL[k] + (150,), outline=COL[k] + (255,))
    for x in d["f"]:
        if x["t"] == "hole":
            q = [to(p) for p in x["p"]]
            dr.line(q, fill=(255, 210, 63, 230), width=2)
            cx, cy = q[0]
            dr.ellipse((cx - 13, cy - 13, cx + 13, cy + 13), fill=(15, 59, 46, 235), outline=(255, 210, 63, 255), width=2)
            t = str(x.get("ref", ""))
            dr.text((cx, cy), t, font=f(15, True), fill=(255, 255, 255, 255), anchor="mm")
    m_per_px = 156543.03 * math.cos(math.radians(sum(la) / len(la))) / 2 ** z / s
    sb = 200 if m_per_px * 120 < 400 else 500
    L = sb / m_per_px
    dr.rectangle((16, img.height - 40, 16 + L + 16, img.height - 12), fill=(255, 255, 255, 220))
    dr.line((24, img.height - 20, 24 + L, img.height - 20), fill=INK + (255,), width=3)
    dr.text((24 + L / 2, img.height - 31), f"{sb}m", font=f(13, True), fill=INK + (255,), anchor="mm")
    return Image.alpha_composite(img, over).convert("RGB")


def num(v):
    return f"{round(v):,}"


def page1(d, tot, outline, n_ai, today):
    pg = Image.new("RGB", (W, H), (250, 248, 242))
    dr = ImageDraw.Draw(pg)
    dr.rectangle((0, 0, W, 230), fill=DARK)
    dr.text((M, 62), "코스 관리 면적 리포트", font=f(26, True), fill=ACC)
    dr.text((M, 100), d["n"], font=f(52, True), fill=(246, 243, 234))
    dr.text((M, 178), f"작성일 {today} · 위성사진과 코스 윤곽 데이터로 산출", font=f(20), fill=(191, 211, 200))
    turf = tot["green"] + tot["fairway"] + tot["tee"]
    cards = [("집중 관리 잔디 합계", turf, "그린 + 페어웨이 + 티"), ("그린", tot["green"], ""),
             ("페어웨이", tot["fairway"], ""), ("티", tot["tee"], ""), ("벙커", tot["bunker"], "모래"),
             ("워터", tot["water"], "연못·호수")]
    cw, ch, gap = (W - 2 * M - 2 * 24) / 3, 128, 24
    for i, (lab, v, sub) in enumerate(cards):
        x = M + (i % 3) * (cw + gap); y = 270 + (i // 3) * (ch + gap)
        first = i == 0
        dr.rounded_rectangle((x, y, x + cw, y + ch), 14, fill=ACC if first else (255, 253, 247), outline=None if first else LINE, width=2)
        dr.text((x + 22, y + 18), lab, font=f(19, True), fill=INK)
        dr.text((x + 22, y + 50), f"{num(v)} ㎡", font=f(36, True), fill=INK if first else DARK)
        dr.text((x + cw - 22, y + 98), sub, font=f(16), fill=SOFT, anchor="ra")
        dr.text((x + 22, y + 98), f"약 {v / 3.3058:,.0f}평", font=f(16), fill=SOFT)
    my = 270 + 2 * (ch + gap) + 10
    mp = course_map(d, W - 2 * M, H - my - 170)
    pg.paste(mp, (M + (W - 2 * M - mp.width) // 2, my))
    ly = my + mp.height + 22
    x = M
    for k in KINDS:
        dr.rectangle((x, ly + 4, x + 22, ly + 22), fill=COL[k])
        dr.text((x + 30, ly), KO[k], font=f(18), fill=INK)
        x += 40 + dr.textlength(KO[k], font=f(18)) + 24
    dr.text((W - M, ly), "노란 선: 홀 경로 · 흰 선: 골프장 경계", font=f(18), fill=SOFT, anchor="ra")
    dr.text((M, H - 80), f"골프장 경계 안 전체 면적 {num(outline)} ㎡ (약 {outline / 3.3058:,.0f}평). 윤곽 {sum(1 for x in d['f'] if x['t'] in KINDS)}개 중 {n_ai}개는 AI가 위성사진에서 추정.",
            font=f(16), fill=SOFT)
    dr.text((M, H - 52), "위성사진 © 국토교통부 브이월드 · 코스 데이터 © OpenStreetMap contributors · 까탈스라 야디지북", font=f(15), fill=SOFT)
    return pg


def page2(d, holes, rows, tot, far, today):
    pg = Image.new("RGB", (W, H), (250, 248, 242))
    dr = ImageDraw.Draw(pg)
    dr.text((M, 80), "홀별 관리 면적", font=f(40, True), fill=INK)
    dr.text((M, 140), f"{d['n']} · 단위 ㎡ · 각 윤곽은 가장 가까운 홀 경로에 배정", font=f(19), fill=SOFT)
    cols = [("홀", 60), ("파", 50), ("그린", 130), ("페어웨이", 150), ("티", 110), ("벙커", 130), ("벙커 수", 100), ("워터", 130), ("잔디 합계", 0)]
    cols[-1] = ("잔디 합계", W - 2 * M - sum(c[1] for c in cols[:-1]))
    y = 200
    rh = 54 if len(holes) <= 18 else max(30, int(1180 / (len(holes) + 2)))
    fs = 20 if rh >= 50 else 16

    def row(vals, yy, bold=False, fill=None):
        if fill:
            dr.rectangle((M, yy, W - M, yy + rh), fill=fill)
        x = M
        for (lab, w), v in zip(cols, vals):
            right = lab not in ("홀",)
            dr.text((x + w - 14 if right else x + 14, yy + rh / 2), str(v), font=f(fs, bold), fill=INK, anchor="rm" if right else "lm")
            x += w
        dr.line((M, yy + rh, W - M, yy + rh), fill=LINE, width=1)

    row([c[0] for c in cols], y, True, (232, 228, 214)); y += rh
    for i, h in enumerate(holes):
        r = rows[i]
        turf = r["green"] + r["fairway"] + r["tee"]
        row([h.get("ref", i + 1), h.get("par", "-"), num(r["green"]), num(r["fairway"]), num(r["tee"]), num(r["bunker"]),
             r["bunker_n"], num(r["water"]), num(turf)], y, fill=(255, 253, 247) if i % 2 else None)
        y += rh
    if any(far.values()):
        row(["공용", "", num(far["green"]), num(far["fairway"]), num(far["tee"]), num(far["bunker"]), "", num(far["water"]),
             num(far["green"] + far["fairway"] + far["tee"])], y); y += rh
    row(["합계", sum(int(h.get("par") or 0) for h in holes) or "", num(tot["green"]), num(tot["fairway"]), num(tot["tee"]),
         num(tot["bunker"]), sum(r["bunker_n"] for r in rows.values()), num(tot["water"]),
         num(tot["green"] + tot["fairway"] + tot["tee"])], y, True, ACC); y += rh + 40
    notes = [
        "활용: 그린·페어웨이 면적으로 비료·약제·종자 물량을, 벙커 면적으로 모래 보충량을 계산할 수 있습니다.",
        "정확도: 윤곽은 위성사진 기준이며 현장 측량이 아닙니다. 발주 물량은 코스관리팀 확인 후 정하세요.",
        "페어웨이가 없는 홀(주로 파3)은 윤곽 데이터가 없거나 티와 그린 사이가 러프인 경우입니다.",
        "'공용'은 어느 홀 경로에서도 120m 넘게 떨어진 구역(연습 그린 등)입니다.",
        "티 윤곽은 지도 데이터에 일부만 있어, 티 면적은 실제보다 작게 나올 수 있습니다.",
        "잔디 합계 = 그린 + 페어웨이 + 티. 1평 = 3.3058㎡로 환산했습니다.",
    ]
    for t in notes:
        dr.text((M, y), "· " + t, font=f(18), fill=SOFT); y += 34
    dr.text((M, H - 52), f"까탈스라 야디지북 · 코스 관리 면적 리포트 · {today}", font=f(15), fill=SOFT)
    return pg


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cid = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "sales")
    d = json.load(open(os.path.join(ROOT, "data", "c", cid + ".json"), encoding="utf-8"))
    holes, rows, tot, far, outline, n_ai = compute(d)
    today = datetime.date.today().strftime("%Y.%m.%d")
    p1, p2 = page1(d, tot, outline, n_ai, today), page2(d, holes, rows, tot, far, today)
    os.makedirs(out, exist_ok=True)
    name = "".join(ch for ch in d["n"] if ch not in '\\/:*?"<>|')
    path = os.path.join(out, f"{name}_코스관리면적_리포트.pdf")
    p1.save(path, save_all=True, append_images=[p2], resolution=150)
    for i, p in enumerate((p1, p2), 1):
        p.save(os.path.join(out, f"{name}_면적리포트_{i}.png"))
    print(path)
    print({KO[k]: round(v) for k, v in tot.items()}, "경계", round(outline))


if __name__ == "__main__":
    main()
