"""제휴 골프장의 로고를 등록한다. 로고는 사용 허락을 받은 골프장만 등록할 것.

사용:
  python tools/add_logo.py <골프장 id 또는 이름> <로고 파일>   # 로고 등록 + 공식 제휴 표시
  python tools/add_logo.py <골프장 id 또는 이름> --remove        # 로고와 제휴 표시 삭제
  python tools/add_logo.py --apply                               # data/logo 기준으로 목록만 다시 맞춤

로고는 data/logo/<id>.png (128px 정사각형 안에 맞춤)로 저장되고,
data/courses.json의 해당 골프장에 logo(경로)와 partner=1이 붙는다.
앱 목록에서는 로고가 있으면 글자 배지 대신 로고가, 이름 옆에 '공식 제휴'가 보인다.
"""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
LOGO = os.path.join(DATA, "logo")
EXTS = (".png", ".jpg", ".jpeg", ".webp", ".svg")


def apply_logos(listing):
    """data/logo에 있는 파일대로 courses.json의 logo/partner를 맞춘다."""
    files = {}
    if os.path.isdir(LOGO):
        for f in os.listdir(LOGO):
            stem, ext = os.path.splitext(f)
            if ext.lower() in EXTS:
                files[stem] = f
    n = 0
    for c in listing["courses"]:
        c.pop("logo", None)
        c.pop("partner", None)
        if c["id"] in files:
            c["logo"] = "data/logo/" + files[c["id"]]
            c["partner"] = 1
            n += 1
    return n


def find(listing, key):
    hit = [c for c in listing["courses"] if c["id"] == key]
    if not hit:
        k = key.replace(" ", "").lower()
        hit = [c for c in listing["courses"] if k in (c.get("n") or "").replace(" ", "").lower()]
    if len(hit) != 1:
        names = ", ".join(f'{c["id"]} {c.get("n")}' for c in hit[:10]) or "없음"
        sys.exit(f"골프장을 하나로 정할 수 없습니다 ({len(hit)}곳: {names}). id로 지정하세요.")
    return hit[0]


def save_logo(src, cid):
    os.makedirs(LOGO, exist_ok=True)
    for f in os.listdir(LOGO):
        if os.path.splitext(f)[0] == cid:
            os.remove(os.path.join(LOGO, f))
    ext = os.path.splitext(src)[1].lower()
    if ext not in EXTS:
        sys.exit("로고는 png, jpg, webp, svg 파일만 됩니다.")
    if ext == ".svg":
        dst = os.path.join(LOGO, cid + ".svg")
        open(dst, "wb").write(open(src, "rb").read())
        return dst
    from PIL import Image
    im = Image.open(src).convert("RGBA")
    im.thumbnail((128, 128))
    canvas = Image.new("RGBA", (128, 128), (255, 255, 255, 0))
    canvas.paste(im, ((128 - im.width) // 2, (128 - im.height) // 2), im)
    dst = os.path.join(LOGO, cid + ".png")
    canvas.save(dst, optimize=True)
    return dst


def main():
    lp = os.path.join(DATA, "courses.json")
    listing = json.load(open(lp, encoding="utf-8"))
    args = sys.argv[1:]
    if args == ["--apply"]:
        pass
    elif len(args) == 2 and args[1] == "--remove":
        c = find(listing, args[0])
        for f in os.listdir(LOGO) if os.path.isdir(LOGO) else []:
            if os.path.splitext(f)[0] == c["id"]:
                os.remove(os.path.join(LOGO, f))
        print(f'로고 삭제: {c.get("n")}')
    elif len(args) == 2:
        c = find(listing, args[0])
        dst = save_logo(args[1], c["id"])
        print(f'로고 등록: {c.get("n")} → {os.path.relpath(dst, ROOT)}')
    else:
        sys.exit(__doc__)
    n = apply_logos(listing)
    json.dump(listing, open(lp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"공식 제휴 로고: {n}곳")


if __name__ == "__main__":
    main()
