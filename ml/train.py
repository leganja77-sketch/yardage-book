"""그린·벙커·워터·페어웨이·티 분할 모델 학습 (U-Net + ResNet34, GPU).

사용: ml/.venv/Scripts/python ml/train.py [--iters 8000]
결과: ml/runs/<시각>/model.pt, report.json, *_compare.jpg (내 PC에만 저장)
"""
import argparse, json, math, os, random, sys, time
import numpy as np
import torch
import torch.nn.functional as F
import segmentation_models_pytorch as smp
from PIL import Image
from scipy import ndimage as ndi

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
CLS = ["fairway", "tee", "green", "bunker", "water"]
Image.MAX_IMAGE_PIXELS = None

ap = argparse.ArgumentParser()
ap.add_argument("--iters", type=int, default=8000)
ap.add_argument("--batch", type=int, default=12)
ap.add_argument("--crop", type=int, default=512)
ap.add_argument("--encoder", default="resnet34")
ap.add_argument("--audit", help="이 폴더의 model.pt로 사진이 가려지거나 흐린 골프장을 찾아 meta.json에 표시")
ap.add_argument("--eval", help="학습 없이 이 폴더의 model.pt로 시험·검증 골프장 평가")
args = ap.parse_args()

torch.backends.cudnn.benchmark = True
dev = "cuda"
meta = json.load(open(os.path.join(DATA, "meta.json"), encoding="utf-8"))
RUN = args.audit or args.eval or os.path.join(HERE, "runs", time.strftime("%Y%m%d-%H%M"))
os.makedirs(RUN, exist_ok=True)


def load(m):
    img = np.asarray(Image.open(os.path.join(DATA, "img", m["id"] + ".jpg")).convert("RGB"))
    lab = np.asarray(Image.open(os.path.join(DATA, "lab", m["id"] + ".png")))
    return img, lab


# 티는 홀당 1.2개 이상 그려진 골프장만 정답으로 믿는다 (덜 그려진 곳은 실제 티를 '티 아님'으로 잘못 배움)
for m in meta:
    m["valid"]["tee"] = m["count"]["tee"] >= 1.2 * m["holes_est"]
ok = lambda m: not m.get("bad")
print("데이터 불러오는 중…", flush=True)
train = [] if (args.eval or args.audit) else [(m, *load(m)) for m in meta if m["split"] == "train" and ok(m) and any(m["valid"].values())]
val = [(m, *load(m)) for m in meta if m["split"] == "val" and ok(m)]
test = [(m, *load(m)) for m in meta if m["split"] == "test"]
print(f"학습 {len(train)}곳, 검증 {len(val)}곳, 시험 {len(test)}곳", flush=True)

MEAN = torch.tensor([0.485, 0.456, 0.406], device=dev).view(1, 3, 1, 1) * 255
STD = torch.tensor([0.229, 0.224, 0.225], device=dev).view(1, 3, 1, 1) * 255

# 골프장 크기에 비례해 뽑고, 정답이 있는 클래스가 많은 골프장을 조금 더 자주 뽑는다
wts = np.array([1.0]) if not train else np.array([math.sqrt(m["size"][0] * m["size"][1]) * (1 + sum(m["valid"].values())) for m, _, _ in train])
wts = wts / wts.sum()


# 작은 대상(티·벙커·워터) 위치를 미리 모아 두고, 일부 조각은 그 위치를 중심으로 자른다
RARE = {}
for m, img, lab in train:
    for c in ("tee", "bunker", "water"):
        if m["valid"][c]:
            pts = np.argwhere((lab[::4, ::4] >> CLS.index(c)) & 1) * 4
            if len(pts):
                RARE.setdefault(c, []).append((m, img, lab, pts))


def sample_batch(B, S):
    xs, ys, vs = [], [], []
    for _ in range(B):
        if RARE and random.random() < 0.4:
            c = random.choice(["tee", "tee", "bunker", "water"] if "tee" in RARE else list(RARE))
            c = c if c in RARE else random.choice(list(RARE))
            m, img, lab, pts = random.choice(RARE[c])
            H, W = lab.shape
            cy, cx = pts[random.randrange(len(pts))]
            y = min(max(cy - S // 2 + random.randint(-S // 3, S // 3), 0), H - S)
            x = min(max(cx - S // 2 + random.randint(-S // 3, S // 3), 0), W - S)
        else:
            m, img, lab = train[np.random.choice(len(train), p=wts)]
            H, W = lab.shape
            inside = (lab >> 7) & 1
            for _ in range(10):  # 대부분 골프장 안쪽에서 자른다
                y, x = random.randint(0, H - S), random.randint(0, W - S)
                if random.random() < 0.15 or inside[y + S // 2, x + S // 2]:
                    break
        im = img[y:y + S, x:x + S]
        lb = lab[y:y + S, x:x + S]
        k = random.randint(0, 3)
        im, lb = np.rot90(im, k), np.rot90(lb, k)
        if random.random() < 0.5:
            im, lb = im[:, ::-1], lb[:, ::-1]
        xs.append(np.ascontiguousarray(im))
        ys.append(np.stack([(lb >> b) & 1 for b in range(5)]))
        vs.append([m["valid"][c] for c in CLS])
    x = torch.from_numpy(np.stack(xs)).to(dev).permute(0, 3, 1, 2).float()
    # 밝기·대비·색 약간 바꾸기 (계절·촬영 시기 차이 대비)
    g = 1 + 0.25 * (torch.rand(B, 1, 1, 1, device=dev) - 0.5)
    c = 1 + 0.12 * (torch.rand(B, 3, 1, 1, device=dev) - 0.5)
    b = 20 * (torch.rand(B, 1, 1, 1, device=dev) - 0.5)
    x = ((x - 128) * g + 128 + b) * c
    x = (x.clamp(0, 255) - MEAN) / STD
    y = torch.from_numpy(np.stack(ys)).to(dev).float()
    v = torch.tensor(vs, device=dev, dtype=torch.float32)
    return x, y, v


model = smp.Unet(args.encoder, encoder_weights=None if (args.eval or args.audit) else "imagenet", classes=len(CLS)).to(dev).to(memory_format=torch.channels_last)
opt = torch.optim.AdamW(model.parameters(), lr=4e-4, weight_decay=1e-4)
sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=4e-4, total_steps=args.iters, pct_start=0.05)
POS_W = torch.tensor([1.0, 5.0, 2.0, 3.0, 2.0], device=dev).view(1, 5, 1, 1)  # 작은 대상(티·벙커)에 가중치


def loss_fn(logit, y, v):
    vm = v.view(*v.shape, 1, 1)
    bce = F.binary_cross_entropy_with_logits(logit, y, reduction="none")
    bce = bce * (1 + (POS_W - 1) * y)
    bce = (bce * vm).sum() / (vm.sum() * y.shape[2] * y.shape[3] + 1e-6)
    p = torch.sigmoid(logit)
    inter = (p * y).sum((2, 3))
    dice = 1 - (2 * inter + 1) / (p.sum((2, 3)) + y.sum((2, 3)) + 1)
    dice = (dice * v).sum() / (v.sum() + 1e-6)
    return bce + dice


@torch.no_grad()
def infer(img, tile=1024, over=128):
    """큰 사진을 겹치게 잘라 예측하고 이어 붙인다. 결과: (5,H,W) 확률."""
    model.eval()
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
            ph, pw = (-h) % 32, (-w) % 32
            t = torch.from_numpy(np.ascontiguousarray(im)).to(dev).permute(2, 0, 1)[None].float()
            t = F.pad((t - MEAN) / STD, (0, pw, 0, ph), mode="reflect")
            with torch.autocast("cuda", dtype=torch.bfloat16):
                p = torch.sigmoid(model(t.contiguous(memory_format=torch.channels_last)).float())
            # 좌우 뒤집기 평균 (TTA)
            with torch.autocast("cuda", dtype=torch.bfloat16):
                p2 = torch.sigmoid(model(torch.flip(t, [3]).contiguous(memory_format=torch.channels_last)).float())
            p = ((p + torch.flip(p2, [3])) / 2)[0, :, :h, :w].cpu().numpy()
            out[:, y:y + h, x:x + w] += p
            cnt[y:y + h, x:x + w] += 1
    model.train()
    return out / np.maximum(cnt, 1)


def iou_report(sets):
    tot = {c: [0, 0] for c in CLS}
    for m, img, lab in sets:
        pr = infer(img) > 0.5
        for i, c in enumerate(CLS):
            if m["valid"][c]:
                t = ((lab >> i) & 1).astype(bool)
                tot[c][0] += (t & pr[i]).sum()
                tot[c][1] += (t | pr[i]).sum()
    return {c: round(float(a / b), 3) if b else None for c, (a, b) in tot.items()}


# ---- 파일럿과 같은 방식의 평가 (단일 라벨 지도 + 정리 + 개수 기준) ----
PCLS = ["other", "fairway", "tee", "green", "bunker", "water"]
MIN_AREA = {"fairway": 600, "tee": 40, "green": 150, "bunker": 12, "water": 80}


def to_single(bits):
    out = np.zeros(bits.shape[-2:], np.uint8)
    for i, c in enumerate(CLS):  # 뒤에 오는 클래스가 우선 (워터 > 벙커 > 그린 > 티 > 페어웨이)
        out[bits[i]] = PCLS.index(c)
    return out


def clean(pred, mpp):
    out = np.zeros_like(pred)
    for c, name in enumerate(PCLS):
        if c == 0:
            continue
        m = ndi.binary_opening(pred == c, iterations=1)
        lab, n = ndi.label(m)
        if n:
            sizes = ndi.sum(m, lab, range(1, n + 1)) * mpp * mpp
            out[np.isin(lab, np.nonzero(sizes >= MIN_AREA[name])[0] + 1)] = c
    return out


def evaluate(truth, pred, valid):
    rep = {}
    for c, name in enumerate(PCLS):
        if c == 0:
            continue
        t, p = (truth == c) & valid, (pred == c) & valid
        inter, union = (t & p).sum(), (t | p).sum()
        rep[name] = {"IoU": round(float(inter / union), 3) if union else None}
        if name in ("green", "bunker", "water", "tee"):
            tl, tn = ndi.label(truth == c)
            pl, pn = ndi.label(p)
            hit_t = sum(1 for i in range(1, tn + 1) if (pred[tl == i] == c).mean() >= 0.3)
            hit_p = sum(1 for i in range(1, pn + 1) if (truth[pl == i] == c).mean() >= 0.3)
            rep[name].update({"찾은 개수(재현율)": f"{hit_t}/{tn}", "맞은 예측(정밀도)": f"{hit_p}/{pn}"})
    return rep


COL = {1: (150, 230, 110), 2: (255, 80, 220), 3: (40, 255, 120), 4: (255, 230, 150), 5: (40, 120, 255)}


def overlay(img, lab):
    o = img.astype(np.float32).copy()
    for c, col in COL.items():
        m = lab == c
        o[m] = o[m] * 0.45 + np.array(col) * 0.55
    return o.astype(np.uint8)


def final_test():
    rep = {}
    for m, img, lab in test:
        prob = infer(img)
        pred = clean(to_single(prob > 0.5), m["mpp"])
        truth = to_single(np.stack([((lab >> i) & 1).astype(bool) for i in range(5)]))
        full = m["valid"]["fairway"]
        valid = np.ones_like(truth, bool) if full else ndi.binary_dilation(truth > 1, iterations=int(15 / m["mpp"]))
        rep[m["n"] or m["id"]] = evaluate(truth, pred, valid)
        a, b = overlay(img, truth), overlay(img, pred)
        s = 1600 / max(img.shape[:2])
        Image.fromarray(np.concatenate([a, b], 1)).resize((int(img.shape[1] * 2 * s), int(img.shape[0] * s))).save(
            os.path.join(RUN, m["id"] + "_compare.jpg"), quality=85)
        np.save(os.path.join(RUN, m["id"] + "_prob.npy"), (prob * 255).astype(np.uint8))
    return rep


if args.audit:
    model.load_state_dict(torch.load(os.path.join(RUN, "model.pt")))
    for m in meta:
        m.pop("bad", None)
        if m.get("sharp", 100) < 20:
            m["bad"] = "blurry"
            print("흐림:", m["n"] or m["id"], flush=True)
            continue
        img, lab = load(m)
        pr = infer(img) > 0.5
        rec = {}
        for i, c in enumerate(CLS):
            t = ((lab >> i) & 1).astype(bool)
            if c in ("green", "fairway", "bunker") and m["valid"][c] and t.sum() > 2000:
                rec[c] = round(float((pr[i] & t).sum() / t.sum()), 3)
        m["agree"] = rec
        # 그린이 가장 확실한 기준: 그려진 그린을 거의 못 찾으면 사진이 가려진 것으로 본다
        key = rec.get("green", max(rec.values()) if rec else None)
        if key is not None and key < 0.15:
            m["bad"] = "masked"
        print(m["n"] or m["id"], m["agree"], m.get("bad", ""), flush=True)
    json.dump([{k: v for k, v in m.items()} for m in meta], open(os.path.join(DATA, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    sys.exit()

if args.eval:
    model.load_state_dict(torch.load(os.path.join(RUN, "model.pt")))
    test = [t for t in test + val if not t[0].get("bad")]  # 흐리거나 가려진 사진(보안 지역)은 제외
    rep = final_test()
    json.dump(rep, open(os.path.join(RUN, "report_eval.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(rep, ensure_ascii=False))
    sys.exit()

log = []
scaler_ctx = dict(device_type="cuda", dtype=torch.bfloat16)
t0 = time.time()
model.train()
best = -1
for it in range(1, args.iters + 1):
    x, y, v = sample_batch(args.batch, args.crop)
    with torch.autocast(**scaler_ctx):
        logit = model(x.contiguous(memory_format=torch.channels_last))
    loss = loss_fn(logit.float(), y, v)
    opt.zero_grad(set_to_none=True)
    loss.backward()
    opt.step()
    sched.step()
    if it % 100 == 0:
        print(f"반복 {it}/{args.iters}  손실 {loss.item():.3f}  {time.time() - t0:.0f}s", flush=True)
    if it % 2000 == 0 or it == args.iters:
        r = iou_report(val)
        score = np.mean([v for v in r.values() if v is not None])
        log.append({"iter": it, "val_IoU": r, "mean": round(float(score), 3)})
        print("  검증 IoU:", r, "평균", round(float(score), 3), flush=True)
        if score > best:
            best = score
            torch.save(model.state_dict(), os.path.join(RUN, "model.pt"))

model.load_state_dict(torch.load(os.path.join(RUN, "model.pt")))
rep = {"args": vars(args), "학습 골프장": len(train), "검증": log, "시험(파일럿과 같은 기준)": final_test(),
       "학습 시간(분)": round((time.time() - t0) / 60, 1)}
json.dump(rep, open(os.path.join(RUN, "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(rep["시험(파일럿과 같은 기준)"], ensure_ascii=False, indent=1))
print("저장:", RUN)
