#!/usr/bin/env python3
"""Veo 클립 결함 자동 점검 (사용자 기준 2026-12-05). 편집자가 눈으로 보기 전에 의심 구간을 먼저 표시해 준다.

macOS Vision(인터넷·외부 서비스 없음)과 OpenCV로 클립마다 0.25초 간격 프레임을 살펴, 아래 신호가 있는 시각을 적는다.
  급변      : 앞 프레임과 그림 특징이 갑자기 크게 달라짐 → 캐릭터가 다른 모습으로 바뀜, 순간이동, 장면 튐
  물체 수   : 전경 물체 개수가 바뀌어 한동안 유지됨 → 캐릭터·물건이 새로 나타남(중복)·사라짐
  물체 크기 : 전경이 차지하는 면적이 갑자기 50% 넘게 바뀌어 유지됨 → 몸이 커지거나 줄어듦, 반투명해짐, 사라짐
  색 덩어리 : 같은 색(캐릭터 털색 등) 덩어리가 2개 넘게 늘어 1초 유지됨 → 캐릭터 복제 /
              그 색 면적이 35% 넘게 바뀌어 유지됨 → 반투명해짐·사라짐·새로 나타남
              (털실 장면은 Vision 전경 분리가 장면 전체를 한 덩어리로 봐서, 캐릭터 색으로 따로 셈 — 2026-12-09 추가)
  글자      : 화면에 글자가 0.5초 넘게 보임 → erase_text.py로 지울 상자(영상 픽셀)를 같이 적음
  흐림      : 선명도가 클립 보통값의 55% 아래로 떨어져 유지됨
  깜빡임    : 1초 안에 밝기가 크게 바뀌는 일이 3번 넘음
  시작 연결 : 클립 첫 프레임이 앞 클립 마지막 프레임과 다름(SSIM < 0.8)
신호는 '여기를 자세히 보라'는 표시일 뿐이다. 결함인지는 편집자가 의심 그림(의심 시각 앞·뒤 프레임)을 보고 정한다.
신호가 없다고 결함이 없다는 뜻도 아니다(배경 물건이 슬쩍 바뀌는 것 등은 못 잡을 수 있음) — 평소 콘택트 시트 검수는 그대로 한다.

사용:
  .venv/bin/python scripts/auto_check.py 4_clips/<기본이름> [--out 4_clips/<기본이름>/review/auto] [--clips 3 8 11]
  .venv/bin/python scripts/auto_check.py <클립.mp4> [<클립.mp4> ...] --out <폴더>
결과: <out>/자동점검.txt (클립별 한 줄 + 의심 시각 목록), <out>/clip_<n>_의심.jpg (의심 시각마다 -0.5초·그 시각·+0.5초, 한 장에 최대 5곳)
화면에는 클립별 한 줄 요약만 출력한다.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SWIFT_SRC = ROOT / "scripts" / "vision_frames.swift"
HELPER = ROOT / "scripts" / ".bin" / "vision_frames"
FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
FPS = 4  # 초당 살펴볼 프레임 수

# 기준값 (2026-12-05 20261205_데굴데굴바퀴 클립 16개로 맞춤, 2026-12-09 20261209_뛰지말고풍덩 결과로 다시 맞춤
#  — 12/9: 물체 크기 25%는 움직임만으로 9곳 헛신호, 결함 4개는 못 잡음 → 50%로 올리고 색 덩어리 신호 추가)
JUMP_MIN = 0.38        # 급변: 특징 거리가 이 값 이상이고
JUMP_REL = 1.7         #       클립 보통값(중앙값)의 이 배 이상
AREA_REL = 0.5         # 물체 크기: 앞 1초 중앙값보다 50% 넘게 바뀜
HUE_BINS = 12          # 색 덩어리: 색상을 12칸으로 나눔 (채도 90·밝기 70 넘는 픽셀만)
BLOB_MIN = 0.004       # 색 덩어리 하나로 셀 최소 면적(화면 비율)
BLOB_ADD = 2           # 색 덩어리: 앞 2초 보통 개수보다 이만큼 늘어
HOLD_BLOB = 4          #            1초(4프레임) 넘게 유지
HUE_AREA_REL = 0.35    # 색 면적: 앞 2초 중앙값보다 35% 넘게 바뀌어
HUE_AREA_MIN = 0.02    #          그 색이 화면의 2% 이상일 때만
HOLD_HUE = 3           #          0.75초 넘게 유지
HOLD = 2               # 흐림·글자는 이만큼 연속(0.5초) 유지되어야 신호로 봄
HOLD_OBJ = 3           # 물체 수·크기는 0.75초 넘게 유지되어야 신호로 봄 (Vision이 한두 프레임씩 흔들림)
BLUR_REL = 0.55        # 흐림: 선명도가 클립 중앙값의 55% 미만
FLASH_DY = 25          # 깜빡임: 밝기(0~255) 변화
TEXT_CONF = 0.5        # 글자 확신도
MAX_FLAGS = 5          # 클립당 의심 그림에 넣을 최대 개수


def helper():
    if not HELPER.exists() or HELPER.stat().st_mtime < SWIFT_SRC.stat().st_mtime:
        HELPER.parent.mkdir(exist_ok=True)
        r = subprocess.run(["swiftc", "-O", str(SWIFT_SRC), "-o", str(HELPER)], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"❌ Vision 도우미 빌드 실패: {r.stderr.strip()[:300]}")
    return HELPER


def clip_no(p):
    m = re.search(r"_(\d+)(_v2)?\.mp4$", p.name)
    return (int(m.group(1)), bool(m.group(2))) if m else (None, False)


def label(p):
    n, v2 = clip_no(p)
    return f"{n}{'_v2' if v2 else ''}" if n is not None else p.stem


def ssim(a, b):
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(a), "-i", str(b), "-lavfi",
                        "[0:v]scale=640:360,format=gray[x];[1:v]scale=640:360,format=gray[y];[x][y]ssim",
                        "-frames:v", "1", "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.search(r"All:([0-9.]+)", r)
    return float(m.group(1)) if m else None


def runs(mask, hold=HOLD):
    """True가 hold번 이상 이어지는 구간의 시작 인덱스들"""
    out, i = [], 0
    while i < len(mask):
        if mask[i]:
            j = i
            while j < len(mask) and mask[j]:
                j += 1
            if j - i >= hold:
                out.append((i, j))
            i = j
        else:
            i += 1
    return out


def hue_blobs(img):
    """색상 칸마다 (덩어리 수, 면적 비율)"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    m = (sat > 90) & (val > 70)
    k = np.ones((5, 5), np.uint8)
    out = []
    for b in range(HUE_BINS):
        lo, hi = b * 180 // HUE_BINS, (b + 1) * 180 // HUE_BINS
        mb = cv2.morphologyEx((m & (h >= lo) & (h < hi)).astype(np.uint8), cv2.MORPH_OPEN, k)
        _, _, st, _ = cv2.connectedComponentsWithStats(mb)
        out.append((int((st[1:, 4] > BLOB_MIN * mb.size).sum()), float(mb.sum()) / mb.size))
    return out


HUE_NAME = ["빨강·주황", "주황·노랑", "노랑", "연두", "초록", "청록", "하늘", "파랑", "남색", "보라", "자주", "분홍"]


def analyse(video, tmp, start_frame=None):
    fdir = tmp / video.stem
    fdir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf", f"fps={FPS},scale=640:-2",
                    "-q:v", "3", str(fdir / "%03d.jpg")], check=True)
    frames = sorted(fdir.glob("*.jpg"))
    lines = subprocess.run([str(helper())] + [str(f) for f in frames], capture_output=True, text=True).stdout.splitlines()
    vis = [json.loads(ln) for ln in lines if ln.startswith("{")]
    if len(vis) != len(frames):
        sys.exit(f"❌ {video.name}: Vision 결과 수가 프레임 수와 다름 ({len(vis)}/{len(frames)})")
    lap, lum, hb = [], [], []
    for f in frames:
        img = cv2.imread(str(f))
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        lap.append(cv2.Laplacian(g, cv2.CV_64F).var())
        lum.append(float(g.mean()))
        hb.append(hue_blobs(img))
    t = [i / FPS for i in range(len(frames))]
    flags = []  # (시각, 점수, 종류, 설명)

    # 급변
    fp = np.array([v["fp_prev"] for v in vis])
    med = float(np.median(fp[1:])) if len(fp) > 1 else 0
    thr = max(JUMP_MIN, JUMP_REL * med)
    for i in range(1, len(fp)):
        if fp[i] >= thr:
            flags.append((t[i], fp[i] / thr, "급변", f"그림이 갑자기 바뀜({fp[i]:.2f}, 보통 {med:.2f})"))

    # 물체 수 — 앞 1초에서 가장 흔한 개수와 달라져 0.5초 넘게 유지
    cnt = [v["fg"] for v in vis]
    base = [max(set(cnt[max(0, i - FPS):i]), key=cnt[max(0, i - FPS):i].count) if i else cnt[0] for i in range(len(cnt))]
    for a, b in runs([i >= 2 and cnt[i] != base[i] for i in range(len(cnt))], HOLD_OBJ):
        flags.append((t[a], 1.2, "물체 수", f"전경 물체 {base[a]}→{cnt[a]}개 ({t[a]:.2f}~{t[b - 1]:.2f}초)"))

    # 물체 크기
    area = [v["fg_area"] for v in vis]
    ref = [float(np.median(area[max(0, i - FPS):i])) if i else area[0] for i in range(len(area))]
    chg = [i >= 2 and ref[i] > 0.02 and abs(area[i] - ref[i]) / ref[i] > AREA_REL for i in range(len(area))]
    for a, b in runs(chg, HOLD_OBJ):
        r = area[a] / ref[a] if ref[a] else 0
        flags.append((t[a], 1.0 + abs(r - 1), "물체 크기", f"전경 면적 {ref[a]:.2f}→{area[a]:.2f} ({'커짐' if r > 1 else '줄어듦'}, ~{t[b - 1]:.2f}초)"))

    # 색 덩어리 — 색상 칸마다 덩어리 수와 면적을 앞 2초와 비교
    W2 = 2 * FPS
    for b in range(HUE_BINS):
        cnt_b = [x[b][0] for x in hb]
        ar_b = [x[b][1] for x in hb]
        if max(ar_b) < HUE_AREA_MIN:
            continue
        base_c = [float(np.median(cnt_b[max(0, i - W2):i])) if i else cnt_b[0] for i in range(len(cnt_b))]
        for a, e in runs([i >= 2 and cnt_b[i] >= base_c[i] + BLOB_ADD for i in range(len(cnt_b))], HOLD_BLOB):
            flags.append((t[a], 1.8, "색 덩어리", f"{HUE_NAME[b]} 덩어리 {base_c[a]:.0f}→{cnt_b[a]}개 (~{t[e - 1]:.2f}초, 복제?)"))
        base_a = [float(np.median(ar_b[max(0, i - W2):i])) if i else ar_b[0] for i in range(len(ar_b))]
        chg_h = [i >= 2 and base_a[i] >= HUE_AREA_MIN and abs(ar_b[i] - base_a[i]) / base_a[i] > HUE_AREA_REL for i in range(len(ar_b))]
        for a, e in runs(chg_h, HOLD_HUE):
            r = ar_b[a] / base_a[a]
            flags.append((t[a], 1.0 + abs(r - 1), "색 덩어리", f"{HUE_NAME[b]} 면적 {base_a[a]:.3f}→{ar_b[a]:.3f} ({'늘어남' if r > 1 else '줄어듦 — 반투명·사라짐?'}, ~{t[e - 1]:.2f}초)"))

    # 글자
    hits = []
    for i, v in enumerate(vis):
        good = [x for x in v["text"] if x[1] >= TEXT_CONF and len(re.sub(r"[^0-9A-Za-z가-힣]", "", x[0])) >= 2]
        hits.append(good)
    for a, b in runs([bool(h) for h in hits]):
        words = sorted({x[0] for h in hits[a:b] for x in h})[:4]
        boxes = [x for h in hits[a:b] for x in h]
        x0 = min(x[2] for x in boxes); y0 = min(x[3] for x in boxes)
        x1 = max(x[2] + x[4] for x in boxes); y1 = max(x[3] + x[5] for x in boxes)
        W, H = 1280, 720
        box = [round(t[a], 2), round(t[b - 1] + 1 / FPS, 2), int(x0 * W) - 8, int(y0 * H) - 8, int(x1 * W) + 8, int(y1 * H) + 8]
        flags.append((t[a], 2.0, "글자", f"글자 {'/'.join(words)} ({t[a]:.2f}~{t[b - 1]:.2f}초) 지울 상자 {box}"))

    # 흐림
    lmed = float(np.median(lap))
    for a, b in runs([x < BLUR_REL * lmed for x in lap]):
        flags.append((t[a], 1.0, "흐림", f"선명도 {min(lap[a:b]):.0f} (보통 {lmed:.0f}, ~{t[b - 1]:.2f}초)"))

    # 깜빡임
    jumps = [t[i] for i in range(1, len(lum)) if abs(lum[i] - lum[i - 1]) > FLASH_DY]
    for k in range(len(jumps)):
        w = [x for x in jumps if jumps[k] <= x < jumps[k] + 1]
        if len(w) >= 3:
            flags.append((jumps[k], 1.5, "깜빡임", f"1초 안에 밝기 급변 {len(w)}번"))
            break

    # 시작 연결
    sv = None
    if start_frame is not None and start_frame.exists():
        sv = ssim(start_frame, frames[0])
        if sv is not None and sv < 0.8:
            flags.append((0.0, 1.3, "시작 연결", f"앞 클립 끝과 다름(SSIM {sv:.2f}, {start_frame.name})"))

    # 0.5초 안의 신호는 하나로 합침 (점수 높은 것 기준, 종류는 모두 적음)
    flags.sort()
    merged = []
    for f in flags:
        if merged and f[0] - merged[-1]["t"] <= 0.5:
            m = merged[-1]
            m["kinds"].append(f[2]); m["notes"].append(f[3]); m["score"] = max(m["score"], f[1])
        else:
            merged.append({"t": f[0], "score": f[1], "kinds": [f[2]], "notes": [f[3]]})
    for m in merged:
        m["score"] += 0.3 * (len(set(m["kinds"])) - 1)  # 여러 신호가 겹치면 더 의심
    return frames, merged, sv


def sheet(frames, merged, out_png, title):
    top = sorted(merged, key=lambda m: -m["score"])[:MAX_FLAGS]
    top.sort(key=lambda m: m["t"])
    tw, th, pad, lh = 320, 180, 6, 26
    img = Image.new("RGB", (pad + 3 * (tw + pad) + 260, lh + len(top) * (th + pad) + pad), (25, 25, 25))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(FONT, 18)
        small = ImageFont.truetype(FONT, 15)
    except OSError:
        font = small = ImageFont.load_default()
    d.text((pad, 3), title, font=font, fill=(255, 255, 255))
    for r, m in enumerate(top):
        y = lh + r * (th + pad)
        for c, dt in enumerate((-0.5, 0.0, 0.5)):
            k = min(max(int(round((m["t"] + dt) * FPS)), 0), len(frames) - 1)
            im = Image.open(frames[k]).resize((tw, th))
            x = pad + c * (tw + pad)
            img.paste(im, (x, y))
            d.rectangle((x, y, x + 58, y + 20), fill=(0, 0, 0))
            d.text((x + 4, y + 2), f"{k / FPS:.2f}s", font=small, fill=(255, 230, 80))
        x = pad + 3 * (tw + pad)
        d.text((x, y + 4), f"{m['t']:.2f}초", font=font, fill=(255, 120, 120))
        for i, kind in enumerate(dict.fromkeys(m["kinds"])):
            d.text((x, y + 30 + i * 20), kind, font=small, fill=(230, 230, 230))
    img.save(out_png, quality=82)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inputs", nargs="+", help="클립 폴더 하나 또는 mp4 파일들")
    ap.add_argument("--out", help="결과 폴더 (기본: <클립 폴더>/review/auto)")
    ap.add_argument("--clips", nargs="*", type=int, help="폴더에서 이 번호만")
    a = ap.parse_args()

    first = Path(a.inputs[0])
    if first.is_dir():
        vids = sorted((p for p in first.glob("*.mp4") if clip_no(p)[0] is not None), key=lambda p: clip_no(p))
        if a.clips:
            vids = [p for p in vids if clip_no(p)[0] in a.clips]
        folder = first
    else:
        vids = [Path(x) for x in a.inputs]
        folder = None
    if not vids:
        sys.exit("❌ 점검할 클립이 없음")
    out = Path(a.out) if a.out else (folder or vids[0].parent) / "review" / "auto"
    out.mkdir(parents=True, exist_ok=True)

    report = ["# 자동 점검 (scripts/auto_check.py) — 신호는 '자세히 볼 곳' 표시. 결함인지는 의심 그림을 보고 판단",
              "# 클립 | 의심 수 | 의심 시각과 종류 (의심 그림: clip_<n>_의심.jpg)", ""]
    detail = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for v in vids:
            n, v2 = clip_no(v)
            start = None
            if folder is not None and n is not None:
                if n == 1:
                    start = folder / "start_scene.png"
                else:
                    fixed = sorted(folder.glob(f"frame_{n - 1}_fixed*.png")) + sorted(folder.glob(f"frame_{n - 1}_clean*.png"))
                    start = fixed[-1] if fixed else folder / f"frame_{n - 1}_last.png"
            frames, merged, sv = analyse(v, tmp, start)
            lab = label(v)
            if merged:
                png = out / f"clip_{lab}_의심.jpg"
                sheet(frames, merged, png, f"클립 {lab} — 의심 {len(merged)}곳 (점수 높은 {min(len(merged), MAX_FLAGS)}곳)")
                short = " · ".join(f"{m['t']:.2f}s {'+'.join(dict.fromkeys(m['kinds']))}" for m in merged)
                report.append(f"클립 {lab} | {len(merged)} | {short}")
                detail.append(f"[클립 {lab}]")
                detail += [f"  {m['t']:.2f}초 (점수 {m['score']:.1f}): " + " / ".join(m["notes"]) for m in merged]
            else:
                report.append(f"클립 {lab} | 0 | 신호 없음")
            print(report[-1][:160])
    (out / "자동점검.txt").write_text("\n".join(report + ["", "# 자세히"] + detail) + "\n", encoding="utf-8")
    print(f"기록: {(out / '자동점검.txt').relative_to(ROOT) if out.is_relative_to(ROOT) else out}")


if __name__ == "__main__":
    main()
