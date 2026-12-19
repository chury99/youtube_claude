#!/usr/bin/env python3
"""
텔레그램으로 알림 메시지나 파일(완성 영상 등)을 보낸다. 표준 라이브러리만 사용한다.
봇 토큰과 채팅 ID는 config/telegram_keys.json에서 읽고 화면에 출력하지 않는다.
설정 파일이 없으면 알림을 건너뛰고 정상 종료한다 (작업 흐름이 멈추지 않도록).

사용 예:
    python3 scripts/notify_telegram.py "🎬 영상 제작 완료"
    python3 scripts/notify_telegram.py "완성 영상입니다" --file 5_videos/shorts/xxx/xxx.mp4
    python3 scripts/notify_telegram.py --get-chat-id      # 봇에게 메시지를 보낸 뒤 채팅 ID 확인
    python3 scripts/notify_telegram.py --card "📹 제목 줄\n내용 줄…"   # 정기 보고 모양(아래)

--card (2026-12-19, 매일 정기 보고용, stock_claude 알림과 같은 모양): 첫 줄은 굵은 제목, 나머지는 코드 박스(<pre>) 안에
한 줄 한 내용. 코드 박스 안 링크는 눌리지 않아서, 링크가 있는 줄은 박스에서 링크만 빼고 박스 아래에 "<이름> <링크>"로 따로 적는다.
"""

import argparse
import html
import json
import re
import mimetypes
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config" / "telegram_keys.json"
MAX_TEXT = 4000            # 텔레그램 메시지 최대 4096자
MAX_UPLOAD = 50 * 1024**2  # 봇이 보낼 수 있는 파일 최대 50MB


def is_placeholder(v):
    return not v or v.startswith("여기에")


def load_config():
    if not CONFIG.exists():
        return None, None
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"❌ {CONFIG} 파일 형식이 잘못되었습니다 (줄 {e.lineno}): {e.msg}")
    token = str(data.get("bot_token", "")).strip()
    chat_id = str(data.get("chat_id", "")).strip()
    return (None if is_placeholder(token) else token), (None if is_placeholder(chat_id) else chat_id)


def call(token, method, fields, file_field=None, file_path=None):
    url = f"https://api.telegram.org/bot{token}/{method}"
    if file_path:
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        ctype = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
            f'filename="{file_path.name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
            + file_path.read_bytes() + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(url, data=b"".join(parts),
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    else:
        req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode())
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        try:
            desc = json.load(e).get("description", "")
        except Exception:
            desc = ""
        hint = " (봇 토큰을 확인하세요)" if e.code in (401, 404) else ""
        hint = hint or (" (채팅 ID를 확인하고, 봇에게 먼저 메시지를 보냈는지 확인하세요)" if e.code in (400, 403) else "")
        sys.exit(f"❌ 텔레그램 오류 ({e.code}): {desc}{hint}")
    except urllib.error.URLError as e:
        sys.exit(f"❌ 네트워크 오류: {e.reason}")


URL_RE = re.compile(r"\s*(?:·\s*)?(https?://\S+)")


def card_html(text):
    """첫 줄 굵은 제목 + 나머지 코드 박스. 링크는 박스 밑에 따로(눌리게). 4000자 넘으면 여러 메시지."""
    head, _, body = text.strip().partition("\n")
    title = f"<b>{html.escape(head.strip())}</b>"
    box, links = [], []
    for line in body.split("\n"):
        urls = URL_RE.findall(line)
        if urls:
            label = line.split(":", 1)[0].strip() if ":" in line else ""
            line = URL_RE.sub("", line).rstrip(" ·")
            links += [f"{html.escape(label)} {html.escape(u)}".strip() for u in urls]
        box.append(line)
    while box and not box[-1].strip():
        box.pop()
    chunks, cur = [], ""
    for line in box:
        if cur and len(cur) + len(line) + 1 > 3500:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)
    msgs = [(title + "\n" if i == 0 else "") + f"<pre>{html.escape(c)}</pre>" for i, c in enumerate(chunks)] or [title]
    if links:
        msgs[-1] += "\n" + "\n".join(links)
    return msgs


def get_chat_id(token):
    data = call(token, "getUpdates", {})
    chats = {}
    for upd in data.get("result", []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat")
        if chat:
            chats[chat["id"]] = chat.get("username") or chat.get("title") or chat.get("first_name", "")
    if not chats:
        sys.exit("ℹ️  받은 메시지가 없습니다. 텔레그램에서 봇에게 아무 메시지나 보낸 뒤 다시 실행하세요.")
    print("채팅 ID 목록 (config/telegram_keys.json의 chat_id에 입력):")
    for cid, name in chats.items():
        print(f"  {cid}  ({name})")


def main():
    p = argparse.ArgumentParser(description="텔레그램으로 알림을 보냅니다.")
    p.add_argument("message", nargs="?", default="", help="보낼 메시지")
    p.add_argument("--file", help="함께 보낼 파일 (mp4는 영상으로, 그 외는 문서로)")
    p.add_argument("--get-chat-id", action="store_true", help="봇에게 온 메시지로 채팅 ID 확인")
    p.add_argument("--card", action="store_true", help="정기 보고 모양: 굵은 제목 + 코드 박스, 링크는 박스 아래")
    args = p.parse_args()

    token, chat_id = load_config()
    if args.get_chat_id:
        if not token:
            sys.exit("❌ config/telegram_keys.json에 bot_token을 먼저 입력하세요.")
        return get_chat_id(token)

    if not token or not chat_id:
        print("ℹ️  텔레그램 설정(config/telegram_keys.json)이 없어 알림을 건너뜁니다.")
        return
    if not args.message and not args.file:
        sys.exit("❌ 보낼 메시지나 파일을 지정하세요.")

    text = args.message.replace("\\n", "\n")
    if args.card and not args.file:
        for m in card_html(text):
            call(token, "sendMessage", {"chat_id": chat_id, "text": m, "parse_mode": "HTML",
                                        "disable_web_page_preview": "true"})
        print("✅ 텔레그램 알림을 보냈습니다.")
        return
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n…(생략)"

    if args.file:
        path = Path(args.file)
        if not path.exists():
            sys.exit(f"❌ 파일이 없습니다: {path}")
        if path.stat().st_size > MAX_UPLOAD:
            print("⚠️  파일이 50MB를 넘어 메시지만 보냅니다.")
            call(token, "sendMessage", {"chat_id": chat_id, "text": f"{text}\n(파일이 커서 첨부하지 못함: {path.name})"})
        else:
            is_video = path.suffix.lower() in (".mp4", ".mov")
            fields = {"chat_id": chat_id, "caption": text[:1000]}
            if is_video:
                fields["supports_streaming"] = "true"
            call(token, "sendVideo" if is_video else "sendDocument", fields,
                 "video" if is_video else "document", path)
            if len(text) > 1000:  # 캡션은 1024자까지라 나머지는 메시지로
                call(token, "sendMessage", {"chat_id": chat_id, "text": text})
    else:
        call(token, "sendMessage", {"chat_id": chat_id, "text": text})
    print("✅ 텔레그램 알림을 보냈습니다.")


if __name__ == "__main__":
    main()
