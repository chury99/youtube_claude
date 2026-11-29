#!/usr/bin/env python3
"""Claude 데스크톱 앱 로그인이 풀리기 전에 텔레그램으로 알린다 (사용자 기준 2026-11-29).

앱 로그인은 마지막 로그인 후 약 30일이 지나면 "로그인이 너무 오래됨"으로 풀리고,
그러면 04시 예약 작업이 시작되지 못한다 (기록: 10/29 16:50 로그인 → 11/28 20:25 만료).

- 앱 기록(~/Library/Logs/Claude/main*.log)에서 마지막 로그인 시각을 읽어 만료 예상일(로그인 + 30일)을 계산한다.
  기록은 읽기만 하고, 로그인 시각만 6_reports/claude_login.json에 남긴다 (기록 파일이 돌아가며 지워져도 기억하려고).
- 만료 5일 전부터 매일 알림을 보낸다. 다시 로그인하면 만료일이 뒤로 밀려 알림이 멈추고, "다시 로그인 확인"을 한 번 보낸다.

사용:
    python3 scripts/check_claude_login.py            # 상태만 출력
    python3 scripts/check_claude_login.py --notify   # 필요하면 텔레그램 알림까지
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = Path.home() / "Library" / "Logs" / "Claude"
STATE = ROOT / "6_reports" / "claude_login.json"
LIFETIME = timedelta(days=30)
WARN_BEFORE = timedelta(days=5)
FMT = "%Y-%m-%d %H:%M:%S"
SIGNIN = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) .*(Using system browser for: /login|\[signin\] cookie sessionKey set)")
STALE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) .*session_stale_relogin")


def scan_logs():
    """앱 기록에서 마지막 로그인 시각과 마지막 '로그인 만료' 오류 시각을 찾는다."""
    last_signin = last_stale = None
    for f in sorted(LOG_DIR.glob("main*.log")):
        try:
            with open(f, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if "login" not in line and "signin" not in line and "stale" not in line:
                        continue
                    m = SIGNIN.match(line)
                    if m and (last_signin is None or m.group(1) > last_signin):
                        last_signin = m.group(1)
                    m = None if "dropped" in line else STALE.match(line)
                    if m and (last_stale is None or m.group(1) > last_stale):
                        last_stale = m.group(1)
        except OSError:
            continue
    return last_signin, last_stale


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def notify(msg):
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "notify_telegram.py"), msg],
                       capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip())
    return r.returncode == 0


def ko_date(dt):
    return f"{dt.month}/{dt.day}({'월화수목금토일'[dt.weekday()]}) {dt:%H:%M}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--notify", action="store_true", help="필요하면 텔레그램으로 알림")
    a = ap.parse_args()

    state = load_state()
    signin, stale = scan_logs()
    known = state.get("last_signin")
    if known and (signin is None or known > signin):
        signin = known
    if not signin:
        print("ℹ️ 앱 기록에서 로그인 시각을 찾지 못했어요.")
        return 0

    now = datetime.now()
    signin_dt = datetime.strptime(signin, FMT)
    expiry = signin_dt + LIFETIME
    expired = bool(stale and stale > signin)
    left = expiry - now
    days = max(0, left.days + (1 if left.seconds else 0))
    print(f"마지막 로그인: {signin} · 만료 예상: {expiry:%Y-%m-%d %H:%M} (약 {days}일 남음)"
          + (" · ⚠️ 이미 만료됨" if expired else ""))

    relogged = bool(state.get("warned_for") and state["warned_for"] != signin)
    warn = expired or left <= WARN_BEFORE
    msg = None
    if relogged and not warn:
        msg = (f"✅ Claude 다시 로그인 확인 ({ko_date(signin_dt)})\n"
               f"다음 만료 예상: {ko_date(expiry)} — 5일 전부터 다시 알려드릴게요.")
        state.pop("warned_for", None)
    elif expired:
        msg = (f"⚠️ Claude 앱 로그인이 풀렸어요 ({stale[5:16].replace('-', '/')}부터)\n"
               "지금은 예약 작업(04시 영상, 08시 보고)이 시작되지 않아요.\n"
               "할 일: Mac의 Claude 앱에서 로그아웃 → 다시 로그인")
        state["warned_for"] = signin
    elif warn:
        msg = (f"🔑 Claude 앱 로그인이 {ko_date(expiry)}쯤 풀려요 (D-{days})\n"
               "풀리면 04시 영상 작업과 08시 보고가 시작되지 않아요.\n"
               "할 일: 그 전에 Mac의 Claude 앱에서 로그아웃 → 다시 로그인\n"
               "(다시 로그인할 때까지 매일 알려드려요)")
        state["warned_for"] = signin

    state.update({"last_signin": signin, "expiry_estimate": f"{expiry:%Y-%m-%d %H:%M}",
                  "checked_at": f"{now:%Y-%m-%d %H:%M}"})
    if msg:
        print(msg)
        if a.notify:
            if notify(msg):
                state["last_notified"] = f"{now:%Y-%m-%d %H:%M}"
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
