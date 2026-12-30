"""ml/predict_all.py가 만든 data/ai/<id>.json을 서비스 데이터에 합친다.

사용: python tools/merge_ai.py
  - data/c/<id>.json: 이전 AI 윤곽(ai=1)을 지우고 새 AI 윤곽을 더한다 (OSM·사람이 그린 데이터는 그대로)
  - data/courses.json: ai(AI 윤곽 개수), mask(사진이 가려진 골프장) 표시
tools/build_data.py도 마지막에 이 합치기를 실행하므로 OSM을 새로 받아도 AI 윤곽은 유지된다.
"""
import json, os
from add_logo import apply_logos
from operating import apply_operating
from import_draft import apply_drafts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")


def merge():
    lp = os.path.join(DATA, "courses.json")
    listing = json.load(open(lp, encoding="utf-8"))
    aidir = os.path.join(DATA, "ai")
    n_ai = n_mask = 0
    for c in listing["courses"]:
        c.pop("ai", None)
        if c.get("skip") != "photo":  # 사람이 '사진 문제'로 표시한 것은 유지
            c.pop("mask", None)
        ap = os.path.join(aidir, c["id"] + ".json")
        cp = os.path.join(DATA, "c", c["id"] + ".json")
        if not os.path.exists(ap) or not os.path.exists(cp):
            continue
        a = json.load(open(ap, encoding="utf-8"))
        d = json.load(open(cp, encoding="utf-8"))
        d["f"] = [f for f in d["f"] if not f.get("ai")] + a.get("f", [])
        json.dump(d, open(cp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        if a.get("masked"):
            c["mask"] = 1
            n_mask += 1
        elif a.get("f"):
            c["ai"] = len(a["f"])
            n_ai += 1
    listing["courses"] = [c for c in listing["courses"] if (c.get("n") or "").strip()]  # 이름 없는 골프장은 목록에서 뺌
    ex = json.load(open(os.path.join(ROOT, "tools", "exclude.json"), encoding="utf-8"))  # 스크린골프장·연습장·파크골프장 등 {id: 이름}
    listing["courses"] = [c for c in listing["courses"] if c["id"] not in ex]
    apply_logos(listing)  # 제휴 로고(data/logo)는 데이터를 새로 만들어도 유지
    apply_drafts(listing)  # 등록한 AI 홀 초안 유지
    apply_operating(listing)  # 운영 골프장 명단(tools/operating_list.json) 밖은 회색 표시
    json.dump(listing, open(lp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"AI 윤곽 합침: {n_ai}곳, 사진 가려짐 표시: {n_mask}곳")


if __name__ == "__main__":
    merge()
