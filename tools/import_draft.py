"""사람이 검수하지 않은 AI 홀 초안(data/draft/<id>.json)을 서비스 데이터에 등록한다.

사용: python tools/import_draft.py <id> ...            # 등록
      python tools/import_draft.py --remove <id> ...   # 등록 취소
등록한 골프장은 courses.json에 draft=1(번호·파를 공식 자료로 확인했으면 2)이 붙고, 앱 목록과 PDF에 'AI 초안'으로 표시된다.
사람이 검수한 파일을 tools/import_course.py로 등록하면 초안 대신 그 홀을 쓴다.
"""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
ACC = os.path.join(DATA, "draft", "accepted.json")


def rd(p, default=None):
    if default is not None and not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def wr(p, v):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(v, f, ensure_ascii=False, separators=(",", ":"))


def apply_drafts(listing):
    """등록한 초안을 data/c와 목록에 맞춘다. 검수한 홀(data/manual)이나 OSM 홀이 9개 이상이면 건드리지 않는다."""
    acc = set(rd(ACC, []))
    for c in listing["courses"]:
        cp = os.path.join(DATA, "c", c["id"] + ".json")
        if c["id"] not in acc and not c.get("draft"):
            continue
        d = rd(cp)
        d["f"] = [f for f in d["f"] if not f.get("draft")]
        n = sum(f["t"] == "hole" for f in d["f"])
        c.pop("draft", None)
        if c["id"] in acc and n < 9:
            src = rd(os.path.join(DATA, "draft", c["id"] + ".json"))
            holes, ok = src["holes"], src.get("official")  # official: 번호·파·핸디캡을 공식 자료로 확인함
            d["f"] = [f for f in d["f"] if f["t"] != "hole"] + [{"t": "hole", "ref": h.get("lab") or h["ref"], "p": h["p"], "draft": 1,
                 **({"par": str(h["par"]), "handicap": h["handicap"]} if ok else {})} for h in holes]
            d["f"] += [{**x, "draft": 1} for x in src.get("extra", [])]  # AI가 놓쳐 사진을 보고 그려 넣은 워터·벙커 등
            n = len(holes)
            c["draft"] = 2 if ok else 1
        c["h"] = n
        wr(cp, d)
    listing["courses"].sort(key=lambda c: (-min(c["h"], 18), c["n"] or "힣"))


def main(a):
    rm = a[0] == "--remove"
    ids = a[1:] if rm else a
    acc = rd(ACC, [])
    for i in ids:
        if not rm and not os.path.exists(os.path.join(DATA, "draft", i + ".json")):
            sys.exit(f"초안이 없습니다: {i}")
    acc = [i for i in acc if i not in ids] + ([] if rm else ids)
    wr(ACC, acc)
    L = rd(os.path.join(DATA, "courses.json"))
    apply_drafts(L)
    wr(os.path.join(DATA, "courses.json"), L)
    for c in L["courses"]:
        if c["id"] in ids:
            print(f"{c['n']}: {c['h']}홀, {'AI 초안으로 등록' if c.get('draft') else '초안 표시 없음'}")


if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 1 else sys.exit(__doc__)
