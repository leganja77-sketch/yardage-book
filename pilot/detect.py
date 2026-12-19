"""위성사진 자동 인식 파일럿.

OpenStreetMap에 홀 데이터가 잘 그려진 골프장으로 픽셀 분류 모델을 학습하고,
학습에 쓰지 않은 골프장에서 그린·벙커·워터·페어웨이·티를 얼마나 맞히는지 잰다.

사용: python pilot/detect.py
결과: pilot/out/ (비교 이미지, 예측 결과 json, report.json)
"""
import json, math, os, sys, time, urllib.request, urllib.error
import concurrent.futures as cf
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi
from sklearn.ensemble import HistGradientBoostingClassifier

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TILES = os.path.join(HERE, "tiles")
OUT = os.path.join(HERE, "out")
os.makedirs(TILES, exist_ok=True)
os.makedirs(OUT, exist_ok=True)

Z = 18            # 받는 타일 확대 단계 (약 0.48m/px)
DS = 2            # 분석 시 2배 축소 (약 0.95m/px)
CLS = ["other", "fairway", "tee", "green", "bunker", "water"]
TRAIN = ["w1029215407", "w1203006849", "w387941564", "r19993832", "w645702323", "r22047974"]
TEST = ["w170608708", "w632238706"]
FULL_FAIRWAY = {"w1029215407", "w1203006849", "w387941564", "w170608708"}
MIN_AREA = {"fairway": 600, "tee": 40, "green": 150, "bunker": 12, "water": 80}  # m²


def wpx(lat, lon, z=Z):
    s = 256 * 2 ** z
    sl = math.sin(math.radians(lat))
    return (lon + 180) / 360 * s, (0.5 - math.log((1 + sl) / (1 - sl)) / (4 * math.pi)) * s


def px2ll(x, y, z=Z):
    s = 256 * 2 ** z
    lon = x / s * 360 - 180
    n = math.pi - 2 * math.pi * y / s
    return math.degrees(math.atan(math.sinh(n))), lon


def fetch(z, x, y):
    p = os.path.join(TILES, f"{z}_{x}_{y}.jpg")
    if os.path.exists(p):
        return p if os.path.getsize(p) else None
    url = f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?blankTile=false"
    for _ in range(3):
        try:
            data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "yardage-pilot"}), timeout=30).read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                data = b""
                break
            time.sleep(2)
        except Exception:
            time.sleep(2)
    else:
        return None
    with open(p, "wb") as f:
        f.write(data)
    return p if data else None


def tile(z, x, y):
    """고해상도 타일이 없으면 상위 단계 타일을 잘라 확대해서 쓴다."""
    for d in range(0, 4):
        p = fetch(z - d, x >> d, y >> d)
        if p:
            im = Image.open(p).convert("RGB")
            if d:
                s = 256 >> d
                ox, oy = (x - ((x >> d) << d)) * s, (y - ((y >> d) << d)) * s
                im = im.crop((ox, oy, ox + s, oy + s)).resize((256, 256), Image.BICUBIC)
            return np.asarray(im)
    return np.zeros((256, 256, 3), np.uint8)


def load_course(cid):
    d = json.load(open(os.path.join(ROOT, "data", "c", cid + ".json"), encoding="utf-8"))
    pts = [p for f in d["f"] for p in f["p"]]
    lat0 = sum(p[0] for p in pts) / len(pts)
    m = 80 / (156543.03 * math.cos(math.radians(lat0)) / 2 ** Z)  # 80m 여백(px)
    xs, ys = zip(*[wpx(*p) for p in pts])
    x0, x1 = int((min(xs) - m) // 256), int((max(xs) + m) // 256)
    y0, y1 = int((min(ys) - m) // 256), int((max(ys) + m) // 256)
    jobs = [(tx, ty) for ty in range(y0, y1 + 1) for tx in range(x0, x1 + 1)]
    with cf.ThreadPoolExecutor(8) as ex:
        tiles = list(ex.map(lambda t: tile(Z, *t), jobs))
    img = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256, 3), np.uint8)
    for (tx, ty), t in zip(jobs, tiles):
        img[(ty - y0) * 256:(ty - y0 + 1) * 256, (tx - x0) * 256:(tx - x0 + 1) * 256] = t
    img = np.asarray(Image.fromarray(img).resize((img.shape[1] // DS, img.shape[0] // DS), Image.LANCZOS))
    origin = (x0 * 256, y0 * 256)
    mpp = 156543.03 * math.cos(math.radians(lat0)) / 2 ** Z * DS
    return d, img, origin, mpp


def to_px(p, origin):
    x, y = wpx(*p)
    return ((x - origin[0]) / DS, (y - origin[1]) / DS)


def labels(d, shape, origin):
    lab = Image.new("L", (shape[1], shape[0]), 0)
    dr = ImageDraw.Draw(lab)
    for k in ["fairway", "tee", "green", "bunker", "water"]:
        for f in d["f"]:
            if f["t"] == k and len(f["p"]) > 2:
                dr.polygon([to_px(p, origin) for p in f["p"]], fill=CLS.index(k))
    return np.asarray(lab)


def features(img):
    f = img.astype(np.float32) / 255
    R, G, B = f[..., 0], f[..., 1], f[..., 2]
    V, mn = f.max(-1), f.min(-1)
    dlt = np.maximum(V - mn, 1e-6)
    S = np.where(V > 0, (V - mn) / np.maximum(V, 1e-6), 0)
    H = np.where(V == R, ((G - B) / dlt) % 6, np.where(V == G, (B - R) / dlt + 2, (R - G) / dlt + 4)) / 6
    L = (R + G + B) / 3
    exg = 2 * G - R - B
    gm = np.hypot(ndi.sobel(L, 0), ndi.sobel(L, 1))
    F = [R, G, B, S, L, exg, np.sin(2 * np.pi * H) * S, np.cos(2 * np.pi * H) * S, gm]
    for w in (5, 15, 41):
        mL = ndi.uniform_filter(L, w)
        F += [mL, np.sqrt(np.maximum(ndi.uniform_filter(L * L, w) - mL * mL, 0)),
              ndi.uniform_filter(exg, w), ndi.uniform_filter(gm, w), ndi.uniform_filter(S, w)]
    F.append(L - ndi.uniform_filter(L, 81))
    F.append(exg - ndi.uniform_filter(exg, 81))
    return np.stack(F, -1).astype(np.float32)


def predict(model, X):
    h, w, k = X.shape
    P = np.zeros((h, w, len(CLS)), np.float32)
    for r in range(0, h, 256):
        blk = X[r:r + 256].reshape(-1, k)
        P[r:r + 256] = model.predict_proba(blk).reshape(-1, w, len(CLS))
    for c in range(len(CLS)):
        P[..., c] = ndi.uniform_filter(P[..., c], 5)
    pred = P.argmax(-1).astype(np.uint8)
    return pred


def clean(pred, mpp):
    out = np.zeros_like(pred)
    for c, name in enumerate(CLS):
        if c == 0:
            continue
        m = ndi.binary_opening(pred == c, iterations=1)
        lab, n = ndi.label(m)
        if n:
            sizes = ndi.sum(m, lab, range(1, n + 1)) * mpp * mpp
            keep = np.isin(lab, np.nonzero(sizes >= MIN_AREA[name])[0] + 1)
            out[keep] = c
    # 잔디 구역(페어웨이·그린) 근처가 아닌 탐지는 버린다
    zone = ndi.binary_dilation(np.isin(out, [1, 3]), iterations=int(35 / mpp))
    for c in (2, 4, 5):
        lab, n = ndi.label(out == c)
        if n:
            ok = ndi.maximum(zone, lab, range(1, n + 1))
            out[np.isin(lab, np.nonzero(~np.asarray(ok, bool))[0] + 1)] = 0
    return out


def objects(mask):
    lab, n = ndi.label(mask)
    return lab, n


def evaluate(truth, pred, valid):
    rep = {}
    for c, name in enumerate(CLS):
        if c == 0:
            continue
        t, p = (truth == c) & valid, (pred == c) & valid
        inter, union = (t & p).sum(), (t | p).sum()
        rep[name] = {"IoU": round(float(inter / union), 3) if union else None}
        if name in ("green", "bunker", "water", "tee"):
            tl, tn = objects(truth == c)
            pl, pn = objects(pred == c)
            hit_t = sum(1 for i in range(1, tn + 1) if (pred[tl == i] == c).mean() >= 0.3)
            hit_p = sum(1 for i in range(1, pn + 1) if (truth[pl == i] == c).mean() >= 0.3)
            rep[name].update({"정답 개수": tn, "찾은 개수(재현율)": f"{hit_t}/{tn}" if tn else "-",
                              "예측 개수": pn, "맞은 예측(정밀도)": f"{hit_p}/{pn}" if pn else "-"})
    return rep


COLORS = {1: (150, 230, 110), 2: (255, 80, 220), 3: (40, 255, 120), 4: (255, 230, 150), 5: (40, 120, 255)}


def overlay(img, lab, alpha=0.5):
    o = img.astype(np.float32).copy()
    for c, col in COLORS.items():
        m = lab == c
        o[m] = o[m] * (1 - alpha) + np.array(col) * alpha
        edge = m & ~ndi.binary_erosion(m)
        o[edge] = col
    return o.astype(np.uint8)


def vectorize(pred, origin, mpp):
    """예측 결과를 위경도 다각형(외곽 사각 근사 대신 경계점 단순화)으로 바꾼다."""
    feats = []
    for c, name in enumerate(CLS):
        if c == 0:
            continue
        lab, n = ndi.label(pred == c)
        for i, sl in enumerate(ndi.find_objects(lab), 1):
            sub = lab[sl] == i
            ys, xs = np.nonzero(sub & ~ndi.binary_erosion(sub))
            if len(xs) < 3:
                continue
            cy, cx = ys.mean(), xs.mean()
            ang = np.arctan2(ys - cy, xs - cx)
            order = np.argsort(ang)
            pts = []
            for j in order[:: max(1, len(order) // 40)]:
                X = (xs[j] + sl[1].start) * DS + origin[0]
                Y = (ys[j] + sl[0].start) * DS + origin[1]
                la, lo = px2ll(X, Y)
                pts.append([round(la, 6), round(lo, 6)])
            feats.append({"t": name, "p": pts, "area": round(float(sub.sum() * mpp * mpp))})
    return feats


def main():
    t0 = time.time()
    data = {}
    for cid in TRAIN + TEST:
        d, img, origin, mpp = load_course(cid)
        lab = labels(d, img.shape, origin)
        data[cid] = (d, img, origin, mpp, lab)
        print(f"{d['n']}: {img.shape[1]}x{img.shape[0]}px, {mpp:.2f}m/px ({time.time()-t0:.0f}s)", flush=True)

    rng = np.random.default_rng(0)
    Xs, ys = [], []
    for cid in TRAIN:
        d, img, origin, mpp, lab = data[cid]
        X = features(img)
        far = ndi.distance_transform_edt(lab == 0) * mpp > 80  # 그려진 요소에서 80m 이상 떨어진 숲·건물
        for c in range(len(CLS)):
            if c == 1 and cid not in FULL_FAIRWAY:
                continue
            if c == 0:
                m = (lab == 0) if cid in FULL_FAIRWAY else far
                idx = np.flatnonzero(m.ravel())
                cap = 20000
            else:
                idx = np.flatnonzero(lab.ravel() == c)
                cap = 8000
            if len(idx):
                pick = rng.choice(idx, min(len(idx), cap), replace=False)
                Xs.append(X.reshape(-1, X.shape[-1])[pick])
                ys.append(np.full(len(pick), c))
    X, y = np.concatenate(Xs), np.concatenate(ys)
    print("학습 표본:", {CLS[c]: int((y == c).sum()) for c in range(len(CLS))}, flush=True)
    w = {c: len(y) / (len(CLS) * max(1, (y == c).sum())) for c in range(len(CLS))}
    model = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.1, max_leaf_nodes=63, random_state=0)
    model.fit(X, y, sample_weight=np.array([w[c] for c in y]))
    print(f"학습 완료 ({time.time()-t0:.0f}s)", flush=True)

    report = {}
    for cid in TEST:
        d, img, origin, mpp, lab = data[cid]
        pred = clean(predict(model, features(img)), mpp)
        valid = np.ones_like(lab, bool) if cid in FULL_FAIRWAY else (lab > 1)
        if cid not in FULL_FAIRWAY:
            valid = ndi.binary_dilation(lab > 1, iterations=int(15 / mpp))  # 그려진 요소 주변만 평가
        report[d["n"]] = evaluate(lab, pred, valid)
        both = np.concatenate([overlay(img, lab), overlay(img, pred)], 1)
        im = Image.fromarray(both)
        im.thumbnail((2400, 2400))
        im.save(os.path.join(OUT, f"{cid}_compare.jpg"), quality=85)
        json.dump({"id": cid, "n": d["n"], "f": vectorize(pred, origin, mpp)},
                  open(os.path.join(OUT, f"{cid}_pred.json"), "w", encoding="utf-8"), ensure_ascii=False)
        np.save(os.path.join(OUT, f"{cid}_pred.npy"), pred)
        json.dump({"origin": origin, "mpp": mpp, "shape": pred.shape}, open(os.path.join(OUT, f"{cid}_meta.json"), "w"))
    json.dump(report, open(os.path.join(OUT, "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    print(f"전체 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
