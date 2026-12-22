"""홀 순서 추정과 새 골프장 초안 만들기 (hole_net.py에서 사용).

원리: n번 그린 옆에 n+1번 티가 있고, 9홀마다 클럽하우스로 돌아온다. 9홀 고리로 나눠 이동 거리 합이 가장 짧은 순서를 찾는다.
사용: python ml/hole_order.py <분할모델폴더>     # 교차검증 예측으로 순서 정확도 채점
"""
import json, math, os, random, re, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def loops(H, mpp, n_expect=None, seed=0, tries=4, steps=25000):
    """홀 인덱스를 9홀 고리들로 나눈다. 반환: [[홀 인덱스...], ...] (각 고리는 1번 홀부터)"""
    n = len(H)
    tee = np.array([h["p"][0] for h in H])
    grn = np.array([h["p"][-1] for h in H])
    C = np.minimum(np.linalg.norm(grn[:, None] - tee[None], axis=2) * mpp, 600)
    np.fill_diagonal(C, 1200)
    C = C.tolist()
    K = max(1, round((n_expect or n) / 9))
    # 고리 크기: 9에 가깝게 (홀을 덜 찾았으면 어떤 고리는 짧다)
    base = [n // K + (1 if i < n % K else 0) for i in range(K)]
    st = np.cumsum([0] + base).tolist()
    nxt = [0] * n
    for a, b in zip(st, st[1:]):
        for i in range(a, b):
            nxt[i] = i + 1 if i + 1 < b else a
    prv = [0] * n
    for i, j in enumerate(nxt):
        prv[j] = i
    rng, best, bc = random.Random(seed), None, 1e18
    for _ in range(tries):
        o = list(range(n))
        rng.shuffle(o)
        cost = sum(C[o[i]][o[nxt[i]]] for i in range(n))
        for s in range(steps):
            T = 120 * (1 - s / steps) ** 2 + .5
            a, b = rng.randrange(n), rng.randrange(n)
            if a == b:
                continue
            e = {prv[a], a, prv[b], b}
            old = sum(C[o[i]][o[nxt[i]]] for i in e)
            o[a], o[b] = o[b], o[a]
            d = sum(C[o[i]][o[nxt[i]]] for i in e) - old
            if d <= 0 or rng.random() < math.exp(-d / T):
                cost += d
            else:
                o[a], o[b] = o[b], o[a]
            if cost < bc - 1e-6:
                best, bc = o[:], cost
    L = [best[a:b] for a, b in zip(st, st[1:])]
    # 클럽하우스: 모든 고리의 어떤 '그린→다음 티' 이동과도 가까운 점
    links = [[((grn[c[i - 1]] + tee[c[i]]) / 2, i) for i in range(len(c))] for c in L if c]
    if len(links) > 1:
        P = min((p for l in links for p, _ in l), key=lambda q: sum(min(np.linalg.norm(q - p) for p, _ in l) for l in links))
        cut = [min(l, key=lambda x: np.linalg.norm(x[0] - P))[1] for l in links]
    else:  # 고리가 하나면 가장 긴 이동 구간에서 끊는다
        cut = [max(range(len(L[0])), key=lambda i: C[L[0][i - 1]][L[0][i]])]
    return [c[k:] + c[:k] for c, k in zip([c for c in L if c], cut)], bc / n


def truth_next(T):
    """정답의 다음 홀 (번호가 이어지는 경우만)."""
    key = {}
    for i, t in enumerate(T):
        m = re.match(r"^([A-Za-z가-힣]*)\s*0*(\d+)", t["ref"])
        if m:
            key.setdefault((m.group(1).upper(), int(m.group(2))), []).append(i)
    return {v[0]: key[(p, n + 1)][0] for (p, n), v in key.items() if len(v) == 1 and len(key.get((p, n + 1), [])) == 1 and n % 9}


def main(run):
    import hole_net as N
    ok = tot = tok = 0
    for it in N.truth_items(run):
        nx = truth_next(it["T"])
        if len(nx) < 8 or len(it["T"]) % 9:
            continue
        o = np.load(os.path.join(N.OUT, "cv", it["id"] + ".npz"))["o"].astype(np.float32)
        H = N.decode_saved(it["id"])
        if len(H) < 9:
            tot += len(nx)
            print(it["n"], "홀을 못 찾음 → 전부 틀림으로 셈")
            continue
        res, _ = N.score(it, H)
        L, avg = loops(H, it["mpp"], len(it["T"]))
        s = {a: b for c in L for a, b in zip(c, c[1:] + c[:1])}
        good = sum(1 for a, b in nx.items() if res[a][2] is not None and res[b][2] is not None and s[res[a][2]] == res[b][2])
        TL, _ = loops([{"p": t["p"]} for t in it["T"]], it["mpp"])
        ts = {a: b for c in TL for a, b in zip(c, c[1:] + c[:1])}
        tg = sum(ts[a] == b for a, b in nx.items())
        ok, tot, tok = ok + good, tot + len(nx), tok + tg
        print(f"{it['n'][:18]}: 다음 홀 {good}/{len(nx)} (정답 위치로는 {tg}/{len(nx)}), 평균 이동 {avg:.0f}m", flush=True)
    print(f"합계: 다음 홀 {ok / tot:.1%}, 정답 티·그린을 넣으면 {tok / tot:.1%} ({tot}쌍)")


def draft(run, ids):
    """새 골프장 초안. 인자는 id 또는 id:기대홀수"""
    import torch
    import hole_net as N
    out = os.path.join(N.OUT, "draft")
    os.makedirs(out, exist_ok=True)
    models = []
    for f in sorted(x for x in os.listdir(N.OUT) if re.match(r"cv\d\.pt$", x)):  # 교차검증 모델 4개의 평균
        m = N.new_model(None)
        m.load_state_dict(torch.load(os.path.join(N.OUT, f)))
        models.append(m.eval())
    for a in ids:
        cid, _, exp = a.partition(":")
        exp = int(exp) if exp else None
        d, r = N.course(cid), N.load(cid, run)
        r["T"] = []
        cp = os.path.join(out, cid + ".npz")
        if not os.path.exists(cp):
            np.savez(cp, o=N.infer(models, r).astype(np.float16))
        full = N.decode(np.load(cp)["o"].astype(np.float32), d, r)
        H = N.choose(full, exp)
        L, avg = loops(H, r["mpp"], exp)
        lab, holes = {}, []
        for li, c in enumerate(L):
            for k, j in enumerate(c):
                no = li * 9 + k + 1
                lab[j] = no
                h = H[j]
                ll = [[round(v, 7) for v in N.A.px2ll(x * N.DS + r["origin"][0], y * N.DS + r["origin"][1])] for x, y in h["p"].tolist()]
                holes.append({"t": "hole", "ref": str(no), "par": "3" if h["len"] < 235 else "4" if h["len"] < 440 else "5",
                              "p": ll, "len": round(h["len"]), "conf": round(h["conf"], 2)})
        json.dump({"id": cid, "n": d["n"], "expect": exp, "found": len(full), "holes": holes},
                  open(os.path.join(out, cid + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        N.picture(r, H, os.path.join(out, cid + ".jpg"), lab)
        c = [h["conf"] for h in H]
        print(f"{d['n']} ({cid}): 기대 {exp}홀, 초안 {len(H)}홀(그중 경계 밖·그린 윤곽 없음 {sum(h['away'] > 0 or not h['outline'] for h in H)}), 확신 중앙값 {np.median(c):.2f}, 0.6 미만 {sum(x < .6 for x in c)}홀, "
              f"길이 {min(h['len'] for h in H):.0f}~{max(h['len'] for h in H):.0f}m, 이동 평균 {avg:.0f}m", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
