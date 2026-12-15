#!/usr/bin/env python3
"""제작자가 Flow 클립 하나를 처리할 때 쓰는 도우미 (사용자 기준 2026-12-04, Claude 사용량 줄이기).

브라우저 밖에서 할 수 있는 일을 명령 한 번으로 묶어, 제작자의 왕복 횟수와 대화에 쌓이는 글을 줄인다.

1) 프롬프트를 클립보드에 넣기 (프롬프트 본문이 대화에 들어가지 않음)
    python3 scripts/flow_clip.py prompt <기본이름> <n> [--append "Only ONE hammock in the scene."]
   → [3] PROMPT 본문을 줄바꿈 없는 한 줄로 만들어 클립보드(pbcopy)에 넣고, 글자 수만 출력한다.
     본문의 {{이름}}은 같은 폴더 <기본이름>_fixed.txt의 "## 이름" 블록으로 바꾼다(연출자가 공통 문단을 한 번만 씀, 2026-12-15).
     python3 scripts/flow_clip.py prompt <기본이름> <n> --print → 클립보드 대신 펼친 본문을 출력(점검용).
     브라우저에서 입력창을 누르고 cmd+a, cmd+v로 붙인 뒤, 입력창 글자 수가 이 숫자와 같은지 확인한다.

2) 내려받은 클립 정리
    python3 scripts/flow_clip.py post <기본이름> <n> --account <계정> [--wait 120] [--tail 0.15]
   → ~/Downloads에서 앞 클립(또는 start_scene.png)보다 새로 생긴 mp4를 기다렸다가 4_clips/<기본이름>/<기본이름>_<n>.mp4로 옮기고,
     길이·해상도 확인, 마지막 프레임 frame_<n>_last.png(끝에서 --tail초)와 작은 미리보기 frame_<n>_last_small.jpg(480px),
     시작 프레임과 이 클립 첫 프레임의 SSIM을 구해 제작 기록용 한 줄을 출력한다(기록에는 쓰지 않음 — 미리보기를 보고 메모를 붙여 쓴다).
     이미 같은 번호의 파일이 있으면 덮어쓰지 않고 멈춘다.
     --redo: 결함 클립 다시 만들기 — 비어 있는 다음 판 <기본이름>_<n>_v2.mp4, _v3.mp4 …와 frame_<n>_v<k>_last.png로 저장
             (사용자 기준 2026-12-15: 클립당 2회까지, v2·v3).
     --start: 그 클립에 실제로 넣은 시작 프레임(예: frame_8_fixed.png) — SSIM 비교용.
"""
import argparse
import shutil
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DL = Path.home() / "Downloads"


def fixed_blocks(base):
    """<기본이름>_fixed.txt의 "## 이름" 블록들 → {이름: 한 줄 본문}"""
    f = ROOT / "3_prompts" / base / f"{base}_fixed.txt"
    blocks, name = {}, None
    if f.exists():
        for ln in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^##\s*(\S+)\s*$", ln)
            if m:
                name = m.group(1)
                blocks[name] = []
            elif name and not ln.startswith("#"):
                blocks[name].append(ln)
    return {k: re.sub(r"\s+", " ", " ".join(v)).strip() for k, v in blocks.items()}


def expand(t, base):
    blocks = fixed_blocks(base)
    missing = sorted(set(m for m in re.findall(r"\{\{(\S+?)\}\}", t) if m not in blocks))
    if missing:
        sys.exit(f"❌ {base}_fixed.txt에 없는 블록: {', '.join(missing)}")
    return re.sub(r"\{\{(\S+?)\}\}", lambda m: blocks[m.group(1)], t)


def prompt_text(base, n, append=""):
    f = ROOT / "3_prompts" / base / f"{base}_{n}.txt"
    lines, on = [], False
    for ln in f.read_text(encoding="utf-8").splitlines():
        if re.match(r"^\[3\] PROMPT", ln):
            on = True
            continue
        if re.match(r"^\[4\] ", ln):
            break
        if on:
            lines.append(ln)
    t = re.sub(r"\s+", " ", expand(" ".join(lines), base)).strip()
    if append:
        t = f"{t} {append.strip()}"
    if not t:
        sys.exit(f"❌ {f.name}에서 [3] PROMPT 본문을 찾지 못함")
    return t


def probe(p):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True).stdout.split()
    wh = out[0].split(",") if out else ["?", "?"]
    dur = float(out[1]) if len(out) > 1 else 0.0
    return dur, f"{wh[0]}x{wh[1]}"


def ssim(a, b):
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(a), "-i", str(b), "-lavfi",
                        "[0:v]scale=640:360,format=gray[x];[1:v]scale=640:360,format=gray[y];[x][y]ssim", "-frames:v", "1",
                        "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.search(r"All:([0-9.]+)", r)
    return float(m.group(1)) if m else None


def cmd_prompt(a):
    t = prompt_text(a.base, a.n, a.append)
    if a.print:
        print(t)
        return
    subprocess.run(["pbcopy"], input=t.encode("utf-8"), check=True)
    print(f"클립보드에 넣음: 클립 {a.n} 프롬프트 {len(t)}자 (앞부분: {t[:50]}…)")


def cmd_post(a):
    d = ROOT / "4_clips" / a.base
    tag = ""
    if a.redo:
        k = 2
        while (d / f"{a.base}_{a.n}_v{k}.mp4").exists():
            k += 1
        tag = f"_v{k}"
    dst = d / f"{a.base}_{a.n}{tag}.mp4"
    if dst.exists():
        sys.exit(f"❌ 이미 있음: {dst.name} — 덮어쓰지 않음")
    # 이 폴더에 마지막으로 들어온 클립보다 새로 내려받은 mp4만 받는다
    mp4s = [p.stat().st_mtime for p in d.glob("*.mp4")]
    since = max(mp4s) if mp4s else (d / "start_scene.png").stat().st_mtime if (d / "start_scene.png").exists() else time.time() - 1800
    start = time.time()
    got = None
    while time.time() - start < a.wait:
        cands = sorted((p for p in DL.glob("*.mp4") if p.stat().st_mtime > since), key=lambda p: p.stat().st_mtime)
        if cands:
            p = cands[-1]
            s1 = p.stat().st_size
            time.sleep(2)
            if p.exists() and p.stat().st_size == s1 and s1 > 0:
                got = p
                break
        time.sleep(3)
    if not got:
        sys.exit(f"❌ {a.wait}초 동안 ~/Downloads에 새 mp4가 없음 — 다운로드 저장 확인 필요 (다음 클립을 만들지 말 것)")
    shutil.move(str(got), str(dst))
    dur, res = probe(dst)
    last = d / f"frame_{a.n}{tag}_last.png"
    small = d / f"frame_{a.n}{tag}_last_small.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-sseof", f"-{a.tail}", "-i", str(dst), "-frames:v", "1", "-update", "1", str(last)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(last), "-vf", "scale=480:-2", "-q:v", "4", str(small)], check=True)
    start_frame = Path(a.start) if a.start else d / ("start_scene.png" if a.n == 1 else f"frame_{a.n - 1}_last.png")
    if not start_frame.is_absolute():
        start_frame = d / start_frame
    sv = None
    if start_frame.exists():
        first = d / f".first_{a.n}{tag}.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(dst), "-frames:v", "1", str(first)], check=True)
        sv = ssim(start_frame, first)
        first.unlink(missing_ok=True)
    warn = []
    if not 7.5 <= dur <= 8.5:
        warn.append(f"길이 이상 {dur:.2f}초")
    if res != "1280x720":
        warn.append(f"해상도 {res}")
    if sv is not None and sv < 0.8:
        warn.append(f"시작 프레임이 앞 클립 끝과 다름(SSIM {sv:.2f})")
    ss = f", SSIM {sv:.2f}" if sv is not None else ""
    print(f"_{a.n}{tag} | 성공{'(다시 만들기)' if a.redo else ''} | {a.account} | Frames to Video ({start_frame.name}{ss}) | {dur:.2f}초 {res} | 1 | ")
    print(f"미리보기: {small.relative_to(ROOT)}" + (f" / ⚠️ {' · '.join(warn)}" if warn else ""))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("prompt")
    p1.add_argument("base"); p1.add_argument("n", type=int); p1.add_argument("--append", default="")
    p1.add_argument("--print", action="store_true", help="클립보드에 넣지 않고 펼친 본문을 출력")
    p2 = sub.add_parser("post")
    p2.add_argument("base"); p2.add_argument("n", type=int); p2.add_argument("--account", required=True)
    p2.add_argument("--wait", type=int, default=120); p2.add_argument("--tail", type=float, default=0.15)
    p2.add_argument("--redo", action="store_true", help="결함 클립 다시 만들기: 다음 판 <기본이름>_<n>_v2/_v3….mp4로 저장(원본은 그대로)")
    p2.add_argument("--start", help="SSIM을 비교할 시작 프레임 파일(클립 폴더 기준, 기본 frame_<n-1>_last.png)")
    a = ap.parse_args()
    (cmd_prompt if a.cmd == "prompt" else cmd_post)(a)


if __name__ == "__main__":
    main()
