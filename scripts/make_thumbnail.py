#!/usr/bin/env python3
"""롱폼 썸네일 만들기 (사용자 기준 2026-12-09: 12/4부터 롱폼 썸네일이 빠져 공용 스크립트로 만듦).

편집자가 upload.json에 적은 "thumbnailText"(문구)와 "thumbnailFrameSec"(추천 프레임 초)를 읽어,
자막 없는 <기본이름>_clean.mp4(없으면 <기본이름>.mp4)의 그 프레임 위에 문구를 얹어 thumbnail.jpg(1280x720, 2MB 이하)를 만든다.
upload.json에 "thumbnail": "thumbnail.jpg"가 없으면 넣는다(업로드 스크립트가 함께 올림). 이 스크립트가 만든 thumbnail.jpg는 덮어쓰지 않고,
문구 없는 다른 thumbnail.jpg(맨 프레임)는 덮어쓴다.
문구 모양은 12/2·12/3 썸네일과 같다: 왼쪽 위, 굵은 흰 글자 + 갈색 테두리 + 그림자, 마지막 단어는 노란색.

사용:
  .venv/bin/python -I scripts/make_thumbnail.py 5_videos/longform/<기본이름> [--sec 12.3] [--text "Walk, Don't Run!"] [--force]
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import skia
from PIL import Image

W, H = 1280, 720
MAX_W = 1180  # 문구 한 줄 최대 너비
MARK = b"make_thumbnail"  # 이 스크립트가 만든 썸네일 표시(JPEG 주석)
WHITE, YELLOW = skia.Color(255, 255, 255), skia.Color(255, 216, 74)


def frame(video, sec):
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(sec), "-i", str(video), "-frames:v", "1",
                        "-vf", f"scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "rgba", "-"], capture_output=True)
    if p.returncode != 0 or len(p.stdout) != W * H * 4:
        sys.exit(f"❌ {video.name} {sec}초 프레임을 뽑지 못함")
    return np.frombuffer(p.stdout, np.uint8).reshape(H, W, 4).copy()


def lines_for(words, font):
    """단어를 MAX_W 안에 들어가게 줄로 나눈다"""
    lines, cur = [], []
    for w in words:
        if cur and font.measureText(" ".join(cur + [w])) > MAX_W:
            lines.append(cur)
            cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def draw(img, text):
    surf = skia.Surface(W, H)
    c = surf.getCanvas()
    c.drawImage(skia.Image.fromarray(img, colorType=skia.kRGBA_8888_ColorType), 0, 0)
    tf = skia.Typeface("Apple SD Gothic Neo", skia.FontStyle(900, 5, skia.FontStyle.kUpright_Slant))
    words = text.split()
    for size in (120, 108, 96, 86, 76):  # 두 줄 안에 들어가는 가장 큰 글자
        font = skia.Font(tf, size)
        lines = lines_for(words, font)
        if len(lines) <= 2:
            break
    y = 50 + size * 0.9
    last = len(words) - 1
    k = 0
    for line in lines:
        x = 50
        for j, w in enumerate(line):
            piece = w + (" " if j < len(line) - 1 else "")
            blob = skia.TextBlob.MakeFromString(piece, font)
            c.drawTextBlob(blob, x + 4, y + 6, skia.Paint(AntiAlias=True, Color=skia.Color(20, 12, 6, 150),
                           MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, 6)))
            c.drawTextBlob(blob, x, y, skia.Paint(AntiAlias=True, Color=skia.Color(60, 42, 30), Style=skia.Paint.kStroke_Style,
                           StrokeWidth=size * 0.13, StrokeJoin=skia.Paint.kRound_Join))
            c.drawTextBlob(blob, x, y, skia.Paint(AntiAlias=True, Color=YELLOW if (k == last and last > 0) else WHITE))
            x += font.measureText(piece)
            k += 1
        y += size * 1.05
    return surf.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)[..., :3]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", help="5_videos/longform/<기본이름>")
    ap.add_argument("--sec", type=float, help="프레임 초 (기본: upload.json thumbnailFrameSec)")
    ap.add_argument("--text", help="문구 (기본: upload.json thumbnailText)")
    ap.add_argument("--force", action="store_true", help="이미 있는 thumbnail.jpg를 다시 만듦")
    a = ap.parse_args()

    d = Path(a.folder).resolve()
    meta_p = d / "upload.json"
    meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
    out = d / "thumbnail.jpg"
    # 이 스크립트가 만든 썸네일만 그대로 둔다. 다른 데서 뽑은 맨 프레임(문구 없음)은 덮어쓴다
    # (2026-12-17·18 편집자가 ffmpeg로 프레임만 뽑아 thumbnail.jpg를 만들어 문구 없는 썸네일이 올라감)
    ours = out.exists() and Image.open(out).info.get("comment") == MARK
    if out.exists() and not a.force and (ours or not meta.get("thumbnailText")):
        print(f"이미 있음: {out.name} (다시 만들려면 --force)")
    else:
        text = (a.text or meta.get("thumbnailText") or "").strip()
        sec = a.sec if a.sec is not None else meta.get("thumbnailFrameSec")
        if not text or sec is None:
            sys.exit("❌ 문구(thumbnailText)나 프레임 초(thumbnailFrameSec)가 없음 — --text/--sec로 주세요")
        video = d / f"{d.name}_clean.mp4"
        if not video.exists():
            video = d / f"{d.name}.mp4"
        if not video.exists():
            sys.exit(f"❌ 영상이 없음: {d.name}_clean.mp4 / {d.name}.mp4")
        if out.exists() and not ours:
            print(f"문구 없는 {out.name}가 있어 다시 만듦")
        img = Image.fromarray(draw(frame(video, sec), text))
        img.save(out, quality=90, comment=MARK)
        if out.stat().st_size > 2 * 1024 ** 2:
            img.save(out, quality=78, comment=MARK)
        print(f"썸네일: {out.relative_to(d.parent.parent.parent) if d.is_relative_to(d.parent.parent.parent) else out} "
              f"({video.name} {sec}초, \"{text}\", {out.stat().st_size // 1024}KB)")
    if meta and meta.get("thumbnail") != "thumbnail.jpg":
        meta["thumbnail"] = "thumbnail.jpg"
        meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("upload.json에 \"thumbnail\": \"thumbnail.jpg\" 넣음")


if __name__ == "__main__":
    main()
