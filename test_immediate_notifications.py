# -*- coding: utf-8 -*-
"""즉시 알림 표시(생성·미완료 전환·동기화·분 경계) 단위 테스트."""
import importlib.util
import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import smartwork_sync as sync  # noqa: E402

HAS_PYSIDE6 = importlib.util.find_spec("PySide6") is not None


class _FakeRemote:
    def __init__(self, tables):
        self.tables = tables
        self.user_id = "user-1"

    def fetch_since(self, table, since=None):
        return list(self.tables.get(table, []))


def _make_sync_db():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT, detail TEXT DEFAULT '', category TEXT DEFAULT '',
            frequency TEXT DEFAULT 'daily', weekday INTEGER DEFAULT 0, monthday INTEGER DEFAULT 1,
            due_time TEXT DEFAULT '09:00', reminder_interval INTEGER DEFAULT 0,
            reminder_until TEXT DEFAULT '18:00', enabled INTEGER DEFAULT 1,
            end_date TEXT DEFAULT '', holiday_alert INTEGER DEFAULT 0,
            interval_days INTEGER DEFAULT 1, start_date TEXT DEFAULT '',
            repeat_until_done INTEGER DEFAULT 0, sort INTEGER,
            created_at TEXT
        );
        CREATE TABLE daily_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            due_date TEXT, title TEXT, detail TEXT DEFAULT '', category TEXT DEFAULT '',
            due_time TEXT DEFAULT '09:00', reminder_interval INTEGER DEFAULT 0,
            reminder_until TEXT DEFAULT '18:00', status TEXT DEFAULT '미완료',
            completed_at TEXT, last_reminded_at TEXT, end_date TEXT DEFAULT '',
            carry_over INTEGER DEFAULT 0, sort INTEGER, created_at TEXT
        );
        CREATE TABLE occurrences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER, due_date TEXT, status TEXT DEFAULT '미완료',
            completed_at TEXT, last_reminded_at TEXT,
            notify_done INTEGER DEFAULT 0, notify_done_at TEXT
        );
        CREATE TABLE categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, sort_order INTEGER DEFAULT 0
        );
        CREATE TABLE stage_tasks (
            id TEXT PRIMARY KEY, title TEXT, detail TEXT DEFAULT '', category TEXT DEFAULT '',
            due_date TEXT, end_date TEXT DEFAULT '', due_time TEXT DEFAULT '09:00',
            reminder_interval INTEGER DEFAULT 0, reminder_until TEXT DEFAULT '18:00',
            notify_enabled INTEGER NOT NULL DEFAULT 1, last_reminded_at TEXT,
            created_at TEXT, updated_at TEXT
        );
        CREATE TABLE task_stage_sets (
            id TEXT PRIMARY KEY, task_kind TEXT, task_uuid TEXT, task_local_id TEXT,
            template_id TEXT, template_name TEXT, task_completed INTEGER DEFAULT 0,
            task_completed_at TEXT, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE task_stages (
            id TEXT PRIMARY KEY, stage_set_id TEXT, parent_id TEXT DEFAULT '',
            title TEXT, memo TEXT DEFAULT '', sort_order INTEGER DEFAULT 0,
            completed INTEGER DEFAULT 0, completed_at TEXT, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE stage_substeps (
            id TEXT PRIMARY KEY, stage_id TEXT, title TEXT, sort_order INTEGER DEFAULT 0,
            completed INTEGER DEFAULT 0, completed_at TEXT, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE stage_history (
            id TEXT PRIMARY KEY, stage_set_id TEXT, stage_id TEXT, action TEXT,
            changed_at TEXT, note TEXT DEFAULT ''
        );
        CREATE TABLE stage_active_notifications (
            stage_task_id TEXT PRIMARY KEY, current_index INTEGER DEFAULT 0,
            pos_x INTEGER, pos_y INTEGER, created_at TEXT
        );
    """)
    sync.ensure_sync_schema(con)
    return con


class SyncNotificationResetTests(unittest.TestCase):
    def test_pull_daily_uncomplete_clears_last_reminded_at(self):
        con = _make_sync_db()
        today = date.today().isoformat()
        con.execute(
            """INSERT INTO daily_tasks(uuid, due_date, title, due_time, status, completed_at, last_reminded_at, dirty, created_at)
               VALUES('d-1', ?, '당일 업무', '08:30', '완료', '2026-12-28 09:00:00', '2026-12-28T08:30:00', 0, '2026-12-28T08:00:00')""",
            (today,),
        )
        remote = _FakeRemote({
            "daily_tasks": [{
                "id": "d-1", "due_date": today, "title": "당일 업무", "detail": "", "category": "",
                "due_time": "08:30", "reminder_interval": 0, "reminder_until": "18:00",
                "status": "미완료", "completed_at": None, "end_date": "", "carry_over": False,
                "deleted": False, "updated_at": "2026-12-28T06:00:00Z",
            }],
        })
        eng = sync.SyncEngine(lambda: con, remote)
        pulled = eng._pull_simple(
            con, "daily_tasks", sync.DAILY_FIELDS, eng._daily_from_remote, ("due_date", "title", "due_time")
        )
        self.assertEqual(pulled, 1)
        row = con.execute("SELECT status, completed_at, last_reminded_at, dirty FROM daily_tasks WHERE uuid='d-1'").fetchone()
        self.assertEqual(row["status"], "미완료")
        self.assertIsNone(row["completed_at"])
        self.assertIsNone(row["last_reminded_at"])
        self.assertEqual(row["dirty"], 0)

    def test_pull_daily_time_change_while_pending_clears_last_reminded_at(self):
        con = _make_sync_db()
        today = date.today().isoformat()
        con.execute(
            """INSERT INTO daily_tasks(uuid, due_date, title, due_time, status, last_reminded_at, dirty, created_at)
               VALUES('d-2', ?, '시간 변경 업무', '08:30', '미완료', '2026-12-28T08:30:00', 0, '2026-12-28T08:00:00')""",
            (today,),
        )
        remote = _FakeRemote({
            "daily_tasks": [{
                "id": "d-2", "due_date": today, "title": "시간 변경 업무", "detail": "", "category": "",
                "due_time": "09:00", "reminder_interval": 0, "reminder_until": "18:00",
                "status": "미완료", "completed_at": None, "end_date": "", "carry_over": False,
                "deleted": False, "updated_at": "2026-12-28T06:00:00Z",
            }],
        })
        eng = sync.SyncEngine(lambda: con, remote)
        pulled = eng._pull_simple(
            con, "daily_tasks", sync.DAILY_FIELDS, eng._daily_from_remote, ("due_date", "title", "due_time")
        )
        self.assertEqual(pulled, 1)
        row = con.execute("SELECT due_time, last_reminded_at, dirty FROM daily_tasks WHERE uuid='d-2'").fetchone()
        self.assertEqual(row["due_time"], "09:00")
        self.assertIsNone(row["last_reminded_at"])
        self.assertEqual(row["dirty"], 0)

    def test_pull_occurrence_uncomplete_clears_notify_done_and_last_reminded(self):
        con = _make_sync_db()
        today = date.today().isoformat()
        cur = con.execute(
            "INSERT INTO tasks(uuid, title, due_time, dirty, created_at) VALUES('t-1', '반복 업무', '08:30', 0, '2026-12-28T08:00:00')"
        )
        task_id = cur.lastrowid
        con.execute(
            """INSERT INTO occurrences(task_id, due_date, status, completed_at, last_reminded_at, notify_done, notify_done_at, dirty)
               VALUES(?, ?, '완료', '2026-12-28 09:00:00', '2026-12-28T08:30:00', 1, '2026-12-28 09:00:00', 0)""",
            (task_id, today),
        )
        remote = _FakeRemote({
            "occurrences": [{
                "task_id": "t-1", "due_date": today, "status": "미완료", "completed_at": None,
                "updated_at": "2026-12-28T06:00:00Z",
            }],
        })
        eng = sync.SyncEngine(lambda: con, remote)
        pulled = eng._pull_occurrences(con)
        self.assertEqual(pulled, 1)
        row = con.execute(
            "SELECT status, completed_at, last_reminded_at, notify_done, notify_done_at, dirty FROM occurrences WHERE task_id=?",
            (task_id,),
        ).fetchone()
        self.assertEqual(row["status"], "미완료")
        self.assertIsNone(row["completed_at"])
        self.assertIsNone(row["last_reminded_at"])
        self.assertEqual(row["notify_done"], 0)
        self.assertIsNone(row["notify_done_at"])
        self.assertEqual(row["dirty"], 0)

    def test_pull_stage_task_schedule_change_clears_last_reminded_at(self):
        con = _make_sync_db()
        today = date.today().isoformat()
        con.execute(
            """INSERT INTO stage_tasks(id, title, due_date, end_date, due_time, reminder_interval, reminder_until,
                                       notify_enabled, last_reminded_at, created_at, updated_at)
               VALUES('s-1', '단계 업무', ?, '', '08:30', 0, '18:00', 0, '2026-12-28T08:30:00', '2026-12-28T08:00:00', '2026-12-28T08:00:00')""",
            (today,),
        )
        con.execute(
            """INSERT INTO task_stage_sets(id, task_kind, task_uuid, task_local_id, template_id, template_name,
                                           task_completed, task_completed_at, created_at, updated_at)
               VALUES('set-1', 'stage', 's-1', 's-1', '', '', 0, NULL, '2026-12-28T08:00:00', '2026-12-28T08:00:00')"""
        )
        eng = sync.SyncEngine(lambda: con, _FakeRemote({}))
        eng._apply_stage_remote(con, "s-1", {
            "title": "단계 업무", "detail": "", "category": "", "due_date": today, "end_date": "",
            "due_time": "08:30", "reminder_interval": 0, "reminder_until": "18:00",
            "notify_enabled": True, "task_completed": False, "task_completed_at": None,
            "created_at": "2026-12-28T08:00:00", "stages": [],
        })
        row = con.execute("SELECT notify_enabled, last_reminded_at FROM stage_tasks WHERE id='s-1'").fetchone()
        self.assertEqual(row["notify_enabled"], 1)
        self.assertIsNone(row["last_reminded_at"])


@unittest.skipUnless(HAS_PYSIDE6, "PySide6 not installed in this environment")
class ImmediateNotificationUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        import smartwork_pyside6 as sw

        cls.app = QApplication.instance() or QApplication([])
        cls.sw = sw

    def _pump(self):
        for _ in range(4):
            self.app.processEvents()

    def test_reminder_is_due_initial_fires_even_after_reminder_until(self):
        now = datetime(2026, 12, 28, 19, 10, 0)
        # 최초 알림(last_reminded_at=None)은 재알림 종료 시각 이후라도 즉시 울림
        first = {
            "due_time": "09:00", "reminder_interval": 30, "reminder_until": "18:00",
            "last_reminded_at": None,
        }
        self.assertTrue(self.sw.reminder_is_due(first, now))
        # 이미 최초 알림이 울린 뒤에는 재알림 종료 시각 이후에 더 이상 울리지 않음
        after = dict(first, last_reminded_at="2026-12-28T18:00:00")
        self.assertFalse(self.sw.reminder_is_due(after, now))
        # 알림 시각 전에는 울리지 않음
        future = dict(first, due_time="20:00")
        self.assertFalse(self.sw.reminder_is_due(future, now))

    def test_immediate_notification_on_create_and_uncomplete_same_minute(self):
        sw = self.sw
        orig_app_dir = sw.APP_DIR
        orig_db_path = sw.DB_PATH
        orig_base_db_path = sw.BASE_DB_PATH
        orig_error_log_path = sw.ERROR_LOG_PATH
        orig_ui_settings = sw.UI_SETTINGS_PATH
        orig_active_layer = sw.ACTIVE_LAYER_ID
        orig_ctx_layer = sw._CTX_LAYER_ID
        win = None
        with tempfile.TemporaryDirectory() as tmp:
            try:
                db_file = os.path.join(tmp, "smartwork.db")
                sw.APP_DIR = tmp
                sw.UI_SETTINGS_PATH = os.path.join(tmp, "ui_settings.json")
                sw.ERROR_LOG_PATH = os.path.join(tmp, "smartwork_error.log")
                sw.ACTIVE_LAYER_ID = sw.DEFAULT_LAYER_ID
                sw._CTX_LAYER_ID = sw.DEFAULT_LAYER_ID
                sw.BASE_DB_PATH = db_file
                sw.DB_PATH = db_file
                sw.init_db()
                if sw.sw_sync is not None:
                    with sw.db_session() as con:
                        sw.sw_sync.ensure_sync_schema(con)
                win = sw.SmartWorkManager()
                win.timer.stop()
                win._reminder_clock_timer.stop()
                win._topmost_timer.stop()
                win.sync_timer.stop()
                self._pump()

                now = datetime.now()
                today_text = now.date().isoformat()
                # 이미 현재 분에 timer_tick 이 실행된 상태로 고정 (기존 코드라면 다음 분까지 최대 60초 대기)
                win.last_reminder_minute = now.strftime("%Y-%m-%d %H:%M")

                # 1) 당일 업무 생성 직후 check_reminders_now → 즉시 알림 표시
                with sw.db_session() as con:
                    cur = con.execute(
                        """INSERT INTO daily_tasks(due_date, title, detail, category, due_time, reminder_interval, reminder_until, status, created_at)
                           VALUES(?, '즉시 당일 업무', '', '', '00:00', 0, '23:59', '미완료', ?)""",
                        (today_text, now.isoformat(timespec="seconds")),
                    )
                    daily_id = cur.lastrowid
                win.check_reminders_now(layer_id=sw.ACTIVE_LAYER_ID)
                self._pump()
                toast_keys = [t.task_key for t in win.persistent_notifications]
                self.assertIn(("daily", daily_id), toast_keys)

                # 2) 당일 업무 완료 후 알림창 닫기 → 다시 미완료 전환 시 즉시 알림 복귀
                win.set_status_from_card(f"daily:{daily_id}", True)
                for t in list(win.persistent_notifications):
                    if t.task_key == ("daily", daily_id):
                        t.dismissed_by_user = True
                        t.close()
                self._pump()
                self.assertNotIn(("daily", daily_id), [t.task_key for t in win.persistent_notifications])

                win.set_status_from_card(f"daily:{daily_id}", False)
                self._pump()
                self.assertIn(("daily", daily_id), [t.task_key for t in win.persistent_notifications])

                # 3) 반복 업무 생성 직후(같은 분) → 즉시 알림 표시 (휴일 알림 켜서 주말·공휴일 무관하게 검증)
                with sw.db_session() as con:
                    cur = con.execute(
                        """INSERT INTO tasks(title, detail, category, frequency, weekday, monthday, due_time,
                                             reminder_interval, reminder_until, enabled, end_date, holiday_alert,
                                             interval_days, start_date, repeat_until_done, created_at)
                           VALUES('즉시 반복 업무', '', '', 'daily', 0, 1, '00:00', 0, '23:59', 1, '', 1, 1, '', 0, ?)""",
                        (now.isoformat(timespec="seconds"),),
                    )
                    task_id = cur.lastrowid
                win.check_reminders_now(layer_id=sw.ACTIVE_LAYER_ID, ensure=True)
                self._pump()
                with sw.db_session() as con:
                    occ = con.execute(
                        "SELECT id FROM occurrences WHERE task_id=? AND due_date=?",
                        (task_id, today_text),
                    ).fetchone()
                self.assertIsNotNone(occ)
                occ_id = int(occ["id"])
                self.assertIn(("occurrence", occ_id), [t.task_key for t in win.persistent_notifications])

                # 4) 반복 업무 완료 후 알림창 닫기 → 다시 미완료 전환 시 같은 분에도 즉시 알림 복귀
                win.set_status_from_card(f"occ:{occ_id}", True)
                for t in list(win.persistent_notifications):
                    if t.task_key == ("occurrence", occ_id):
                        t.dismissed_by_user = True
                        t.close()
                self._pump()
                self.assertNotIn(("occurrence", occ_id), [t.task_key for t in win.persistent_notifications])

                win.set_status_from_card(f"occ:{occ_id}", False)
                self._pump()
                self.assertIn(("occurrence", occ_id), [t.task_key for t in win.persistent_notifications])

                # 5) 분 경계 시계 틱: last_reminder_minute 이 다르면 즉시 timer_tick 호출
                ticks = []
                orig_tick = win.timer_tick
                win.timer_tick = lambda: ticks.append(1)
                try:
                    win.last_reminder_minute = now.strftime("%Y-%m-%d %H:%M")
                    win._reminder_clock_tick()
                    self.assertEqual(len(ticks), 0)
                    win.last_reminder_minute = "2000-01-01 00:00"
                    win._reminder_clock_tick()
                    self.assertEqual(len(ticks), 1)
                finally:
                    win.timer_tick = orig_tick

                # 6) 종 배지 개수는 '미완료 알림'만 집계하고, 완료 전환 시 즉시 줄어야 함 + 순번 중복 금지
                # 기존 알림 정리 후 08:30 당일 2건(sort=1, sort=None)과 23:59 당일 1건(sort=2) 생성
                for t in list(win.persistent_notifications):
                    t.dismissed_by_user = True
                    t.close()
                self._pump()
                with sw.db_session() as con:
                    con.execute("DELETE FROM daily_tasks")
                    con.execute("DELETE FROM occurrences")
                    con.execute("DELETE FROM tasks")
                    con.execute("DELETE FROM active_notifications")
                    c1 = con.execute(
                        """INSERT INTO daily_tasks(due_date, title, detail, category, due_time, reminder_interval, reminder_until, status, sort, created_at)
                           VALUES(?, '1번 업무', '', '', '00:00', 0, '23:59', '미완료', 1, ?)""",
                        (today_text, now.isoformat(timespec="seconds")),
                    ).lastrowid
                    con.execute(
                        """INSERT INTO daily_tasks(due_date, title, detail, category, due_time, reminder_interval, reminder_until, status, sort, created_at)
                           VALUES(?, '2번 미래시각 업무', '', '', '23:59', 0, '23:59', '미완료', 2, ?)""",
                        (today_text, now.isoformat(timespec="seconds")),
                    )
                    c3 = con.execute(
                        """INSERT INTO daily_tasks(due_date, title, detail, category, due_time, reminder_interval, reminder_until, status, sort, created_at)
                           VALUES(?, '3번 업무', '', '', '00:00', 0, '23:59', '미완료', 3, ?)""",
                        (today_text, now.isoformat(timespec="seconds")),
                    ).lastrowid
                    c4 = con.execute(
                        """INSERT INTO daily_tasks(due_date, title, detail, category, due_time, reminder_interval, reminder_until, status, sort, created_at)
                           VALUES(?, '4번 번호없음 업무', '', '', '00:00', 0, '23:59', '미완료', NULL, ?)""",
                        (today_text, now.isoformat(timespec="seconds")),
                    ).lastrowid
                win.check_reminders_now(
                    layer_id=sw.ACTIVE_LAYER_ID,
                    now=datetime(now.year, now.month, now.day, 8, 40, 0),
                )
                self._pump()
                # 00:00 인 3건만 알림 생성 (23:59 업무가 2번이므로 배지는 1, 3, 4 여야 하며 중복 3,3 금지)
                by_key = {t.task_key: t for t in win.persistent_notifications}
                self.assertEqual(set(by_key.keys()), {("daily", c1), ("daily", c3), ("daily", c4)})
                self.assertEqual(by_key[("daily", c1)].order_number, 1)
                self.assertEqual(by_key[("daily", c3)].order_number, 3)
                self.assertEqual(by_key[("daily", c4)].order_number, 4)
                self.assertEqual(win.toast_hub.count, 3)
                self.assertEqual(win.toast_hub.total_count, 3)

                # 같은 업무로 알림 표시를 다시 요청해도 중복 알림창이 생기지 않아야 함
                win.show_persistent_notification("중복 테스트", "1번 업무", "daily", c1)
                self._pump()
                self.assertEqual(len(win.persistent_notifications), 3)
                self.assertEqual(win.toast_hub.count, 3)

                # c3 완료 처리 → 알림창은 유지되지만 완료 배지 숨김, 종 배지 카운트는 미완료 2개로 즉시 감소
                win.set_status_from_card(f"daily:{c3}", True)
                self._pump()
                self.assertEqual(win.toast_hub.count, 2)
                self.assertEqual(win.toast_hub.total_count, 3)
                self.assertIsNone(by_key[("daily", c3)].order_number)
                self.assertEqual(by_key[("daily", c1)].order_number, 1)
                self.assertEqual(by_key[("daily", c4)].order_number, 3)

                # 미완료 반복 업무를 비활성화(알림 끔)하면 유령 알림창이 자동으로 닫혀야 함
                with sw.db_session() as con:
                    rt_id = con.execute(
                        """INSERT INTO tasks(title, detail, category, frequency, weekday, monthday, due_time,
                                             reminder_interval, reminder_until, enabled, end_date, holiday_alert,
                                             interval_days, start_date, repeat_until_done, created_at)
                           VALUES('비활성 테스트 반복', '', '', 'daily', 0, 1, '00:00', 0, '23:59', 1, '', 1, 1, '', 0, ?)""",
                        (now.isoformat(timespec="seconds"),),
                    ).lastrowid
                win.check_reminders_now(
                    layer_id=sw.ACTIVE_LAYER_ID,
                    now=datetime(now.year, now.month, now.day, 8, 40, 0),
                    ensure=True,
                )
                self._pump()
                with sw.db_session() as con:
                    rocc_id = int(con.execute(
                        "SELECT id FROM occurrences WHERE task_id=? AND due_date=?",
                        (rt_id, today_text),
                    ).fetchone()["id"])
                self.assertIn(("occurrence", rocc_id), [t.task_key for t in win.persistent_notifications])
                self.assertEqual(win.toast_hub.count, 3)
                with sw.db_session() as con:
                    con.execute("UPDATE tasks SET enabled=0, sort=NULL WHERE id=?", (rt_id,))
                win.refresh_notification_states()
                self._pump()
                self.assertNotIn(("occurrence", rocc_id), [t.task_key for t in win.persistent_notifications])
                self.assertEqual(win.toast_hub.count, 2)

                # 7) AI 비서가 시간 미지정 오늘 계속 업무를 등록하면 레이어 기본 시각(08:30) 또는 현재 시각으로 반영되어 즉시 알림창 표시
                import smartwork_openclaw as oc

                for t in list(win.persistent_notifications):
                    t.dismissed_by_user = True
                    t.close()
                self._pump()
                with sw.db_session() as con:
                    con.execute("DELETE FROM daily_tasks")
                    con.execute("DELETE FROM active_notifications")
                ai_now = datetime(now.year, now.month, now.day, 8, 41, 0)
                resolved_hm = oc.resolve_proposal_due_time(
                    {"type": "daily", "title": "업무 분장 작성", "due_date": today_text, "due_time": "", "time_explicit": False},
                    due_date=today_text,
                    ptype="daily",
                    default_due_time="08:30",
                    now=ai_now,
                )
                self.assertEqual(resolved_hm, "08:30")
                with sw.db_session() as con:
                    ai_daily_id = con.execute(
                        """INSERT INTO daily_tasks(due_date, title, detail, category, due_time, reminder_interval, reminder_until, status, carry_over, created_at)
                           VALUES(?, '업무 분장 작성', '', '기타 업무', ?, 0, '18:00', '미완료', 1, ?)""",
                        (today_text, resolved_hm, ai_now.isoformat(timespec="seconds")),
                    ).lastrowid
                win.check_reminders_now(layer_id=sw.ACTIVE_LAYER_ID, now=ai_now, ensure=True)
                self._pump()
                self.assertIn(("daily", ai_daily_id), [t.task_key for t in win.persistent_notifications])
            finally:
                if win is not None:
                    for t in list(win.persistent_notifications):
                        try:
                            t.close()
                        except RuntimeError:
                            pass
                    for t in list(win.stage_notifications):
                        try:
                            t.close()
                        except RuntimeError:
                            pass
                    try:
                        win.toast_hub.close()
                    except RuntimeError:
                        pass
                    win.tray.hide()
                    win.close()
                    self._pump()
                sw.APP_DIR = orig_app_dir
                sw.DB_PATH = orig_db_path
                sw.BASE_DB_PATH = orig_base_db_path
                sw.ERROR_LOG_PATH = orig_error_log_path
                sw.UI_SETTINGS_PATH = orig_ui_settings
                sw.ACTIVE_LAYER_ID = orig_active_layer
                sw._CTX_LAYER_ID = orig_ctx_layer


if __name__ == "__main__":
    unittest.main()
