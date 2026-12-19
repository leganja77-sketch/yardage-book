"""2단계: 인식 결과(그린·티·페어웨이)로 홀(티→그린)을 자동 연결하고 OSM 정답과 비교한다.

방법: 페어웨이/티/그린 위는 싸고 나머지는 비싼 비용 지도를 만들고, 각 그린에서
최단 비용 경로로 도달하는 티 후보 중 '경로가 대부분 잔디 위'인 것을 고른다.
사용: python pilot/route.py  (detect.py 실행 후)
"""
import json, math, os
import numpy as np
from scipy import ndimage as ndi
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
import detect as D

K = 4  # 경로 계산용 추가 축소 (약 3.8m/px)


def hav(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def grid_graph(cost):
    h, w = cost.shape
    idx = np.arange(h * w).reshape(h, w)
    rows, cols, vals = [], [], []
    for dy, dx, s in [(0, 1, 1), (1, 0, 1), (1, 1, 1.414), (1, -1, 1.414)]:
        a = idx[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)]
        b = idx[max(0, dy):h - max(0, -dy) or None, max(0, dx):w - max(0, -dx) or None]
        ca = cost.ravel()[a.ravel()]
        cb = cost.ravel()[b.ravel()]
        v = (ca + cb) / 2 * s
        rows += [a.ravel(), b.ravel()]
        cols += [b.ravel(), a.ravel()]
        vals += [v, v]
    return coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(h * w, h * w)).tocsr()


def centers(mask, min_px):
    lab, n = ndi.label(mask)
    out = []
    for i in range(1, n + 1):
        m = lab == i
        if m.sum() >= min_px:
            y, x = ndi.center_of_mass(m)
            out.append((y, x, int(m.sum())))
    return out


def route(cid):
    pred = np.load(os.path.join(D.OUT, f"{cid}_pred.npy"))
    meta = json.load(open(os.path.join(D.OUT, f"{cid}_meta.json")))
    origin, mpp = meta["origin"], meta["mpp"]
    small = pred[::K, ::K]
    m2 = mpp * K
    play = np.isin(small, [1, 2, 3])
    cost = np.where(play, 1.0, np.where(small == 5, 12.0, np.where(small == 4, 3.0, 6.0)))
    G = grid_graph(cost)
    h, w = small.shape
    greens = centers(small == 3, 150 / m2 ** 2)
    tees = centers(small == 2, 30 / m2 ** 2)
    # 페어웨이 끝점(그린에서 먼 쪽)도 티 후보로 쓴다
    flab, fn = ndi.label(small == 1)
    def ll(y, x):
        return D.px2ll((x * K + .5) * D.DS + origin[0], (y * K + .5) * D.DS + origin[1])
    cand = [(y, x) for y, x, _ in tees]
    gsrc = [int(round(y)) * w + int(round(x)) for y, x, _ in greens]
    if not gsrc:
        return []
    dist, pred_idx = dijkstra(G, indices=gsrc, return_predecessors=True)
    for gi, (gy, gx, _) in enumerate(greens):
        for i in range(1, fn + 1):
            ys, xs = np.nonzero(flab == i)
            dd = np.hypot(ys - gy, xs - gx)
            if dd.min() * m2 < 60:  # 그린에 닿은 페어웨이
                j = dd.argmax()
                cand.append((ys[j], xs[j]))
    cand = list({(int(y), int(x)) for y, x in cand})
    pairs = []
    for gi, (gy, gx, _) in enumerate(greens):
        for ty, tx in cand:
            eu = math.hypot(ty - gy, tx - gx) * m2
            if not 90 <= eu <= 560:
                continue
            c = dist[gi, ty * w + tx] * m2
            if not np.isfinite(c):
                continue
            ratio = c / eu  # 1에 가까울수록 잔디 위로 곧게 이어짐
            if ratio < 2.2:
                pairs.append((ratio - eu / 2000, gi, (ty, tx)))
    pairs.sort()
    used_g, used_t, holes = set(), [], []
    for score, gi, t in pairs:
        if gi in used_g or any(math.hypot(t[0] - u[0], t[1] - u[1]) * m2 < 40 for u in used_t):
            continue
        used_g.add(gi)
        used_t.append(t)
        # 경로 복원 후 단순화
        node, path = t[0] * w + t[1], []
        while node >= 0 and node != gsrc[gi]:
            path.append(divmod(node, w))
            node = pred_idx[gi, node]
        path.append((int(round(greens[gi][0])), int(round(greens[gi][1]))))
        pts = [ll(y, x) for y, x in path[:: max(1, len(path) // 12)]] + [ll(*path[-1])]
        holes.append({"tee": list(ll(*t)), "green": list(ll(greens[gi][0], greens[gi][1])), "line": [list(p) for p in pts], "score": round(score, 2)})
    return holes


def truth_holes(cid):
    d = json.load(open(os.path.join(D.ROOT, "data", "c", cid + ".json"), encoding="utf-8"))
    gs = [f["p"] for f in d["f"] if f["t"] == "green"]
    gc = [(sum(p[0] for p in g) / len(g), sum(p[1] for p in g) / len(g)) for g in gs]
    out = []
    for f in d["f"]:
        if f["t"] != "hole":
            continue
        a, b = f["p"][0], f["p"][-1]
        if gc and min(hav(a, g) for g in gc) + 5 < min(hav(b, g) for g in gc):
            a, b = b, a
        out.append((a, b))
    return d["n"], out


def main():
    rep = {}
    for cid in D.TEST:
        holes = route(cid)
        name, truth = truth_holes(cid)
        g_ok = sum(1 for _, g in truth if any(hav(g, h["green"]) < 30 for h in holes))
        full = sum(1 for t, g in truth if any(hav(g, h["green"]) < 30 and hav(t, h["tee"]) < 60 for h in holes))
        good = sum(1 for h in holes if any(hav(g, h["green"]) < 30 and hav(t, h["tee"]) < 60 for t, g in truth))
        rep[name] = {"정답 홀": len(truth), "자동으로 만든 홀": len(holes), "그린 위치 맞음": f"{g_ok}/{len(truth)}",
                     "티·그린 모두 맞음(재현율)": f"{full}/{len(truth)}", "만든 홀 중 맞은 것(정밀도)": f"{good}/{len(holes)}"}
        json.dump({"holes": holes}, open(os.path.join(D.OUT, f"{cid}_holes.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(rep, open(os.path.join(D.OUT, "route_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
