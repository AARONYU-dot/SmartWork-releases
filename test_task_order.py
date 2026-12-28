# -*- coding: utf-8 -*-
"""업무 순서(sort) 정렬·자동 재정렬·알림 순서·동기화 단위 테스트."""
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

    def test_order_mode_puts_incomplete_sorted_first_and_completed_last(self):
        out = self.sw.ordered_dashboard_items(self.rows(), "order")
        self.assertEqual([r["title"] for r in out], ["근무", "TV", "적산", "초과"])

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

    def test_compaction_promotes_lower_priority_when_middle_completed(self):
        # 1:근무(미완료), 2:적산(미완료), 3:TV(완료), 4:초과(미완료) -> 초과가 3으로 올라오고 TV는 4로 이동
        rows = [
            {"kind": "occurrence", "rid": 1, "title": "근무", "time": "08:30", "status": "미완료", "enabled": True, "sort": 1},
            {"kind": "daily", "rid": 2, "title": "적산", "time": "09:00", "status": "미완료", "enabled": True, "sort": 2},
            {"kind": "occurrence", "rid": 3, "title": "TV", "time": "08:30", "status": "완료", "enabled": True, "sort": 3, "completed_at": "2026-12-28 09:10:00"},
            {"kind": "occurrence", "rid": 4, "title": "초과", "time": "08:30", "status": "미완료", "enabled": True, "sort": 4},
        ]
        updates = self.sw.compute_compacted_sort_updates(rows)
        self.assertEqual(dict(((k, r), v) for k, r, v in updates), {
            ("occurrence", 4): 3,
            ("occurrence", 3): 4,
        })
        # 적용 후 다시 계산하면 변경 없음(멱등)
        for k, r, v in updates:
            for row in rows:
                if row["kind"] == k and row["rid"] == r:
                    row["sort"] = v
        self.assertEqual(self.sw.compute_compacted_sort_updates(rows), [])

    def test_compaction_clears_completed_daily_and_restores_on_uncomplete(self):
        rows = [
            {"kind": "occurrence", "rid": 1, "title": "근무", "time": "08:30", "status": "미완료", "enabled": True, "sort": 1},
            {"kind": "daily", "rid": 2, "title": "적산", "time": "09:00", "status": "완료", "enabled": True, "sort": 2},
            {"kind": "occurrence", "rid": 4, "title": "초과", "time": "08:30", "status": "미완료", "enabled": True, "sort": 3},
        ]
        updates = self.sw.compute_compacted_sort_updates(rows)
        self.assertEqual(dict(((k, r), v) for k, r, v in updates), {
            ("occurrence", 4): 2,
            ("daily", 2): None,
        })
        # 당일 업무 완료 취소(미완료) 시 기존 번호 뒤에 새 순위 부여
        rows[1]["status"] = "미완료"
        rows[1]["sort"] = None
        rows[2]["sort"] = 2
        undo_updates = self.sw.compute_compacted_sort_updates(rows, uncompleted_ident=("daily", 2))
        self.assertEqual(undo_updates, [("daily", 2, 3)])

    def test_compaction_clears_disabled_repeat_and_promotes_rest(self):
        rows = [
            {"kind": "occurrence", "rid": 1, "title": "근무", "time": "08:30", "status": "완료", "enabled": False, "sort": 1},
            {"kind": "daily", "rid": 2, "title": "적산", "time": "09:00", "status": "미완료", "enabled": True, "sort": 2},
            {"kind": "occurrence", "rid": 4, "title": "초과", "time": "08:30", "status": "미완료", "enabled": True, "sort": 3},
        ]
        updates = self.sw.compute_compacted_sort_updates(rows)
        self.assertEqual(dict(((k, r), v) for k, r, v in updates), {
            ("daily", 2): 1,
            ("occurrence", 4): 2,
            ("occurrence", 1): None,
        })

    def test_notification_order_puts_highest_priority_at_top(self):
        class FakeToast:
            def __init__(self, key, sort, done=False):
                self.key = key
                self.sort = sort
                self.done = done

        t1 = FakeToast("occ:1", 1, done=False)
        t2 = FakeToast("daily:2", 2, done=False)
        t3 = FakeToast("occ:4", 3, done=False)
        t_done = FakeToast("occ:3", 4, done=True)
        # 입력 순서가 섞여 있어도 위→아래는 1, 2, 3, 완료 순
        top_to_bottom = self.sw.order_notifications_top_to_bottom(
            [t3, t_done, t1, t2],
            sort_lookup=lambda t: t.sort,
            key_lookup=lambda t: t.key,
            is_done_lookup=lambda t: t.done,
        )
        self.assertEqual([t.key for t in top_to_bottom], ["occ:1", "daily:2", "occ:4", "occ:3"])
        # 위로 쌓을 때(stack_up=True)는 reversed 로 배치하므로 배열 끝(화면 맨 위)이 1번이 됨
        stack_up_layout = list(reversed(top_to_bottom))
        self.assertEqual(stack_up_layout[-1].key, "occ:1")
        self.assertEqual(stack_up_layout[0].key, "occ:3")


if __name__ == "__main__":
    unittest.main()
