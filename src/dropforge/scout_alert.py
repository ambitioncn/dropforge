"""Read-only, bounded operator summaries for Scout storefront changes."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path


def _event(connection: sqlite3.Connection, event_id: int) -> dict | None:
    row = connection.execute(
        "SELECT id, status, checked_at, payload FROM events "
        "WHERE id = ? AND target_id = 'travis-future-shoes'", (event_id,)
    ).fetchone()
    if row is None:
        return None
    payload = json.loads(row[3])
    return {"id": row[0], "status": row[1], "checked_at": row[2],
            "detail": payload.get("detail"), "cards": payload.get("scout_snapshot", [])}


def latest(connection: sqlite3.Connection) -> dict:
    row = connection.execute(
        "SELECT id FROM events WHERE target_id = 'travis-future-shoes' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return _event(connection, row[0]) if row else {"id": 0, "status": "none"}


def after(connection: sqlite3.Connection, previous_id: int, *, limit: int = 8) -> list[int]:
    return [row[0] for row in connection.execute(
        "SELECT id FROM events WHERE target_id = 'travis-future-shoes' "
        "AND id > ? ORDER BY id ASC LIMIT ?", (previous_id, limit)
    )]


def _cards(event: dict | None) -> dict[str, tuple[str, bool, str]]:
    if event is None or event.get("status") != "catalog_visible":
        return {}
    result = {}
    for item in event.get("cards", [])[:100]:
        if (isinstance(item, list) and len(item) == 4 and
                isinstance(item[0], str) and isinstance(item[1], str) and
                isinstance(item[2], bool) and isinstance(item[3], str)):
            result[item[0][:200]] = (item[1][:220], item[2], item[3][:160])
    return result


def _safe(value: str, limit: int = 100) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", value).strip()[:limit]


def summarize(previous: dict | None, current: dict) -> str:
    if current["status"] != "catalog_visible":
        return (f"Travis Scout 监控状态变化：{_safe(current['status'])}。"
                "店面暂时无法可靠侦察；不会加购或下单。")
    if previous is None or previous.get("status") != "catalog_visible" or not _cards(previous):
        count = len(_cards(current))
        return (f"Travis Scout 店面侦察恢复：当前可见 {count} 个商品卡片。"
                "这不是新增上架通知，库存未核实；Scout 不加购、不结账。")
    before, after = _cards(previous), _cards(current)
    added = sorted(after.keys() - before.keys())
    removed = sorted(before.keys() - after.keys())
    updated = sorted(key for key in after.keys() & before.keys() if after[key] != before[key])
    parts = ["Travis Scout 店面变化（仅展示，库存未核实）：",
             f"新增 {len(added)}，移除 {len(removed)}，展示/链接变化 {len(updated)}。"]
    for key in added[:4]:
        parts.append("新增：" + _safe(after[key][0]))
    for key in removed[:3]:
        parts.append("移除：" + _safe(before[key][0]))
    for key in updated[:4]:
        before_card, after_card = before[key], after[key]
        label = _safe(after_card[0])
        if before_card[1] != after_card[1]:
            change = "售罄标识改变"
        elif before_card[2] != after_card[2]:
            change = "页面链接/按钮改变"
        else:
            change = "展示文字改变"
        parts.append(f"变化：{label}（{change}）")
    parts.append("请回复要关注的具体产品；确认后才制定抢购计划。Scout 不加购、不结账。")
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Travis Scout event inspector")
    parser.add_argument("--db", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("latest")
    diff = sub.add_parser("diff")
    diff.add_argument("previous", type=int)
    diff.add_argument("current", type=int)
    unseen = sub.add_parser("after")
    unseen.add_argument("previous", type=int)
    batch = sub.add_parser("batch")
    batch.add_argument("previous", type=int)
    batch.add_argument("current", type=int)
    args = parser.parse_args(argv)
    connection = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        if args.command == "latest":
            event = latest(connection)
            print(json.dumps({"id": event["id"], "status": event["status"]}))
        elif args.command == "after":
            print(json.dumps({"ids": after(connection, args.previous)}))
        elif args.command == "batch":
            ids = after(connection, args.previous)
            if not ids or args.current not in ids:
                raise ValueError("Scout batch event id not found")
            previous = _event(connection, args.previous) if args.previous else None
            messages = []
            for event_id in ids:
                current = _event(connection, event_id)
                assert current is not None
                messages.append(summarize(previous, current))
                previous = current
                if event_id == args.current:
                    break
            print("\n\n".join(messages))
        else:
            current = _event(connection, args.current)
            previous = _event(connection, args.previous)
            if current is None or (args.previous > 0 and previous is None):
                raise ValueError("Scout event id not found")
            print(summarize(previous, current))
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
