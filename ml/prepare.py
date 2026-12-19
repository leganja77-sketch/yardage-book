"""분할 모델 학습 데이터 준비.

OSM에 그린이 9개 이상 그려진 골프장마다
  ml/data/img/<id>.jpg   브이월드 z18 위성사진 (약 0.48m/px)
  ml/data/lab/<id>.png   클래스별 비트 마스크 (bit0 페어웨이, bit1 티, bit2 그린, bit3 벙커, bit4 워터, bit7 골프장 안쪽)
  ml/data/meta.json      골프장별 원점·해상도·클래스별 정답 신뢰 여부(valid)
를 만든다. OSM 정답이 빠진 클래스는 그 골프장에서 학습하지 않는다(valid=false).
위성사진은 내 PC에만 두고 저장소에는 올리지 않는다 (.gitignore: ml/data/).
"""
import concurrent.futures as cf
import json, math, os, re, sys, time, urllib.error, urllib.request
import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(HERE, "data")
TILES = os.path.join(DATA, "tiles")
for d in ("tiles", "img", "lab"):
    os.makedirs(os.path.join(DATA, d), exist_ok=True)

Z = 18
CLS = ["fairway", "tee", "green", "bunker", "water"]
TEST = ["w170608708", "w632238706"]  # 파일럿과 같은 시험 골프장 (우정힐스, 김포 씨사이드)

KEY = re.search(r"VWORLD_KEY\s*=\s*'([0-9A-Fa-f-]{36})'", open(os.path.join(ROOT, "config.local.js"), encoding="utf-8").read()).group(1)


def wpx(lat, lon, z=Z):
    s = 256 * 2 ** z
    sl = math.sin(math.radians(lat))
    return (lon + 180) / 360 * s, (0.5 - math.log((1 + sl) / (1 - sl)) / (4 * math.pi)) * s


def fetch(z, x, y):
    p = os.path.join(TILES, f"{z}_{x}_{y}.jpg")
    if os.path.exists(p):
        return p if os.path.getsize(p) else None
    url = f"https://api.vworld.kr/req/wmts/1.0.0/{KEY}/Satellite/{z}/{y}/{x}.jpeg"
    data = None
    for i in range(4):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={
                "User-Agent": "yardage-book-ml", "Referer": "https://leganja77-sketch.github.io/"}), timeout=30)
            data = r.read()
            if not r.headers.get("Content-Type", "").startswith("image"):
                data = b""  # 키 오류·사진 없음은 XML로 온다
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                data = b""
                break
            time.sleep(2 * (i + 1))
        except Exception:
            time.sleep(2 * (i + 1))
    if data is None:
        return None
    with open(p, "wb") as f:
        f.write(data)
    return p if data else None


def tile(x, y):
    for d in range(0, 4):
        p = fetch(Z - d, x >> d, y >> d)
        if p:
            im = Image.open(p).convert("RGB")
            if d:
                s = 256 >> d
                ox, oy = (x - ((x >> d) << d)) * s, (y - ((y >> d) << d)) * s
                im = im.crop((ox, oy, ox + s, oy + s)).resize((256, 256), Image.BICUBIC)
            return np.asarray(im)
    return np.zeros((256, 256, 3), np.uint8)


def area_ha(ring):
    la0 = math.radians(ring[0][0])
    P = [(p[1] * 111320 * math.cos(la0), p[0] * 110540) for p in ring]
    return abs(sum(P[i][0] * P[i - 1][1] - P[i - 1][0] * P[i][1] for i in range(len(P)))) / 2 / 1e4


def validity(d):
    n = {k: 0 for k in CLS}
    for f in d["f"]:
        t = "water" if "water" in f["t"] else f["t"]
        if t in n and len(f["p"]) > 2:
            n[t] += 1
    holes = sum(f["t"] == "hole" for f in d["f"])
    ha = sum(area_ha(r) for r in d.get("o") or [] if len(r) > 2)
    H = max(holes, 9 * round(ha / 50), 9)  # 9홀당 약 50ha로 홀 수 추정
    v = {
        "green": n["green"] >= 0.85 * H,
        "bunker": n["bunker"] >= 1.5 * H,
        "fairway": n["fairway"] >= 0.7 * H,
        "tee": n["tee"] >= 0.8 * H,
    }
    v["water"] = n["water"] >= 1 and v["bunker"] and v["fairway"]
    return v, n, H, round(ha)


def build(cid):
    d = json.load(open(os.path.join(ROOT, "data", "c", cid + ".json"), encoding="utf-8"))
    pts = [p for r in (d.get("o") or []) for p in r] or [p for f in d["f"] for p in f["p"]]
    lat0 = sum(p[0] for p in pts) / len(pts)
    mpp = 156543.03392 * math.cos(math.radians(lat0)) / 2 ** Z
    m = 60 / mpp
    xs, ys = zip(*[wpx(*p) for p in pts])
    x0, x1 = int((min(xs) - m) // 256), int((max(xs) + m) // 256)
    y0, y1 = int((min(ys) - m) // 256), int((max(ys) + m) // 256)
    if (x1 - x0 + 1) * (y1 - y0 + 1) > 600:
        return None  # 너무 넓은 경계(잘못된 OSM 경계)는 건너뜀
    ip = os.path.join(DATA, "img", cid + ".jpg")
    W, H = (x1 - x0 + 1) * 256, (y1 - y0 + 1) * 256
    if not os.path.exists(ip):
        jobs = [(tx, ty) for ty in range(y0, y1 + 1) for tx in range(x0, x1 + 1)]
        with cf.ThreadPoolExecutor(4) as ex:
            tiles = list(ex.map(lambda t: tile(*t), jobs))
        img = np.zeros((H, W, 3), np.uint8)
        for (tx, ty), t in zip(jobs, tiles):
            img[(ty - y0) * 256:(ty - y0 + 1) * 256, (tx - x0) * 256:(tx - x0 + 1) * 256] = t
        Image.fromarray(img).save(ip, quality=92)
    ox, oy = x0 * 256, y0 * 256
    px = lambda p: (wpx(*p)[0] - ox, wpx(*p)[1] - oy)
    lab = np.zeros((H, W), np.uint8)
    for bit, k in enumerate(CLS):
        im = Image.new("L", (W, H), 0)
        dr = ImageDraw.Draw(im)
        for f in d["f"]:
            t = "water" if "water" in f["t"] else f["t"]
            if t == k and len(f["p"]) > 2:
                dr.polygon([px(p) for p in f["p"]], fill=1)
        lab |= (np.asarray(im) << bit).astype(np.uint8)
    im = Image.new("L", (W, H), 0)
    dr = ImageDraw.Draw(im)
    for r in d.get("o") or []:
        if len(r) > 2:
            dr.polygon([px(p) for p in r], fill=1)
    lab |= (np.asarray(im) << 7).astype(np.uint8)
    Image.fromarray(lab).save(os.path.join(DATA, "lab", cid + ".png"))
    v, n, Hh, ha = validity(d)
    return {"id": cid, "n": d["n"], "origin": [ox, oy], "z": Z, "mpp": mpp, "size": [W, H],
            "valid": v, "count": n, "holes_est": Hh, "ha": ha}


def main():
    ids = []
    for fn in os.listdir(os.path.join(ROOT, "data", "c")):
        d = json.load(open(os.path.join(ROOT, "data", "c", fn), encoding="utf-8"))
        if sum(f["t"] == "green" for f in d["f"]) >= 9 or d["id"] in TEST:
            ids.append(d["id"])
    ids.sort(key=lambda c: c not in TEST)
    meta = []
    t0 = time.time()
    for i, cid in enumerate(ids):
        r = build(cid)
        if r:
            r["split"] = "test" if cid in TEST else "train"
            meta.append(r)
            print(f"[{i + 1}/{len(ids)}] {r['n'] or cid}: {r['size'][0]}x{r['size'][1]} valid={[k for k, v in r['valid'].items() if v]} ({time.time() - t0:.0f}s)", flush=True)
        else:
            print(f"[{i + 1}/{len(ids)}] {cid}: 건너뜀", flush=True)
    # 학습 골프장 중 일부(약 12%)는 검증용으로 뗀다
    tr = [m for m in meta if m["split"] == "train"]
    for m in tr[::8]:
        m["split"] = "val"
    json.dump(meta, open(os.path.join(DATA, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    tot = {k: sum(m["valid"][k] for m in meta if m["split"] == "train") for k in CLS}
    print("완료:", len(meta), "곳 · 학습에 쓰는 골프장 수(클래스별):", tot)


if __name__ == "__main__":
    main()
