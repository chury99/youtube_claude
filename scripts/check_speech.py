#!/usr/bin/env python3
"""완성 영상의 대사·노래를 음성 인식(whisper.cpp, 로컬)으로 받아 적고 대본과 비교한다 (사용자 기준 2026-12-02).

- 인식: whisper-cli(Homebrew whisper.cpp) + ~/whisper-models/ggml-small.en.bin. 인터넷을 쓰지 않는다.
- 대본: --prompts 폴더의 클립 프롬프트(txt)에서 큰따옴표 안 영어 문장을 모은다(한글 문장은 뺌). --expect 파일(한 줄에 한 문장)도 쓸 수 있다.
- 인식 결과에 대본을 힌트로 주지 않는다(맞는 척하게 만들지 않으려고).
- 결과: <영상이름>_음성확인.txt (대본 문장별 일치도·시각, 대본에 없는 말, 전체 받아쓰기)와 <영상이름>_speech.json.

판정: ✅ 들림(일치도 0.75 이상) / ⚠️ 흐림(0.45~0.75) / ❌ 안 들림(0.45 미만, 편집에서 잘린 문장일 수도 있음).
노래는 말보다 인식이 약하므로 노래 가사의 ⚠️·❌는 "의심 구간"으로만 보고 귀로 확인할 후보로 삼는다.

사용:
    python3 scripts/check_speech.py <영상.mp4> --prompts 3_prompts/<기본이름>/
    python3 scripts/check_speech.py <영상.mp4> --expect lines.txt
쇼츠는 롱폼에서 잘라 만들므로 롱폼(자막 없는 _clean.mp4)만 확인하면 된다.
"""
import argparse
import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MODEL = Path.home() / "whisper-models" / "ggml-small.en.bin"
CHUNK = 25
NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)|♪")
INTERJ = re.compile(r"^(a+h+|o+h+|u+h+|w+h*e+|w+o+w+|p+h+e+w+|h+m+|e+k+|o+o+p+s+|y+i+p+e+e+)$")


def words(text):
    text = NOISE.sub(" ", text.lower()).replace("’", "'")
    return re.findall(r"[a-z0-9']+", text)


def expected_lines(prompts_dir, expect_file):
    lines = []
    if prompts_dir:
        for f in sorted(Path(prompts_dir).glob("*.txt"), key=lambda p: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", p.name)]):
            if "character" in f.name:
                continue
            m = re.search(r"_(\d+)\.txt$", f.name)
            clip = m.group(1) if m else "?"
            for q in re.findall(r"[\"“]([^\"”]+)[\"”]", f.read_text(encoding="utf-8", errors="ignore")):
                if re.search(r"[가-힣]", q):
                    continue
                for part in q.split(" / "):
                    if len(words(part)) >= 1 and len(part.strip()) >= 3:
                        lines.append((clip, part.strip()))
    if expect_file:
        for ln in Path(expect_file).read_text(encoding="utf-8").splitlines():
            if ln.strip():
                lines.append(("-", ln.strip()))
    seen, out = set(), []
    for clip, ln in lines:
        key = " ".join(words(ln))
        if key and key not in seen:
            seen.add(key)
            out.append((clip, ln))
    # 같은 클립에서 더 긴 문장의 일부인 문장(나눠 적은 중복)은 뺀다
    keys = [(c, " " + " ".join(words(l)) + " ") for c, l in out]
    return [(c, l) for (c, l), (_, k) in zip(out, keys)
            if not any(c == c2 and k != k2 and k in k2 for c2, k2 in keys)]


def run_whisper(wav, base, t0=0.0, no_context=False):
    cmd = ["whisper-cli", "-m", str(MODEL), "-f", str(wav), "-l", "en", "-oj", "-ml", "60", "-sow", "-of", str(base), "-np"]
    if no_context:
        cmd[-3:-3] = ["-mc", "0"]
    subprocess.run(cmd, check=True, capture_output=True)
    data = json.loads(Path(str(base) + ".json").read_text(encoding="utf-8"))
    return [{"start": round(t0 + s["offsets"]["from"] / 1000, 2), "end": round(t0 + s["offsets"]["to"] / 1000, 2),
             "text": s["text"].strip()} for s in data.get("transcription", [])]


def transcribe(video, out_base):
    """두 번 받아 적는다 (2026-12-03).
    - 통째로: 문장이 구간 경계에서 잘리지 않지만, 긴 영상에서는 시각이 밀리거나 같은 말을 지어내 반복할 때가 있다.
    - CHUNK초씩 나눠(앞 구간 문맥 없이): 지어내기·밀림이 적지만 경계에 걸친 말을 놓친다.
    대본 문장마다 두 결과 중 더 잘 맞는 쪽을 쓴다."""
    if not shutil.which("whisper-cli"):
        sys.exit("❌ whisper-cli가 없습니다: brew install whisper.cpp")
    if not MODEL.exists():
        sys.exit(f"❌ 모델이 없습니다: {MODEL}")
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "a.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-ac", "1", "-ar", "16000", str(wav)], check=True)
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(wav)],
                                   capture_output=True, text=True, check=True).stdout.strip())
        whole = run_whisper(wav, Path(td) / "whole")
        chunks, k, t0 = [], 0, 0.0
        while t0 < dur - 0.3:
            part = Path(td) / f"p{k}.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t0}", "-t", f"{CHUNK}", "-i", str(wav), str(part)], check=True)
            chunks += run_whisper(part, Path(td) / f"p{k}", t0, no_context=True)
            k, t0 = k + 1, t0 + CHUNK
    Path(str(out_base) + ".json").write_text(json.dumps({"chunk_seconds": CHUNK, "whole": whole, "chunks": chunks},
                                                        ensure_ascii=False, indent=1), encoding="utf-8")
    return whole, chunks


def word_list(segs):
    tw, tpos = [], []
    for s in segs:
        for w in words(s["text"]):
            tw.append(w)
            tpos.append(s["start"])
    return tw, tpos


def best_match(target, tw, tpos, start=0):
    """대본 문장과 가장 비슷한 받아쓰기 구간을 영상 전체에서 찾는다.
    점수가 같으면(0.01 차이 안) 앞 문장 뒤(start 이후)에 있는 것을 고른다 — 대본 순서를 참고만 하고,
    한 번 잘못 맞춘 위치 때문에 뒤 문장을 못 찾는 일이 없게 한다."""
    n = len(target)
    cands = []
    for size in ({n - 1, n, n + 1, n + 2} if n >= 5 else {n, n + 1}):
        for i in range(0, max(1, len(tw) - size + 1)):
            win = tw[i:i + size]
            cands.append((difflib.SequenceMatcher(None, target, win).ratio(), i, i + len(win)))
    if not cands:
        return (0.0, None, start)
    top = max(c[0] for c in cands)
    near = sorted((c for c in cands if c[0] >= top - 0.01), key=lambda c: c[1])
    pick = next((c for c in near if c[1] >= start), near[0])
    return (pick[0], tpos[pick[1]] if pick[1] < len(tpos) else None, pick[2])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--prompts", help="클립 프롬프트 폴더 (3_prompts/<기본이름>/)")
    ap.add_argument("--expect", help="대본 문장 파일(한 줄에 한 문장)")
    ap.add_argument("--out", help="결과 폴더 (기본: 영상 폴더)")
    a = ap.parse_args()

    video = Path(a.video)
    out_dir = Path(a.out) if a.out else video.parent
    out_base = out_dir / f"{video.stem}_speech"
    whole, chunks = transcribe(video, out_base)
    passes = [word_list(whole), word_list(chunks)]

    lines = expected_lines(a.prompts, a.expect)
    rows, pos = [], [0, 0]
    wins = [0, 0]
    for clip, ln in lines:
        target = words(ln)
        res = [best_match(target, tw, tp, pos[k]) if tw else (0.0, None, pos[k]) for k, (tw, tp) in enumerate(passes)]
        k = 0 if res[0][0] >= res[1][0] else 1
        score, t, end = res[k]
        mark = "✅ 들림" if score >= 0.75 else ("⚠️ 흐림" if score >= 0.45 else "❌ 안 들림")
        if score < 0.75 and all(INTERJ.match(w) for w in target):
            mark = "– 감탄사(판정 제외)"
        if score < 0.45:
            t = None
        else:
            wins[k] += 1
        for kk in (0, 1):  # 확실히 맞은 긴 문장만 순서 기준점으로 쓴다
            sc, _, en = res[kk]
            if sc >= 0.75 and len(target) >= 3 and not all(INTERJ.match(w) for w in target):
                pos[kk] = en
        rows.append((clip, ln, score, t, mark))
    segs = whole if wins[0] >= wins[1] else chunks  # 대본과 더 잘 맞은 받아쓰기를 보여 준다
    seg_kind = "통째로" if segs is whole else f"{CHUNK}초씩 나눠"

    # 대본에 없는 말: 어떤 대본 문장과도 잘 맞지 않는 받아쓰기 구간
    all_expected = [words(ln) for _, ln in lines]
    extra = []
    for s in segs:
        sw = words(s["text"])
        if len(sw) < 2:
            continue
        r = max((difflib.SequenceMatcher(None, sw, e).ratio() for e in all_expected), default=0.0)
        if r < 0.35:
            extra.append((s["start"], s["text"]))

    ok = sum(1 for r in rows if r[4].startswith("✅"))
    warn = sum(1 for r in rows if r[4].startswith("⚠️"))
    bad = sum(1 for r in rows if r[4].startswith("❌"))
    rep = [f"음성 확인 — {video.name} (whisper.cpp small.en, 로컬)",
           f"대본 문장 {len(rows)}개: ✅ {ok} · ⚠️ {warn} · ❌ {bad} / 대본에 없는 말 {len(extra)}곳",
           "※ ❌는 편집에서 잘린 클립의 대사일 수 있다. 노래 가사의 ⚠️·❌는 인식 한계일 수 있어 귀로 확인할 후보로만 본다.",
           "", "[대본 문장별]", "클립 | 문장 | 일치도 | 시각(초) | 판정"]
    for clip, ln, score, t, mark in rows:
        rep.append(f"{clip} | {ln} | {score:.2f} | {'-' if t is None else f'{t:.1f}'} | {mark}")
    rep += ["", "[대본에 없는 말 (Veo가 넣은 말·웅얼거림 후보)]"]
    rep += [f"{t:.1f}초: {txt}" for t, txt in extra] or ["없음"]
    rep += ["", f"[전체 받아쓰기 — {seg_kind} 받아 적은 쪽, 다른 쪽은 _speech.json]"]
    rep += [f"{s['start']:.1f}~{s['end']:.1f}초: {s['text']}" for s in segs] or ["(말소리 없음)"]
    report = out_dir / f"{video.stem}_음성확인.txt"
    report.write_text("\n".join(rep) + "\n", encoding="utf-8")
    print("\n".join(rep[:2]))
    for clip, ln, score, t, mark in rows:
        if mark[0] in "⚠❌":
            print(f"  {mark} 클립{clip} ({score:.2f}): {ln}")
    for t, txt in extra:
        print(f"  ⚠️ 대본에 없는 말 {t:.1f}초: {txt}")
    print(f"→ {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
