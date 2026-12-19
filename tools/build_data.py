"""OpenStreetMap에서 한국 골프장 목록과 홀 데이터를 받아 data/ 폴더에 저장한다.

사용: python tools/build_data.py
결과:
  data/courses.json      전체 골프장 목록 [{id, n(이름), la, lo, h(홀 수)}]
  data/c/<id>.json       홀 데이터가 있는 골프장의 홀·그린·벙커·워터·페어웨이
데이터 © OpenStreetMap contributors (ODbL)
"""
import json, os, sys, time, urllib.parse, urllib.request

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

os.makedirs(os.path.join(OUT, "c"), exist_ok=True)
listing = []
for c in courses:
    holes = sum(f["t"] == "hole" for f in c["feat"])
    listing.append({"id": c["id"], "n": c["n"], "la": c["la"], "lo": c["lo"], "h": holes})
    path = os.path.join(OUT, "c", c["id"] + ".json")
    if holes:
        with open(path, "w", encoding="utf-8") as fp:
            json.dump({"id": c["id"], "n": c["n"], "f": c["feat"]}, fp, ensure_ascii=False, separators=(",", ":"))
    elif os.path.exists(path):
        os.remove(path)
listing.sort(key=lambda c: (-min(c["h"], 18), c["n"] or "힣"))
with open(os.path.join(OUT, "courses.json"), "w", encoding="utf-8") as fp:
    json.dump({"updated": time.strftime("%Y-%m-%d"), "courses": listing}, fp, ensure_ascii=False, separators=(",", ":"))
print("완료:", len(listing), "곳 중", sum(c["h"] >= 9 for c in listing), "곳 자동 생성 가능")
