"""운영 중인 골프장 명단(CSV)과 앱 목록을 맞춘다. 명단에 없는 골프장은 앱에서 회색 글씨로 보인다.

사용:
  python tools/operating.py <명단.csv> [<명단2.csv> ...]   # 명단을 새로 등록(여러 파일이면 합침)하고 목록에 반영
  python tools/operating.py --add <명단.csv> ...           # 기존 명단에 추가
  python tools/operating.py --apply                        # 저장된 명단으로 목록만 다시 맞춤
  python tools/operating.py --clear                        # 명단을 지우고 회색 표시를 모두 없앰

CSV에는 '골프장명' 열이 있어야 하고, '주소' 열이 있으면 같이 저장한다(이름·주소만 저장, 임원 등 개인 정보는 버림).
명단은 tools/operating_list.json, 사람이 직접 고정하는 짝은 tools/operating_fix.json({"명단 이름": "골프장 id" 또는 null})에 둔다.
courses.json에는 명단에 있으면 op=1, 명단이 있는데 못 찾으면 nl=1이 붙는다.
"""
import csv, json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LISTING = os.path.join(ROOT, "data", "courses.json")
OPLIST = os.path.join(ROOT, "tools", "operating_list.json")
OPFIX = os.path.join(ROOT, "tools", "operating_fix.json")

SUFFIX = [
    "컨트리클럽", "칸트리클럽", "골프앤리조트", "골프앤드리조트", "골프&리조트", "골프리조트", "골프클럽", "골프코스",
    "골프장", "골프링크스", "리조트", "클럽", "골프", "countryclub", "golfclub", "golfresort", "golf&resort",
    "golfandresort", "resort", "golf", "club", "cc", "gc",
]


def core(name):
    s = (name or "").lower()
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    for w in SUFFIX:
        s = s.replace(w, " ")
    return [t for t in re.split(r"[\s\-·.,/&']+", s) if t]


def xlsx_rows(path):
    """openpyxl 없이 xlsx 첫 시트를 dict 행 목록으로 읽는다(제목 행은 '골프장명'이 든 줄)."""
    import zipfile, xml.etree.ElementTree as ET
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    z = zipfile.ZipFile(path)
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
    sheet = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))[0]
    grid = []
    for row in ET.fromstring(z.read(sheet)).iter("{%s}row" % ns["m"]):
        cells = {}
        for c in row.findall("m:c", ns):
            col = re.match(r"[A-Z]+", c.get("r")).group()
            idx = 0
            for ch in col:
                idx = idx * 26 + ord(ch) - 64
            v = c.find("m:v", ns)
            if c.get("t") == "s" and v is not None:
                val = shared[int(v.text)]
            elif c.get("t") == "inlineStr":
                val = "".join(t.text or "" for t in c.iter("{%s}t" % ns["m"]))
            else:
                val = v.text if v is not None else ""
            cells[idx - 1] = (val or "").strip()
        grid.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
    head = next((i for i, r in enumerate(grid) if any("골프장" in x for x in r)), None)
    if head is None:
        return []
    keys = ["골프장명" if ("골프장" in k and "골프장명" not in [*grid[head]]) else k for k in grid[head]]
    return [dict(zip(keys, r)) for r in grid[head + 1:]]


def read_csv(path):
    if path.lower().endswith(".xlsx"):
        rows = xlsx_rows(path)
        out = [{"n": (r.get("골프장명") or "").strip(), "addr": (r.get("주소") or "").strip()} for r in rows]
        out = [e for e in out if e["n"]]
        if not out:
            raise SystemExit(f"{path}: 골프장 이름 열을 찾지 못했습니다.")
        return out
    for enc in ("utf-8-sig", "cp949"):
        try:
            with open(path, encoding=enc, newline="") as f:
                rows = list(csv.DictReader(f))
            break
        except UnicodeDecodeError:
            continue
    out = []
    for r in rows:
        n = (r.get("골프장명") or "").strip()
        if n:
            out.append({"n": n, "addr": (r.get("주소") or "").strip()})
    if not out:
        raise SystemExit(f"{path}: '골프장명' 열을 찾지 못했습니다.")
    return out


def load(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def match(listing, names, fixes):
    """명단 이름마다 골프장 id 목록을 찾는다. 반환: {명단 이름: [id...]}"""
    courses = [c for c in listing["courses"] if c.get("n")]
    cores = {c["id"]: "".join(core(c["n"])) for c in courses}
    found = {}
    for e in names:
        n = e["n"]
        if n in fixes:
            v = fixes[n]
            found[n] = [] if v is None else (v if isinstance(v, list) else [v])
            continue
        toks = core(n)
        key = "".join(toks)
        hit = [i for i, k in cores.items() if k and k == key]
        if not hit and len(key) >= 3:
            hit = [i for i, k in cores.items() if k and all(t in k for t in toks)]
        found[n] = hit
    return found


def apply_operating(listing):
    """저장된 명단으로 courses.json의 op/nl 표시를 맞춘다. 반환: (명단 수, 찾은 골프장 수, 못 찾은 명단 이름들, 여러 곳에 걸린 이름들)"""
    names = load(OPLIST, [])
    for c in listing["courses"]:
        c.pop("op", None)
        c.pop("nl", None)
    if not names:
        return 0, 0, [], {}
    fixes = load(OPFIX, {})
    found = match(listing, names, fixes)
    ids = {i for v in found.values() for i in v}
    for c in listing["courses"]:
        if c["id"] in ids:
            c["op"] = 1
        else:
            c["nl"] = 1
    miss = [n for n, v in found.items() if not v]
    multi = {n: v for n, v in found.items() if len(v) > 1 and n not in fixes}
    return len(names), len(ids), miss, multi


def main(argv):
    if not argv:
        print(__doc__)
        return
    names = load(OPLIST, [])
    if argv[0] == "--clear":
        names = []
    elif argv[0] == "--add":
        names += [e for p in argv[1:] for e in read_csv(p)]
    elif argv[0] != "--apply":
        names = [e for p in argv for e in read_csv(p)]
    if argv[0] != "--apply":
        seen, uniq = set(), []
        for e in names:
            if e["n"] not in seen:
                seen.add(e["n"])
                uniq.append(e)
        with open(OPLIST, "w", encoding="utf-8") as f:
            json.dump(uniq, f, ensure_ascii=False, indent=1)
    with open(LISTING, encoding="utf-8") as f:
        listing = json.load(f)
    total, hit, miss, multi = apply_operating(listing)
    with open(LISTING, "w", encoding="utf-8") as f:
        json.dump(listing, f, ensure_ascii=False, separators=(",", ":"))
    if not total:
        print("명단이 없어 회색 표시를 모두 없앴습니다.")
        return
    byid = {c["id"]: c["n"] for c in listing["courses"]}
    print(f"명단 {total}곳 → 앱 목록에서 {hit}곳 찾음, 회색 {len(listing['courses']) - hit}곳")
    if multi:
        print("\n[여러 곳에 걸림 - 확인 필요]")
        for n, v in multi.items():
            print(f"  {n}: " + ", ".join(f"{byid[i]}({i})" for i in v))
    if miss:
        print(f"\n[명단에는 있는데 앱 목록에서 못 찾음 {len(miss)}곳]")
        print("  " + ", ".join(miss))


if __name__ == "__main__":
    main(sys.argv[1:])
