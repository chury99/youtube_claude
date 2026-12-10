#!/usr/bin/env python3
"""
파생 컷 만들기 — AI 클립 하나에서 크레딧 없이 새 컷(줌·패닝·정지 화면·슬로모션·반복)을 만든다.
(사용자 기준 2026-12-10: 하루 AI 클립 10개 + 파생 컷(롱폼의 30% 이내)으로 롱폼 90초 이상)

결과는 언제나 1280x720 · 30fps · H.264 + AAC 48kHz 스테레오(소리 없으면 무음 트랙)라서
edit.json의 clips에 원본 클립처럼 그대로 넣을 수 있다.

종류
  움직이는 컷(기본): --start/--end 구간을 쓰고, 여기에 --slow · --loop · --boomerang · 줌/패닝을 더한다.
  정지 컷: --still <초> --dur <길이> — 그 프레임 한 장을 천천히 밀어 들어가거나(줌) 옆으로 훑는다(패닝, Ken Burns).

줌/패닝
  --zoom 1.0:1.3        처음 배율 : 끝 배율 (1.0 = 원본 전체, 2.0 = 가로 절반 확대). 기본 1.0:1.0
  --center 0.5,0.5      확대 중심(가로·세로 0~1). 패닝은 "0.3,0.5:0.7,0.5"처럼 처음:끝
  움직임은 부드럽게(처음·끝 감속). 확대 창이 화면 밖으로 나가지 않게 중심을 자동으로 맞춘다.

소리
  움직이는 컷은 원본 구간 소리를 쓴다(--slow면 음높이 유지한 채 느리게, --boomerang의 거꾸로 부분은 무음).
  정지 컷은 무음. --mute로 끄고, --gain -6 처럼 dB로 줄인다. 앞뒤 0.08초 페이드.

예
  # 클립 3의 2.0~5.0초 재채기를 0.5배 슬로모션 + 얼굴로 천천히 줌 (다시 보기)
  .venv/bin/python -I scripts/make_cut.py 4_clips/X/X_3.mp4 5_videos/longform/X/cuts/c01_replay.mp4 \
      --start 2.0 --end 5.0 --slow 0.5 --zoom 1.0:1.35 --center 0.42,0.40
  # 클립 1 첫 프레임에서 방 전체를 왼쪽→오른쪽으로 훑는 4초 정지 패닝 (오프닝)
  .venv/bin/python -I scripts/make_cut.py 4_clips/X/X_1.mp4 cuts/c00_open.mp4 --still 0.2 --dur 4 \
      --zoom 1.25:1.25 --center 0.35,0.5:0.65,0.5
  # 클립 6의 1~3초 손 흔들기를 앞뒤로 두 번 (반복 루프)
  .venv/bin/python -I scripts/make_cut.py 4_clips/X/X_6.mp4 cuts/c05_wave.mp4 --start 1 --end 3 --loop 2 --boomerang
"""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

W, H, FPS, SR = 1280, 720, 30, 48000


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True)
    info = json.loads(out.stdout)
    return float(info["format"]["duration"]), any(s.get("codec_type") == "audio" for s in info.get("streams", []))


def read_frames(src, start, end):
    """구간을 1280x720·30fps BGR 프레임 목록으로 읽는다."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(src),
           "-vf", f"scale={W}:{H}:flags=lanczos,fps={FPS}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    n = len(raw) // (W * H * 3)
    if n == 0:
        sys.exit(f"❌ 프레임을 읽지 못함: {src} {start}~{end}초")
    return list(np.frombuffer(raw[: n * W * H * 3], np.uint8).reshape(n, H, W, 3))


def slow_frames(frames, factor):
    """factor<1이면 느리게: 이웃 프레임을 섞어 중간 프레임을 만든다."""
    if factor >= 1.0:
        return frames
    n_out = int(round(len(frames) / factor))
    out = []
    for k in range(n_out):
        t = k * factor
        i = min(int(t), len(frames) - 1)
        j = min(i + 1, len(frames) - 1)
        a = t - int(t)
        out.append(frames[i] if a < 1e-3 or i == j else cv2.addWeighted(frames[i], 1 - a, frames[j], a, 0))
    return out


def parse_pair(s, cast=float):
    a, b = (s.split(":") + [None])[:2]
    return a, (b if b is not None else a)


def ease(u):
    return u * u * (3 - 2 * u)


def apply_zoom(frames, z0, z1, c0, c1):
    if z0 == 1.0 and z1 == 1.0:
        return frames
    n = len(frames)
    out = []
    for k, f in enumerate(frames):
        u = ease(k / max(n - 1, 1))
        z = z0 + (z1 - z0) * u
        cx = c0[0] + (c1[0] - c0[0]) * u
        cy = c0[1] + (c1[1] - c0[1]) * u
        cw, ch = W / z, H / z
        x = min(max(cx * W - cw / 2, 0), W - cw)
        y = min(max(cy * H - ch / 2, 0), H - ch)
        M = np.float32([[z, 0, -x * z], [0, z, -y * z]])
        out.append(cv2.warpAffine(f, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT))
    return out


def audio_part(src, start, end, slow, tmp, idx):
    p = Path(tmp) / f"a{idx}.wav"
    af = []
    if slow < 1.0:
        f = slow
        while f < 0.5:  # atempo 한 번에 0.5까지
            af.append("atempo=0.5")
            f /= 0.5
        af.append(f"atempo={f:.4f}")
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(src)]
    if af:
        cmd += ["-af", ",".join(af)]
    cmd += ["-ar", str(SR), "-ac", "2", str(p)]
    subprocess.run(cmd, check=True)
    return p


def silence(dur, tmp, idx):
    p = Path(tmp) / f"s{idx}.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=stereo",
                    "-t", f"{dur:.3f}", str(p)], check=True)
    return p


def main():
    ap = argparse.ArgumentParser(description="AI 클립에서 크레딧 없이 파생 컷(줌·패닝·정지·슬로·반복)을 만든다")
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--still", type=float, help="이 초의 프레임 한 장으로 정지 컷")
    ap.add_argument("--dur", type=float, default=3.0, help="정지 컷 길이(초)")
    ap.add_argument("--slow", type=float, default=1.0, help="0.5 = 반 속도 (0.25~1)")
    ap.add_argument("--loop", type=int, default=1, help="구간 반복 횟수")
    ap.add_argument("--boomerang", action="store_true", help="반복할 때 앞으로·거꾸로 번갈아")
    ap.add_argument("--zoom", default="1.0:1.0")
    ap.add_argument("--center", default="0.5,0.5")
    ap.add_argument("--mute", action="store_true")
    ap.add_argument("--gain", type=float, default=0.0, help="소리 dB (예: -6)")
    a = ap.parse_args()

    src, out = Path(a.src), Path(a.out)
    dur, has_audio = probe(src)
    if not 0.25 <= a.slow <= 1.0:
        sys.exit("❌ --slow는 0.25~1.0")
    z0, z1 = (float(v) for v in parse_pair(a.zoom))
    if min(z0, z1) < 1.0:
        sys.exit("❌ --zoom은 1.0 이상 (화면 밖이 생기지 않게)")
    c0s, c1s = parse_pair(a.center)
    c0 = tuple(float(v) for v in c0s.split(","))
    c1 = tuple(float(v) for v in c1s.split(","))
    out.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        parts = []  # (wav or None, 길이)
        if a.still is not None:
            t = min(max(a.still, 0.0), dur - 0.05)
            f = read_frames(src, t, t + 0.1)[0]
            frames = [f] * int(round(a.dur * FPS))
            parts.append((None, len(frames) / FPS))
            mute = True
        else:
            end = min(a.end if a.end is not None else dur, dur)
            if end - a.start < 0.2:
                sys.exit("❌ 구간이 너무 짧음")
            seg = slow_frames(read_frames(src, a.start, end), a.slow)
            frames = []
            for k in range(max(a.loop, 1)):
                rev = a.boomerang and k % 2 == 1
                piece = seg[::-1] if rev else seg
                if frames and a.boomerang:
                    piece = piece[1:]
                frames += piece
                parts.append(("rev" if rev else "fwd", len(piece) / FPS))
            mute = a.mute or not has_audio
            end_used = end
        frames = apply_zoom(frames, z0, z1, c0, c1)
        total = len(frames) / FPS

        # 소리
        wavs = []
        if mute:
            wavs.append(silence(total, tmp, 0))
        else:
            fwd = audio_part(src, a.start, end_used, a.slow, tmp, 0)
            for i, (kind, d) in enumerate(parts):
                wavs.append(fwd if kind == "fwd" else silence(d, tmp, i + 1))
        lst = Path(tmp) / "a.txt"
        lst.write_text("".join(f"file '{w}'\n" for w in wavs))
        fade = f"afade=t=in:d=0.08,afade=t=out:st={max(total - 0.08, 0):.3f}:d=0.08"
        vol = f",volume={a.gain}dB" if a.gain else ""

        enc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y",
             "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
             "-f", "concat", "-safe", "0", "-i", str(lst),
             "-filter_complex", f"[1:a]apad,atrim=0:{total:.3f},{fade}{vol}[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2",
             "-movflags", "+faststart", str(out)],
            stdin=subprocess.PIPE)
        for f in frames:
            enc.stdin.write(np.ascontiguousarray(f).tobytes())
        enc.stdin.close()
        if enc.wait() != 0:
            sys.exit("❌ 인코딩 실패")
    print(f"✅ {out} {total:.2f}초 ({'정지' if a.still is not None else '움직임'}, 줌 {z0}→{z1}, "
          f"슬로 {a.slow}, 반복 {a.loop}{' 부메랑' if a.boomerang else ''}, 소리 {'없음' if mute else '원본'})")


if __name__ == "__main__":
    main()
