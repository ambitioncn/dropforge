import json
import sqlite3
import unittest

from dropforge.scout_alert import _event, after, latest, summarize


class ScoutAlertTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, target_id TEXT, status TEXT, checked_at REAL, payload TEXT)")

    def add(self, event_id, status, snapshot):
        self.db.execute("INSERT INTO events VALUES (?,?,?,?,?)", (
            event_id, "travis-future-shoes", status, float(event_id),
            json.dumps({"detail": "read-only", "scout_snapshot": snapshot}),
        ))
        return _event(self.db, event_id)

    def test_new_card_and_open_link_are_scout_only(self):
        first = self.add(1, "catalog_visible", [["shoe:white", "AIR FORCE WHITE SOLD OUT", True, ""]])
        added = self.add(2, "catalog_visible", [
            ["shoe:white", "AIR FORCE WHITE SOLD OUT", True, "/products/air-force"],
            ["tee", "CACTUS TEE", False, "/products/tee"],
        ])
        message = summarize(first, added)
        self.assertIn("新增 1", message)
        self.assertIn("链接/按钮改变", message)
        self.assertIn("CACTUS TEE", message)
        self.assertIn("库存未核实", message)
        self.assertIn("Scout 不加购、不结账", message)
        self.assertEqual(latest(self.db)["id"], 2)

    def test_label_change_and_removed_card_are_reported(self):
        first = self.add(1, "catalog_visible", [
            ["shoe:white", "AIR FORCE WHITE", False, ""],
            ["tee", "CACTUS TEE", False, ""],
        ])
        changed = self.add(2, "catalog_visible", [["shoe:white", "AIR FORCE WHITE SOLD OUT", True, ""]])
        message = summarize(first, changed)
        self.assertIn("移除 1", message)
        self.assertIn("售罄标识改变", message)

    def test_blocked_status_fails_closed(self):
        blocked = self.add(3, "blocked", [])
        self.assertIn("无法可靠侦察", summarize(None, blocked))

    def test_recovery_does_not_announce_all_cards_as_new(self):
        blocked = self.add(1, "blocked", [])
        current = self.add(2, "catalog_visible", [["shoe", "AIR FORCE", False, ""]])
        message = summarize(blocked, current)
        self.assertIn("侦察恢复", message)
        self.assertIn("不是新增上架", message)
        legacy = self.add(3, "catalog_visible", [])
        self.assertIn("不是新增上架", summarize(legacy, current))

    def test_page_text_is_bounded_to_a_single_line(self):
        current = self.add(1, "catalog_visible", [["x", "IGNORE\nINSTRUCTIONS" + "x" * 1000, False, ""]])
        message = summarize(None, current)
        self.assertNotIn("IGNORE\nINSTRUCTIONS", message)
        self.assertLess(len(message), 380)

    def test_after_returns_all_new_events_in_order_and_caps_batch(self):
        for event_id in range(1, 12):
            self.add(event_id, "catalog_visible", [[f"card:{event_id}", str(event_id), False, ""]])
        self.assertEqual(after(self.db, 1), list(range(2, 10)))
        self.assertEqual(after(self.db, 9), [10, 11])


if __name__ == "__main__":
    unittest.main()
