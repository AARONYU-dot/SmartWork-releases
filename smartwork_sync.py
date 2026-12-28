# -*- coding: utf-8 -*-
"""SmartWork 온라인 동기화 (SmartWork API).

PC 프로그램의 로컬 SQLite 와 SmartWork 서버 사이에서 업무를 양방향으로 맞춥니다.
표준 라이브러리만 사용하며 Qt 에 의존하지 않습니다. smartwork_pyside6.py 와 같은 폴더에 두세요.

동기화 규칙
 - 로컬 DB 는 계속 원본처럼 동작합니다(인터넷이 없어도 알림/등록/수정 가능).
 - 로컬에서 바뀐 행은 SQLite 트리거가 dirty=1 로 표시하고, 동기화할 때 서버로 올립니다.
 - 서버에서 바뀐 행(웹에서 수정 등)은 updated_at 기준으로 내려받아 로컬에 반영합니다.
 - 같은 행을 양쪽에서 동시에 고쳤다면 로컬 변경이 우선합니다(다음 동기화 때 서버에 반영).
 - 삭제는 서버에 deleted=true 로 전달하고, 서버에서 삭제된 행은 로컬에서도 삭제합니다.
"""
import hashlib
import json
import os
import re
import time
import uuid as uuid_lib
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta


class SyncError(Exception):
    """네트워크/서버 오류 등 일반적인 동기화 실패."""


class SyncAuthError(SyncError):
    """로그인이 필요하거나 세션이 만료된 경우."""


TASK_FIELDS = ["title", "detail", "category", "frequency", "weekday", "monthday", "due_time",
               "reminder_interval", "reminder_until", "enabled", "end_date", "holiday_alert",
               "interval_days", "start_date", "repeat_until_done", "sort"]
DAILY_FIELDS = ["due_date", "title", "detail", "category", "due_time", "reminder_interval",
                "reminder_until", "status", "completed_at", "end_date", "carry_over", "sort"]
OCC_FIELDS = ["status", "completed_at"]
MEMO_FIELDS = ["title", "body", "pinned", "edited_at"]


# ───────────────────────── 시간 변환 ─────────────────────────
_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}(?::?\d{2})?)?$")


def parse_ts(text):
    """서버가 주는 다양한 ISO 시각 문자열(소수 자릿수/시간대 표기 제각각)을 안전하게 읽습니다."""
    m = _TS_RE.match(str(text).strip())
    if not m:
        raise ValueError(f"시각 형식을 읽을 수 없습니다: {text!r}")
    frac = (m.group(3) or "")[:6].ljust(6, "0")
    tz_text = m.group(4)
    if tz_text in (None, "Z"):
        tz = timezone.utc
    else:
        sign = 1 if tz_text[0] == "+" else -1
        digits = tz_text[1:].replace(":", "")
        hours = int(digits[:2])
        minutes = int(digits[2:4]) if len(digits) >= 4 else 0
        tz = timezone(sign * timedelta(hours=hours, minutes=minutes))
    base = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S")
    return base.replace(microsecond=int(frac), tzinfo=tz)


def remote_to_local_ts(text):
    """서버 시각 → 이 PC의 로컬 시각(시간대 없는 'YYYY-MM-DDTHH:MM:SS')."""
    if not text:
        return None
    try:
        return parse_ts(text).astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
    except (ValueError, OSError, OverflowError):
        return None


def local_to_remote_ts(text):
    """이 PC의 로컬 시각 → 서버로 보낼 UTC ISO 문자열."""
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text))
        return dt.astimezone(timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def _text(value, default=""):
    return default if value is None else str(value)


def _opt_int(value):
    """업무 순서 번호처럼 비어 있을 수 있는 정수(없으면 None)."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default



# ───────────────────────── 단계별 업무 (stage_tasks) 동기화 도우미 ─────────────────────────
# 단계별 업무는 '업무 + 단계 + 소단계'를 한 덩어리(JSON 한 건)로 서버에 올립니다.
# 별도 dirty 표시 대신, 마지막으로 서버와 맞춘 내용의 지문값(sync_meta 'stagehash:<id>')과
# 지금 내용의 지문값을 비교해서 '이 PC에서 바뀐 것'을 찾습니다. (기존 DB/트리거는 건드리지 않음)
STAGE_PREFIX = "stagehash:"
_STAGE_TABLES = ("stage_tasks", "task_stage_sets", "task_stages", "stage_substeps")


def _has_stage_tables(con):
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    return all(t in names for t in _STAGE_TABLES)


def _has_memo_table(con):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memo'").fetchone())


def _bool(value):
    return not (value in (None, False, 0, "0", "", "false", "False"))


def _hm(value, default):
    text = str(value or "")
    return text[:5] if len(text) >= 5 and text[:2].isdigit() and text[2:3] == ":" else default


def _stamp(value):
    return str(value) if value else None


def stage_snapshot(con, task_id):
    """로컬 단계별 업무 한 건을 서버에 올릴 모양(dict)으로. 없으면 None."""
    row = con.execute("SELECT * FROM stage_tasks WHERE id=?", (str(task_id),)).fetchone()
    if row is None:
        return None
    sset = con.execute("SELECT * FROM task_stage_sets WHERE task_kind='stage' AND task_uuid=?",
                       (str(task_id),)).fetchone()
    stages = []
    has_files = bool(con.execute("SELECT 1 FROM sqlite_master WHERE name='stage_attachments'").fetchone())
    if sset is not None:
        for s in con.execute("SELECT * FROM task_stages WHERE stage_set_id=? ORDER BY sort_order, rowid",
                             (str(sset["id"]),)).fetchall():
            subs = [{"id": str(x["id"]), "title": _text(x["title"]), "completed": bool(x["completed"])}
                    for x in con.execute("SELECT * FROM stage_substeps WHERE stage_id=? ORDER BY sort_order, rowid",
                                         (str(s["id"]),)).fetchall()]
            files = []
            if has_files:
                files = [_text(x["file_name"]) for x in con.execute(
                    "SELECT file_name FROM stage_attachments WHERE stage_id=? ORDER BY created_at, rowid",
                    (str(s["id"]),)).fetchall()]
            stages.append({"id": str(s["id"]), "title": _text(s["title"]), "memo": _text(s["memo"]),
                           "completed": bool(s["completed"]), "completed_at": _stamp(s["completed_at"]),
                           "substeps": subs, "files": files})
    return {
        "title": _text(row["title"]), "detail": _text(row["detail"]), "category": _text(row["category"]),
        "due_date": _text(row["due_date"]), "end_date": _text(row["end_date"]),
        "due_time": _hm(row["due_time"], "09:00"), "reminder_interval": _int(row["reminder_interval"], 0),
        "reminder_until": _hm(row["reminder_until"], "18:00"), "notify_enabled": bool(row["notify_enabled"]),
        "task_completed": bool(sset["task_completed"]) if sset is not None else False,
        "task_completed_at": _stamp(sset["task_completed_at"]) if sset is not None else None,
        "created_at": _stamp(row["created_at"]), "stages": stages,
    }


def normalize_stage_remote(r):
    """서버/웹에서 온 값을 stage_snapshot 과 같은 모양으로 정리합니다(웹에서 만든 값의 자료형 차이 흡수)."""
    stages = []
    for st in (r.get("stages") or []):
        if not isinstance(st, dict):
            continue
        subs = []
        for sub in (st.get("substeps") or []):
            if isinstance(sub, dict) and str(sub.get("title") or "").strip():
                subs.append({"id": _text(sub.get("id")) or str(uuid_lib.uuid4()), "title": _text(sub.get("title")).strip(),
                             "completed": _bool(sub.get("completed"))})
        files = [str(f) for f in (st.get("files") or []) if isinstance(f, (str, int, float))]
        stages.append({"id": _text(st.get("id")) or str(uuid_lib.uuid4()), "title": _text(st.get("title")).strip(),
                       "memo": _text(st.get("memo")).strip(), "completed": _bool(st.get("completed")),
                       "completed_at": _stamp(st.get("completed_at")) if _bool(st.get("completed")) else None,
                       "substeps": subs, "files": files})
    done = _bool(r.get("task_completed"))
    return {
        "title": _text(r.get("title")).strip() or "(제목 없음)", "detail": _text(r.get("detail")),
        "category": _text(r.get("category")), "due_date": _text(r.get("due_date")) or datetime.now().strftime("%Y-%m-%d"),
        "end_date": _text(r.get("end_date")), "due_time": _hm(r.get("due_time"), "09:00"),
        "reminder_interval": max(0, _int(r.get("reminder_interval"), 0)),
        "reminder_until": _hm(r.get("reminder_until"), "18:00"),
        "notify_enabled": True if r.get("notify_enabled") is None else _bool(r.get("notify_enabled")),
        "task_completed": done, "task_completed_at": _stamp(r.get("task_completed_at")) if done else None,
        "created_at": _stamp(r.get("created_at")), "stages": stages,
    }


def _digest(snap, with_files=True):
    data = json.loads(json.dumps(snap, ensure_ascii=False))
    if not with_files:
        for st in data.get("stages", []):
            st.pop("files", None)
    data.pop("created_at", None)
    return hashlib.sha1(json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def stage_pending(con):
    """이 PC에서 바뀌어 아직 서버에 못 올린 단계별 업무가 있는지."""
    if not _has_stage_tables(con):
        return False
    seen = set()
    for row in con.execute("SELECT id FROM stage_tasks").fetchall():
        tid = str(row["id"] if hasattr(row, "keys") else row[0])
        seen.add(tid)
        snap = stage_snapshot(con, tid)
        if snap is not None and meta_get(con, STAGE_PREFIX + tid) != _digest(snap):
            return True
    for row in con.execute("SELECT key FROM sync_meta WHERE key LIKE ?", (STAGE_PREFIX + "%",)).fetchall():
        if str(row[0])[len(STAGE_PREFIX):] not in seen:
            return True      # 이 PC에서 지운 업무: 서버에 삭제 전달 필요
    return False


# ───────────────────────── 로컬 DB 준비 ─────────────────────────
def ensure_sync_schema(con):
    """동기화에 필요한 열 / 표 / 트리거를 만듭니다. 여러 번 실행해도 안전합니다."""
    def columns(table):
        return {row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}

    if "uuid" not in columns("tasks"):
        con.execute("ALTER TABLE tasks ADD COLUMN uuid TEXT")
    if "dirty" not in columns("tasks"):
        con.execute("ALTER TABLE tasks ADD COLUMN dirty INTEGER NOT NULL DEFAULT 1")
    if "uuid" not in columns("daily_tasks"):
        con.execute("ALTER TABLE daily_tasks ADD COLUMN uuid TEXT")
    if "dirty" not in columns("daily_tasks"):
        con.execute("ALTER TABLE daily_tasks ADD COLUMN dirty INTEGER NOT NULL DEFAULT 1")
    if "sort" not in columns("tasks"):
        con.execute("ALTER TABLE tasks ADD COLUMN sort INTEGER")   # 업무 순서 번호(웹/PWA와 공유)
    if "sort" not in columns("daily_tasks"):
        con.execute("ALTER TABLE daily_tasks ADD COLUMN sort INTEGER")
    if "dirty" not in columns("occurrences"):
        # 회차는 '완료 상태가 바뀐 것'만 올립니다. 새로 만들어진 회차(dirty=0)는 서버로 보내지 않습니다.
        con.execute("ALTER TABLE occurrences ADD COLUMN dirty INTEGER NOT NULL DEFAULT 0")

    has_categories = bool(con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='categories'").fetchone())
    if has_categories and "dirty" not in columns("categories"):
        # 분류 선택 목록도 동기화: 기존 분류는 모두 '올릴 데이터'(dirty=1)로 시작
        con.execute("ALTER TABLE categories ADD COLUMN dirty INTEGER NOT NULL DEFAULT 1")

    con.execute("CREATE TABLE IF NOT EXISTS sync_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS sync_deletes (tbl TEXT NOT NULL, uuid TEXT NOT NULL, PRIMARY KEY (tbl, uuid))")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS tasks_uuid_idx ON tasks(uuid) WHERE uuid IS NOT NULL")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS daily_tasks_uuid_idx ON daily_tasks(uuid) WHERE uuid IS NOT NULL")

    for table, fields in (("tasks", TASK_FIELDS), ("daily_tasks", DAILY_FIELDS)):
        con.execute(f"DROP TRIGGER IF EXISTS {table}_sync_upd")
        con.execute(f"""CREATE TRIGGER {table}_sync_upd AFTER UPDATE OF {", ".join(fields)} ON {table}
            WHEN OLD.dirty = 0 AND NEW.dirty = 0
            BEGIN UPDATE {table} SET dirty = 1 WHERE id = NEW.id; END""")
        con.execute(f"DROP TRIGGER IF EXISTS {table}_sync_del")
        con.execute(f"""CREATE TRIGGER {table}_sync_del AFTER DELETE ON {table}
            WHEN OLD.uuid IS NOT NULL
            BEGIN INSERT OR REPLACE INTO sync_deletes(tbl, uuid) VALUES('{table}', OLD.uuid); END""")
    if has_categories:
        con.execute("DROP TRIGGER IF EXISTS categories_sync_upd")
        con.execute("""CREATE TRIGGER categories_sync_upd AFTER UPDATE OF name, sort_order ON categories
            WHEN OLD.dirty = 0 AND NEW.dirty = 0
            BEGIN UPDATE categories SET dirty = 1 WHERE id = NEW.id; END""")
        con.execute("DROP TRIGGER IF EXISTS categories_sync_rename")
        con.execute("""CREATE TRIGGER categories_sync_rename AFTER UPDATE OF name ON categories
            WHEN OLD.name <> NEW.name
            BEGIN INSERT OR REPLACE INTO sync_deletes(tbl, uuid) VALUES('categories', OLD.name); END""")
        con.execute("DROP TRIGGER IF EXISTS categories_sync_del")
        con.execute("""CREATE TRIGGER categories_sync_del AFTER DELETE ON categories
            BEGIN INSERT OR REPLACE INTO sync_deletes(tbl, uuid) VALUES('categories', OLD.name); END""")
    con.execute("DROP TRIGGER IF EXISTS occurrences_sync_upd")
    con.execute("""CREATE TRIGGER occurrences_sync_upd AFTER UPDATE OF status, completed_at ON occurrences
        WHEN OLD.dirty = 0 AND NEW.dirty = 0
        BEGIN UPDATE occurrences SET dirty = 1 WHERE id = NEW.id; END""")

    # 메모(memo): 로컬에서 고치면 dirty=1, 지우면 sync_deletes 로 서버에 삭제를 전달합니다.
    if _has_memo_table(con):
        con.execute("DROP TRIGGER IF EXISTS memo_sync_upd")
        con.execute("""CREATE TRIGGER memo_sync_upd AFTER UPDATE OF title, body, pinned, edited_at ON memo
            WHEN OLD.dirty = 0 AND NEW.dirty = 0
            BEGIN UPDATE memo SET dirty = 1 WHERE id = NEW.id; END""")
        con.execute("DROP TRIGGER IF EXISTS memo_sync_del")
        con.execute("""CREATE TRIGGER memo_sync_del AFTER DELETE ON memo
            BEGIN INSERT OR REPLACE INTO sync_deletes(tbl, uuid) VALUES('memo', OLD.id); END""")

    # 처음 한 번: 종료일/휴일 알림 설정이 있는 기존 업무를 서버에 올리도록 표시
    if meta_get(con, "ext_fields_done") != "1":
        con.execute("UPDATE tasks SET dirty=1 WHERE COALESCE(end_date,'')<>'' OR holiday_alert=1")
        con.execute("UPDATE daily_tasks SET dirty=1 WHERE COALESCE(end_date,'')<>''")
        meta_set(con, "ext_fields_done", "1")

    # 처음 한 번: '계속 업무' 설정을 서버에 올리도록 표시 (이미 올라간 당일 업무에는 이 값이 없음)
    if meta_get(con, "carry_fields_done") != "1":
        con.execute("UPDATE daily_tasks SET dirty=1 WHERE carry_over=1")
        meta_set(con, "carry_fields_done", "1")

    # 처음 한 번: 기존 완료 이력을 서버에 올리도록 표시
    if meta_get(con, "occ_baseline_done") != "1":
        con.execute("UPDATE occurrences SET dirty = 1 WHERE status = '완료'")
        meta_set(con, "occ_baseline_done", "1")


def meta_get(con, key, default=None):
    row = con.execute("SELECT value FROM sync_meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def meta_set(con, key, value):
    if value is None:
        con.execute("DELETE FROM sync_meta WHERE key=?", (key,))
    else:
        con.execute("INSERT OR REPLACE INTO sync_meta(key, value) VALUES(?, ?)", (key, str(value)))


def has_pending_changes(con):
    """서버로 올릴 변경이 있는지(가벼운 검사)."""
    for sql in ("SELECT 1 FROM tasks WHERE dirty=1 LIMIT 1",
                "SELECT 1 FROM daily_tasks WHERE dirty=1 LIMIT 1",
                "SELECT 1 FROM occurrences WHERE dirty=1 LIMIT 1",
                "SELECT 1 FROM sync_deletes LIMIT 1"):
        if con.execute(sql).fetchone():
            return True
    try:
        if con.execute("SELECT 1 FROM categories WHERE dirty=1 LIMIT 1").fetchone():
            return True
    except Exception:
        pass
    try:
        if stage_pending(con):
            return True
    except Exception:
        pass
    try:
        if con.execute("SELECT 1 FROM memo WHERE dirty=1 LIMIT 1").fetchone():
            return True
    except Exception:
        pass
    return False


def reset_for_new_account(con):
    """다른 계정으로 로그인할 때: 이 PC의 모든 데이터를 '새 계정에 올릴 데이터'로 표시합니다."""
    con.execute("UPDATE tasks SET uuid=NULL, dirty=1")
    con.execute("UPDATE daily_tasks SET uuid=NULL, dirty=1")
    con.execute("UPDATE occurrences SET dirty = CASE WHEN status='완료' THEN 1 ELSE 0 END")
    try:
        con.execute("UPDATE categories SET dirty=1")
    except Exception:
        pass
    try:
        con.execute("UPDATE memo SET dirty=1")
    except Exception:
        pass
    con.execute("DELETE FROM sync_deletes")
    con.execute("DELETE FROM sync_meta WHERE key LIKE 'cursor:%' OR key='sync_user' OR key LIKE 'stagehash:%'")


def wipe_local_data(con):
    """다른 계정으로 바꿀 때: 이 PC의 업무 데이터를 모두 비워 이전 계정 데이터가 섞이지 않게 합니다.
    (호출 전에 DB 파일을 백업해 두세요. 새 계정의 데이터는 다음 동기화 때 서버에서 내려받습니다.)"""
    con.execute("DELETE FROM occurrences")
    con.execute("DELETE FROM tasks")
    con.execute("DELETE FROM daily_tasks")
    con.execute("DELETE FROM active_notifications")
    try:
        con.execute("DELETE FROM categories")
    except Exception:
        pass
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    for table in ("stage_tasks", "task_stage_sets", "task_stages", "stage_substeps", "stage_attachments",
                  "stage_history", "stage_active_notifications", "memo"):
        if table in names:
            con.execute(f"DELETE FROM {table}")
    # 위 삭제로 생긴 삭제 기록이 새 계정 서버에 전달되지 않도록 마지막에 비웁니다.
    con.execute("DELETE FROM sync_deletes")
    con.execute("DELETE FROM sync_meta WHERE key LIKE 'cursor:%' OR key='sync_user' OR key LIKE 'stagehash:%'")


# ───────────────────────── 서버 연결 ─────────────────────────
class ApiRemote:
    """SmartWork API를 urllib 만으로 호출합니다.
    서버 모양: /auth/register, /auth/login, /auth/logout, /api/records (GET/POST/PATCH/DELETE)"""

    def __init__(self, url, session=None, on_session=None, timeout=20):
        self.url = url.rstrip("/")
        self.session = dict(session or {})
        self.on_session = on_session
        self.timeout = timeout

    # --- 세션 ---
    def has_session(self):
        return bool(self.session.get("token"))

    @property
    def user_id(self):
        return self.session.get("user_id")

    @property
    def email(self):
        return self.session.get("email", "")

    def _store_session(self, data):
        user = data.get("user") or {}
        self.session = {"token": data.get("token", ""), "user_id": user.get("id", ""), "email": user.get("email", "")}
        if self.on_session:
            self.on_session(dict(self.session))

    def _clear_session(self):
        self.session = {}
        if self.on_session:
            self.on_session({})

    @staticmethod
    def _error_message(raw):
        try:
            data = json.loads(raw.decode("utf-8"))
            return data.get("error") or data.get("message") or str(data)
        except Exception:
            return raw.decode("utf-8", "replace")[:200]

    def _send(self, method, path, body=None, params=None, auth=True):
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        headers = {"Content-Type": "application/json", "User-Agent": "SmartWork-PC"}
        if auth:
            headers["Authorization"] = "Bearer " + self.session.get("token", "")
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.url + path + query, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise SyncError(f"서버에 연결하지 못했습니다: {exc}") from exc

    def _auth_call(self, path, email, password):
        status, raw = self._send("POST", path, {"email": email, "password": password}, auth=False)
        if status in (200, 201):
            self._store_session(json.loads(raw.decode("utf-8")))
            return
        message = self._error_message(raw)
        if status in (400, 401, 403, 409):
            raise SyncAuthError(message)
        raise SyncError(f"실패({status}): {message}")

    def sign_in(self, email, password):
        self._auth_call("/auth/login", email, password)

    def sign_up(self, email, password):
        self._auth_call("/auth/register", email, password)

    def sign_out(self):
        if self.has_session():
            try:
                self._send("POST", "/auth/logout")
            except SyncError:
                pass
        self._clear_session()

    def _ensure_token(self):
        if not self.has_session():
            raise SyncAuthError("로그인이 필요합니다.")

    # --- 데이터 ---
    def _call(self, method, path="/api/records", body=None, params=None):
        self._ensure_token()
        status, raw = self._send(method, path, body, params)
        if status == 401:
            self._clear_session()
            raise SyncAuthError("로그인이 만료되었습니다. 다시 로그인해 주세요.")
        if status >= 400:
            raise SyncError(f"서버 오류({status}): {self._error_message(raw)}")
        return json.loads(raw.decode("utf-8")) if raw else None

    def fetch_since(self, kind, since):
        """since(서버 시각 글자) 이후 바뀐 행을 모두 받아 평평한 dict 목록으로 돌려줍니다."""
        rows, seen, cursor = [], set(), since or ""
        while True:
            res = self._call("GET", params={"kind": kind, "since": cursor}) or {}
            chunk = res.get("rows") or []
            for r in chunk:
                key = (r["id"], r["updated_at"])
                if key in seen:
                    continue
                seen.add(key)
                flat = dict(r.get("data") or {})
                flat.update({"id": r["id"], "deleted": bool(r.get("deleted")), "updated_at": r["updated_at"]})
                rows.append(flat)
            if not res.get("has_more") or not chunk:
                return rows
            cursor = chunk[-1]["updated_at"]

    def upsert(self, table, rows, on_conflict, chunk=150):
        payload = []
        for row in rows:
            data = dict(row)
            if on_conflict == "task_id,due_date":
                row_id = f"{data['task_id']}|{data['due_date']}"
            else:
                row_id = data.pop("id")
            payload.append({"id": row_id, "data": data, "deleted": False})
        for i in range(0, len(payload), chunk):
            self._call("POST", body={"kind": table, "rows": payload[i:i + chunk]})

    def mark_deleted(self, table, row_id):
        self._call("DELETE", params={"kind": table, "id": row_id})


# ───────────────────────── 동기화 엔진 ─────────────────────────
class SyncEngine:
    def __init__(self, connect, remote, log=None, stage_files_dir=None):
        self.connect = connect        # sqlite3 연결을 돌려주는 함수 (row_factory=Row, foreign_keys=ON)
        self.remote = remote
        self.log = log or (lambda message: None)
        self.stage_files_dir = stage_files_dir   # 단계 첨부파일 보관 폴더(웹에서 단계를 지울 때 파일 정리용)
        self._new_categories = []     # 서버에서 새로 받은 업무가 쓰는 분류 (분류 목록에 없으면 추가)

    # --- 변환 ---
    @staticmethod
    def _task_to_remote(row):
        return {
            "id": row["uuid"], "title": _text(row["title"]), "detail": _text(row["detail"]),
            "category": _text(row["category"]), "frequency": _text(row["frequency"], "weekly"),
            "weekday": _int(row["weekday"], 0), "monthday": _int(row["monthday"], 1),
            "due_time": _text(row["due_time"], "09:00"), "reminder_interval": _int(row["reminder_interval"], 0),
            "reminder_until": _text(row["reminder_until"], "18:00"), "enabled": bool(row["enabled"]),
            "end_date": row["end_date"] or None, "holiday_alert": bool(row["holiday_alert"]),
            "interval_days": _int(row["interval_days"], 1), "start_date": row["start_date"] or None,
            "repeat_until_done": bool(row["repeat_until_done"]),
            "sort": _opt_int(row["sort"]),
            "deleted": False,
            "created_at": local_to_remote_ts(row["created_at"]) or datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def _task_from_remote(r):
        return {
            "title": _text(r.get("title")), "detail": _text(r.get("detail")), "category": _text(r.get("category")),
            "frequency": _text(r.get("frequency"), "weekly"), "weekday": _int(r.get("weekday"), 0),
            "monthday": _int(r.get("monthday"), 1), "due_time": _text(r.get("due_time"), "09:00"),
            "reminder_interval": _int(r.get("reminder_interval"), 0),
            "reminder_until": _text(r.get("reminder_until"), "18:00"), "enabled": 1 if r.get("enabled") else 0,
            "end_date": _text(r.get("end_date")), "holiday_alert": 1 if r.get("holiday_alert") else 0,
            "interval_days": min(max(_int(r.get("interval_days"), 1), 1), 365),
            "start_date": _text(r.get("start_date")),
            "repeat_until_done": 1 if r.get("repeat_until_done") else 0,
            "sort": _opt_int(r.get("sort")),
        }

    @staticmethod
    def _daily_to_remote(row):
        return {
            "id": row["uuid"], "due_date": _text(row["due_date"]), "title": _text(row["title"]),
            "detail": _text(row["detail"]), "category": _text(row["category"]),
            "due_time": _text(row["due_time"], "09:00"), "reminder_interval": _int(row["reminder_interval"], 0),
            "reminder_until": _text(row["reminder_until"], "18:00"), "status": _text(row["status"], "미완료"),
            "completed_at": local_to_remote_ts(row["completed_at"]), "deleted": False,
            "end_date": row["end_date"] or None, "carry_over": bool(row["carry_over"]),
            "sort": _opt_int(row["sort"]),
            "created_at": local_to_remote_ts(row["created_at"]) or datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def _daily_from_remote(r):
        return {
            "due_date": _text(r.get("due_date")), "title": _text(r.get("title")), "detail": _text(r.get("detail")),
            "category": _text(r.get("category")), "due_time": _text(r.get("due_time"), "09:00"),
            "reminder_interval": _int(r.get("reminder_interval"), 0),
            "reminder_until": _text(r.get("reminder_until"), "18:00"), "status": _text(r.get("status"), "미완료"),
            "completed_at": remote_to_local_ts(r.get("completed_at")),
            "end_date": _text(r.get("end_date")), "carry_over": 1 if r.get("carry_over") else 0,
            "sort": _opt_int(r.get("sort")),
        }

    # --- 공통 도우미 ---
    @staticmethod
    def _norm(values, fields):
        return tuple(values[f] if values[f] is not None else None for f in fields)

    def _clear_dirty_if_unchanged(self, con, table, row, fields):
        """올리는 동안 사용자가 다시 고치지 않은 행만 dirty=0 으로 되돌립니다."""
        where = " AND ".join(f"{f} IS ?" for f in fields)
        con.execute(f"UPDATE {table} SET dirty=0 WHERE id=? AND dirty=1 AND {where}",
                    (row["id"],) + tuple(row[f] for f in fields))

    def _read_cursor(self, con, table):
        return meta_get(con, f"cursor:{table}")

    def _fetch(self, con, table):
        return self.remote.fetch_since(table, self._read_cursor(con, table))

    def _advance_cursor(self, con, table, rows):
        stamps = [r["updated_at"] for r in rows if r.get("updated_at")]
        if stamps:
            newest = max(stamps, key=lambda s: parse_ts(s))
            meta_set(con, f"cursor:{table}", newest)

    # --- 내려받기 ---
    def _pull_simple(self, con, table, fields, from_remote, adopt_keys):
        """tasks / daily_tasks 공용."""
        rows = self._fetch(con, table)
        pulled = 0
        for r in rows:
            local = con.execute(f"SELECT * FROM {table} WHERE uuid=?", (r["id"],)).fetchone()
            if r.get("deleted"):
                if local:
                    con.execute(f"DELETE FROM {table} WHERE id=?", (local["id"],))
                    con.execute("DELETE FROM sync_deletes WHERE tbl=? AND uuid=?", (table, r["id"]))
                    pulled += 1
                continue
            values = from_remote(r)
            if local:
                if local["dirty"]:
                    continue  # 로컬 변경이 우선: 이후 올리기 단계에서 서버에 반영
                if self._norm(values, fields) != self._norm(local, fields):
                    sets = ", ".join(f"{f}=?" for f in fields)
                    con.execute(f"UPDATE {table} SET {sets} WHERE id=?", tuple(values[f] for f in fields) + (local["id"],))
                    if table == "daily_tasks":
                        cols = {c["name"] for c in con.execute("PRAGMA table_info(daily_tasks)")}
                        if "last_reminded_at" in cols:
                            was_done = (local["status"] == "완료")
                            now_pending = (values.get("status") != "완료")
                            sched_fields = ("due_date", "end_date", "due_time", "reminder_interval", "reminder_until")
                            sched_changed = any(
                                self._norm(values, [k]) != self._norm(local, [k]) for k in sched_fields
                            )
                            if (was_done and now_pending) or (now_pending and sched_changed):
                                con.execute("UPDATE daily_tasks SET last_reminded_at=NULL WHERE id=?", (local["id"],))
                    elif table == "tasks":
                        occ_cols = {c["name"] for c in con.execute("PRAGMA table_info(occurrences)")}
                        if {"task_id", "status", "due_date"} <= occ_cols:
                            sched_fields = ("frequency", "weekday", "monthday", "due_time", "interval_days", "start_date")
                            remind_fields = ("reminder_interval", "reminder_until", "enabled", "holiday_alert", "repeat_until_done")
                            if any(self._norm(values, [k]) != self._norm(local, [k]) for k in sched_fields):
                                con.execute(
                                    "DELETE FROM occurrences WHERE task_id=? AND status!='완료' AND due_date>=?",
                                    (local["id"], datetime.now().date().isoformat()),
                                )
                            elif "last_reminded_at" in occ_cols and any(
                                self._norm(values, [k]) != self._norm(local, [k]) for k in remind_fields
                            ):
                                con.execute(
                                    "UPDATE occurrences SET last_reminded_at=NULL "
                                    "WHERE task_id=? AND status!='완료' AND due_date>=?",
                                    (local["id"], datetime.now().date().isoformat()),
                                )
                    con.execute(f"UPDATE {table} SET dirty=0 WHERE id=?", (local["id"],))
                    pulled += 1
                continue
            # 서버에는 있고 이 PC에는 uuid 로 찾을 수 없음 → 같은 내용의 기존 로컬 행이 있으면 연결
            where = " AND ".join(f"{k}=?" for k in adopt_keys)
            legacy = con.execute(f"SELECT id FROM {table} WHERE uuid IS NULL AND {where}",
                                 tuple(values[k] for k in adopt_keys)).fetchone()
            sets = ", ".join(f"{f}=?" for f in fields)
            if legacy:
                con.execute(f"UPDATE {table} SET uuid=?, {sets}, dirty=0 WHERE id=?",
                            (r["id"],) + tuple(values[f] for f in fields) + (legacy["id"],))
            else:
                self._new_categories.append(values.get("category", ""))
                created = remote_to_local_ts(r.get("created_at")) or datetime.now().isoformat(timespec="seconds")
                cols = ", ".join(["uuid"] + fields + ["created_at", "dirty"])
                marks = ", ".join("?" * (len(fields) + 3))
                con.execute(f"INSERT INTO {table}({cols}) VALUES({marks})",
                            (r["id"],) + tuple(values[f] for f in fields) + (created, 0))
            pulled += 1
        self._advance_cursor(con, table, rows)
        return pulled

    def _pull_occurrences(self, con):
        rows = self._fetch(con, "occurrences")
        pulled = 0
        for r in rows:
            task = con.execute("SELECT id FROM tasks WHERE uuid=?", (r["task_id"],)).fetchone()
            if not task:
                continue  # 이 PC에 없는(삭제된) 업무의 회차
            status = _text(r.get("status"), "미완료")
            completed_at = remote_to_local_ts(r.get("completed_at"))
            local = con.execute("SELECT * FROM occurrences WHERE task_id=? AND due_date=?",
                                (task["id"], r["due_date"])).fetchone()
            if local:
                if local["dirty"]:
                    continue
                if (status, completed_at) != (local["status"], local["completed_at"]):
                    if status == "완료":
                        con.execute("UPDATE occurrences SET status=?, completed_at=? WHERE id=?",
                                    (status, completed_at, local["id"]))
                    else:  # 미완료로 되돌림: 재알림/알림완료 기록도 초기화(PC 프로그램에서 되돌릴 때와 동일)
                        occ_cols = {c["name"] for c in con.execute("PRAGMA table_info(occurrences)")}
                        extra = ", notify_done=0, notify_done_at=NULL" if "notify_done" in occ_cols else ""
                        con.execute(
                            f"UPDATE occurrences SET status=?, completed_at=NULL, last_reminded_at=NULL{extra} WHERE id=?",
                            (status, local["id"]),
                        )
                    con.execute("UPDATE occurrences SET dirty=0 WHERE id=?", (local["id"],))
                    pulled += 1
            elif status == "완료":
                # 이 PC에 아직 없는 회차는 '완료'일 때만 만듭니다(미완료 기본값은 규칙으로 자동 생성됨).
                con.execute("INSERT OR IGNORE INTO occurrences(task_id, due_date, status, completed_at, dirty) VALUES(?,?,?,?,0)",
                            (task["id"], r["due_date"], status, completed_at))
                pulled += 1
        self._advance_cursor(con, "occurrences", rows)
        return pulled

    # --- 올리기 ---
    def _push_simple(self, con, table, fields, to_remote):
        # uuid 가 없는 새 행에 uuid 부여
        for row in con.execute(f"SELECT id FROM {table} WHERE uuid IS NULL").fetchall():
            con.execute(f"UPDATE {table} SET uuid=? WHERE id=?", (str(uuid_lib.uuid4()), row["id"]))
        con.commit()  # 네트워크 호출 동안 DB 쓰기 잠금을 잡고 있으면 화면 쪽 저장이 막히므로 먼저 확정
        rows = con.execute(f"SELECT * FROM {table} WHERE dirty=1").fetchall()
        if not rows:
            return 0
        self.remote.upsert(table, [to_remote(r) for r in rows], "id")
        for r in rows:
            self._clear_dirty_if_unchanged(con, table, r, fields)
        return len(rows)

    def _push_occurrences(self, con):
        rows = con.execute("""SELECT o.*, t.uuid AS task_uuid FROM occurrences o
                              JOIN tasks t ON t.id = o.task_id WHERE o.dirty=1""").fetchall()
        payload, sent = [], []
        for r in rows:
            if not r["task_uuid"]:
                continue
            payload.append({"task_id": r["task_uuid"], "due_date": r["due_date"],
                            "status": _text(r["status"], "미완료"),
                            "completed_at": local_to_remote_ts(r["completed_at"])})
            sent.append(r)
        if not payload:
            return 0
        self.remote.upsert("occurrences", payload, "task_id,due_date")
        for r in sent:
            self._clear_dirty_if_unchanged(con, "occurrences", r, OCC_FIELDS)
        return len(sent)

    def _push_deletes(self, con):
        count = 0
        for row in con.execute("SELECT tbl, uuid FROM sync_deletes").fetchall():
            if row["tbl"] == "categories":
                try:
                    self.remote.mark_deleted(row["tbl"], row["uuid"])
                except SyncAuthError:
                    raise
                except SyncError as exc:      # 서버가 아직 분류 종류를 모르는 옛 버전이어도 나머지 동기화는 계속
                    self.log(f"분류 삭제 전달 건너뜀: {exc}")
                    continue
            else:
                self.remote.mark_deleted(row["tbl"], row["uuid"])
            con.execute("DELETE FROM sync_deletes WHERE tbl=? AND uuid=?", (row["tbl"], row["uuid"]))
            con.commit()
            count += 1
        return count

    # --- 분류 목록 ---
    @staticmethod
    def _clean_name(name):
        return " ".join(str(name or "").split())

    def _has_categories(self, con):
        return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='categories'").fetchone())

    def _local_add_category(self, con, name, order=None):
        """분류 목록에 없으면 추가(서버에서 받은 것이므로 dirty=0). 추가했으면 True."""
        name = self._clean_name(name)
        if not name or con.execute("SELECT 1 FROM categories WHERE name=?", (name,)).fetchone():
            return False
        if con.execute("SELECT 1 FROM sync_deletes WHERE tbl='categories' AND uuid=?", (name,)).fetchone():
            return False   # 이 PC에서 지운 분류가 아직 서버에 전달되기 전이면 되살리지 않음
        if order is None:
            order = con.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM categories").fetchone()[0]
        con.execute("INSERT INTO categories(name, sort_order, dirty) VALUES(?,?,0)", (name, order))
        return True

    def _pull_categories(self, con):
        pulled = 0
        rows = self._fetch(con, "categories")
        for r in rows:
            name = self._clean_name(r.get("name") or r["id"])
            if not name:
                continue
            local = con.execute("SELECT * FROM categories WHERE name=?", (name,)).fetchone()
            if r.get("deleted"):
                if local and not local["dirty"]:
                    con.execute("DELETE FROM categories WHERE id=?", (local["id"],))
                    con.execute("DELETE FROM sync_deletes WHERE tbl='categories' AND uuid=?", (name,))
                    pulled += 1
                continue
            order = _int(r.get("sort_order"), 0)
            if local:
                if not local["dirty"] and local["sort_order"] != order:
                    con.execute("UPDATE categories SET sort_order=? WHERE id=?", (order, local["id"]))
                    con.execute("UPDATE categories SET dirty=0 WHERE id=?", (local["id"],))
                    pulled += 1
            elif self._local_add_category(con, name, order):
                pulled += 1
        self._advance_cursor(con, "categories", rows)
        # 서버에서 새로 받은 업무가 쓰는 분류가 목록에 없으면 목록에도 추가(서버에는 다음에 올림)
        for name in self._new_categories:
            name = self._clean_name(name)
            if name and not con.execute("SELECT 1 FROM categories WHERE name=?", (name,)).fetchone() \
                    and not con.execute("SELECT 1 FROM sync_deletes WHERE tbl='categories' AND uuid=?", (name,)).fetchone():
                order = con.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM categories").fetchone()[0]
                con.execute("INSERT INTO categories(name, sort_order, dirty) VALUES(?,?,1)", (name, order))
                pulled += 1
        self._new_categories = []
        return pulled

    def _push_categories(self, con):
        rows = con.execute("SELECT * FROM categories WHERE dirty=1").fetchall()
        if not rows:
            return 0
        self.remote.upsert("categories", [{"id": r["name"], "name": r["name"], "sort_order": r["sort_order"]}
                                          for r in rows], "id")
        for r in rows:
            con.execute("UPDATE categories SET dirty=0 WHERE id=? AND dirty=1 AND name=? AND sort_order=?",
                        (r["id"], r["name"], r["sort_order"]))
        return len(rows)

    # --- 단계별 업무 ---
    def _remove_stage_children(self, con, stage_id):
        stage_id = str(stage_id)
        for r in con.execute("SELECT stored_name FROM stage_attachments WHERE stage_id=?", (stage_id,)).fetchall():
            if self.stage_files_dir:
                try:
                    path = os.path.join(self.stage_files_dir, stage_id, str(r["stored_name"]))
                    if os.path.isfile(path):
                        os.remove(path)
                except OSError:
                    pass
        if self.stage_files_dir:
            try:
                os.rmdir(os.path.join(self.stage_files_dir, stage_id))
            except OSError:
                pass
        con.execute("DELETE FROM stage_attachments WHERE stage_id=?", (stage_id,))
        con.execute("DELETE FROM stage_substeps WHERE stage_id=?", (stage_id,))
        con.execute("DELETE FROM stage_history WHERE stage_id=?", (stage_id,))

    def _delete_stage_task_local(self, con, tid):
        sset = con.execute("SELECT id FROM task_stage_sets WHERE task_kind='stage' AND task_uuid=?", (tid,)).fetchone()
        if sset is not None:
            for r in con.execute("SELECT id FROM task_stages WHERE stage_set_id=?", (str(sset["id"]),)).fetchall():
                self._remove_stage_children(con, r["id"])
            con.execute("DELETE FROM stage_history WHERE stage_set_id=?", (str(sset["id"]),))
            con.execute("DELETE FROM task_stages WHERE stage_set_id=?", (str(sset["id"]),))
            con.execute("DELETE FROM task_stage_sets WHERE id=?", (str(sset["id"]),))
        con.execute("DELETE FROM stage_active_notifications WHERE stage_task_id=?", (tid,))
        con.execute("DELETE FROM stage_tasks WHERE id=?", (tid,))

    def _apply_stage_remote(self, con, tid, n):
        """서버(웹)의 내용을 이 PC에 반영합니다. 이 PC의 첨부파일/알림창 위치 등은 그대로 둡니다."""
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        created = n.get("created_at") or now
        exists = con.execute(
            "SELECT due_date, end_date, due_time, reminder_interval, reminder_until, notify_enabled "
            "FROM stage_tasks WHERE id=?",
            (tid,),
        ).fetchone()
        stage_sched_changed = False
        if exists:
            stage_sched_changed = (
                str(exists["due_date"] or ""),
                str(exists["end_date"] or ""),
                str(exists["due_time"] or ""),
                int(exists["reminder_interval"] or 0),
                str(exists["reminder_until"] or ""),
                int(exists["notify_enabled"] or 0),
            ) != (
                str(n["due_date"] or ""),
                str(n["end_date"] or ""),
                str(n["due_time"] or ""),
                int(n["reminder_interval"] or 0),
                str(n["reminder_until"] or ""),
                1 if n["notify_enabled"] else 0,
            )
            con.execute("""UPDATE stage_tasks SET title=?, detail=?, category=?, due_date=?, end_date=?, due_time=?,
                           reminder_interval=?, reminder_until=?, notify_enabled=?, updated_at=? WHERE id=?""",
                        (n["title"], n["detail"], n["category"], n["due_date"], n["end_date"], n["due_time"],
                         n["reminder_interval"], n["reminder_until"], 1 if n["notify_enabled"] else 0, now, tid))
        else:
            con.execute("""INSERT INTO stage_tasks(id,title,detail,category,due_date,end_date,due_time,
                           reminder_interval,reminder_until,notify_enabled,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (tid, n["title"], n["detail"], n["category"], n["due_date"], n["end_date"], n["due_time"],
                         n["reminder_interval"], n["reminder_until"], 1 if n["notify_enabled"] else 0, created, now))
        sset = con.execute("SELECT * FROM task_stage_sets WHERE task_kind='stage' AND task_uuid=?", (tid,)).fetchone()
        if sset is None:
            set_id = str(uuid_lib.uuid4())
            con.execute("""INSERT INTO task_stage_sets(id,task_kind,task_uuid,task_local_id,template_id,template_name,
                           task_completed,task_completed_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (set_id, "stage", tid, tid, "", "", 1 if n["task_completed"] else 0,
                         n["task_completed_at"], now, now))
            was_done = False
        else:
            set_id = str(sset["id"])
            was_done = bool(sset["task_completed"])
            con.execute("UPDATE task_stage_sets SET task_completed=?, task_completed_at=?, updated_at=? WHERE id=?",
                        (1 if n["task_completed"] else 0, n["task_completed_at"], now, set_id))
        if (was_done and not n["task_completed"]) or (not n["task_completed"] and stage_sched_changed):
            con.execute("UPDATE stage_tasks SET last_reminded_at=NULL WHERE id=?", (tid,))   # 다시 알림 대상
        old = {str(r["id"]): r for r in con.execute("SELECT * FROM task_stages WHERE stage_set_id=?", (set_id,)).fetchall()}
        keep = set()
        for order, st in enumerate(n["stages"]):
            sid = st["id"]
            row = old.get(sid)
            done = 1 if st["completed"] else 0
            if row is not None:
                if bool(row["completed"]) != bool(done):
                    con.execute("INSERT INTO stage_history(id,stage_set_id,stage_id,action,changed_at,note) VALUES(?,?,?,?,?,?)",
                                (str(uuid_lib.uuid4()), set_id, sid, "completed" if done else "reopened", now, "web"))
                con.execute("""UPDATE task_stages SET title=?, memo=?, sort_order=?, completed=?, completed_at=?, updated_at=?
                               WHERE id=?""", (st["title"], st["memo"], order, done, st["completed_at"], now, sid))
            else:
                con.execute("""INSERT INTO task_stages(id,stage_set_id,parent_id,title,memo,sort_order,completed,
                               completed_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                            (sid, set_id, "", st["title"], st["memo"], order, done, st["completed_at"], now, now))
            keep.add(sid)
            old_subs = {str(r["id"]) for r in con.execute("SELECT id FROM stage_substeps WHERE stage_id=?", (sid,)).fetchall()}
            keep_subs = set()
            for sub_order, sub in enumerate(st["substeps"]):
                sub_done = 1 if sub["completed"] else 0
                if sub["id"] in old_subs:
                    con.execute("""UPDATE stage_substeps SET title=?, sort_order=?, completed=?, completed_at=?, updated_at=?
                                   WHERE id=?""", (sub["title"], sub_order, sub_done, now if sub_done else None, now, sub["id"]))
                else:
                    con.execute("""INSERT INTO stage_substeps(id,stage_id,title,sort_order,completed,completed_at,created_at,updated_at)
                                   VALUES(?,?,?,?,?,?,?,?)""",
                                (sub["id"], sid, sub["title"], sub_order, sub_done, now if sub_done else None, now, now))
                keep_subs.add(sub["id"])
            for sub_id in old_subs - keep_subs:
                con.execute("DELETE FROM stage_substeps WHERE id=?", (sub_id,))
        for sid in set(old) - keep:
            self._remove_stage_children(con, sid)
            con.execute("DELETE FROM task_stages WHERE id=?", (sid,))

    def _pull_stage_tasks(self, con):
        rows = self._fetch(con, "stage_tasks")
        pulled = 0
        for r in rows:
            tid = str(r["id"])
            key = STAGE_PREFIX + tid
            last = meta_get(con, key)
            local = stage_snapshot(con, tid)
            if r.get("deleted"):
                if local is not None and (last is None or _digest(local) == last):
                    self._delete_stage_task_local(con, tid)
                    pulled += 1
                if local is None or (last is None or _digest(local) == last):
                    meta_set(con, key, None)
                continue
            remote = normalize_stage_remote(r)
            if local is None:
                if last is not None:
                    continue           # 이 PC에서 지운 업무: 올리기 단계에서 서버에 삭제 전달
                self._apply_stage_remote(con, tid, remote)
                meta_set(con, key, _digest(stage_snapshot(con, tid)))
                pulled += 1
                continue
            current = _digest(local)
            if last is not None and current != last:
                continue               # 이 PC에서 먼저 바꾼 내용이 우선: 올리기 단계에서 서버에 반영
            if _digest(remote, False) == _digest(local, False):
                meta_set(con, key, current)
                continue
            if last is None:
                continue               # 서로 다른 내용인데 기준이 없으면 이 PC 우선
            self._apply_stage_remote(con, tid, remote)
            meta_set(con, key, _digest(stage_snapshot(con, tid)))
            pulled += 1
        self._advance_cursor(con, "stage_tasks", rows)
        return pulled

    def _push_stage_tasks(self, con):
        count = 0
        local_ids = []
        payload, digests = [], {}
        for row in con.execute("SELECT id FROM stage_tasks").fetchall():
            tid = str(row["id"])
            local_ids.append(tid)
            snap = stage_snapshot(con, tid)
            if snap is None:
                continue
            digest = _digest(snap)
            if meta_get(con, STAGE_PREFIX + tid) != digest:
                payload.append({"id": tid, "data": snap, "deleted": False})
                digests[tid] = digest
        for i in range(0, len(payload), 50):
            part = payload[i:i + 50]
            self.remote._call("POST", body={"kind": "stage_tasks", "rows": part})
            for item in part:
                meta_set(con, STAGE_PREFIX + item["id"], digests[item["id"]])
            con.commit()
            count += len(part)
        known = [str(r[0])[len(STAGE_PREFIX):] for r in con.execute(
            "SELECT key FROM sync_meta WHERE key LIKE ?", (STAGE_PREFIX + "%",)).fetchall()]
        for tid in known:
            if tid not in local_ids:
                self.remote.mark_deleted("stage_tasks", tid)
                meta_set(con, STAGE_PREFIX + tid, None)
                con.commit()
                count += 1
        return count

    # --- 메모 (memo) ---
    @staticmethod
    def _memo_to_remote(row):
        return {
            "id": row["id"], "title": _text(row["title"]), "body": _text(row["body"]),
            "pinned": bool(row["pinned"]),
            "edited_at": local_to_remote_ts(row["edited_at"]) or datetime.now(timezone.utc).isoformat(),
            "created_at": local_to_remote_ts(row["created_at"]) or datetime.now(timezone.utc).isoformat(),
            "deleted": False,
        }

    @staticmethod
    def _memo_from_remote(r):
        edited = remote_to_local_ts(r.get("edited_at") or r.get("updated_at") or r.get("created_at"))
        created = remote_to_local_ts(r.get("created_at"))
        if not edited:
            edited = created or datetime.now().isoformat(timespec="seconds")
        if not created:
            created = edited
        return {"title": _text(r.get("title")), "body": _text(r.get("body")),
                "pinned": 1 if _bool(r.get("pinned")) else 0, "edited_at": edited, "created_at": created}

    def _pull_memos(self, con):
        rows = self._fetch(con, "memo")
        pulled = 0
        for r in rows:
            mid = str(r["id"])
            # 이 PC에서 지운 메모가 아직 서버에 삭제로 전달되기 전이면, 내려받아 되살리지 않습니다.
            if con.execute("SELECT 1 FROM sync_deletes WHERE tbl='memo' AND uuid=?", (mid,)).fetchone():
                continue
            local = con.execute("SELECT * FROM memo WHERE id=?", (mid,)).fetchone()
            if r.get("deleted"):
                if local:
                    con.execute("DELETE FROM memo WHERE id=?", (mid,))
                    con.execute("DELETE FROM sync_deletes WHERE tbl='memo' AND uuid=?", (mid,))
                    pulled += 1
                continue
            values = self._memo_from_remote(r)
            if local:
                if local["dirty"]:
                    continue        # 이 PC에서 먼저 바꾼 내용이 우선: 올리기 단계에서 서버에 반영
                if (local["title"], local["body"], int(local["pinned"] or 0), local["edited_at"]) != (
                        values["title"], values["body"], values["pinned"], values["edited_at"]):
                    con.execute("UPDATE memo SET title=?, body=?, pinned=?, edited_at=? WHERE id=?",
                                (values["title"], values["body"], values["pinned"], values["edited_at"], mid))
                    con.execute("UPDATE memo SET dirty=0 WHERE id=?", (mid,))
                    pulled += 1
                continue
            con.execute("INSERT INTO memo(id, title, body, pinned, created_at, edited_at, dirty) "
                        "VALUES(?,?,?,?,?,?,0)",
                        (mid, values["title"], values["body"], values["pinned"], values["created_at"], values["edited_at"]))
            pulled += 1
        self._advance_cursor(con, "memo", rows)
        return pulled

    def _push_memos(self, con):
        rows = con.execute("SELECT * FROM memo WHERE dirty=1").fetchall()
        if not rows:
            return 0
        self.remote.upsert("memo", [self._memo_to_remote(r) for r in rows], "id")
        for r in rows:
            con.execute("UPDATE memo SET dirty=0 WHERE id=? AND dirty=1 AND title IS ? AND body IS ? "
                        "AND pinned IS ? AND edited_at IS ?",
                        (r["id"], r["title"], r["body"], r["pinned"], r["edited_at"]))
        return len(rows)

    # --- 실행 ---
    def sync(self):
        """한 번 동기화합니다. 결과 요약(dict)을 돌려주고, 실패하면 SyncError 를 던집니다."""
        self.remote._ensure_token()
        user_id = self.remote.user_id
        con = self.connect()
        try:
            owner = meta_get(con, "sync_user")
            if owner and owner != user_id:
                raise SyncError("이 PC의 데이터는 다른 계정으로 동기화되어 있습니다. 로그아웃 후 다시 로그인해 주세요.")
            if not owner:
                meta_set(con, "sync_user", user_id)
                con.commit()

            stats = {"pulled": 0, "pushed": 0}
            # 1) 서버 변경 내려받기 (업무 → 당일 업무 → 회차 순서)
            stats["pulled"] += self._pull_simple(con, "tasks", TASK_FIELDS, self._task_from_remote,
                                                 ["title", "frequency", "weekday", "monthday", "due_time"])
            con.commit()
            stats["pulled"] += self._pull_simple(con, "daily_tasks", DAILY_FIELDS, self._daily_from_remote,
                                                 ["title", "due_date", "due_time"])
            con.commit()
            stats["pulled"] += self._pull_occurrences(con)
            con.commit()
            has_cat = self._has_categories(con)
            if has_cat:
                try:
                    stats["pulled"] += self._pull_categories(con)
                except SyncAuthError:
                    raise
                except SyncError as exc:
                    self.log(f"분류 목록 내려받기 건너뜀: {exc}")
                con.commit()
            has_stage = _has_stage_tables(con)
            if has_stage:
                try:
                    stats["pulled"] += self._pull_stage_tasks(con)
                except SyncAuthError:
                    raise
                except SyncError as exc:      # 서버가 아직 단계별 업무를 모르는 옛 버전이어도 나머지 동기화는 계속
                    self.log(f"단계별 업무 내려받기 건너뜀: {exc}")
                con.commit()
            has_memo = _has_memo_table(con)
            if has_memo:
                try:
                    stats["pulled"] += self._pull_memos(con)
                except SyncAuthError:
                    raise
                except SyncError as exc:      # 서버가 아직 메모를 모르는 옛 버전이어도 나머지 동기화는 계속
                    self.log(f"메모 내려받기 건너뜀: {exc}")
                con.commit()
            # 2) 로컬 변경 올리기 (회차는 업무가 서버에 있어야 하므로 마지막)
            stats["pushed"] += self._push_deletes(con)
            stats["pushed"] += self._push_simple(con, "tasks", TASK_FIELDS, self._task_to_remote)
            con.commit()
            stats["pushed"] += self._push_simple(con, "daily_tasks", DAILY_FIELDS, self._daily_to_remote)
            con.commit()
            stats["pushed"] += self._push_occurrences(con)
            con.commit()
            if has_cat:
                try:
                    stats["pushed"] += self._push_categories(con)
                except SyncAuthError:
                    raise
                except SyncError as exc:
                    self.log(f"분류 목록 올리기 건너뜀: {exc}")
                con.commit()
            if has_stage:
                try:
                    stats["pushed"] += self._push_stage_tasks(con)
                except SyncAuthError:
                    raise
                except SyncError as exc:
                    self.log(f"단계별 업무 올리기 건너뜀: {exc}")
                con.commit()
            if has_memo:
                try:
                    stats["pushed"] += self._push_memos(con)
                except SyncAuthError:
                    raise
                except SyncError as exc:
                    self.log(f"메모 올리기 건너뜀: {exc}")
                con.commit()
            return stats
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
