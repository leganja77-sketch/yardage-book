"""홀 자동 추정·순서 매칭 파일럿.

OSM에 홀 정답이 있는 골프장에서 정답을 숨기고
  1) AI 그린(또는 OSM 그린) + AI 페어웨이 + AI 티로 홀(티→그린)을 추정하고
  2) "n번 그린 옆에서 n+1번 티가 시작한다"는 동선 원리로 다음 홀을 정한 뒤 (최소 비용 할당 → 9홀 고리)
  3) 정답 홀과 비교해 채점한다.
사용: ml/.venv/Scripts/python ml/route_pilot.py ml/runs/<학습폴더> [--greens osm]
결과: ml/runs/<학습폴더>/route_<ai|osm>.json, 골프장별 그림 route_<id>.jpg
"""
import json, math, os, re, sys
import numpy as np
import torch
import segmentation_models_pytorch as smp
import cv2
from PIL import Image, ImageDraw
from scipy.optimize import linear_sum_assignment
from scipy import ndimage as ndi

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import predict_all as A
import prepare as P

RUN = sys.argv[1]
LENGTH_ORACLE = "--len" in sys.argv
GSRC = "osm" if "--greens" in sys.argv and sys.argv[sys.argv.index("--greens") + 1] == "osm" else "ai"
DS = 4  # 분석 해상도 축소 (약 1.9m/px)
OUT = os.path.join(RUN, "route_" + GSRC + ("_len" if LENGTH_ORACLE else ""))
os.makedirs(OUT, exist_ok=True)


def truth_holes(d, origin):
    """OSM 홀 정답: [{"lab","grp","n","tee","green"}] (원본 해상도 픽셀 좌표)"""
    px = lambda p: np.array([P.wpx(*p)[0] - origin[0], P.wpx(*p)[1] - origin[1]])
    greens = [np.mean([px(p) for p in f["p"]], 0) for f in d["f"] if f["t"] == "green" and len(f["p"]) > 2]
    seen, out = set(), []
    for f in d["f"]:
        if f["t"] != "hole" or len(f["p"]) < 2:
            continue
        a, b = px(f["p"][0]), px(f["p"][-1])
        if greens:
            da = min(np.linalg.norm(a - g) for g in greens)
            db = min(np.linalg.norm(b - g) for g in greens)
            if da + 5 < db:
                a, b = b, a
        m = re.match(r"^([A-Za-z가-힣]*)\s*0*(\d+)", str(f.get("ref", "")))
        if not m:
            continue
        pre, n = m.group(1).upper(), int(m.group(2))
        if (pre, n) in seen:
            continue
        seen.add((pre, n))
        out.append({"lab": f"{pre}{n}", "pre": pre, "n": n, "tee": a, "green": b})
    # 9홀 묶음: 접두어가 있으면 접두어별, 없으면 1-9 / 10-18 / ...
    for h in out:
        h["grp"] = h["pre"] if h["pre"] else str((h["n"] - 1) // 9)
    return out


def truth_succ(T):
    succ = {}
    by = {}
    for i, h in enumerate(T):
        by.setdefault(h["grp"], []).append(i)
    for g, idx in by.items():
        idx.sort(key=lambda i: T[i]["n"])
        for k, i in enumerate(idx):
            succ[i] = idx[(k + 1) % len(idx)]  # 마지막 홀 → 첫 홀 (클럽하우스로 돌아옴)
    return succ


def comps(mask, min_px):
    n, lab, st, cen = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    return [(lab == i, cen[i]) for i in range(1, n) if st[i, cv2.CC_STAT_AREA] >= min_px]


def estimate(prob, d, origin, mpp):
    """AI 결과로 홀 후보 [(tee, green, kind)] 를 만든다 (원본 픽셀 좌표)."""
    m = mpp * DS
    pr = prob[:, ::DS, ::DS]
    shape = pr.shape[1:]
    inside = A.raster(d["o"], (shape[0] * DS, shape[1] * DS), origin)[::DS, ::DS]
    near = ndi.binary_dilation(inside, iterations=int(30 / m))
    # 그린
    if GSRC == "osm":
        G = []
        for f in d["f"]:
            if f["t"] == "green" and len(f["p"]) > 2:
                mk = A.raster([f["p"]], (shape[0] * DS, shape[1] * DS), origin)[::DS, ::DS]
                if mk.sum():
                    G.append((mk, np.argwhere(mk).mean(0)[::-1]))
    else:
        G = comps((pr[2] > 0.5) & near, 150 / m / m)
    # 투그린 묶기 (중심 거리 45m 이내)
    parent = list(range(len(G)))
    find = lambda i: i if parent[i] == i else find(parent[i])
    for i in range(len(G)):
        for j in range(i + 1, len(G)):
            if np.linalg.norm(G[i][1] - G[j][1]) * m < 45:
                parent[find(i)] = find(j)
    nodes = {}
    for i in range(len(G)):
        nodes.setdefault(find(i), []).append(i)
    gnodes = []
    for mem in nodes.values():
        mk = np.any([G[i][0] for i in mem], 0)
        gnodes.append({"mask": mk, "c": np.mean([G[i][1] for i in mem], 0), "mem": [G[i][1] for i in mem]})
    # 페어웨이 (붙은 페어웨이를 떼기 위해 살짝 깎음)
    fw = cv2.morphologyEx(((pr[0] > 0.5) & near).astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    F = comps(fw, 600 / m / m)
    gdist = [ndi.distance_transform_edt(~g["mask"]) * m for g in gnodes]
    own = {gi: [] for gi in range(len(gnodes))}
    for fm, _ in F:
        pts = np.argwhere(fm)
        adj = [gi for gi in range(len(gnodes)) if gdist[gi][fm].min() < 40]
        if not adj:
            continue
        if len(adj) == 1:
            own[adj[0]].append(pts)
        else:  # 여러 그린에 붙은 페어웨이: 가까운 그린 쪽으로 나눔
            dd = np.stack([gdist[gi][pts[:, 0], pts[:, 1]] for gi in adj])
            k = dd.argmin(0)
            for a, gi in enumerate(adj):
                if (k == a).any():
                    own[gi].append(pts[k == a])
    tees = comps((pr[1] > 0.3) & near, 20 / m / m)
    holes = []
    for gi, g in enumerate(gnodes):
        c = g["c"]
        if own[gi]:
            pts = np.concatenate(own[gi])[:, ::-1].astype(float)
            dg = np.linalg.norm(pts - c, axis=1)
            near_p = pts[dg < 150 / m]
            if not len(near_p):
                near_p = pts
            u = near_p.mean(0) - c
            u /= np.linalg.norm(u) + 1e-9
            # 페어웨이를 따라 한 걸음씩(최대 160m, ±35°) 걸어가며 티 쪽 끝을 찾는다 (도그레그 대응, 옆 홀로 안 넘어감)
            p, end = c.copy(), c.copy()
            for _ in range(6):
                v = pts - p
                L = np.linalg.norm(v, axis=1)
                cosang = (v @ u) / (L + 1e-9)
                ok = (L * m > 20) & (L * m < 160) & (cosang > math.cos(math.radians(35))) & (dg > np.linalg.norm(p - c) + 10 / m)
                if not ok.any():
                    break
                q = pts[ok][L[ok].argmax()]
                nu = (q - p) / (np.linalg.norm(q - p) + 1e-9)
                u = nu * 0.7 + u * 0.3
                u /= np.linalg.norm(u)
                p = end = q
            if np.linalg.norm(end - c) * m < 60:  # 걸을 곳이 없으면 가장 먼 점
                end = pts[dg.argmax()]
            u = (end - c) / (np.linalg.norm(end - c) + 1e-9)
            best, bd = None, -1
            for tm, tc in tees:
                v = tc - c
                L = np.linalg.norm(v)
                ang = np.degrees(np.arccos(np.clip(np.dot(v / (L + 1e-9), u), -1, 1)))
                beyond = (np.dot(tc - end, u)) * m
                if ang < 30 and -30 < beyond < 150 and L > bd:
                    best, bd = tc, L
            tee = best if best is not None else end + u * (40 / m)
            kind = "fw"
        else:  # 파3로 보고 80~230m 안의 티를 찾는다
            best, bw = None, 0
            for tm, tc in tees:
                L = np.linalg.norm(tc - c) * m
                if 80 < L < 230 and tm.sum() > bw:
                    best, bw = tc, tm.sum()
            if best is None:
                continue
            tee, kind = best, "p3"
        holes.append({"tee": tee * DS, "green": c * DS, "mem": [x * DS for x in g["mem"]], "kind": kind})
    return holes


DIAG = []


def main():
    model = smp.Unet("resnet34", encoder_weights=None, classes=5).to("cuda").eval()
    model.load_state_dict(torch.load(os.path.join(RUN, "model.pt")))
    L = json.load(open(os.path.join(ROOT, "data", "courses.json"), encoding="utf-8"))["courses"]
    meta = {m["id"]: m for m in json.load(open(os.path.join(HERE, "data", "meta.json"), encoding="utf-8"))}
    ids = [c["id"] for c in L if c["h"] >= 9 and not c.get("mask") and not c.get("draft")]
    tot = {"holes": 0, "green_ok": 0, "hole_ok": 0, "pairs": 0, "succ_ok": 0, "courses": 0, "perfect": 0}
    rows = []
    for cid in ids:
        d = json.load(open(os.path.join(ROOT, "data", "c", cid + ".json"), encoding="utf-8"))
        got = A.course_image(d)
        if not got:
            continue
        img, origin, mpp = got
        T = truth_holes(d, origin)
        if len(T) < 9:
            continue
        prob = A.infer(model, img)
        H = estimate(prob, d, origin, mpp)
        # 정답 홀 ↔ 추정 홀 짝짓기 (그린 35m, 티 60m 이내)
        gm = {}
        for i, t in enumerate(T):
            cand = [(min(np.linalg.norm(t["green"] - x) for x in h["mem"]) * mpp, j) for j, h in enumerate(H)]
            cand = [c for c in cand if c[0] < 35]
            if cand:
                j = min(cand)[1]
                if j not in gm.values():
                    gm[i] = j
        if LENGTH_ORACLE:  # 홈페이지 홀 거리를 안다고 가정: 추정 방향 그대로, 거리만 정답 길이로
            for i, j in gm.items():
                u = H[j]["tee"] - H[j]["green"]
                u = u / (np.linalg.norm(u) + 1e-9)
                H[j]["tee"] = H[j]["green"] + u * np.linalg.norm(T[i]["tee"] - T[i]["green"])
        hole_ok = {i for i, j in gm.items() if np.linalg.norm(T[i]["tee"] - H[j]["tee"]) * mpp < 60}
        for i, j in gm.items():
            vt, vp = T[i]["tee"] - T[i]["green"], H[j]["tee"] - H[j]["green"]
            ang = math.degrees(math.acos(np.clip(vt @ vp / (np.linalg.norm(vt) * np.linalg.norm(vp) + 1e-9), -1, 1)))
            DIAG.append((ang, np.linalg.norm(vp) / (np.linalg.norm(vt) + 1e-9), np.linalg.norm(vt) * mpp, H[j]["kind"]))
        # 다음 홀 할당 (그린 → 다음 티 거리 최소)
        n = len(H)
        succ = {}
        if n > 1:
            C = np.array([[np.linalg.norm(H[i]["green"] - H[j]["tee"]) * mpp if i != j else 1e6 for j in range(n)] for i in range(n)])
            r, c = linear_sum_assignment(C)
            succ = dict(zip(r, c))
        ts = truth_succ(T)
        sok = sum(1 for a, b in ts.items() if a in gm and b in gm and succ.get(gm[a]) == gm[b])
        perfect = len(hole_ok) == len(T) and sok == len(ts)
        row = {"id": cid, "n": d["n"], "train": meta.get(cid, {}).get("split", "-"), "정답홀": len(T), "추정홀": len(H),
               "그린맞음": len(gm), "티까지맞음": len(hole_ok), "다음홀맞음": f"{sok}/{len(ts)}", "완벽": perfect}
        rows.append(row)
        print(row, flush=True)
        for k, v in (("holes", len(T)), ("green_ok", len(gm)), ("hole_ok", len(hole_ok)), ("pairs", len(ts)), ("succ_ok", sok), ("courses", 1), ("perfect", int(perfect))):
            tot[k] += v
        # 그림: 정답(노랑 점선) / 추정(빨강) / 다음 홀 연결(하늘색)
        im = Image.fromarray(img)
        dr = ImageDraw.Draw(im)
        for t in T:
            dr.line([tuple(t["tee"]), tuple(t["green"])], fill=(255, 220, 0), width=6)
            dr.text(tuple(t["green"] + 8), t["lab"], fill=(255, 255, 0))
        for i, h in enumerate(H):
            dr.line([tuple(h["tee"]), tuple(h["green"])], fill=(255, 40, 40), width=4)
            dr.ellipse([h["tee"][0] - 8, h["tee"][1] - 8, h["tee"][0] + 8, h["tee"][1] + 8], outline=(255, 255, 255), width=3)
            if i in succ:
                dr.line([tuple(h["green"]), tuple(H[succ[i]]["tee"])], fill=(80, 220, 255), width=3)
        im.thumbnail((1800, 1800))
        im.save(os.path.join(OUT, cid + ".jpg"), quality=82)
    rep = {"그린 출처": GSRC, "합계": tot,
           "그린 맞은 비율": round(tot["green_ok"] / tot["holes"], 3), "홀(티+그린) 맞은 비율": round(tot["hole_ok"] / tot["holes"], 3),
           "다음 홀 맞은 비율": round(tot["succ_ok"] / tot["pairs"], 3), "완벽한 골프장": f'{tot["perfect"]}/{tot["courses"]}', "골프장별": rows}
    json.dump(rep, open(OUT + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    print({k: v for k, v in rep.items() if k != "골프장별"})
    D = np.array([x[:3] for x in DIAG])
    print("방향 오차 30° 이내:", round(float((D[:, 0] < 30).mean()), 2), " 그중 길이비 0.75~1.25:", round(float(((D[:, 0] < 30) & (abs(D[:, 1] - 1) < .25)).mean()), 2))
    print("방향 맞고 짧음(<0.75):", round(float(((D[:, 0] < 30) & (D[:, 1] < .75)).mean()), 2), " 길음(>1.25):", round(float(((D[:, 0] < 30) & (D[:, 1] > 1.25)).mean()), 2))
    print("방향 틀림 중 파3로 처리된 비율:", round(float(np.mean([x[3] == "p3" for x in DIAG if x[0] >= 30])), 2), " 정답 길이 중앙값(m):", round(float(np.median(D[:, 2]))))


if __name__ == "__main__":
    main()
