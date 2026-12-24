# -*- coding: utf-8 -*-
"""업무 순서(sort) 정렬·동기화 단위 테스트 (1.4.8)."""
import os
import sqlite3
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import smartwork_sync as sync  # noqa: E402


class TaskOrderTests(unittest.TestCase):
    def test_sync_fields_include_sort(self):
        self.assertIn("sort", sync.TASK_FIELDS)
        self.assertIn("sort", sync.DAILY_FIELDS)

    def test_task_remote_roundtrip_keeps_sort(self):
        remote = sync.SyncEngine._task_to_remote({
            "uuid": "u1", "title": "업무", "detail": "", "category": "", "frequency": "daily",
            "weekday": 0, "monthday": 1, "due_time": "08:30", "reminder_interval": 0,
            "reminder_until": "18:00", "enabled": 1, "end_date": "", "holiday_alert": 0,
            "interval_days": 1, "start_date": "", "repeat_until_done": 0, "sort": 3,
            "created_at": "2026-12-24T00:00:00",
        })
        self.assertEqual(remote["sort"], 3)
        back = sync.SyncEngine._task_from_remote(remote)
        self.assertEqual(back["sort"], 3)
        remote.pop("sort")
        self.assertIsNone(sync.SyncEngine._task_from_remote(remote)["sort"])

    def test_daily_remote_roundtrip_keeps_sort(self):
        remote = sync.SyncEngine._daily_to_remote({
            "uuid": "d1", "due_date": "2026-12-24", "title": "당일", "detail": "", "category": "",
            "due_time": "09:00", "reminder_interval": 0, "reminder_until": "18:00", "status": "미완료",
            "completed_at": None, "end_date": "", "carry_over": 0, "sort": 2, "created_at": "2026-12-24T00:00:00",
        })
        self.assertEqual(remote["sort"], 2)
        self.assertEqual(sync.SyncEngine._daily_from_remote(remote)["sort"], 2)

    def test_ensure_sync_schema_adds_sort_columns(self):
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.executescript("""
            CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, created_at TEXT, end_date TEXT DEFAULT '', holiday_alert INTEGER DEFAULT 0);
            CREATE TABLE daily_tasks (id INTEGER PRIMARY KEY, title TEXT, due_date TEXT, created_at TEXT, end_date TEXT DEFAULT '', carry_over INTEGER DEFAULT 0);
            CREATE TABLE occurrences (id INTEGER PRIMARY KEY, status TEXT, completed_at TEXT, last_reminded_at TEXT, notify_done INTEGER DEFAULT 0, notify_done_at TEXT);
            CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT, sort_order INTEGER DEFAULT 0);
        """)
        sync.ensure_sync_schema(con)
        task_cols = {r["name"] for r in con.execute("PRAGMA table_info(tasks)")}
        daily_cols = {r["name"] for r in con.execute("PRAGMA table_info(daily_tasks)")}
        self.assertIn("sort", task_cols)
        self.assertIn("sort", daily_cols)


class OrderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import smartwork_pyside6 as sw
        cls.sw = sw

    def rows(self):
        return [
            {"title": "적산", "time": "09:00", "status": "미완료", "sort": None, "category": "용역"},
            {"title": "TV", "time": "08:30", "status": "미완료", "sort": 3, "category": "서무"},
            {"title": "근무", "time": "08:30", "status": "미완료", "sort": 1, "category": "서무"},
            {"title": "초과", "time": "08:30", "status": "완료", "sort": 2, "category": "기타"},
        ]

    def test_order_mode_uses_sort_then_legacy_for_unsorted(self):
        out = self.sw.ordered_dashboard_items(self.rows(), "order")
        self.assertEqual([r["title"] for r in out], ["근무", "초과", "TV", "적산"])

    def test_no_sort_falls_back_to_legacy(self):
        rows = self.rows()
        for r in rows:
            r["sort"] = None
        out = self.sw.ordered_dashboard_items(rows, "order")
        self.assertEqual([r["title"] for r in out], ["TV", "근무", "적산", "초과"])

    def test_time_mode_is_legacy(self):
        out = self.sw.ordered_dashboard_items(self.rows(), "time")
        self.assertEqual([r["title"] for r in out], ["TV", "근무", "적산", "초과"])

    def test_sort_number_helper(self):
        self.assertEqual(self.sw.sort_number("4"), 4)
        self.assertEqual(self.sw.sort_number(2), 2)
        self.assertIsNone(self.sw.sort_number(None))
        self.assertIsNone(self.sw.sort_number(""))
        self.assertIsNone(self.sw.sort_number("abc"))


if __name__ == "__main__":
    unittest.main()
