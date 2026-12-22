#!/usr/bin/env python3
"""把最新一筆報價異動總結推送到 Telegram。

由 GitHub Actions 在抓價後執行：fetch_parse.py 有產生新異動時會寫
.last_diff.json，這支讀它組訊息，經 Telegram Bot API 送出。
沒有設定 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 時直接略過（exit 0），
所以還沒建 bot 之前 workflow 不會失敗。

用法：
    python3 scripts/notify_telegram.py --dry-run   # 只印訊息不送
    python3 scripts/notify_telegram.py --latest    # 用 history.json 最新一筆
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HISTORY_URL = "https://pukeygoddess.github.io/lamepc/history.html"


def fmt(n) -> str:
    return f"{int(n):,}"


def short(name: str, limit: int = 56) -> str:
    return name if len(name) <= limit else name[:limit - 1] + "…"


def build_message(entry: dict) -> str | None:
    """組異動總結訊息（Telegram HTML 排版）；基準或無異動回傳 None。"""
    if not entry or entry.get("baseline"):
        return None
    added = entry.get("added") or []
    removed = entry.get("removed") or []
    changed = entry.get("price_changed") or []
    discount = entry.get("discount_changed") or []
    renamed = entry.get("renamed") or []
    if not (added or removed or changed or discount or renamed):
        return None

    def esc(name: str) -> str:
        return html.escape(short(name))

    lines = [
        "📊 <b>lamepc 報價異動 %s</b>（上一版 %s）"
        % (entry.get("quote_date") or "?", entry.get("prev_quote_date") or "—"),
        "🆕 新增 <b>%d</b>・🗑 刪除 <b>%d</b>・💲 價格異動 <b>%d</b>"
        "・🎟 折抵 <b>%d</b>・✏️ 改名 <b>%d</b>"
        % (len(added), len(removed), len(changed), len(discount), len(renamed)),
    ]

    drops = [c for c in changed if c["diff"] < 0][:5]
    rises = [c for c in changed if c["diff"] > 0][:3]
    if drops:
        lines.append("")
        lines.append("🟢 <b>降價重點</b>")
        for c in drops:
            lines.append("▼ %s\n　<s>$%s</s> → <b>$%s</b>（%s%%）" % (
                esc(c["name"]), fmt(c["old"]), fmt(c["new"]), c["pct"]))
    if rises:
        lines.append("")
        lines.append("🔴 <b>漲價重點</b>")
        for c in rises:
            lines.append("▲ %s\n　<s>$%s</s> → <b>$%s</b>（+%s%%）" % (
                esc(c["name"]), fmt(c["old"]), fmt(c["new"]), c["pct"]))
    if added:
        lines.append("")
        lines.append("🆕 <b>新增品項</b>")
        for i in added[:5]:
            lines.append("・%s <b>$%s</b>" % (esc(i["name"]), fmt(i["price"])))
        if len(added) > 5:
            lines.append("・…等共 %d 件" % len(added))
    if removed:
        lines.append("")
        lines.append("🗑 <b>刪除品項</b>")
        for i in removed[:5]:
            lines.append("・<s>%s</s> 原 $%s" % (esc(i["name"]), fmt(i["price"])))
        if len(removed) > 5:
            lines.append("・…等共 %d 件" % len(removed))
    lines.append("")
    lines.append('🔗 <a href="%s">完整異動</a>' % HISTORY_URL)
    message = "\n".join(lines)
    return message[:4096]


def send_telegram(token: str, chat_id: str, message: str) -> None:
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": "true",
        "parse_mode": "HTML",
    }).encode()
    request = urllib.request.Request(
        "https://api.telegram.org/bot%s/sendMessage" % token, data=data)
    with urllib.request.urlopen(request, timeout=20) as response:
        body = json.loads(response.read().decode("utf-8"))
    if not body.get("ok"):
        raise RuntimeError("Telegram API 回傳失敗：%s" % body)


def load_entry(args) -> dict | None:
    if args.latest:
        history = REPO_ROOT / "docs" / "history.json"
        entries = json.loads(history.read_text(encoding="utf-8")).get("entries") or []
        return entries[0] if entries else None
    diff_path = REPO_ROOT / ".last_diff.json"
    if not diff_path.exists():
        return None
    return json.loads(diff_path.read_text(encoding="utf-8"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="推送報價異動總結到 Telegram")
    parser.add_argument("--dry-run", action="store_true", help="只印訊息不送出")
    parser.add_argument("--latest", action="store_true",
                        help="用 history.json 最新一筆（手動測試用）")
    args = parser.parse_args(argv)

    entry = load_entry(args)
    message = build_message(entry) if entry else None
    if not message:
        print("沒有新的異動需要推送")
        return 0
    if args.dry_run:
        print(message)
        return 0
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("未設定 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID，略過推送")
        return 0
    send_telegram(token, chat_id, message)
    print("已推送 Telegram 異動總結")
    return 0


if __name__ == "__main__":
    sys.exit(main())
