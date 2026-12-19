"""앱의 [서비스 등록용 홀 파일 내보내기]로 받은 파일을 서비스 데이터에 등록한다.

사용: python tools/import_course.py 내려받은파일.json [더 많은 파일...]
하는 일:
  1. data/manual/<id>.json 에 사람이 그린 홀을 보관 (OSM 데이터를 다시 받아도 유지됨)
  2. data/c/<id>.json 의 홀을 사람이 그린 홀로 교체
  3. data/courses.json 의 홀 수를 갱신
그 뒤 git commit + push 하면 배포 사이트에 반영된다.
"""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")


def main(paths):
    listing_path = os.path.join(DATA, "courses.json")
    listing = json.load(open(listing_path, encoding="utf-8"))
    by_id = {c["id"]: c for c in listing["courses"]}
    os.makedirs(os.path.join(DATA, "manual"), exist_ok=True)
    for p in paths:
        m = json.load(open(p, encoding="utf-8"))
        cid, holes = m.get("id"), m.get("holes") or []
        if cid not in by_id:
            print(f"건너뜀: {p} — 골프장 목록에 없는 id ({cid})")
            continue
        ok = [h for h in holes if h.get("t") == "hole" and len(h.get("p", [])) >= 2
              and all(isinstance(v, (int, float)) for pt in h["p"] for v in pt)]
        if not ok:
            print(f"건너뜀: {p} — 올바른 홀이 없음")
            continue
        clean = [{"t": "hole", "p": [[round(a, 7), round(b, 7)] for a, b in h["p"]],
                  **{k: str(h[k]) for k in ("ref", "par", "handicap") if h.get(k)}} for h in ok]
        json.dump({"id": cid, "n": m.get("n", ""), "saved": m.get("saved"), "holes": clean},
                  open(os.path.join(DATA, "manual", cid + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
        cpath = os.path.join(DATA, "c", cid + ".json")
        d = json.load(open(cpath, encoding="utf-8"))
        d["f"] = [f for f in d["f"] if f["t"] != "hole"] + clean
        json.dump(d, open(cpath, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        by_id[cid]["h"] = len(clean)
        by_id[cid]["src"] = "manual"
        print(f"등록: {by_id[cid]['n']} ({cid}) — {len(clean)}개 홀")
    listing["courses"].sort(key=lambda c: (-min(c["h"], 18), c["n"] or "힣"))
    json.dump(listing, open(listing_path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
