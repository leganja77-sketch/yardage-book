"""학습된 분할 모델로 전체 골프장을 분석해 AI 윤곽 데이터를 만든다.

사용: ml/.venv/Scripts/python ml/predict_all.py ml/runs/<학습폴더> [골프장id ...]
결과: data/ai/<id>.json  {"id","model","masked","f":[{"t":"green|bunker|water|fairway","p":[[lat,lon],...],"ai":1}]}
  - OSM에 이미 같은 종류가 그려진 자리는 건너뛰고, 빠진 것만 채운다
  - 그린을 거의 못 찾으면(사진이 숲으로 가려진 보안 지역 등) masked=true
그 뒤 python tools/build_data.py --merge-only 로 data/c 와 courses.json 에 반영한다.
"""
import json, math, os, sys, time
import numpy as np
import torch
import torch.nn.functional as F
import segmentation_models_pytorch as smp
import cv2
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import prepare as P  # 타일 받기·좌표 변환 재사용

CLS = ["fairway", "tee", "green", "bunker", "water"]
OUT_CLS = ["fairway", "green", "bunker", "water"]  # 티는 아직 정확도가 낮아 내보내지 않는다
MIN_AREA = {"fairway": 600, "green": 150, "bunker": 12, "water": 80}  # m²
SIMPLIFY = {"fairway": 2.0, "green": 0.6, "bunker": 0.5, "water": 1.5}  # m
OUT = os.path.join(ROOT, "data", "ai")
os.makedirs(OUT, exist_ok=True)
dev = "cuda"
MEAN = torch.tensor([0.485, 0.456, 0.406], device=dev).view(1, 3, 1, 1) * 255
STD = torch.tensor([0.229, 0.224, 0.225], device=dev).view(1, 3, 1, 1) * 255


def px2ll(x, y, z=P.Z):
    s = 256 * 2 ** z
    lon = x / s * 360 - 180
    n = math.pi - 2 * math.pi * y / s
    return math.degrees(math.atan(math.sinh(n))), lon


@torch.no_grad()
def infer(model, img, tile=1024, over=128):
    H, W, _ = img.shape
    out = np.zeros((5, H, W), np.float32)
    cnt = np.zeros((H, W), np.float32)
    step = tile - over
    ys = list(range(0, max(H - tile, 0) + 1, step)) + ([H - tile] if H > tile and (H - tile) % step else [])
    xs = list(range(0, max(W - tile, 0) + 1, step)) + ([W - tile] if W > tile and (W - tile) % step else [])
    for y in ys:
        for x in xs:
            im = img[y:y + tile, x:x + tile]
            h, w = im.shape[:2]
            t = torch.from_numpy(np.ascontiguousarray(im)).to(dev).permute(2, 0, 1)[None].float()
            t = F.pad((t - MEAN) / STD, (0, (-w) % 32, 0, (-h) % 32), mode="reflect")
            with torch.autocast("cuda", dtype=torch.bfloat16):
                p = torch.sigmoid(model(t).float())
                p2 = torch.sigmoid(model(torch.flip(t, [3])).float())
            p = ((p + torch.flip(p2, [3])) / 2)[0, :, :h, :w].cpu().numpy()
            out[:, y:y + h, x:x + w] += p
            cnt[y:y + h, x:x + w] += 1
    return out / np.maximum(cnt, 1)


def course_image(d):
    pts = [p for r in (d.get("o") or []) for p in r]
    if len(pts) < 3:
        return None
    lat0 = sum(p[0] for p in pts) / len(pts)
    mpp = 156543.03392 * math.cos(math.radians(lat0)) / 2 ** P.Z
    m = 40 / mpp
    xs, ys = zip(*[P.wpx(*p) for p in pts])
    x0, x1 = int((min(xs) - m) // 256), int((max(xs) + m) // 256)
    y0, y1 = int((min(ys) - m) // 256), int((max(ys) + m) // 256)
    if (x1 - x0 + 1) * (y1 - y0 + 1) > 600:
        return None
    import concurrent.futures as cf
    jobs = [(tx, ty) for ty in range(y0, y1 + 1) for tx in range(x0, x1 + 1)]
    with cf.ThreadPoolExecutor(4) as ex:
        tiles = list(ex.map(lambda t: P.tile(*t), jobs))
    img = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256, 3), np.uint8)
    for (tx, ty), t in zip(jobs, tiles):
        img[(ty - y0) * 256:(ty - y0 + 1) * 256, (tx - x0) * 256:(tx - x0 + 1) * 256] = t
    return img, (x0 * 256, y0 * 256), mpp


def raster(polys, shape, origin):
    im = Image.new("L", (shape[1], shape[0]), 0)
    dr = ImageDraw.Draw(im)
    for r in polys:
        if len(r) > 2:
            dr.polygon([(P.wpx(*p)[0] - origin[0], P.wpx(*p)[1] - origin[1]) for p in r], fill=1)
    return np.asarray(im).astype(bool)


def analyse(model, cid, tag):
    d = json.load(open(os.path.join(ROOT, "data", "c", cid + ".json"), encoding="utf-8"))
    got = course_image(d)
    if not got:
        return None
    img, origin, mpp = got
    if float(np.asarray(Image.fromarray(img).convert("L"), np.float32).std()) < 5:
        return {"id": cid, "model": tag, "masked": True, "reason": "no-image", "f": []}
    prob = infer(model, img)
    shape = img.shape[:2]
    inside = raster(d["o"], shape, origin)
    near = cv2.dilate(inside.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=int(30 / mpp)).astype(bool)
    feats, found = [], {}
    for c in OUT_CLS:
        mask = (prob[CLS.index(c)] > 0.5) & near
        osm = raster([f["p"] for f in d["f"] if (("water" in f["t"]) if c == "water" else f["t"] == c)], shape, origin)
        mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        found[c] = 0
        for i in range(1, n):
            area = stats[i, cv2.CC_STAT_AREA] * mpp * mpp
            if area < MIN_AREA[c]:
                continue
            comp = lab == i
            found[c] += 1
            if osm[comp].mean() > 0.3:  # OSM에 이미 있는 것
                continue
            cs, _ = cv2.findContours(comp.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cnt = max(cs, key=cv2.contourArea)
            cnt = cv2.approxPolyDP(cnt, SIMPLIFY[c] / mpp, True)[:, 0, :]
            if len(cnt) < 3:
                continue
            feats.append({"t": c, "ai": 1, "p": [[round(v, 7) for v in px2ll(origin[0] + x + .5, origin[1] + y + .5)] for x, y in cnt]})
    ha = inside.sum() * mpp * mpp / 1e4
    holes_est = max(9, 9 * round(ha / 50))
    masked = ha > 15 and found["green"] < 0.3 * holes_est
    return {"id": cid, "model": tag, "masked": bool(masked), "found": found, "ha": round(ha), "f": [] if masked else feats}


def main():
    run = sys.argv[1]
    tag = os.path.basename(os.path.normpath(run))
    model = smp.Unet("resnet34", encoder_weights=None, classes=5).to(dev).eval()
    model.load_state_dict(torch.load(os.path.join(run, "model.pt")))
    if len(sys.argv) > 2:
        ids = sys.argv[2:]
    else:
        L = json.load(open(os.path.join(ROOT, "data", "courses.json"), encoding="utf-8"))["courses"]
        ids = [c["id"] for c in L if c["n"] or c["h"]]
    t0 = time.time()
    for i, cid in enumerate(ids):
        op = os.path.join(OUT, cid + ".json")
        if len(sys.argv) <= 2 and os.path.exists(op):
            continue
        try:
            r = analyse(model, cid, tag)
        except Exception as e:  # 한 곳이 실패해도 계속
            print(f"[{i + 1}/{len(ids)}] {cid}: 실패 {e}", flush=True)
            continue
        if r is None:
            print(f"[{i + 1}/{len(ids)}] {cid}: 경계 없음/너무 넓음", flush=True)
            r = {"id": cid, "model": tag, "masked": False, "skip": True, "f": []}
        json.dump(r, open(op, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print(f"[{i + 1}/{len(ids)}] {cid}: {'가려짐 ' if r.get('masked') else ''}{r.get('found', '')} 추가 {len(r['f'])}개 ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
