"""OpenStreetMap에서 한국 골프장 목록과 홀 데이터를 받아 data/ 폴더에 저장한다.

사용: python tools/build_data.py
결과:
  data/courses.json      전체 골프장 목록 [{id, n(이름), la, lo, h(홀 수)}]
  data/c/<id>.json       골프장 경계선(o)과 홀·그린·벙커·워터·페어웨이(f)
  data/manual/<id>.json  사람이 그린 홀 (OSM 홀보다 우선)
데이터 © OpenStreetMap contributors (ODbL)
"""
import json, math, os, sys, time, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data")
API = "https://overpass-api.de/api/interpreter"
AREA = 'area["ISO3166-1"="KR"][admin_level=2]->.kr;'


def overpass(q):
    body = urllib.parse.urlencode({"data": "[out:json][timeout:300];" + q}).encode()
    for attempt in range(4):
        try:
            req = urllib.request.Request(API, body, {"User-Agent": "yardage-book-builder"})
            with urllib.request.urlopen(req, timeout=330) as r:
                return json.load(r)["elements"]
        except Exception as e:  # 서버 혼잡 시 재시도
            print("  재시도", attempt + 1, e, file=sys.stderr)
            time.sleep(20 * (attempt + 1))
    raise SystemExit("Overpass 요청 실패")


def pts(geom):
    return [(round(g["lat"], 6), round(g["lon"], 6)) for g in geom if g]


def inside(p, ring):
    y, x = p
    c = False
    j = len(ring) - 1
    for i in range(len(ring)):
        yi, xi = ring[i]
        yj, xj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-15) + xi:
            c = not c
        j = i
    return c


def bbox(rings):
    a = [p for r in rings for p in r]
    return min(p[0] for p in a), min(p[1] for p in a), max(p[0] for p in a), max(p[1] for p in a)


print("골프장 목록 받는 중…")
courses = []
for e in overpass(AREA + '(way["leisure"="golf_course"](area.kr);relation["leisure"="golf_course"](area.kr););out geom;'):
    if e["type"] == "way":
        rings = [pts(e["geometry"])]
    else:
        rings = [pts(m["geometry"]) for m in e.get("members", []) if m.get("role") != "inner" and m.get("geometry")]
    rings = [r for r in rings if len(r) > 2]
    if not rings:
        continue
    b = bbox(rings)
    t = e.get("tags", {})
    courses.append({
        "id": e["type"][0] + str(e["id"]),
        "n": t.get("name:ko") or t.get("name") or t.get("name:en") or "",
        "rings": rings, "bb": b,
        "la": round((b[0] + b[2]) / 2, 5), "lo": round((b[1] + b[3]) / 2, 5),
        "area": (b[2] - b[0]) * (b[3] - b[1]),
        "feat": [],
    })
print(" ", len(courses), "곳")

print("홀·벙커·워터 받는 중…")
KIND = {"hole": "hole", "green": "green", "bunker": "bunker", "water_hazard": "water",
        "lateral_water_hazard": "water", "fairway": "fairway", "tee": "tee"}
feats = overpass(AREA + 'way["golf"~"^(hole|green|bunker|water_hazard|lateral_water_hazard|fairway|tee)$"](area.kr);out geom;')
print(" ", len(feats), "개")


def owner(p):
    hit = [c for c in courses if c["bb"][0] <= p[0] <= c["bb"][2] and c["bb"][1] <= p[1] <= c["bb"][3]]
    inn = [c for c in hit if any(inside(p, r) for r in c["rings"])]
    pool = inn or hit
    if pool:
        return min(pool, key=lambda c: c["area"])
    near = min(courses, key=lambda c: (c["la"] - p[0]) ** 2 + ((c["lo"] - p[1]) * 0.8) ** 2)
    return near if (near["la"] - p[0]) ** 2 + ((near["lo"] - p[1]) * 0.8) ** 2 < 0.01 ** 2 else None


for f in feats:
    g = pts(f.get("geometry", []))
    if len(g) < 2:
        continue
    t = f.get("tags", {})
    k = KIND[t["golf"]]
    mid = g[len(g) // 2] if k == "hole" else (sum(p[0] for p in g) / len(g), sum(p[1] for p in g) / len(g))
    c = owner(mid)
    if not c:
        continue
    item = {"t": k, "p": g}
    if k == "hole":
        item.update({kk: t[kk] for kk in ("ref", "par", "handicap", "name", "dist") if kk in t})
    c["feat"].append(item)

def simplify(ring, tol_m=8.0):
    """더글러스-포이커 단순화 (경계선 용량 줄이기)."""
    if len(ring) < 5:
        return ring
    la0 = math.radians(ring[0][0])
    P = [((p[1]) * 111320 * math.cos(la0), p[0] * 110540) for p in ring]

    def seg(i, a, b):
        (x, y), (x1, y1), (x2, y2) = P[i], P[a], P[b]
        dx, dy = x2 - x1, y2 - y1
        l = dx * dx + dy * dy
        t = 0 if not l else max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / l))
        return math.hypot(x - x1 - t * dx, y - y1 - t * dy)

    keep = {0, len(ring) - 1}
    stack = [(0, len(ring) - 1)]
    while stack:
        a, b = stack.pop()
        best, bi = tol_m, None
        for i in range(a + 1, b):
            d = seg(i, a, b)
            if d > best:
                best, bi = d, i
        if bi is not None:
            keep.add(bi)
            stack += [(a, bi), (bi, b)]
    return [ring[i] for i in sorted(keep)]


MANUAL = os.path.join(OUT, "manual")  # 사람이 그린 홀 (tools/import_course.py로 추가). OSM 갱신 때도 유지된다
os.makedirs(os.path.join(OUT, "c"), exist_ok=True)
os.makedirs(MANUAL, exist_ok=True)
listing = []
for c in courses:
    feats = c["feat"]
    src = "osm"
    skip = None
    mp = os.path.join(MANUAL, c["id"] + ".json")
    if os.path.exists(mp):
        man = json.load(open(mp, encoding="utf-8"))
        if man.get("holes"):
            feats = [f for f in feats if f["t"] != "hole"] + man["holes"]
            src = "manual"
        skip = man.get("skip")
    holes = sum(f["t"] == "hole" for f in feats)
    listing.append({"id": c["id"], "n": c["n"], "la": c["la"], "lo": c["lo"], "h": holes,
                    "bb": [round(v, 5) for v in c["bb"]], **({"src": "manual"} if src == "manual" else {}),
                    **({"skip": skip} if skip else {}), **({"mask": 1} if skip == "photo" else {})})
    with open(os.path.join(OUT, "c", c["id"] + ".json"), "w", encoding="utf-8") as fp:
        json.dump({"id": c["id"], "n": c["n"], "o": [simplify(r) for r in c["rings"]], "f": feats},
                  fp, ensure_ascii=False, separators=(",", ":"))
listing.sort(key=lambda c: (-min(c["h"], 18), c["n"] or "힣"))
with open(os.path.join(OUT, "courses.json"), "w", encoding="utf-8") as fp:
    json.dump({"updated": time.strftime("%Y-%m-%d"), "courses": listing}, fp, ensure_ascii=False, separators=(",", ":"))
print("완료:", len(listing), "곳 중", sum(c["h"] >= 9 for c in listing), "곳 자동 생성 가능,",
      sum(any(f["t"] in ("green", "bunker") for f in c["feat"]) for c in courses), "곳은 그린·벙커 데이터 있음")

# AI가 위성사진에서 찾은 윤곽(data/ai)을 다시 합친다
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from merge_ai import merge
merge()
