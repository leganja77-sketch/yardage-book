"""홀 자동 연결 모델: 위성사진에서 홀이 지나는 길을 찾고, 길 위의 각 점이 자기 홀의 티와 그린 위치에 투표한다.

규칙 기반 route_pilot.py(홀 맞음 36%)의 병목이던 티 위치를 직접 학습한다.
사용:
  python ml/hole_net.py cv  <분할모델폴더> <겹 0~3>     # 골프장 단위 4겹 교차검증의 한 겹 (배우지 않은 골프장을 예측)
  python ml/hole_net.py score <분할모델폴더>            # 교차검증 예측 채점
  python ml/hole_net.py fit <분할모델폴더>              # 정답 전체로 학습해 저장
  python ml/hole_net.py draft <분할모델폴더> <id> ...   # 새 골프장 홀 초안 → ml/runs/holes/draft/<id>.json, .jpg
결과는 모두 ml/runs/holes/ (저장소에 올리지 않음).
"""
import json, math, os, random, sys, time
import cv2
import numpy as np
import torch
import torch.nn.functional as F
import segmentation_models_pytorch as smp
from scipy import ndimage as ndi

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import predict_all as A
import prepare as P

DS = 4            # 원본 z18의 1/4 (약 1.9m/px)
CROP = 640
UNIT = 100.0      # 투표 벡터 단위(축소 픽셀)
OUT = os.path.join(HERE, "runs", "holes")
CACHE = os.path.join(OUT, "cache")
os.makedirs(CACHE, exist_ok=True)
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
dev = "cuda"
_seg = None


def listing():
    return json.load(open(os.path.join(ROOT, "data", "courses.json"), encoding="utf-8"))["courses"]


def course(cid):
    return json.load(open(os.path.join(ROOT, "data", "c", cid + ".json"), encoding="utf-8"))


def load(cid, run):
    """축소 사진, 분할 확률(5), 원점, m/px. 분할 결과는 캐시한다."""
    global _seg
    p = os.path.join(CACHE, cid + ".npz")
    if not os.path.exists(p):
        got = A.course_image(course(cid))
        if not got:
            return None
        img, origin, mpp = got
        if _seg is None:
            _seg = smp.Unet("resnet34", encoder_weights=None, classes=5).to(dev).eval()
            _seg.load_state_dict(torch.load(os.path.join(run, "model.pt")))
        pr = A.infer(_seg, img)
        h, w = img.shape[0] // DS, img.shape[1] // DS
        small = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
        ps = np.stack([cv2.resize(c, (w, h), interpolation=cv2.INTER_AREA) for c in pr])
        np.savez_compressed(p, img=small, prob=(ps * 255).astype(np.uint8), origin=np.array(origin), mpp=mpp * DS)
    z = np.load(p)
    return {"img": z["img"], "prob": z["prob"], "origin": z["origin"], "mpp": float(z["mpp"])}


def to_px(p, origin):
    x, y = P.wpx(*p)
    return [(x - origin[0]) / DS, (y - origin[1]) / DS]


def truth(d, origin):
    """정답 홀 폴리라인 (티→그린, 축소 픽셀)."""
    G = [np.mean([to_px(p, origin) for p in f["p"]], 0) for f in d["f"] if f["t"] == "green" and len(f["p"]) > 2]
    T = []
    for f in d["f"]:
        if f["t"] != "hole" or len(f["p"]) < 2:
            continue
        q = np.array([to_px(p, origin) for p in f["p"]], np.float32)
        if G and min(np.linalg.norm(q[0] - g) for g in G) + 3 < min(np.linalg.norm(q[-1] - g) for g in G):
            q = q[::-1].copy()
        T.append({"p": q, "ref": str(f.get("ref", ""))})
    return T


def inside_mask(d, shape, origin, grow):
    m = np.zeros(shape, np.uint8)
    for r in d.get("o") or []:
        if len(r) > 2:
            cv2.fillPoly(m, [np.round([to_px(p, origin) for p in r]).astype(np.int32)], 1)
    return cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=max(1, int(grow)))


def make_item(cid, run):
    d = course(cid)
    r = load(cid, run)
    if r is None:
        return None
    r["T"] = truth(d, r["origin"])
    shape = r["img"].shape[:2]
    w = inside_mask(d, shape, r["origin"], 10 / r["mpp"])
    if len(r["T"]) % 9:  # 일부 홀만 그려진 골프장: 그려진 홀 근처에서만 학습
        n = np.zeros(shape, np.uint8)
        for t in r["T"]:
            cv2.polylines(n, [np.round(t["p"]).astype(np.int32)], False, 1, int(60 / r["mpp"]))
        w = w & n
    r["w"], r["id"], r["n"] = w, cid, d["n"]
    return r


def sample(it):
    """무작위 회전·확대·뒤집기 후 잘라 (입력, 목표, 가중치)를 만든다."""
    t = random.choice(it["T"])["p"]
    c = t[random.randrange(len(t))] + np.random.uniform(-120, 120, 2)
    a, s = random.uniform(0, 2 * math.pi), random.uniform(0.85, 1.2)
    R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]) * s
    if random.random() < .5:
        R[0] *= -1
    M = np.hstack([R, (np.array([CROP / 2, CROP / 2]) - R @ c)[:, None]]).astype(np.float32)
    wa = lambda x, f: cv2.warpAffine(x, M, (CROP, CROP), flags=f)
    im = wa(it["img"], cv2.INTER_LINEAR).astype(np.float32) / 255
    im = np.clip((im - .5) * random.uniform(.75, 1.3) + .5 + np.random.uniform(-.1, .1, 3), 0, 1)
    pr = wa(it["prob"].transpose(1, 2, 0), cv2.INTER_LINEAR).astype(np.float32) / 255
    if random.random() < .15:
        pr[..., random.randrange(5)] = 0
    w = wa(it["w"], cv2.INTER_NEAREST).astype(np.float32)
    lines = [h["p"] @ R.T + M[:, 2] for h in it["T"]]
    x = np.concatenate([(im - MEAN) / STD, pr], 2).transpose(2, 0, 1)
    return np.ascontiguousarray(x, np.float32), w, lines, it["mpp"] / s


def targets(lines, mpp):
    """GPU에서 계산: 0 길, 1 티 열지도, 2-3 티까지 벡터, 4-5 그린까지 벡터"""
    y = torch.zeros((6, CROP, CROP), device=dev)
    lines = [q for q in lines if (q.max(0) > -40).all() and (q.min(0) < CROP + 40).all()]
    if not lines:
        return y
    g = torch.arange(CROP, device=dev, dtype=torch.float32)
    yy, xx = torch.meshgrid(g, g, indexing="ij")
    best = torch.full((CROP, CROP), 1e9, device=dev)
    own = torch.zeros((CROP, CROP), dtype=torch.long, device=dev)
    for i, q in enumerate(lines):
        for (ax, ay), (bx, by) in zip(q[:-1].tolist(), q[1:].tolist()):
            dx, dy = bx - ax, by - ay
            t = (((xx - ax) * dx + (yy - ay) * dy) / (dx * dx + dy * dy + 1e-6)).clamp(0, 1)
            dist = (xx - ax - t * dx) ** 2 + (yy - ay - t * dy) ** 2
            k = dist < best
            best = torch.where(k, dist, best)
            own = torch.where(k, i, own)
        y[1] = torch.maximum(y[1], torch.exp(-((xx - float(q[0][0])) ** 2 + (yy - float(q[0][1])) ** 2) / (2 * (9 / mpp) ** 2)))
    on = (best < (16 / mpp) ** 2).float()
    y[0] = on
    E = torch.tensor(np.array([[*q[0], *q[-1]] for q in lines]), dtype=torch.float32, device=dev)[own]
    for ch, base in ((2, xx), (3, yy), (4, xx), (5, yy)):
        y[ch] = (E[..., ch - 2] - base) / UNIT * on
    return y


def new_model(weights="imagenet"):
    return smp.Unet("resnet34", encoder_weights=weights, in_channels=8, classes=6).to(dev)


def train(items, iters, log=""):
    model = new_model()
    opt = torch.optim.AdamW(model.parameters(), 6e-4, weight_decay=1e-2)
    sch = torch.optim.lr_scheduler.OneCycleLR(opt, 6e-4, total_steps=iters, pct_start=.1)
    import concurrent.futures as cf
    cv2.setNumThreads(1)
    wts = [len(i["T"]) for i in items]
    BS = 6
    t0, run = time.time(), []
    model.train()
    with cf.ThreadPoolExecutor(10) as ex:
        sub = lambda: [ex.submit(sample, i) for i in random.choices(items, wts, k=BS)]
        q = [sub() for _ in range(6)]
        for it in range(iters):
            b = [f.result() for f in q.pop(0)]
            q.append(sub())
            x, w = (torch.from_numpy(np.stack(v)).to(dev) for v in list(zip(*b))[:2])
            y = torch.stack([targets(l, m) for _, _, l, m in b])
            with torch.autocast("cuda", dtype=torch.bfloat16):
                o = model(x)
            o = o.float()
            bce = F.binary_cross_entropy_with_logits(o[:, 0], y[:, 0], reduction="none", pos_weight=torch.tensor(2., device=dev))
            pc = torch.sigmoid(o[:, 0]) * w
            dice = 1 - (2 * (pc * y[:, 0]).sum() + 1) / (pc.sum() + (y[:, 0] * w).sum() + 1)
            tee = ((torch.sigmoid(o[:, 1]) - y[:, 1]) ** 2 * (1 + 30 * y[:, 1]) * w).sum() / (w.sum() + 1)
            on = y[:, 0] * w
            vec = ((o[:, 2:6] - y[:, 2:6]).abs().sum(1) * on).sum() / (on.sum() + 1)
            loss = (bce * w).sum() / (w.sum() + 1) + dice + 5 * tee + vec
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5)
            opt.step()
            sch.step()
            run.append([loss.item(), dice.item(), vec.item()])
            if (it + 1) % 250 == 0:
                print(log, it + 1, np.mean(run[-250:], 0).round(3), f"{time.time() - t0:.0f}s", flush=True)
    return model.eval()


@torch.no_grad()
def infer(models, it):
    """여러 모델 × 8방향 평균."""
    H, W = it["img"].shape[:2]
    x = np.concatenate([(it["img"].astype(np.float32) / 255 - MEAN) / STD, it["prob"].transpose(1, 2, 0) / 255.], 2).transpose(2, 0, 1)
    x = torch.from_numpy(x.astype(np.float32)).to(dev)[None]
    tot = 0
    for model in models:
        for k in range(4):
            for fl in (0, 1):
                z = torch.rot90(x, k, (2, 3))
                z = torch.flip(z, [3]) if fl else z
                h, w = z.shape[2:]
                z = F.pad(z, (0, -w % 32, 0, -h % 32))
                with torch.autocast("cuda", dtype=torch.bfloat16):
                    o = model(z)
                o = o.float()[:, :, :h, :w]
                o[:, :2] = torch.sigmoid(o[:, :2])
                if fl:
                    o = torch.flip(o, [3])
                    o[:, [2, 4]] *= -1
                o = torch.rot90(o, -k, (2, 3))
                for a in (2, 4):  # 벡터도 되돌린다: rot90 1회 = 화면에서 반시계 90도
                    vx, vy = o[:, a].clone(), o[:, a + 1].clone()
                    for _ in range(k):
                        vx, vy = -vy, vx
                    o[:, a], o[:, a + 1] = vx, vy
                tot = tot + o
    return (tot / (8 * len(models)))[0].cpu().numpy()


def green_nodes(d, origin, mpp):
    """그린 윤곽(OSM+AI)을 45m 안쪽끼리 투그린으로 묶는다."""
    G = [np.mean([to_px(p, origin) for p in f["p"]], 0) for f in d["f"] if f["t"] == "green" and len(f["p"]) > 2]
    left, nodes = list(range(len(G))), []
    while left:
        a = left.pop(0)
        near = [j for j in left if np.linalg.norm(G[a] - G[j]) * mpp < 45]
        left = [j for j in left if j not in near]
        nodes.append([G[k] for k in [a] + near])
    return nodes


def cluster(V, w, r):
    """점마다 반경 r 안의 (가중) 점 수"""
    D = ((V[:, None] - V[None]) ** 2).sum(2) < r * r
    return D @ w if w is not None else D.sum(1)


_all = None


def other_courses(d, shape, origin):
    """이웃한 다른 골프장의 경계 (이 골프장 경계와 겹치는 곳은 제외)"""
    global _all
    if _all is None:
        _all = {}
        for f in os.listdir(os.path.join(ROOT, "data", "c")):
            c = course(f[:-5])
            q = [p for r in c.get("o") or [] for p in r]
            if len(q) > 2:
                _all[c["id"]] = (min(p[0] for p in q), min(p[1] for p in q), max(p[0] for p in q), max(p[1] for p in q), c["o"])
    m = np.zeros(shape, np.uint8)
    a = _all.get(d["id"])
    for cid, b in _all.items():
        if a and cid != d["id"] and b[0] < a[2] + .01 and b[2] > a[0] - .01 and b[1] < a[3] + .01 and b[3] > a[1] - .01:
            m |= inside_mask({"o": b[4]}, shape, origin, 1)
    m[inside_mask(d, shape, origin, 1) > 0] = 0
    return m


def decode(o, d, it):
    """투표를 모아 홀 목록 [{p: 폴리라인, mem: 그린들, conf}] 을 만든다."""
    mpp = it["mpp"]
    away = ndi.distance_transform_edt(inside_mask(d, o.shape[1:], it["origin"], 20 / mpp) == 0) * mpp  # 골프장 경계에서 벗어난 거리
    turf = np.maximum(it["prob"][0], it["prob"][2]).astype(np.float32) / 255  # 분할 모델이 본 페어웨이·그린
    other = other_courses(d, o.shape[1:], it["origin"])
    # 경계 밖은 학습하지 않아 숲에도 길을 상상한다 → 잔디 근처만 본다
    ys, xs = np.nonzero((o[0] > .4) & ((away == 0) | (ndi.maximum_filter(turf, 9) > .5)))
    if not len(ys):
        return []
    pt = np.stack([xs, ys], 1).astype(np.float32)
    vt = pt + o[2:4, ys, xs].T * UNIT
    vg = pt + o[4:6, ys, xs].T * UNIT
    w = o[0, ys, xs]
    N = green_nodes(d, it["origin"], mpp)
    known = len(N)
    # 그린 윤곽이 없는 자리에 그린 투표가 모이면 그 자리를 그린으로 본다 (경계 밖·윤곽 누락)
    far = np.min([np.linalg.norm(vg - g, axis=1) for n in N for g in n], 0) * mpp > 45 if N else np.ones(len(vg), bool)
    for _ in range(60):
        if far.sum() * mpp * mpp < 1500:
            break
        V = vg[far]
        idx = np.random.default_rng(0).choice(len(V), min(len(V), 1500), replace=False)
        cnt = cluster(V[idx], None, 25 / mpp) * len(V) / len(idx)
        if cnt.max() * mpp * mpp < 1500:
            break
        c = V[idx[cnt.argmax()]]
        N.append([np.median(V[np.linalg.norm(V - c, axis=1) * mpp < 25], 0)])
        far &= np.linalg.norm(vg - N[-1][0], axis=1) * mpp > 45
    if not N:
        return []
    D = np.stack([np.min([np.linalg.norm(vg - g, axis=1) for g in n], 0) for n in N], 1) * mpp
    own, dd = D.argmin(1), D.min(1)
    H = []
    for gi, n in enumerate(N):
        k = (own == gi) & (dd < 45)
        if k.sum() * mpp * mpp < 900:  # 길 면적 900㎡ 미만이면 연습 그린 등으로 본다
            continue
        # 한 그린에 티 투표가 여러 뭉치면 가장 큰 뭉치
        V, ww, pp = vt[k], w[k], pt[k]
        idx = np.random.default_rng(0).choice(len(V), min(len(V), 1500), replace=False)
        cnt = cluster(V[idx], ww[idx], 40 / mpp)
        c = V[idx[cnt.argmax()]]
        near = np.linalg.norm(V - c, axis=1) * mpp < 40
        agree = float(ww[near].sum() / ww.sum())
        tee = np.median(V[near], 0)
        # 티 열지도 봉우리로 다듬기 (25m 안)
        r = int(25 / mpp)
        x0, y0 = int(tee[0]) - r, int(tee[1]) - r
        if x0 >= 0 and y0 >= 0:
            h = o[1, y0:y0 + 2 * r + 1, x0:x0 + 2 * r + 1]
            if h.size and h.max() > .3:
                j = np.unravel_index(h.argmax(), h.shape)
                tee = np.array([x0 + j[1], y0 + j[0]], np.float32)
        g = min(n, key=lambda q: np.linalg.norm(np.median(vg[k], 0) - q))
        # 길 가운데 점들: 티까지 벡터 거리와 그린까지 벡터 거리의 비율로 구간을 나눠 평균
        q = pp[near]
        a, b = np.linalg.norm(V[near] - q, axis=1), np.linalg.norm(vg[k][near] - q, axis=1)
        s = a / (a + b + 1e-6)
        mid = [np.average(q[m], 0, ww[near][m]) for lo in (.2, .4, .6) for m in [(s > lo) & (s < lo + .2)] if m.sum() > 15]
        p = np.array([tee, *mid, g], np.float32)
        L = np.linalg.norm(np.diff(p, axis=0), axis=1).sum() * mpp
        if L < 70 or L > 680:
            continue
        H.append({"p": p, "mem": n, "len": L, "agree": agree, "conf": float(min(1, ww.mean()) * agree),
                  "away": float(np.median(away[ys[k], xs[k]])), "outline": gi < known, "turf": float(turf[ys[k], xs[k]].mean()), "other": float(other[ys[k], xs[k]].mean()), "mpp": mpp})
    return H


def same_hole(a, b):
    """티가 가깝고 방향도 같으면 한 홀을 두 번 찾은 것"""
    u, v = a["p"][-1] - a["p"][0], b["p"][-1] - b["p"][0]
    cos = u @ v / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-6)
    return np.linalg.norm(a["p"][0] - b["p"][0]) * a["mpp"] < 70 and cos > math.cos(math.radians(20))


def choose(H, n):
    """공식 홀 수 n에 맞춰 고른다. 경계 안 + 그린 윤곽 있는 홀이 먼저, 모자랄 때만 나머지를 가까운 순서로 더한다."""
    base = sorted([h for h in H if h["away"] == 0 and h["outline"]], key=lambda h: -h["conf"])
    rest = sorted([h for h in H if not (h["away"] == 0 and h["outline"]) and h["conf"] > .6 and h["away"] < 400 and h["turf"] > .4], key=lambda h: h["away"] - 100 * h["conf"])
    out = base[:n] if n else base
    for h in rest if n else []:
        if len(out) >= n:
            break
        if h["other"] > .3 or any(same_hole(h, b) for b in out):
            continue
        out.append(h)
    return out


def score(it, H):
    """정답 홀마다 (그린 35m, 티 60m, 티 30m) 맞음 여부."""
    mpp, used, res = it["mpp"], set(), []
    for t in it["T"]:
        c = [(min(np.linalg.norm(t["p"][-1] - g) for g in h["mem"]) * mpp, np.linalg.norm(t["p"][0] - h["p"][0]) * mpp, j)
             for j, h in enumerate(H) if j not in used]
        c = [x for x in c if x[0] < 35]
        if not c:
            res.append((False, 999., None))
            continue
        g, tee, j = min(c, key=lambda x: x[0])
        used.add(j)
        res.append((True, tee, j))
    return res, len(H) - len(used)


def picture(it, H, path, order=None):
    im = it["img"].copy()
    im = cv2.resize(im, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)[:, :, ::-1].copy()
    for t in it.get("T", []):
        cv2.polylines(im, [np.round(t["p"] * 2).astype(np.int32)], False, (0, 220, 255), 6)
    for j, h in enumerate(H):
        q = np.round(h["p"] * 2).astype(np.int32)
        cv2.polylines(im, [q], False, (40, 40, 255), 3)
        cv2.circle(im, tuple(int(v) for v in q[0]), 9, (255, 255, 255), 3)
        cv2.circle(im, tuple(int(v) for v in q[-1]), 9, (80, 255, 80), -1)
        lab = str(order[j]) if order else f"{h['conf']:.2f}"
        m = q[len(q) // 2]
        cv2.putText(im, lab, (int(m[0]) + 8, int(m[1])), 0, .9, (0, 0, 0), 5)
        cv2.putText(im, lab, (int(m[0]) + 8, int(m[1])), 0, .9, (255, 255, 255), 2)
    k = 1800 / max(im.shape[:2])
    if k < 1:
        im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 85])
    buf.tofile(path)


def truth_items(run):
    its = []
    for c in listing():
        if c["h"] >= 9 and not c.get("mask") and not c.get("draft"):  # AI 초안은 정답이 아니다
            it = make_item(c["id"], run)
            if it and it["T"]:
                its.append(it)
    return its


def cv_main(run, only, iters=3000, folds=4):
    """only번째 겹만 학습하고, 배우지 않은 골프장의 예측을 저장한다 (겹마다 따로 실행 가능)."""
    its = truth_items(run)
    random.Random(1).shuffle(its)
    os.makedirs(os.path.join(OUT, "cv"), exist_ok=True)
    m = train([x for i, x in enumerate(its) if i % folds != only], iters, f"[{only + 1}/{folds}]")
    torch.save(m.state_dict(), os.path.join(OUT, f"cv{only}.pt"))
    for it in its[only::folds]:
        np.savez(os.path.join(OUT, "cv", it["id"] + ".npz"), o=infer([m], it).astype(np.float16))
        print("예측", it["n"], flush=True)


def decode_saved(cid):
    it = make_item(cid, "")
    o = np.load(os.path.join(OUT, "cv", cid + ".npz"))["o"].astype(np.float32)
    return choose(decode(o, course(cid), it), len(it["T"]) if len(it["T"]) % 9 == 0 else None)


def score_main(run):
    """저장된 교차검증 예측을 채점한다."""
    meta = {m["id"]: m for m in json.load(open(os.path.join(HERE, "data", "meta.json"), encoding="utf-8"))}
    rows = []
    import concurrent.futures as cf
    its = truth_items(run)
    with cf.ProcessPoolExecutor(6) as ex:
        done = list(ex.map(decode_saved, [i["id"] for i in its]))
    for it, H in zip(its, done):
        res, extra = score(it, H)
        picture(it, H, os.path.join(OUT, "cv", it["id"] + ".jpg"))
        more = [j for j, h in enumerate(H) if h["away"] > 0 or not h["outline"]]
        hit = {x[2] for x in res if x[0] and x[1] < 60}
        r = {"id": it["id"], "n": it["n"], "더한홀": len(more), "더한홀맞음": len(hit & set(more)), "seg": meta.get(it["id"], {}).get("split", "-"), "정답": len(res), "그린": int(sum(x[0] for x in res)),
             "티60": int(sum(x[1] < 60 for x in res)), "티30": int(sum(x[1] < 30 for x in res)), "남는추정": extra}
        rows.append(r)
        print(*r.values(), sep=" | ", flush=True)
    json.dump(rows, open(os.path.join(OUT, "cv.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for name, R in (("전체", rows), ("분할모델도 안 배운 곳", [r for r in rows if r["seg"] != "train"]), ("18홀 단위로 정답 완비", [r for r in rows if r["정답"] % 9 == 0])):
        s = lambda k: sum(r[k] for r in R)
        if R:
            print(f"[경계 밖·윤곽 없음에서 더한 {s('더한홀')}홀 중 {s('더한홀맞음')} 맞음] {name} {len(R)}곳 {s('정답')}홀: 그린 {s('그린') / s('정답'):.1%}, 홀(티60m) {s('티60') / s('정답'):.1%}, 홀(티30m) {s('티30') / s('정답'):.1%}, 남는 추정 {s('남는추정')}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    mode, run = sys.argv[1], sys.argv[2]
    random.seed(0); np.random.seed(0); torch.manual_seed(0)
    if mode == "cv":
        cv_main(run, int(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 3000)
    elif mode == "score":
        score_main(run)
    elif mode == "fit":
        torch.save(train(truth_items(run), 4000, "[전체]").state_dict(), os.path.join(OUT, "model.pt"))
    else:
        import hole_order
        hole_order.draft(run, sys.argv[3:])
