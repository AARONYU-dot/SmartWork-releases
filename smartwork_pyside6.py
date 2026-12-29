# -*- coding: utf-8 -*-
"""
SmartWorkManager - PySide6 기반 반복 업무 관리
기존 smartwork.db를 그대로 사용해 등록 업무와 완료 이력을 유지합니다.
필요 패키지: PySide6 holidays
"""
import os
import sys
import json
import hashlib
import unicodedata
import sqlite3
import calendar
import threading
import time
import tempfile
import uuid
import shutil
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from html import escape as html_escape

from PySide6.QtCore import Signal, Qt, QTimer, QDate, QRectF, QPointF, QSize, QItemSelection, QItemSelectionModel, QRect, QObject, QEvent, QPoint, QUrl
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QParallelAnimationGroup, QPropertyAnimation, QVariantAnimation
from PySide6.QtNetwork import QLocalServer, QLocalSocket, QAbstractSocket
from PySide6.QtGui import QPainterPath, QPen, QAction, QIcon, QPixmap, QPainter, QColor, QFont, QImage, QRegion, QFontMetrics, QCursor, QDesktopServices, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout, QFormLayout,
    QLabel, QPushButton, QLineEdit, QTextEdit, QComboBox, QCheckBox,
    QSpinBox, QTableWidget, QTableWidgetItem, QMessageBox, QFileDialog, QGroupBox,
    QHeaderView, QSystemTrayIcon, QMenu, QAbstractItemView, QDateEdit,
    QFrame, QScrollArea, QGridLayout, QProgressBar, QStyledItemDelegate, QAbstractItemDelegate, QDialog,
    QStackedWidget, QButtonGroup, QStyle, QStyleOptionViewItem, QSizePolicy, QScrollBar,
    QListWidget, QListWidgetItem, QInputDialog, QAbstractSpinBox, QAbstractButton,
    QColorDialog, QGraphicsDropShadowEffect, QDialogButtonBox, QTabWidget, QSplitter
)

try:
    import holidays as holidays_lib
except ImportError:
    holidays_lib = None

try:
    import smartwork_sync as sw_sync   # 온라인 동기화 모듈 - 같은 폴더에 있어야 합니다.
except ImportError:
    sw_sync = None

try:
    import smartwork_update as sw_update   # 자동 업데이트 모듈 - 같은 폴더에 있어야 합니다.
except ImportError:
    sw_update = None

try:
    import smartwork_openclaw as sw_openclaw   # OpenClaw AI 비서 모듈 - 같은 폴더에 있어야 합니다.
except ImportError:
    sw_openclaw = None

APP_NAME = "SmartWorkManager"
APP_VERSION = "1.4.14"   # 새 버전을 배포할 때마다 이 숫자를 올립니다 (예: 1.0.1, 1.1.0)
APP_DIR = os.path.dirname(os.path.abspath(sys.argv[0]))
DB_PATH = os.path.join(APP_DIR, "smartwork.db")
ERROR_LOG_PATH = os.path.join(APP_DIR, "smartwork_error.log")


def make_app_icon():
    """노란 둥근 사각형 + 검정 S 아이콘을 여러 해상도로 그립니다."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        pix = QPixmap(size, size)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#F5C542"))
        radius = size * 0.23
        painter.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)
        painter.setPen(QColor("#161616"))
        font = QFont("Malgun Gothic")
        font.setBold(True)
        font.setPixelSize(max(8, int(size * 0.62)))
        painter.setFont(font)
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, "S")
        painter.end()
        icon.addPixmap(pix)
    return icon


def get_startup_folder():
    return os.path.join(
        os.environ.get("APPDATA", os.path.expanduser("~")),
        "Microsoft", "Windows", "Start Menu", "Programs", "Startup"
    )


def get_startup_shortcut_path():
    return os.path.join(get_startup_folder(), "SmartWorkManager.lnk")


def is_startup_enabled():
    return os.path.exists(get_startup_shortcut_path())


def set_startup_enabled(enabled):
    shortcut_path = get_startup_shortcut_path()
    if not enabled:
        if os.path.exists(shortcut_path):
            os.remove(shortcut_path)
        return False

    os.makedirs(get_startup_folder(), exist_ok=True)
    vbs_path = os.path.join(APP_DIR, "start_smartwork.vbs")
    if os.path.exists(vbs_path):
        target_path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "wscript.exe")
        arguments = f'"{vbs_path}"'
    elif getattr(sys, "frozen", False):
        target_path = sys.executable
        arguments = ""
    else:
        target_path = sys.executable
        pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if os.path.basename(sys.executable).lower() == "python.exe" and os.path.exists(pythonw):
            target_path = pythonw  # 콘솔 창 없이 실행
        arguments = f'"{os.path.abspath(sys.argv[0])}"'

    import subprocess
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{shortcut_path.replace(chr(39), chr(39)+chr(39))}'); "
        f"$sc.TargetPath = '{target_path.replace(chr(39), chr(39)+chr(39))}'; "
        f"$sc.Arguments = '{arguments.replace(chr(39), chr(39)+chr(39))}'; "
        f"$sc.WorkingDirectory = '{APP_DIR.replace(chr(39), chr(39)+chr(39))}'; "
        "$sc.Save()"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        capture_output=True, text=True,
        encoding="mbcs" if os.name == "nt" else "utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
    if result.returncode != 0 or not os.path.exists(shortcut_path):
        raise RuntimeError(result.stderr.strip() or "시작프로그램 바로가기를 만들지 못했습니다.")
    return True


MAX_LOG_BYTES = 512 * 1024
REMIND_TOLERANCE_SEC = 20  # 15초 타이머 오차 보정
URGENT_BEFORE_MIN = 30     # 당일/반복 업무 종료 시각 N분 전부터 알림창을 빨갛게 깜빡임
BLINK_INTERVAL_MS = 500    # 깜빡임 속도(0.5초마다 전환)


def log_error(message):
    try:
        if os.path.exists(ERROR_LOG_PATH) and os.path.getsize(ERROR_LOG_PATH) > MAX_LOG_BYTES:
            backup = ERROR_LOG_PATH + ".1"
            if os.path.exists(backup):
                os.remove(backup)
            os.replace(ERROR_LOG_PATH, backup)
        with open(ERROR_LOG_PATH, "a", encoding="utf-8") as log_file:
            log_file.write(f"[{datetime.now().isoformat(timespec='seconds')}] {message}\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 화면 설정 (DB와 같은 폴더의 ui_settings.json)
# ---------------------------------------------------------------------------
UI_SETTINGS_PATH = os.path.join(APP_DIR, "ui_settings.json")


def load_ui_settings():
    try:
        with open(UI_SETTINGS_PATH, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        log_error(f"화면 설정 읽기 오류: {type(exc).__name__}: {exc}")
        return {}


def save_ui_settings(settings):
    tmp_path = UI_SETTINGS_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, UI_SETTINGS_PATH)


# ---- 온라인 동기화(SmartWork 서버) 설정 ----
API_URL = os.environ.get("SMARTWORK_API_URL", "https://aaronyuu.kozow.com/smartwork-api").rstrip("/")   # 자체 NAS SmartWork API
UPDATE_INFO_URL = "https://github.com/AARONYU-dot/SmartWork-releases/releases/latest/download/version.json"   # 자동 업데이트 정보 파일(GitHub 최신 릴리스)
_sync_settings_lock = threading.Lock()


# ---- 레이어: 테마별로 업무를 나누어 관리 ----
# 레이어마다 업무 DB 파일과 온라인 동기화 계정(캘린더)이 따로입니다.
# 기본 레이어는 예전과 같은 smartwork.db / 'sync' 설정을 그대로 씁니다.
DEFAULT_LAYER_ID = "default"
DEFAULT_LAYER_NAME = "회사"        # 기본 레이어 표시 이름
LEGACY_DEFAULT_LAYER_NAME = "기본"   # 예전 기본 레이어 이름 (불러올 때 '회사'로 옮깁니다)
LAYER_COLORS = ["#F5C542", "#5ED08A", "#5AA9FF", "#FF7A8A", "#B58CFF", "#FFA64D", "#4FD1C5", "#E78BD0"]
MAX_LAYERS = 12
BASE_DB_PATH = DB_PATH
ACTIVE_LAYER_ID = DEFAULT_LAYER_ID   # 화면에 보이는 레이어
_CTX_LAYER_ID = DEFAULT_LAYER_ID     # 지금 DB 함수들이 바라보는 레이어 (layer_context 안에서만 달라짐)


# ---- 신규 업무 등록 기본값: 마지막으로 저장한 알림 시간/종료 시각 ----
_LAST_REMINDER_TIMES_KEY = "last_reminder_times"

def load_last_reminder_times(layer_id=None):
    """현재 레이어의 마지막 저장값을 읽습니다. 최초 실행이면 기존 업무의 최근 저장 건을 참고합니다."""
    lid = layer_id or ACTIVE_LAYER_ID
    settings = load_ui_settings()
    store = settings.get(_LAST_REMINDER_TIMES_KEY)
    item = store.get(lid, {}) if isinstance(store, dict) else {}
    if not isinstance(item, dict):
        item = {}

    due_value = item.get("due_time")
    until_value = item.get("reminder_until")
    if not due_value or not until_value:
        # 업데이트 직후에도 기존 업무의 시간 설정을 이어받도록 최초 기본값을 보정합니다.
        # created_at이 가장 최근인 당일/반복 업무를 기준으로 합니다.
        try:
            with db_session() as con:
                recent = con.execute("""SELECT due_time, reminder_until FROM (
                    SELECT due_time, reminder_until, created_at, id FROM daily_tasks
                    UNION ALL
                    SELECT due_time, reminder_until, created_at, id FROM tasks
                ) ORDER BY COALESCE(created_at, '') DESC, id DESC LIMIT 1""").fetchone()
            if recent:
                due_value = due_value or recent["due_time"]
                until_value = until_value or recent["reminder_until"]
                if not item:
                    save_last_reminder_times(due_value, until_value, lid)
        except Exception as exc:
            log_error(f"기존 업무의 마지막 알림 시간 조회 오류: {type(exc).__name__}: {exc}")

    return {
        "due_time": safe_hm(due_value, "09:00"),
        "reminder_until": safe_hm(until_value, "18:00"),
    }

def save_last_reminder_times(due_time, reminder_until, layer_id=None):
    """업무 저장에 성공한 시간값을 현재 레이어의 신규 등록 기본값으로 기억합니다."""
    try:
        due = normalize_hm(due_time)
        until = normalize_hm(reminder_until)
        lid = layer_id or ACTIVE_LAYER_ID
        with _sync_settings_lock:
            settings = load_ui_settings()
            store = settings.get(_LAST_REMINDER_TIMES_KEY)
            store = dict(store) if isinstance(store, dict) else {}
            store[lid] = {"due_time": due, "reminder_until": until}
            settings[_LAST_REMINDER_TIMES_KEY] = store
            save_ui_settings(settings)
    except Exception as exc:
        # 기본값 저장 실패가 업무 자체의 저장을 되돌리지는 않도록 기록만 남깁니다.
        log_error(f"마지막 알림 시간 저장 오류: {type(exc).__name__}: {exc}")


def _valid_color(value):
    text = str(value or "")
    return len(text) == 7 and text[0] == "#" and all(ch in "0123456789abcdefABCDEF" for ch in text[1:])


def clean_layer_name(text):
    return " ".join(str(text or "").split())[:20]


def layer_db_path(layer_id):
    if layer_id == DEFAULT_LAYER_ID:
        return BASE_DB_PATH
    safe = "".join(ch for ch in str(layer_id) if ch.isalnum() or ch in "-_")[:40] or "layer"
    return os.path.join(APP_DIR, f"smartwork_layer_{safe}.db")


def connect_db_at(path):
    """지정한 DB 파일에 연결합니다 (동기화 스레드처럼 전역 설정과 무관하게 쓸 때)."""
    con = sqlite3.connect(path, timeout=15.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def load_layers():
    """저장된 레이어 목록 [{'id','name','color'}]. 기본 레이어는 항상 맨 앞에 있습니다."""
    raw = load_ui_settings().get("layers")
    layers, seen, migrated = [], set(), False
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            lid = str(item.get("id") or "").strip()
            if not lid or lid in seen:
                continue
            seen.add(lid)
            name = clean_layer_name(item.get("name")) or (DEFAULT_LAYER_NAME if lid == DEFAULT_LAYER_ID else "레이어")
            color = item.get("color") if _valid_color(item.get("color")) else LAYER_COLORS[len(layers) % len(LAYER_COLORS)]
            layers.append({"id": lid, "name": name, "color": str(color)})
    default = next((l for l in layers if l["id"] == DEFAULT_LAYER_ID), None)
    if default is None:
        default = {"id": DEFAULT_LAYER_ID, "name": DEFAULT_LAYER_NAME, "color": LAYER_COLORS[0]}
    elif default["name"] == LEGACY_DEFAULT_LAYER_NAME:
        # 예전 기본 레이어 이름('기본')을 '회사'로 옮깁니다. 사용자가 다른 이름으로 바꾼 경우는 그대로 둡니다.
        default["name"] = DEFAULT_LAYER_NAME
        migrated = True
    layers = [default] + [l for l in layers if l["id"] != DEFAULT_LAYER_ID]
    layers = layers[:MAX_LAYERS]
    if migrated:
        try:
            save_layers(layers)
        except Exception as exc:
            log_error(f"기본 레이어 이름 옮기기 저장 오류: {type(exc).__name__}: {exc}")
    return layers


def save_layers(layers):
    with _sync_settings_lock:
        settings = load_ui_settings()
        settings["layers"] = [{"id": l["id"], "name": l["name"], "color": l["color"]} for l in layers]
        save_ui_settings(settings)


def load_active_layer_id(layers=None):
    ids = {l["id"] for l in (layers or load_layers())}
    saved = load_ui_settings().get("active_layer")
    return saved if saved in ids else DEFAULT_LAYER_ID


def save_active_layer_id(layer_id):
    with _sync_settings_lock:
        settings = load_ui_settings()
        settings["active_layer"] = layer_id
        save_ui_settings(settings)


def set_active_layer_id(layer_id):
    """화면에 보여 줄 레이어를 바꿉니다. (DB 연결 대상도 함께 바뀝니다)"""
    global ACTIVE_LAYER_ID, _CTX_LAYER_ID, DB_PATH
    ACTIVE_LAYER_ID = layer_id
    _CTX_LAYER_ID = layer_id
    DB_PATH = layer_db_path(layer_id)


def current_layer_id():
    return _CTX_LAYER_ID


@contextmanager
def layer_context(layer_id):
    """with 블록 안의 DB 함수들이 화면에 보이는 레이어가 아닌 layer_id 의 DB 를 쓰게 합니다.
    (알림은 모든 레이어가 계속 울려야 하므로 타이머가 레이어별로 이 안에서 확인합니다.
     블록 안에서는 대화상자/이벤트 루프를 돌리지 마세요.)"""
    global DB_PATH, _CTX_LAYER_ID
    prev_path, prev_layer = DB_PATH, _CTX_LAYER_ID
    DB_PATH = layer_db_path(layer_id)
    _CTX_LAYER_ID = layer_id
    try:
        yield
    finally:
        DB_PATH, _CTX_LAYER_ID = prev_path, prev_layer


def load_sync_settings(layer_id=None):
    """레이어별 동기화 설정(로그인 세션·자동 동기화 여부 등). layer_id 를 생략하면 화면에 보이는 레이어."""
    lid = layer_id or ACTIVE_LAYER_ID
    settings = load_ui_settings()
    if lid == DEFAULT_LAYER_ID:
        data = settings.get("sync")
    else:
        store = settings.get("layer_sync")
        data = store.get(lid) if isinstance(store, dict) else None
    return data if isinstance(data, dict) else {}


def update_sync_settings(layer_id=None, **changes):
    """동기화 설정을 ui_settings.json 에 저장합니다. 기본 레이어는 'sync', 나머지는 'layer_sync' 아래에 둡니다."""
    lid = layer_id or ACTIVE_LAYER_ID
    with _sync_settings_lock:
        settings = load_ui_settings()
        if lid == DEFAULT_LAYER_ID:
            sync = settings.get("sync")
            sync = dict(sync) if isinstance(sync, dict) else {}
            sync.update(changes)
            settings["sync"] = sync
        else:
            store = settings.get("layer_sync")
            store = dict(store) if isinstance(store, dict) else {}
            sync = store.get(lid)
            sync = dict(sync) if isinstance(sync, dict) else {}
            sync.update(changes)
            store[lid] = sync
            settings["layer_sync"] = store
        save_ui_settings(settings)


def remove_layer_sync_settings(layer_id):
    with _sync_settings_lock:
        settings = load_ui_settings()
        store = settings.get("layer_sync")
        if isinstance(store, dict) and layer_id in store:
            store = dict(store)
            del store[layer_id]
            settings["layer_sync"] = store
            save_ui_settings(settings)


WEEKDAYS = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]
FREQ_LABELS = {"daily": "매일", "weekly": "매주", "monthly": "매월", "interval": "N일마다"}
LABEL_FREQS = {v: k for k, v in FREQ_LABELS.items()}
HOLIDAY_CACHE = {}

# 같은 프로그램 중복 실행 방지 (로컬 소켓으로 이미 실행 중인 창을 불러옴)
def single_instance_name():
    digest = hashlib.md5(os.path.normcase(BASE_DB_PATH).encode("utf-8")).hexdigest()[:12]
    return f"{APP_NAME}-{digest}"


def notify_running_instance(name):
    """이미 실행 중인 프로그램이 있으면 창을 띄우라고 알리고 True 를 반환합니다."""
    sock = QLocalSocket()
    sock.connectToServer(name)
    if sock.waitForConnected(500):
        sock.write(b"show")
        sock.waitForBytesWritten(500)
        sock.disconnectFromServer()
        return True
    return False


def start_instance_server(name):
    """(서버, 이미실행중) 을 반환합니다. 서버를 못 만들어도 프로그램은 계속 실행합니다."""
    QLocalServer.removeServer(name)  # 비정상 종료로 남은 찌꺼기 정리
    server = QLocalServer()
    if server.listen(name):
        return server, False
    if server.serverError() == QAbstractSocket.SocketError.AddressInUseError:
        return None, True
    log_error(f"중복 실행 방지 서버 시작 실패: {server.errorString()}")
    return None, False


def format_day(day):
    return f"{day.year}년 {day.month:02d}월 {day.day:02d}일 ({WEEKDAYS[day.weekday()]})"


def format_today():
    return format_day(date.today())


def connect_db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def db_session():
    """커밋/롤백 후 연결을 확실히 닫는 컨텍스트 매니저."""
    con = connect_db()
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def normalize_hm(text):
    """'9:00' 같은 입력을 '09:00'으로 정규화합니다. 형식이 틀리면 ValueError.
    콜론 없이 숫자만 입력해도 됩니다. (1000 → 10:00, 930 → 09:30, 9 → 09:00)"""
    s = str(text).strip()
    if s.isdigit():
        if len(s) in (3, 4):
            s = f"{s[:-2]}:{s[-2:]}"
        elif len(s) in (1, 2):
            s = f"{s}:00"
    return datetime.strptime(s, "%H:%M").strftime("%H:%M")


class TimeEdit(QLineEdit):
    """시간 입력 칸. 숫자 4개(예: 1000)를 치면 자동으로 10:00 처럼 ':'를 넣어 줍니다."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setMaxLength(5)
        self.setPlaceholderText("예: 1000")
        self.textEdited.connect(self._auto_colon)

    def _auto_colon(self, text):
        if ":" in text:
            return  # 직접 ':'를 친 경우는 그대로 둠
        digits = "".join(ch for ch in text if ch.isdigit())[:4]
        formatted = f"{digits[:2]}:{digits[2:]}" if len(digits) == 4 else digits
        if formatted != text:
            self.setText(formatted)


def safe_hm(value, default):
    try:
        return normalize_hm(value)
    except (ValueError, TypeError):
        return default


def cell_to_hm(value, default):
    """엑셀 셀 값(문자열/시간 서식)을 HH:MM으로 변환합니다."""
    if hasattr(value, "strftime"):
        return value.strftime("%H:%M")
    text = str(value).strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).strftime("%H:%M")
        except ValueError:
            pass
    return default


def cell_to_ymd(value):
    """엑셀 셀 값(날짜 서식/문자열)을 YYYY-MM-DD로 변환합니다. 비어 있거나 틀리면 ''(종료일 없음)."""
    if not value:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def init_db():
    with db_session() as con:
        categories_existed = bool(con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='categories'").fetchone())
        con.executescript("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            detail TEXT DEFAULT '',
            category TEXT DEFAULT '',
            frequency TEXT NOT NULL DEFAULT 'weekly',
            weekday INTEGER DEFAULT 0,
            monthday INTEGER DEFAULT 1,
            due_time TEXT DEFAULT '09:00',
            reminder_interval INTEGER NOT NULL DEFAULT 0,
            reminder_until TEXT DEFAULT '18:00',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            end_date TEXT DEFAULT '',
            holiday_alert INTEGER NOT NULL DEFAULT 0,
            interval_days INTEGER NOT NULL DEFAULT 1,
            start_date TEXT DEFAULT '',
            repeat_until_done INTEGER NOT NULL DEFAULT 0,
            sort INTEGER
        );
        CREATE TABLE IF NOT EXISTS occurrences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            due_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '미완료',
            completed_at TEXT,
            reminder_sent INTEGER NOT NULL DEFAULT 0,
            UNIQUE(task_id, due_date),
            FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS daily_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            due_date TEXT NOT NULL,
            title TEXT NOT NULL,
            detail TEXT DEFAULT '',
            category TEXT DEFAULT '',
            due_time TEXT DEFAULT '09:00',
            reminder_interval INTEGER NOT NULL DEFAULT 0,
            reminder_until TEXT DEFAULT '18:00',
            status TEXT NOT NULL DEFAULT '미완료',
            completed_at TEXT,
            last_reminded_at TEXT,
            created_at TEXT NOT NULL,
            end_date TEXT DEFAULT '',
            carry_over INTEGER NOT NULL DEFAULT 0,
            sort INTEGER
        );
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            sort_order INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS active_notifications (
            task_kind TEXT NOT NULL,
            task_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            pos_x INTEGER,
            pos_y INTEGER,
            created_at TEXT NOT NULL,
            PRIMARY KEY (task_kind, task_id)
        );
        CREATE TABLE IF NOT EXISTS memo (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            pinned INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            edited_at TEXT NOT NULL,
            dirty INTEGER NOT NULL DEFAULT 1
        );
        """)
        # 기존 데이터베이스에도 재알림 설정 열을 추가합니다.
        task_columns = {row["name"] for row in con.execute("PRAGMA table_info(tasks)").fetchall()}
        if "reminder_interval" not in task_columns:
            con.execute("ALTER TABLE tasks ADD COLUMN reminder_interval INTEGER NOT NULL DEFAULT 0")
        if "reminder_until" not in task_columns:
            con.execute("ALTER TABLE tasks ADD COLUMN reminder_until TEXT DEFAULT '18:00'")
        if "end_date" not in task_columns:
            con.execute("ALTER TABLE tasks ADD COLUMN end_date TEXT DEFAULT ''")
        if "holiday_alert" not in task_columns:
            con.execute("ALTER TABLE tasks ADD COLUMN holiday_alert INTEGER NOT NULL DEFAULT 0")
            # 앞서 전체 설정으로 휴일 알림을 켜 두었다면 기존 업무에 그대로 이어서 적용
            if load_ui_settings().get("alert_on_non_working_days"):
                con.execute("UPDATE tasks SET holiday_alert=1")
        if "interval_days" not in task_columns:
            # 'N일마다' 반복: 며칠 간격인지
            con.execute("ALTER TABLE tasks ADD COLUMN interval_days INTEGER NOT NULL DEFAULT 1")
        if "start_date" not in task_columns:
            # 'N일마다' 반복의 기준일(첫 회차 날짜). 이 날짜부터 N일 간격으로 돌아옵니다.
            con.execute("ALTER TABLE tasks ADD COLUMN start_date TEXT DEFAULT ''")
        if "repeat_until_done" not in task_columns:
            # 반복 업무의 각 회차를 완료할 때까지 매일 같은 시간에 다시 알릴지 여부
            con.execute("ALTER TABLE tasks ADD COLUMN repeat_until_done INTEGER NOT NULL DEFAULT 0")
        if "sort" not in task_columns:
            # 사용자가 매긴 업무 순서 번호(1,2,3…). 웹/PWA 와 같은 값을 동기화합니다.
            con.execute("ALTER TABLE tasks ADD COLUMN sort INTEGER")
        occurrence_columns = {row["name"] for row in con.execute("PRAGMA table_info(occurrences)").fetchall()}
        if "last_reminded_at" not in occurrence_columns:
            con.execute("ALTER TABLE occurrences ADD COLUMN last_reminded_at TEXT")
        if "notify_done" not in occurrence_columns:
            # '이번만 완료': 알림창에서 이번 회차를 완료한 표시 (프로그램의 이번 회차 완료와 함께 처리됨)
            con.execute("ALTER TABLE occurrences ADD COLUMN notify_done INTEGER NOT NULL DEFAULT 0")
        if "notify_done_at" not in occurrence_columns:
            con.execute("ALTER TABLE occurrences ADD COLUMN notify_done_at TEXT")
        con.execute("UPDATE occurrences SET status='완료', completed_at=COALESCE(notify_done_at, completed_at) "
                    "WHERE notify_done=1 AND status!='완료'")  # 예전 방식으로 '이번만 완료'만 눌린 회차 정리
        daily_columns = {row["name"] for row in con.execute("PRAGMA table_info(daily_tasks)").fetchall()}
        if "end_date" not in daily_columns:
            # 며칠간 진행되는 '기간 업무': 비어 있으면 하루짜리(기존 당일 업무), 값이 있으면 시작일~종료일
            con.execute("ALTER TABLE daily_tasks ADD COLUMN end_date TEXT DEFAULT ''")
        if "carry_over" not in daily_columns:
            # '계속 업무': 완료할 때까지 주말·공휴일을 뺀 매 근무일에 자동으로 당일 업무로 다시 올라옴
            con.execute("ALTER TABLE daily_tasks ADD COLUMN carry_over INTEGER NOT NULL DEFAULT 0")
        if "sort" not in daily_columns:
            # 사용자가 매긴 업무 순서 번호(1,2,3…). 웹/PWA 와 같은 값을 동기화합니다.
            con.execute("ALTER TABLE daily_tasks ADD COLUMN sort INTEGER")
        if not categories_existed:
            # 분류 목록이 처음 만들어질 때: 이미 등록된 업무에서 쓰던 분류를 선택 목록으로 가져옵니다.
            old_rows = con.execute(
                "SELECT TRIM(category) AS name FROM tasks WHERE TRIM(COALESCE(category,'')) <> '' "
                "UNION SELECT TRIM(category) FROM daily_tasks WHERE TRIM(COALESCE(category,'')) <> '' "
                "ORDER BY name").fetchall()
            for old_row in old_rows:
                ensure_category(con, old_row["name"])


# ---------------------------------------------------------------------------
# 분류 목록 (선택 상자에 나타날 항목을 사용자가 직접 만들고 관리)
# ---------------------------------------------------------------------------
    # 단계별 업무 전용 테이블: 기존 업무/알림 테이블은 수정하지 않습니다.
    with db_session() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS stage_templates (
            id TEXT PRIMARY KEY, category TEXT NOT NULL, name TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stage_template_items (
            id TEXT PRIMARY KEY, template_id TEXT NOT NULL, parent_id TEXT DEFAULT '',
            title TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS task_stage_sets (
            id TEXT PRIMARY KEY, task_kind TEXT NOT NULL, task_uuid TEXT NOT NULL,
            task_local_id TEXT DEFAULT '', template_id TEXT DEFAULT '',
            template_name TEXT NOT NULL DEFAULT '', task_completed INTEGER NOT NULL DEFAULT 0,
            task_completed_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(task_kind, task_uuid)
        );
        CREATE TABLE IF NOT EXISTS task_stages (
            id TEXT PRIMARY KEY, stage_set_id TEXT NOT NULL, parent_id TEXT DEFAULT '',
            title TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0,
            completed INTEGER NOT NULL DEFAULT 0, completed_at TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stage_history (
            id TEXT PRIMARY KEY, stage_set_id TEXT NOT NULL, stage_id TEXT NOT NULL,
            action TEXT NOT NULL, changed_at TEXT NOT NULL, note TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_stage_templates_category ON stage_templates(category, sort_order);
        CREATE INDEX IF NOT EXISTS idx_task_stages_set_order ON task_stages(stage_set_id, sort_order);
        -- 단계별 업무(당일 업무와 별개로 등록): 업무 정보 + 알림 설정
        CREATE TABLE IF NOT EXISTS stage_tasks (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, detail TEXT DEFAULT '', category TEXT DEFAULT '',
            due_date TEXT NOT NULL, end_date TEXT DEFAULT '', due_time TEXT DEFAULT '09:00',
            reminder_interval INTEGER NOT NULL DEFAULT 0, reminder_until TEXT DEFAULT '18:00',
            notify_enabled INTEGER NOT NULL DEFAULT 1, last_reminded_at TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        -- 떠 있는 단계 알림창 기록(재실행 복원용): 위치와 보고 있던 단계
        CREATE TABLE IF NOT EXISTS stage_active_notifications (
            stage_task_id TEXT PRIMARY KEY, pos_x INTEGER, pos_y INTEGER,
            current_index INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        -- 단계 안의 소단계(체크리스트)
        CREATE TABLE IF NOT EXISTS stage_substeps (
            id TEXT PRIMARY KEY, stage_id TEXT NOT NULL, title TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0, completed INTEGER NOT NULL DEFAULT 0, completed_at TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        -- 단계별 첨부파일 (파일 자체는 프로그램 폴더의 stage_files/<단계id>/ 에 복사해 보관)
        CREATE TABLE IF NOT EXISTS stage_attachments (
            id TEXT PRIMARY KEY, stage_id TEXT NOT NULL, file_name TEXT NOT NULL, stored_name TEXT NOT NULL,
            size INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_stage_substeps_stage ON stage_substeps(stage_id, sort_order);
        CREATE INDEX IF NOT EXISTS idx_stage_attachments_stage ON stage_attachments(stage_id);
        """)
        # 단계별 메모(챙길 서류/행동) 열을 기존 DB에도 추가합니다.
        stage_cols = {row["name"] for row in con.execute("PRAGMA table_info(task_stages)").fetchall()}
        if "memo" not in stage_cols:
            con.execute("ALTER TABLE task_stages ADD COLUMN memo TEXT DEFAULT ''")
        tpl_cols = {row["name"] for row in con.execute("PRAGMA table_info(stage_template_items)").fetchall()}
        if "memo" not in tpl_cols:
            con.execute("ALTER TABLE stage_template_items ADD COLUMN memo TEXT DEFAULT ''")
        if "substeps" not in tpl_cols:
            con.execute("ALTER TABLE stage_template_items ADD COLUMN substeps TEXT DEFAULT ''")

def ensure_category(con, name):
    """분류 목록에 없으면 추가합니다. 새로 추가했으면 True."""
    name = " ".join(str(name or "").split())
    if not name or con.execute("SELECT 1 FROM categories WHERE name=?", (name,)).fetchone():
        return False
    order = con.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM categories").fetchone()[0]
    con.execute("INSERT INTO categories(name, sort_order) VALUES (?, ?)", (name, order))
    return True


def load_categories():
    with db_session() as con:
        return [r["name"] for r in con.execute("SELECT name FROM categories ORDER BY sort_order, id").fetchall()]


def rename_category(old, new):
    """분류 이름을 바꾸고, 이미 등록된 업무의 분류도 같이 바꿉니다."""
    new = " ".join(str(new or "").split())
    if not new:
        raise ValueError("분류 이름을 입력해 주세요.")
    with db_session() as con:
        if con.execute("SELECT 1 FROM categories WHERE name=? AND name<>?", (new, old)).fetchone():
            raise ValueError("이미 있는 분류 이름입니다.")
        con.execute("UPDATE categories SET name=? WHERE name=?", (new, old))
        con.execute("UPDATE tasks SET category=? WHERE TRIM(category)=?", (new, old))
        con.execute("UPDATE daily_tasks SET category=? WHERE TRIM(category)=?", (new, old))


def delete_category(name):
    """선택 목록에서만 지웁니다. 이미 등록된 업무에 적힌 분류는 그대로 남습니다."""
    with db_session() as con:
        con.execute("DELETE FROM categories WHERE name=?", (name,))


def is_non_working_day(day):
    if day.weekday() >= 5:
        return True
    if holidays_lib is None:
        return False
    if day.year not in HOLIDAY_CACHE:
        HOLIDAY_CACHE[day.year] = holidays_lib.country_holidays("KR", years=[day.year], observed=True)
    return day in HOLIDAY_CACHE[day.year]


def alert_date_for(due_day, holiday_alert=False):
    """알림이 울리는 날짜. holiday_alert=True 면 주말·공휴일에도 예정일 당일에 울리고,
    False 면 주말·공휴일은 직전 평일로 앞당깁니다."""
    if holiday_alert or not is_non_working_day(due_day):
        return due_day
    candidate = due_day - timedelta(days=1)
    while is_non_working_day(candidate):
        candidate -= timedelta(days=1)
    return candidate


MAX_INTERVAL_DAYS = 365


def task_interval_days(task):
    """'N일마다' 업무의 간격(일). 값이 이상하면 1~365 범위로 맞춥니다."""
    try:
        n = int(task["interval_days"] or 1)
    except (ValueError, TypeError, IndexError, KeyError):
        n = 1
    return min(max(n, 1), MAX_INTERVAL_DAYS)


def task_interval_anchor(task):
    """'N일마다' 업무의 기준일(첫 회차). 비어 있으면 업무를 등록한 날을 기준으로 합니다."""
    for key in ("start_date", "created_at"):
        try:
            text = str(task[key] or "")[:10]
        except (IndexError, KeyError):
            text = ""
        if text:
            try:
                return date.fromisoformat(text)
            except ValueError:
                pass
    return date.today()


def task_schedule_text(task):
    """반복 일정을 사람이 읽는 글자로: 매일 / 매주 월요일 / 매월 5일 / 7일마다"""
    freq = task["frequency"]
    if freq == "weekly":
        try:
            return f"매주 {WEEKDAYS[int(task['weekday'] or 0)]}"
        except (IndexError, ValueError, TypeError):
            return "매주"
    if freq == "monthly":
        return f"매월 {int(task['monthday'] or 1)}일"
    if freq == "interval":
        return f"{task_interval_days(task)}일마다"
    return "매일"


def task_is_due(task, day):
    freq = task["frequency"]
    if freq == "daily":
        return True
    if freq == "interval":
        # 기준일 당일부터 N일 간격 (기준일 이전 날짜에는 만들지 않음)
        diff = (day - task_interval_anchor(task)).days
        return diff >= 0 and diff % task_interval_days(task) == 0
    if freq == "weekly":
        return day.weekday() == int(task["weekday"])
    if freq == "monthly":
        return day.day == min(int(task["monthday"]), calendar.monthrange(day.year, day.month)[1])
    return False


def task_skips_day(task, day):
    """'매일' 반복 업무는 주말·공휴일에 알림을 아예 건너뜁니다. (업무별 '휴' 버튼을 켠 경우는 제외)
    매주/매월 업무는 예정일이 휴일이면 기존처럼 직전 평일로 앞당겨 알립니다."""
    return (task["frequency"] == "daily" and not task["holiday_alert"]
            and is_non_working_day(day))


def normalize_search_text(text):
    """검색용으로 글자를 정리합니다: 띄어쓰기·줄바꿈·탭을 모두 없애고 대소문자를 구분하지 않게 합니다."""
    text = unicodedata.normalize("NFC", str(text or ""))
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff"):    # 눈에 안 보이는 글자
        text = text.replace(ch, "")
    return "".join(text.split()).casefold()


def task_matches_query(query, fields):
    """띄어쓰기와 상관없이 글자가 이어서 들어 있으면 찾습니다. (예: '월말보고' = '월말 보고')
    검색어를 띄어 쓴 경우 단어 순서가 달라도 모든 단어가 들어 있으면 찾습니다."""
    joined = normalize_search_text(query)
    if not joined:
        return False
    normalized = [normalize_search_text(f) for f in fields]
    if any(joined in n for n in normalized):
        return True
    tokens = [normalize_search_text(t) for t in unicodedata.normalize("NFC", str(query or "")).split()]
    tokens = [t for t in tokens if t]
    if len(tokens) > 1:
        combined = "\n".join(normalized)
        return all(t in combined for t in tokens)
    return False


def daily_span(row):
    """당일/기간 업무의 (시작일, 종료일)을 돌려줍니다. 종료일이 비어 있으면 하루짜리(시작일=종료일).
    날짜 값이 올바르지 않으면 None."""
    try:
        start = date.fromisoformat(str(row["due_date"]))
    except (ValueError, TypeError):
        return None
    end = start
    text = str(row["end_date"] or "")
    if text:
        try:
            end = max(date.fromisoformat(text), start)
        except ValueError:
            pass
    return start, end


def format_daily_period(span):
    """표에 보여줄 날짜 글자와 말풍선(툴팁)을 돌려줍니다. 하루짜리는 툴팁 없음."""
    start, end = span
    if end <= start:
        return start.isoformat(), ""
    days = (end - start).days + 1
    tip = f"{start.isoformat()} ~ {end.isoformat()} ({days}일간)"
    if start.year == end.year:
        return f"{start:%m-%d} ~ {end:%m-%d}", tip
    return f"{start.isoformat()} ~ {end.isoformat()}", tip


CARRY_ROLLED = []   # 날짜가 넘어간 '계속 업무' (레이어, id) (타이머가 옛 알림창을 닫는 데 씁니다)


def next_working_day(day):
    """day 당일을 포함해, 주말·공휴일이 아닌 가장 가까운 날짜."""
    while is_non_working_day(day):
        day += timedelta(days=1)
    return day


def roll_carry_over_tasks(today=None):
    """'계속 업무'(완료 전까지 계속)를 오늘(주말·공휴일이면 다음 근무일)로 옮깁니다.
    같은 업무 한 건의 날짜만 앞으로 옮기므로 알림 시간/재알림 설정은 그대로 매일 반복됩니다.
    옮긴 업무 id 목록을 돌려줍니다."""
    today = today or date.today()
    target = next_working_day(today).isoformat()
    moved = []
    with db_session() as con:
        rows = con.execute(
            "SELECT id, due_date FROM daily_tasks WHERE carry_over=1 AND status!='완료' AND due_date<?",
            (target,)).fetchall()
        for r in rows:
            con.execute("UPDATE daily_tasks SET due_date=?, end_date='', last_reminded_at=NULL WHERE id=?",
                        (target, r["id"]))
            con.execute("DELETE FROM active_notifications WHERE task_kind='daily' AND task_id=?", (r["id"],))
            moved.append(r["id"])
    CARRY_ROLLED.extend((current_layer_id(), i) for i in moved)   # (레이어, id): 레이어마다 id 가 겹칠 수 있음
    return moved


def ensure_occurrences(days_ahead=35, start=None):
    roll_carry_over_tasks()
    start = start or date.today()
    with db_session() as con:
        tasks = con.execute("SELECT * FROM tasks WHERE enabled=1").fetchall()
        for offset in range(days_ahead + 1):
            day = start + timedelta(days=offset)
            for task in tasks:
                end_text = str(task["end_date"] or "")
                if end_text and day.isoformat() > end_text:
                    continue  # 반복 종료일이 지난 날짜는 만들지 않음
                if task_skips_day(task, day):
                    # 주말·공휴일: 만들지 않고, 이미 만들어진 미완료 회차도 지움
                    con.execute("DELETE FROM occurrences WHERE task_id=? AND due_date=? AND status!='완료'",
                                (task["id"], day.isoformat()))
                    continue
                if task_is_due(task, day):
                    con.execute(
                        "INSERT OR IGNORE INTO occurrences(task_id, due_date) VALUES (?, ?)",
                        (task["id"], day.isoformat())
                    )


def fetch_task_status(task_kind, task_id):
    """알림창이 가리키는 업무의 (상태, 완료시각)을 반환합니다. 업무가 삭제됐거나 미완료 상태로 비활성화됐으면 None."""
    with db_session() as con:
        if task_kind == "daily":
            row = con.execute("SELECT status, completed_at FROM daily_tasks WHERE id=?", (task_id,)).fetchone()
        else:
            row = con.execute(
                "SELECT o.status, o.completed_at, o.notify_done, o.notify_done_at, t.enabled "
                "FROM occurrences o JOIN tasks t ON t.id=o.task_id WHERE o.id=?",
                (task_id,),
            ).fetchone()
    if not row:
        return None
    if task_kind != "daily":
        if row["status"] != "완료" and row["notify_done"]:
            # 알림창에서 '이번만 완료'를 누른 회차: 알림창에는 완료로 보이지만 DB 상태는 그대로 미완료
            return ("완료", row["notify_done_at"])
        if not bool(row["enabled"]) and row["status"] != "완료":
            # 반복 업무가 미완료 상태에서 비활성화(알림 끔)되면 오늘의 업무에서도 빠지므로 알림창도 닫습니다.
            return None
    return (row["status"], row["completed_at"])


def complete_occurrence_permanently(occurrence_id):
    """반복 업무를 '영구 완료'합니다.
    - 이번 회차를 완료 처리하고
    - 해당 반복 업무의 알림을 꺼서(enabled=0) 다음 주기부터는 더 이상 울리지 않게 하며
    - 아직 완료하지 않은 앞으로의 예정 회차는 지웁니다. (완료 이력은 그대로 보존)
    다시 알림을 받으려면 반복 업무 설정 표의 '알림' ● 버튼을 눌러 사용으로 바꾸면 됩니다."""
    with db_session() as con:
        row = con.execute("SELECT task_id FROM occurrences WHERE id=?", (occurrence_id,)).fetchone()
        if row is None:
            return False
        task_id = row["task_id"]
        con.execute("UPDATE occurrences SET status='완료', completed_at=? WHERE id=?",
                    (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), occurrence_id))
        con.execute("UPDATE tasks SET enabled=0, sort=NULL WHERE id=?", (task_id,))
        con.execute("DELETE FROM occurrences WHERE task_id=? AND status!='완료' AND id!=?",
                    (task_id, occurrence_id))
    return True


# ---------------------------------------------------------------------------
# 열려 있는 알림창 저장/복원
#   - 알림창이 뜨면 DB에 기록하고, 사용자가 × 로 닫을 때만 기록을 지웁니다.
#   - 컴퓨터 종료/프로그램 재시작으로 사라진 알림창은 다음 실행 때 다시 띄웁니다.
# ---------------------------------------------------------------------------
def save_active_notification(task_kind, task_id, title, message):
    with db_session() as con:
        con.execute(
            "INSERT OR IGNORE INTO active_notifications "
            "(task_kind, task_id, title, message, created_at) VALUES (?,?,?,?,?)",
            (task_kind, task_id, title, message, datetime.now().isoformat(timespec="seconds"))
        )
        con.execute(
            "UPDATE active_notifications SET title=?, message=? WHERE task_kind=? AND task_id=?",
            (title, message, task_kind, task_id)
        )


def update_active_notification_message(task_kind, task_id, message):
    with db_session() as con:
        con.execute(
            "UPDATE active_notifications SET message=? WHERE task_kind=? AND task_id=?",
            (message, task_kind, task_id)
        )


def update_active_notification_pos(task_kind, task_id, x, y):
    """알림창 위치를 저장합니다. x/y 가 None 이면 사용자 지정 위치를 지웁니다."""
    with db_session() as con:
        con.execute(
            "UPDATE active_notifications SET pos_x=?, pos_y=? WHERE task_kind=? AND task_id=?",
            (int(x) if x is not None else None,
             int(y) if y is not None else None, task_kind, task_id)
        )


def delete_active_notification(task_kind, task_id):
    with db_session() as con:
        con.execute("DELETE FROM active_notifications WHERE task_kind=? AND task_id=?",
                    (task_kind, task_id))


def load_active_notifications():
    with db_session() as con:
        return con.execute(
            "SELECT task_kind, task_id, title, message, pos_x, pos_y "
            "FROM active_notifications ORDER BY created_at, rowid"
        ).fetchall()


def fetch_task_message(task_kind, task_id):
    """업무의 현재 DB 내용으로 알림창에 표시할 문구를 만듭니다. 업무가 삭제됐으면 None.
    (알림이 처음 만들어질 때의 문구 규칙과 동일합니다.)"""
    with db_session() as con:
        if task_kind == "daily":
            row = con.execute("SELECT title FROM daily_tasks WHERE id=?", (task_id,)).fetchone()
        else:
            row = con.execute(
                "SELECT t.title, o.due_date, t.holiday_alert FROM occurrences o "
                "JOIN tasks t ON t.id=o.task_id WHERE o.id=?", (task_id,)).fetchone()
    if not row:
        return None
    message = f"{row['title']}"
    if task_kind != "daily":
        try:
            due_day = date.fromisoformat(row["due_date"])
            if alert_date_for(due_day, bool(row["holiday_alert"])) != due_day:
                message += f"\n원래 예정일: {due_day.isoformat()}"
        except ValueError:
            pass
    return message


def fetch_task_alert_day(task_kind, task_id):
    """알림이 울리는 날짜(date)를 반환합니다. 업무가 없거나 값이 올바르지 않으면 None.
    (여러 날 진행되는 기간 업무는 마지막 날 = 종료 날짜를 돌려줍니다.)"""
    with db_session() as con:
        if task_kind == "daily":
            row = con.execute("SELECT due_date, end_date FROM daily_tasks WHERE id=?", (task_id,)).fetchone()
        else:
            row = con.execute(
                "SELECT o.due_date, o.status, o.completed_at, o.notify_done, t.holiday_alert, t.enabled, t.repeat_until_done "
                "FROM occurrences o JOIN tasks t ON t.id=o.task_id WHERE o.id=?", (task_id,)).fetchone()
    if not row:
        return None
    if task_kind == "daily":
        span = daily_span(row)
        return span[1] if span else None
    try:
        day = date.fromisoformat(row["due_date"])
    except ValueError:
        return None
    if bool(row["repeat_until_done"]):
        if row["status"] != "완료" and bool(row["enabled"]) and not row["notify_done"]:
            return max(alert_date_for(day, bool(row["holiday_alert"])), date.today())
        # 미완료 회차를 오늘 완료했다면 완료 표시도 오늘 하루 유지합니다.
        if row["status"] == "완료" and str(row["completed_at"] or "")[:10] == date.today().isoformat():
            return date.today()
    return alert_date_for(day, bool(row["holiday_alert"]))


def fetch_task_deadline(task_kind, task_id):
    """업무의 알림 종료 시각(datetime)을 반환합니다. 업무가 없거나 값이 올바르지 않으면 None.

    - 당일 업무: 업무 날짜 + 종료 시각
    - 반복 업무: 실제 알림이 울리는 날(휴일이면 앞당겨진 날) + 종료 시각
    """
    with db_session() as con:
        if task_kind == "daily":
            row = con.execute("SELECT due_date, end_date, reminder_until FROM daily_tasks WHERE id=?",
                              (task_id,)).fetchone()
        else:
            row = con.execute(
                "SELECT o.due_date, o.status, o.notify_done, t.reminder_until, t.holiday_alert, "
                "t.enabled, t.repeat_until_done FROM occurrences o "
                "JOIN tasks t ON t.id=o.task_id WHERE o.id=?", (task_id,)).fetchone()
    if not row:
        return None
    try:
        day = date.fromisoformat(row["due_date"])
        if task_kind == "daily":
            span = daily_span(row)
            if span:  # 기간 업무: 오늘이 기간 안이면 '오늘'의 종료 시각을 기준으로 함
                day = min(max(date.today(), span[0]), span[1])
        else:
            day = alert_date_for(day, bool(row["holiday_alert"]))
            if (bool(row["repeat_until_done"]) and bool(row["enabled"])
                    and row["status"] != "완료" and not row["notify_done"]):
                day = max(day, date.today())
        hm = safe_hm(row["reminder_until"], "18:00")
        return datetime.fromisoformat(f"{day.isoformat()} {hm}")
    except ValueError:
        return None


# ───────────── 알림창을 항상 다른 창들 맨 앞에 두기 (Windows) ─────────────
def _hwnd_of(widget):
    try:
        return int(widget.winId())
    except Exception:
        return 0


def force_topmost(widget):
    """창을 '항상 위' 층의 맨 앞으로 올립니다. 포커스는 가져오지 않습니다(입력 중인 작업을 방해하지 않게)."""
    try:
        if os.name == "nt":
            import ctypes
            hwnd = _hwnd_of(widget)
            if hwnd:
                HWND_TOPMOST = ctypes.c_void_p(-1)
                # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW
                ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(hwnd), HWND_TOPMOST, 0, 0, 0, 0,
                                                  0x0001 | 0x0002 | 0x0010 | 0x0040)
                return
        widget.raise_()
    except Exception:
        pass


def is_covered_by_foreign_window(widgets):
    """우리 알림창 위에 다른 프로그램의 창이 덮여 있으면 True. (Windows 에서만 확인, 그 외는 항상 False)"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetWindow.restype = ctypes.c_void_p
        user32.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        ours = {_hwnd_of(w) for w in widgets}
        ours.discard(0)
        for hwnd in ours:
            above = user32.GetWindow(ctypes.c_void_p(hwnd), 3)      # GW_HWNDPREV: 바로 위에 있는 창
            guard = 0
            while above and guard < 400:
                guard += 1
                if above not in ours and user32.IsWindowVisible(ctypes.c_void_p(above)):
                    return True
                above = user32.GetWindow(ctypes.c_void_p(above), 3)
        return False
    except Exception:
        return True    # 확인에 실패하면 그냥 올려 둡니다


class PersistentNotification(QWidget):
    """오른쪽 아래에 표시되며 사용자가 × 버튼으로 닫을 때까지 유지되는 알림창.

    완료 / 미완료 버튼으로 상태를 바꿔도 알림창은 닫히지 않습니다.
    """
    STATUS_DONE = "완료"
    STATUS_PENDING = "미완료"

    def __init__(self, title, message, on_set_status, on_closed,
                 status="미완료", completed_at=None, on_open=None, on_moved=None, parent=None,
                 on_permanent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.on_permanent = on_permanent  # 반복 업무에만 전달됨 (영구 완료 버튼 표시용)
        self.on_set_status = on_set_status
        self.on_closed = on_closed
        self.on_open = on_open
        self.on_moved = on_moved
        self.dismissed_by_user = False  # × 버튼으로 직접 닫았을 때만 True
        self._urgent = False         # 종료 시각 임박 -> 빨간색 깜빡임
        self._blink_on = False
        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(BLINK_INTERVAL_MS)
        self._blink_timer.timeout.connect(self._toggle_blink)
        self.current_status = status
        self.user_moved = False      # 사용자가 직접 옮긴 알림은 자동 정렬에서 제외
        self.collapsed = False       # 알림 버튼으로 '모두 숨기기' 해서 잠시 숨겨진 상태
        self._home_pos = None        # 숨기기 직전 위치 (사용자가 옮긴 알림을 되돌릴 때 사용)
        self._free_pos = None        # 사용자가 직접 옮겨 둔 자리 (한 줄 정리를 풀 때 되돌아갈 곳)
        self._drag_offset = None
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)  # 모서리 바깥만 투명하게
        self.setWindowTitle(title)
        self.setObjectName("persistentNotification")
        self.setToolTip("다른 알림창 위로 끌어 놓으면 알림 순서를 바꿀 수 있습니다.\n빈 공간에 놓으면 원하는 위치로 이동합니다.")
        width = 350 if on_permanent is not None else 260
        self.setFixedWidth(width)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 8, 8)
        outer.setSpacing(6)

        # 1줄: 순서 번호 배지 + 업무 내용 + 닫기 버튼
        top = QHBoxLayout()
        top.setSpacing(4)
        self.order_number = None
        self.order_badge = QLabel("")
        self.order_badge.setAlignment(Qt.AlignCenter)
        self.order_badge.setFixedSize(22, 22)
        self.order_badge.setStyleSheet(
            f"QLabel {{ background: {ACCENT}; color: #1b1b1b; border-radius: 11px; "
            "font-size: 9pt; font-weight: 800; }"
        )
        self.order_badge.setVisible(False)
        top.addWidget(self.order_badge, 0, Qt.AlignTop)
        body = QLabel(message)
        self.body_label = body
        self.message_text = message
        self._outer = outer
        self._fixed_width = width
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        body.setTextFormat(Qt.PlainText)
        body.setToolTip("끌어서 다른 알림 위에 놓으면 순서를 바꿉니다(업무 순서 번호도 함께 바뀝니다).")
        body.setFixedWidth(width - 12 - 8 - 20 - 4 - 26)
        body.setStyleSheet(
            "font-size: 12px; font-weight: 700; color: #ffffff; "
            "background: transparent; padding: 0px; margin: 0px;"
        )
        top.addWidget(body, 1)

        close_button = QPushButton("×")
        close_button.setFixedSize(20, 20)
        close_button.setToolTip("알림 닫기")
        close_button.setStyleSheet(
            "QPushButton { color: #ffffff; background: transparent; border: none; "
            "font-size: 16px; font-weight: bold; padding: 0px; }"
            "QPushButton:hover { background: #555555; border-radius: 4px; }"
        )
        close_button.clicked.connect(self.dismiss)
        top.addWidget(close_button, 0, Qt.AlignTop)
        outer.addLayout(top)

        # 2줄: 상태 표시 + 미완료 / 완료 버튼
        bottom = QHBoxLayout()
        bottom.setSpacing(5)
        self.status_icon = QLabel()
        self.status_icon.setFixedSize(14, 14)
        self.status_icon.setStyleSheet("background: transparent;")
        bottom.addWidget(self.status_icon)
        self.status_label = QLabel()
        bottom.addWidget(self.status_label, 1)
        self.pending_button = QPushButton()
        self.complete_button = QPushButton()
        for button in (self.pending_button, self.complete_button):
            button.setCursor(Qt.PointingHandCursor)
        self.pending_button.clicked.connect(lambda: self._request_status(False))
        self.complete_button.clicked.connect(lambda: self._request_status(True))
        bottom.addWidget(self.pending_button)
        bottom.addWidget(self.complete_button)
        self.permanent_button = None
        if self.on_permanent is not None:
            self.permanent_button = QPushButton("영구 완료")
            self.permanent_button.setCursor(Qt.PointingHandCursor)
            self.permanent_button.setToolTip(
                "이 반복 업무를 완전히 끝냅니다.\n이번 회차를 완료 처리하고, 다음 주기부터는 알림이 울리지 않습니다.\n"
                "(다시 받으려면 반복 업무 설정에서 알림을 '사용'으로 켜세요)")
            self.permanent_button.setStyleSheet(self._button_style("#7A3B3B", "#964A4A"))
            self.permanent_button.clicked.connect(self._request_permanent)
            bottom.addWidget(self.permanent_button)
        outer.addLayout(bottom)

        self.setStyleSheet(
            "#persistentNotification { background: transparent; border: none; }"
        )
        self.set_status(status, completed_at)
        height = max(self.sizeHint().height(), outer.heightForWidth(width))
        self.resize(width, height)
        # 처음 위치는 SmartWorkManager.reposition_notifications()가 정하고,
        # 이후에는 마우스로 끌어 어디로든 옮길 수 있습니다.

    # ---- 드래그 이동 / 더블클릭으로 프로그램 열기 ----
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            if new_pos != self.pos():
                self.move(new_pos)
                self.user_moved = True
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = None
            self.unsetCursor()
            if self.user_moved and self.on_moved is not None:
                try:
                    self.on_moved(self)
                except Exception as exc:
                    log_error(f"알림창 위치 저장 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.on_open is not None:
            try:
                self.on_open()
            except Exception as exc:
                log_error(f"알림창 더블클릭 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        """검정 테마(#303030) 배경과 테두리를 네 모서리 모두 둥글게 직접 그립니다."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        urgent_red = self._urgent and self._blink_on
        painter.fillPath(path, QColor("#C62828" if urgent_red else "#303030"))
        painter.setPen(QPen(QColor("#FF8A80" if urgent_red else "#555555"), 1))
        painter.drawPath(path)
        painter.end()

    @staticmethod
    def _button_style(background, hover):
        return (
            f"QPushButton {{ color: white; background: {background}; border: none; "
            "border-radius: 5px; padding: 3px 9px; font-size: 11px; font-weight: 700; }"
            f"QPushButton:hover {{ background: {hover}; }}"
            "QPushButton:disabled { color: #bdbdbd; background: #4a4a4a; }"
        )

    def set_status(self, status, completed_at=None):
        """상태 표시와 버튼 모양을 갱신합니다. 알림창은 닫지 않습니다."""
        self.current_status = status
        done = (status == self.STATUS_DONE)
        if done:
            time_text = ""
            if completed_at:
                try:
                    time_text = f" ({datetime.fromisoformat(completed_at).strftime('%H:%M')})"
                except ValueError:
                    pass
            self.status_label.setText(f"완료{time_text}")
            color = "#5ed08a"
            self.status_icon.setPixmap(make_symbol_pixmap("check", color, 14))
        else:
            self.status_label.setText("미완료")
            color = "#ffb454"
            self.status_icon.setPixmap(make_symbol_pixmap("dot", color, 14))
        self.status_label.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {color}; background: transparent;"
        )
        # 현재 상태에 해당하는 버튼은 체크 표시 + 비활성, 반대 버튼은 눌러서 전환
        check_icon = make_symbol_icon("check", "#bdbdbd", 14, keep_disabled=True)
        self.complete_button.setText("이번만 완료" if self.on_permanent is not None else "완료")
        if self.on_permanent is not None:
            self.complete_button.setToolTip("이번 회차만 완료합니다. 다음 주기에는 알림이 다시 울립니다.")
        self.complete_button.setIcon(check_icon if done else QIcon())
        self.complete_button.setIconSize(QSize(13, 13))
        self.complete_button.setEnabled(not done)
        self.complete_button.setStyleSheet(self._button_style("#287D4B", "#32945B"))
        self.pending_button.setText("미완료")
        self.pending_button.setIcon(QIcon() if done else check_icon)
        self.pending_button.setIconSize(QSize(13, 13))
        self.pending_button.setEnabled(done)
        self.pending_button.setStyleSheet(self._button_style("#9A6A1E", "#B37D26"))

    def set_message(self, message):
        """알림 문구를 바꾸고, 줄 수에 맞게 알림창 높이를 다시 맞춥니다."""
        if message == self.message_text:
            return False
        self.message_text = message
        self.body_label.setText(message)
        self.body_label.updateGeometry()
        self._outer.invalidate()
        self._outer.activate()
        height = max(self.sizeHint().height(), self._outer.heightForWidth(self._fixed_width))
        self.resize(self._fixed_width, height)
        self.update()
        return True

    def set_order_number(self, number):
        """알림에 업무 순서 번호 배지를 표시합니다. number 가 None 이면 배지를 숨깁니다."""
        number = sort_number(number)
        if number == self.order_number:
            return
        self.order_number = number
        if number is None:
            self.order_badge.setText("")
            self.order_badge.setVisible(False)
        else:
            self.order_badge.setText(str(number))
            self.order_badge.setVisible(True)
            self.order_badge.setToolTip(f"업무 순서 {number}번 · 알림도 이 번호 순서대로 정렬됩니다")

    def set_urgent(self, urgent):
        """종료 시각 임박 여부. True면 빨간색으로 깜빡이고, False면 원래 색으로 돌아갑니다."""
        urgent = bool(urgent)
        if urgent == self._urgent:
            return
        self._urgent = urgent
        if urgent:
            self._blink_on = True
            self._blink_timer.start()
        else:
            self._blink_timer.stop()
            self._blink_on = False
        self.update()

    def _toggle_blink(self):
        self._blink_on = not self._blink_on
        self.update()

    def set_deleted(self):
        """연결된 업무가 삭제된 경우."""
        self.set_urgent(False)
        self.status_label.setText("삭제된 업무")
        self.status_label.setStyleSheet(
            "font-size: 11px; font-weight: 700; color: #bdbdbd; background: transparent;"
        )
        self.complete_button.setEnabled(False)
        self.pending_button.setEnabled(False)
        if self.permanent_button is not None:
            self.permanent_button.setEnabled(False)

    def _request_status(self, done):
        try:
            self.on_set_status(done)
        except Exception as exc:
            log_error(f"알림창 상태 변경 오류: {type(exc).__name__}: {exc}")

    def _request_permanent(self):
        try:
            self.on_permanent()
        except Exception as exc:
            log_error(f"알림창 영구 완료 오류: {type(exc).__name__}: {exc}")

    def showEvent(self, event):
        super().showEvent(event)
        force_topmost(self)                       # 나타날 때 다른 창 뒤로 가지 않게 맨 앞으로
        QTimer.singleShot(150, lambda: force_topmost(self))   # 창이 완전히 뜬 뒤 한 번 더

    def dismiss(self):
        """사용자가 × 버튼으로 직접 닫음 -> 재실행 때 다시 뜨지 않도록 기록을 지웁니다."""
        self.dismissed_by_user = True
        self.close()

    def closeEvent(self, event):
        self._blink_timer.stop()
        super().closeEvent(event)
        self.on_closed(self)


class NotificationHub(QWidget):
    """알림창 '모두 숨기기 / 펼치기' 버튼. 화면 위에 떠 있고, 끌어서 어디로든 옮길 수 있습니다.

    - 누르면 알림창이 이 버튼 속으로 촤르륵 접히고, 다시 누르면 버튼에서 촤라락 펼쳐집니다.
    - 알림창이 쌓이는 방향(위/아래, 왼쪽/오른쪽 정렬)은 이 버튼의 위치에 따라 정해집니다.
    - 접힌 상태에서 종료 임박 알림이 있으면 버튼이 빨갛게 깜빡입니다.
    """
    SIZE = 46

    def __init__(self, on_toggle, on_moved, on_double=None, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.on_toggle = on_toggle
        self.on_moved = on_moved          # on_moved(final: bool)
        self.on_double = on_double        # 더블클릭: 알림을 세로 한 줄로 정리 / 해제
        self.count = 0
        self.total_count = 0
        self.collapsed = False
        self._urgent = False
        self._blink_on = False
        self._press_global = None
        self._drag_offset = None
        self._dragged = False
        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(BLINK_INTERVAL_MS)
        self._blink_timer.timeout.connect(self._toggle_blink)
        # 한 번 클릭은 더블클릭이 아님이 확인된 뒤에 처리합니다 (더블클릭 때 접혔다 펼쳐지지 않게)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(self._fire_single)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self._refresh_tip()

    # ---- 위치 ----
    def place(self, saved=None):
        """저장된 위치로, 없으면 화면 오른쪽 아래 구석에 놓습니다. (화면 밖이면 안으로 보정)"""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        if isinstance(saved, dict) and isinstance(saved.get("x"), int) and isinstance(saved.get("y"), int):
            x, y = saved["x"], saved["y"]
            hit = QApplication.screenAt(QPoint(x + self.SIZE // 2, y + self.SIZE // 2))
            if hit is not None:
                area = hit.availableGeometry()
        else:
            x, y = area.right() + 1 - 18 - self.SIZE, area.bottom() + 1 - 18 - self.SIZE
        x = max(area.left(), min(x, area.right() + 1 - self.SIZE))
        y = max(area.top(), min(y, area.bottom() + 1 - self.SIZE))
        self.move(x, y)

    # ---- 상태 ----
    def set_state(self, count, collapsed, urgent, total_count=None):
        """collapsed 가 None 이면 접힘 표시는 그대로 두고 개수/깜빡임만 갱신합니다.
        count 는 미완료 알림 개수(배지 표시), total_count 는 완료 포함 전체 열린 알림창 개수입니다."""
        self.count = max(0, int(count))
        self.total_count = max(self.count, int(total_count)) if total_count is not None else self.count
        if collapsed is not None:
            self.collapsed = collapsed
        self._urgent = bool(urgent)
        want_blink = self._urgent and self.collapsed
        if want_blink and not self._blink_timer.isActive():
            self._blink_on = True
            self._blink_timer.start()
        elif not want_blink and self._blink_timer.isActive():
            self._blink_timer.stop()
            self._blink_on = False
        self._refresh_tip()
        self.update()

    def _refresh_tip(self):
        action = "눌러서 알림 모두 펼치기" if self.collapsed else "눌러서 알림 모두 숨기기"
        done_count = max(0, self.total_count - self.count)
        count_text = (
            f"미완료 알림 {self.count}개 (완료 {done_count}개 포함 총 {self.total_count}개)"
            if done_count > 0 else f"미완료 알림 {self.count}개"
        )
        self.setToolTip(
            f"{count_text} · {action}\n"
            "더블클릭: 알림을 세로 한 줄로 정리 / 해제\n"
            "알림창을 다른 알림 위로 끌어 놓으면 순서 변경\n"
            "빈 공간에 놓으면 알림창 위치 이동"
        )

    def showEvent(self, event):
        super().showEvent(event)
        force_topmost(self)
        QTimer.singleShot(150, lambda: force_topmost(self))

    def _toggle_blink(self):
        self._blink_on = not self._blink_on
        self.update()

    # ---- 마우스: 짧게 누르면 접기/펼치기, 끌면 이동 ----
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._drag_offset = self._press_global - self.frameGeometry().topLeft()
            self._dragged = False
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            cur = event.globalPosition().toPoint()
            if not self._dragged and (cur - self._press_global).manhattanLength() < 5:
                return
            self._dragged = True
            self._click_timer.stop()
            self.setCursor(Qt.ClosedHandCursor)
            self.move(cur - self._drag_offset)
            self.on_moved(False)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag_offset is not None:
            dragged = self._dragged
            self._drag_offset = None
            self._dragged = False
            self.setCursor(Qt.PointingHandCursor)
            try:
                if dragged:
                    self.place({"x": self.x(), "y": self.y()})   # 화면 밖으로 못 나가게 보정
                    self.on_moved(True)
                else:
                    self._click_timer.start(QApplication.doubleClickInterval())
            except Exception as exc:
                log_error(f"알림 버튼 처리 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def _fire_single(self):
        try:
            self.on_toggle()
        except Exception as exc:
            log_error(f"알림 버튼 처리 오류: {type(exc).__name__}: {exc}")

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._click_timer.stop()
            self._drag_offset = None
            self._dragged = False
            try:
                if self.on_double is not None:
                    self.on_double()
            except Exception as exc:
                log_error(f"알림 버튼 더블클릭 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    # ---- 그리기: 둥근 버튼 + 종 모양 + 개수 배지 ----
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        red = self._urgent and self.collapsed and self._blink_on
        if red:
            bg, border, fg = "#C62828", "#FF8A80", "#ffffff"
        elif self.collapsed:
            bg, border, fg = "#F5C542", "#FFE08A", "#1b1b1b"
        else:
            bg, border, fg = "#303030", "#6a6a6a", "#f2f2f2"
        circle = QRectF(1.5, 5.5, 38, 38)
        painter.setPen(QPen(QColor(border), 1.5))
        painter.setBrush(QColor(bg))
        painter.drawEllipse(circle)
        cx, cy = 20.5, 24.5
        bell = QPainterPath()
        bell.moveTo(cx - 9, cy + 5)
        bell.cubicTo(cx - 6, cy + 3, cx - 6, cy - 2, cx - 6, cy - 4)
        bell.cubicTo(cx - 6, cy - 11, cx + 6, cy - 11, cx + 6, cy - 4)
        bell.cubicTo(cx + 6, cy - 2, cx + 6, cy + 3, cx + 9, cy + 5)
        bell.closeSubpath()
        painter.fillPath(bell, QColor(fg))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(fg))
        painter.drawEllipse(QPointF(cx, cy + 8), 2.4, 2.4)
        if self.count > 0:
            badge = QRectF(27, 1, 18, 18)
            painter.setBrush(QColor("#C62828" if self.collapsed else "#555555"))
            painter.setPen(QPen(QColor("#222222"), 1.5))
            painter.drawEllipse(badge)
            font = QFont(painter.font())
            font.setPixelSize(10)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge, Qt.AlignCenter, str(self.count) if self.count < 10 else "9+")
        painter.end()


SYMBOL_NAMES = {"✔": "check", "○": "ring", "●": "dot", "-": "dash"}


def make_symbol_pixmap(symbol, color="#ffffff", size=18, scale=4):
    """체크 / 원 / 점 / 줄표를 고해상도(기본 4배)로 직접 그려 정확히 가운데에 놓인 그림을 만듭니다."""
    pix = QPixmap(size * scale, size * scale)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    full = size * scale
    center = QPointF(full / 2, full / 2)
    pen = QPen(QColor(color), full * 0.11, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    if symbol == "check":
        pen.setWidthF(full * 0.125)
        painter.setPen(pen)
        path = QPainterPath(QPointF(full * 0.22, full * 0.53))
        path.lineTo(QPointF(full * 0.42, full * 0.72))
        path.lineTo(QPointF(full * 0.79, full * 0.32))
        painter.drawPath(path)
    elif symbol == "ring":
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        radius = full * 0.30 - pen.widthF() / 2
        painter.drawEllipse(center, radius, radius)
    elif symbol == "dot":
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        radius = full * 0.30
        painter.drawEllipse(center, radius, radius)
    else:  # dash
        painter.setPen(pen)
        painter.drawLine(QPointF(full * 0.30, full / 2), QPointF(full * 0.70, full / 2))
    painter.end()
    pix.setDevicePixelRatio(scale)
    return pix


def make_symbol_icon(symbol, color="#ffffff", size=18, scale=4, keep_disabled=False):
    pix = make_symbol_pixmap(symbol, color, size, scale)
    icon = QIcon(pix)
    if keep_disabled:  # 비활성 버튼에서도 같은 색을 유지
        icon.addPixmap(pix, QIcon.Disabled)
    return icon


def make_cell_button(text, background, hover, on_click, tooltip="", enabled=True, width=None):
    """표의 셀 안에 넣는 작은 버튼. 알림창 버튼과 같은 색상을 사용합니다."""
    wrap = QWidget()
    wrap.setObjectName("cellWrap")
    wrap.setStyleSheet("QWidget#cellWrap { background: transparent; }")
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(6, 4, 6, 4)
    lay.setAlignment(Qt.AlignVCenter)
    symbol = SYMBOL_NAMES.get(text)
    button = QPushButton("" if symbol else text)
    if symbol:
        button.setIcon(make_symbol_icon(symbol, "#ffffff" if enabled else "#bdbdbd"))
        button.setIconSize(QSize(18, 18))
    button.setFixedHeight(30)
    if width:
        button.setFixedWidth(width)
    button.setCursor(Qt.PointingHandCursor)
    if tooltip:
        button.setToolTip(tooltip)
    button.setStyleSheet(
        f"QPushButton {{ color: white; background: {background}; border: none; "
        "border-radius: 8px; padding: 0px 4px; font-weight: 700; }"
        f"QPushButton:hover {{ background: {hover}; }}"
        "QPushButton:disabled { color: #bdbdbd; background: #4a4a4a; }"
    )
    button.setEnabled(enabled)
    button.clicked.connect(lambda _checked=False: on_click())
    button.setMaximumWidth(72)
    button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    lay.addWidget(button, 0, Qt.AlignCenter)
    return wrap


def make_cell_button_pair(buttons):
    """한 칸에 작은 버튼 여러 개를 나란히 놓습니다. buttons = [(글자, 배경, 호버, 클릭함수, 툴팁), ...]"""
    wrap = QWidget()
    wrap.setObjectName("cellWrap")
    wrap.setStyleSheet("QWidget#cellWrap { background: transparent; }")
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(4, 4, 4, 4)
    lay.setSpacing(4)
    lay.setAlignment(Qt.AlignCenter)
    for text, background, hover, on_click, tooltip in buttons:
        symbol = SYMBOL_NAMES.get(text)
        button = QPushButton("" if symbol else text)
        if symbol:
            button.setIcon(make_symbol_icon(symbol, "#ffffff"))
            button.setIconSize(QSize(16, 16))
        button.setFixedSize(26, 26)
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(tooltip)
        button.setStyleSheet(
            f"QPushButton {{ color: white; background: {background}; border: none; "
            "border-radius: 7px; padding: 0px; font-size: 12px; font-weight: 700; }"
            f"QPushButton:hover {{ background: {hover}; }}"
        )
        button.clicked.connect(lambda _checked=False, f=on_click: f())
        lay.addWidget(button)
    return wrap


def reminder_is_due(r, now, repeat_each_day=False):
    """지금 이 업무의 (재)알림을 울려야 하면 True.
    repeat_each_day=True인 반복 업무는 마지막 알림이 전날 이전이면 새 날짜의 최초 알림으로 취급합니다.
    - 알림 시간 전에는 울리지 않음
    - 최초 알림(last_reminded_at 없음)은 알림 시간 이후라면 종료 시각과 무관하게 즉시 울림
    - 종료 시각은 당일 재알림(간격 > 0)에만 적용
    - 같은 날에는 재알림 간격을 따르고, 다음 날에는 같은 시간에 다시 시작"""
    current_hm = now.strftime("%H:%M")
    interval = int(r["reminder_interval"] or 0)
    if current_hm < safe_hm(r["due_time"], "09:00"):
        return False
    last = r["last_reminded_at"]
    if repeat_each_day and str(last or "")[:10] != now.date().isoformat():
        last = None
    if not last:
        return True
    if interval <= 0:
        return False
    if current_hm > safe_hm(r["reminder_until"], "18:00"):
        return False
    try:
        last_dt = datetime.fromisoformat(last)
    except ValueError:
        last_dt = now
    return (now - last_dt).total_seconds() >= interval * 60 - REMIND_TOLERANCE_SEC


def current_row_id(table):
    """표에서 현재 선택된 행의 DB id (업무명 칸에 보관). 선택이 없으면 None."""
    row = table.currentRow()
    item = table.item(row, 0) if row >= 0 else None
    return item.data(Qt.UserRole) if item else None


def parse_hm_or_raise(text, message):
    try:
        return normalize_hm(text)
    except ValueError:
        raise ValueError(message)


def parse_minutes_or_raise(text):
    try:
        value = int(str(text).strip())
    except ValueError:
        raise ValueError("재알림 간격은 0~240 사이의 숫자(분)로 입력해 주세요. (0 = 재알림 안 함)")
    if not 0 <= value <= 240:
        raise ValueError("재알림 간격은 0~240 사이의 숫자(분)로 입력해 주세요. (0 = 재알림 안 함)")
    return value


class SpinDelegate(QStyledItemDelegate):
    """셀을 더블클릭하면 숫자 편집기(위/아래 화살표)를 띄웁니다."""

    def __init__(self, minimum, maximum, step=1, suffix="", parent=None):
        super().__init__(parent)
        self.minimum, self.maximum, self.step, self.suffix = minimum, maximum, step, suffix

    def createEditor(self, parent, option, index):
        spin = QSpinBox(parent)
        spin.setRange(self.minimum, self.maximum)
        spin.setSingleStep(self.step)
        spin.setSuffix(self.suffix)
        return spin

    def setEditorData(self, editor, index):
        try:
            editor.setValue(int(str(index.data() or "0").strip()))
        except ValueError:
            editor.setValue(self.minimum)

    def setModelData(self, editor, model, index):
        editor.interpretText()
        model.setData(index, str(editor.value()))


class DateEditDelegate(QStyledItemDelegate):
    """표 셀을 더블클릭하면 달력 선택이 가능한 날짜 편집기를 띄웁니다."""

    def createEditor(self, parent, option, index):
        editor = QDateEdit(parent)
        editor.setCalendarPopup(True)
        editor.setDisplayFormat("yyyy-MM-dd")
        return editor

    def setEditorData(self, editor, index):
        d = QDate.fromString(str(index.data() or ""), "yyyy-MM-dd")
        editor.setDate(d if d.isValid() else QDate.currentDate())

    def setModelData(self, editor, model, index):
        model.setData(index, editor.date().toString("yyyy-MM-dd"))


class DailyPeriodDialog(QDialog):
    """당일/기간 업무의 시작 날짜와 종료 날짜를 함께 고치는 작은 창."""

    def __init__(self, start, end, parent=None):
        super().__init__(parent)
        self.setWindowTitle("업무 날짜 / 기간 수정")
        self.setModal(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        self.start_edit = QDateEdit()
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd")
        self.start_edit.setDate(QDate(start.year, start.month, start.day))
        self.start_edit.setFixedWidth(160)
        self.range_check = QCheckBox("여러 날 진행되는 업무 (기간 지정)")
        self.end_edit = QDateEdit()
        self.end_edit.setCalendarPopup(True)
        self.end_edit.setDisplayFormat("yyyy-MM-dd")
        self.end_edit.setFixedWidth(160)
        has_range = end > start
        self.range_check.setChecked(has_range)
        self.end_edit.setEnabled(has_range)
        self.end_edit.setDate(QDate(end.year, end.month, end.day))
        self.start_label = QLabel("시작 날짜" if has_range else "업무 날짜")
        self.start_label.setObjectName("fieldLabel")
        form.addRow(self.start_label, self.start_edit)
        form.addRow("", self.range_check)
        form.addRow("종료 날짜", self.end_edit)
        lay.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        ok_btn = QPushButton("저장")
        ok_btn.setObjectName("primary")
        ok_btn.setDefault(True)
        cancel_btn = QPushButton("취소")
        ok_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(ok_btn)
        buttons.addWidget(cancel_btn)
        lay.addLayout(buttons)
        self.range_check.toggled.connect(self._on_range_toggled)
        self.start_edit.dateChanged.connect(self._sync_min)
        self._sync_min()

    def _sync_min(self, *_args):
        if self.range_check.isChecked():
            self.end_edit.setMinimumDate(self.start_edit.date())  # 종료 날짜가 시작보다 앞서지 않게 자동 보정

    def _on_range_toggled(self, checked):
        self.end_edit.setEnabled(checked)
        self.start_label.setText("시작 날짜" if checked else "업무 날짜")
        if checked:
            start = self.start_edit.date()
            self.end_edit.setMinimumDate(start)
            if self.end_edit.date() <= start:
                self.end_edit.setDate(start.addDays(1))
        else:
            self.end_edit.clearMinimumDate()

    def values(self):
        """(시작일 'YYYY-MM-DD', 종료일 'YYYY-MM-DD' 또는 하루짜리면 '')"""
        start = self.start_edit.date()
        end_text = ""
        if self.range_check.isChecked() and self.end_edit.date() > start:
            end_text = self.end_edit.date().toString("yyyy-MM-dd")
        return start.toString("yyyy-MM-dd"), end_text


class DailyDateDelegate(QStyledItemDelegate):
    """당일 업무 표의 '업무 날짜' 칸: 표 안 편집기는 열지 않습니다. (더블클릭 / [기간 수정] 버튼은 기간 수정 창을 엽니다)"""

    def createEditor(self, parent, option, index):
        return None


class OptionalDateEdit(QDateEdit):
    """가장 이른 날짜(2000-01-01)를 '종료 안 함'으로 쓰는 날짜 편집기. Delete / Backspace 로 종료일을 지웁니다."""

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.setDate(self.minimumDate())
            event.accept()
            return
        super().keyPressEvent(event)


class EndDateDelegate(QStyledItemDelegate):
    """반복 종료일 칸: 달력으로 고르거나 Delete 키로 '종료 안 함'(빈 값)으로 되돌립니다."""

    def createEditor(self, parent, option, index):
        editor = OptionalDateEdit(parent)
        editor.setCalendarPopup(True)
        editor.setDisplayFormat("yyyy-MM-dd")
        editor.setMinimumDate(QDate(2000, 1, 1))
        editor.setSpecialValueText("종료 안 함")
        return editor

    def setEditorData(self, editor, index):
        d = QDate.fromString(str(index.data() or ""), "yyyy-MM-dd")
        editor.setDate(d if d.isValid() else editor.minimumDate())

    def setModelData(self, editor, model, index):
        if editor.date() == editor.minimumDate():
            model.setData(index, "")
        else:
            model.setData(index, editor.date().toString("yyyy-MM-dd"))


class ComboDelegate(QStyledItemDelegate):
    """셀을 더블클릭하면 목록에서 고르는 편집기를 띄웁니다."""

    def __init__(self, choices, parent=None):
        super().__init__(parent)
        self.choices = list(choices)

    def createEditor(self, parent, option, index):
        combo = QComboBox(parent)
        combo.addItems(self.choices)
        combo.activated.connect(lambda _i=0, c=combo: self._finish(c))
        return combo

    def _finish(self, combo):
        self.commitData.emit(combo)
        self.closeEditor.emit(combo, QAbstractItemDelegate.EndEditHint.NoHint)

    def setEditorData(self, editor, index):
        editor.setCurrentIndex(max(editor.findText(str(index.data() or "")), 0))

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentText())


class ScheduleDelegate(QStyledItemDelegate):
    """반복 주기에 맞는 편집기: 매주=요일 목록, 매월=날짜(1~31), 매일=편집 없음."""

    def createEditor(self, parent, option, index):
        freq = str(index.sibling(index.row(), 1).data() or "")
        if freq == FREQ_LABELS["weekly"]:
            combo = QComboBox(parent)
            combo.addItems(WEEKDAYS)
            combo.activated.connect(lambda _i=0, c=combo: self._finish(c))
            return combo
        if freq == FREQ_LABELS["monthly"]:
            spin = QSpinBox(parent)
            spin.setRange(1, 31)
            spin.setSuffix(" 일")
            return spin
        return None

    def _finish(self, combo):
        self.commitData.emit(combo)
        self.closeEditor.emit(combo, QAbstractItemDelegate.EndEditHint.NoHint)

    def setEditorData(self, editor, index):
        text = str(index.data() or "")
        if isinstance(editor, QComboBox):
            editor.setCurrentIndex(max(editor.findText(text), 0))
        else:
            digits = "".join(ch for ch in text if ch.isdigit())
            editor.setValue(int(digits) if digits else 1)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText())
        else:
            model.setData(index, f"매월 {editor.value()}일")


DAILY_DIALOG_STYLE = """
QDialog { background: #2a2a2a; }
QLabel#panelTitle { font-size: 13pt; font-weight: 800; color: #ffffff; }
QLabel#dlgLabel { color: #cfcfcf; font-weight: 700; font-size: 9pt; }
QLineEdit, QTextEdit, QComboBox, QSpinBox, QDateEdit {
    background: #1f1f1f; color: #f2f2f2; border: 1px solid #3f3f3f; border-radius: 10px;
    padding: 9px 12px; min-height: 22px;
}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDateEdit:focus { border: 1px solid #F5C542; }
QComboBox, QDateEdit { padding-right: 34px; }
QSpinBox { padding-right: 30px; }
QPushButton#ghostBtn {
    background: transparent; color: #cfcfcf; border: 1px solid #484848; border-radius: 8px;
    padding: 8px 14px; font-weight: 600;
}
QPushButton#ghostBtn:hover { background: #3a3a3a; color: #ffffff; border-color: #6a6a6a; }
QPushButton#primary { border-radius: 10px; padding: 9px 16px; }
"""

NO_CATEGORY_LABEL = "(분류 없음)"


class CategoryCombo(QComboBox):
    """분류를 목록에서 고르는 선택 상자. 목록은 [분류 관리]에서 직접 만든 항목입니다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(130)
        self.reload()

    def value(self):
        return str(self.currentData() or "")

    def set_value(self, text):
        self.setCurrentIndex(max(self.findData(str(text or "").strip()), 0))

    def reload(self):
        """DB의 분류 목록으로 다시 채웁니다. 선택해 둔 분류가 아직 있으면 그대로 유지합니다."""
        current = self.value()
        self.blockSignals(True)
        self.clear()
        self.addItem(NO_CATEGORY_LABEL, "")
        for name in load_categories():
            self.addItem(name, name)
        self.blockSignals(False)
        self.set_value(current)


class CategoryDelegate(QStyledItemDelegate):
    """표의 '분류' 칸을 더블클릭하면 분류 목록에서 고르는 선택 상자를 띄웁니다.
    (PrefixDelegate 가 감싸서 쓰므로, 선택 즉시 확정하는 처리는 PrefixDelegate 가 맡습니다.)"""

    def createEditor(self, parent, option, index):
        combo = QComboBox(parent)
        combo.addItem(NO_CATEGORY_LABEL, "")
        names = load_categories()
        current = str(index.data() or "").strip()
        if current and current not in names:
            names.append(current)  # 목록에서 지워진 분류라도 현재 값은 그대로 보이게 함
        for name in names:
            combo.addItem(name, name)
        return combo

    def setEditorData(self, editor, index):
        editor.setCurrentIndex(max(editor.findData(str(index.data() or "").strip()), 0))

    def setModelData(self, editor, model, index):
        model.setData(index, str(editor.currentData() or ""))


class FormDialog(QDialog):
    """등록 입력 칸들을 담아 화면 가운데에 띄우는 플로팅 입력 창."""

    def __init__(self, title, content, parent=None, min_width=780, head_text=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(min_width)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(12)
        head = QLabel(head_text or title)
        head.setObjectName("panelTitle")
        self.head_label = head
        layout.addWidget(head)
        content.setTitle("")
        content.setStyleSheet("QGroupBox { border: none; margin-top: 0px; padding: 0px; background: transparent; }")
        layout.addWidget(content)

    def set_heading(self, text):
        """등록 창을 수정 창으로 재사용할 때 제목을 바꿉니다."""
        self.head_label.setText(text)
        self.setWindowTitle(text)


class CategoryManagerDialog(QDialog):
    """분류 선택 목록에 나올 항목을 직접 추가 / 이름 변경 / 삭제하는 창."""

    def __init__(self, on_changed=None, parent=None):
        super().__init__(parent)
        self.on_changed = on_changed
        self.setWindowTitle("분류 관리")
        self.setMinimumSize(400, 440)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        info = QLabel(
            "당일 업무 / 반복 업무의 '분류' 선택 상자에 나올 항목을 직접 만듭니다.\n"
            "이름을 바꾸면 이미 등록된 업무의 분류도 함께 바뀌고,\n"
            "삭제해도 이미 등록된 업무의 분류는 그대로 남습니다.")
        info.setObjectName("hintLabel")
        info.setWordWrap(True)
        layout.addWidget(info)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("새 분류 이름 입력 후 Enter")
        self.name_edit.setMaxLength(30)
        self.name_edit.returnPressed.connect(self.add_item)
        add_btn = QPushButton("추가")
        add_btn.setObjectName("primary")
        add_btn.clicked.connect(lambda _=False: self.add_item())
        add_row.addWidget(self.name_edit, 1)
        add_row.addWidget(add_btn)
        layout.addLayout(add_row)

        self.list_widget = QListWidget()
        self.list_widget.setStyleSheet(
            "QListWidget { background: #262626; border: 1px solid #343434; border-radius: 8px; padding: 4px; }"
            "QListWidget::item { padding: 7px 8px; border-radius: 5px; }"
            "QListWidget::item:selected { background: #3b3520; color: #ffffff; }")
        self.list_widget.setToolTip("더블클릭하면 이름을 바꿀 수 있습니다")
        self.list_widget.itemDoubleClicked.connect(lambda _item: self.rename_item())
        layout.addWidget(self.list_widget, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        rename_btn = QPushButton("이름 변경")
        rename_btn.clicked.connect(lambda _=False: self.rename_item())
        delete_btn = QPushButton("삭제")
        delete_btn.setObjectName("danger")
        delete_btn.clicked.connect(lambda _=False: self.delete_item())
        close_btn = QPushButton("닫기")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(rename_btn)
        buttons.addWidget(delete_btn)
        buttons.addStretch(1)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        # 입력 칸에서 Enter 를 눌렀을 때 엉뚱한 버튼(삭제 등)이 눌리지 않게 기본 버튼을 없앱니다.
        for btn in (add_btn, rename_btn, delete_btn, close_btn):
            btn.setAutoDefault(False)
            btn.setDefault(False)
        self.reload()

    def reload(self, select=None):
        names = load_categories()
        self.list_widget.clear()
        self.list_widget.addItems(names)
        if select in names:
            self.list_widget.setCurrentRow(names.index(select))

    def _notify(self):
        if self.on_changed is not None:
            try:
                self.on_changed()
            except Exception as exc:
                log_error(f"분류 변경 반영 오류: {type(exc).__name__}: {exc}")

    def add_item(self):
        name = " ".join(self.name_edit.text().split())
        if not name:
            return
        try:
            with db_session() as con:
                added = ensure_category(con, name)
        except Exception as exc:
            QMessageBox.critical(self, "저장 실패", f"분류를 추가하지 못했습니다.\n{exc}")
            return
        self.name_edit.clear()
        self.reload(select=name)   # 이미 있는 분류면 새로 만들지 않고 그 항목을 선택해 보여줌
        if added:
            self._notify()

    def rename_item(self):
        item = self.list_widget.currentItem()
        if item is None:
            QMessageBox.warning(self, "선택 필요", "이름을 바꿀 분류를 선택해 주세요.")
            return
        old = item.text()
        new, ok = QInputDialog.getText(self, "분류 이름 변경", f"'{old}'의 새 이름", text=old)
        new = " ".join(str(new).split())
        if not ok or not new or new == old:
            return
        try:
            rename_category(old, new)
        except ValueError as exc:
            QMessageBox.warning(self, "입력 확인", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "저장 실패", f"이름을 바꾸지 못했습니다.\n{exc}")
            return
        self.reload(select=new)
        self._notify()

    def delete_item(self):
        item = self.list_widget.currentItem()
        if item is None:
            QMessageBox.warning(self, "선택 필요", "삭제할 분류를 선택해 주세요.")
            return
        name = item.text()
        if QMessageBox.question(
                self, "삭제 확인",
                f"'{name}' 분류를 선택 목록에서 삭제할까요?\n(이미 등록된 업무의 분류는 그대로 유지됩니다.)"
        ) != QMessageBox.Yes:
            return
        try:
            delete_category(name)
        except Exception as exc:
            QMessageBox.critical(self, "삭제 실패", f"분류를 삭제하지 못했습니다.\n{exc}")
            return
        self.reload()
        self._notify()


class EnterSubmitFilter(QObject):
    """입력 칸에서 Enter 를 누르면 callback(업무 등록)을 실행합니다.
    Enter 를 꾹 눌러 자동 반복되는 입력은 무시해서 같은 업무가 여러 번 등록되지 않게 합니다."""

    def __init__(self, owner, callback):
        super().__init__(owner)
        self.owner = owner
        self.callback = callback

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat():
                if isinstance(self.owner, QAbstractSpinBox):
                    self.owner.interpretText()   # 입력 중이던 숫자/날짜를 값에 먼저 반영
                QTimer.singleShot(0, self.callback)   # 키 처리가 끝난 뒤에 등록 실행
            return True
        return False


def enter_to_submit(callback, *widgets):
    """주어진 입력 칸들(글자칸·숫자칸·날짜칸·선택 상자·체크 상자)에서 Enter 를 누르면 callback 을 실행합니다."""
    for widget in widgets:
        flt = EnterSubmitFilter(widget, callback)
        targets = [widget]
        if isinstance(widget, QAbstractSpinBox):
            # 숫자/날짜 칸은 안쪽 글자 입력창이 키를 받습니다. (달력 팝업 안의 입력창은 제외)
            targets += widget.findChildren(QLineEdit, options=Qt.FindDirectChildrenOnly)
        for target in targets:
            target.installEventFilter(flt)


class CtrlWCloseFilter(QObject):
    """어느 창에 포커스가 있든 Ctrl+W 로 그 창을 닫습니다.

    - 한글 IME 입력 상태에서도 동작하도록 키 값(Qt.Key_W)과 함께 물리 키(VK 0x57)를 봅니다.
    - 입력칸(QLineEdit·QTextEdit 등)에 포커스가 있어도 글자를 지우지 않고 창을 닫습니다.
    - 메인 창은 기존 closeEvent(트레이로 숨김·열 너비 저장)를 그대로 타고,
      상주 알림창은 × 버튼과 같은 dismiss() 로 닫아 재실행 복원 기록도 함께 정리합니다.
    - 다이얼로그는 close() → reject() 로 닫혀 기존 결과 처리를 유지합니다.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

    @staticmethod
    def is_ctrl_w_event(event):
        try:
            key = event.key()
            native = int(event.nativeVirtualKey() or 0)
            if key != Qt.Key.Key_W and native != 0x57:
                return False
            mods = event.modifiers()
            if not (mods & Qt.KeyboardModifier.ControlModifier):
                return False
            if mods & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
                return False
            return True
        except Exception:
            return False

    @staticmethod
    def _window_for(widget):
        if widget is None:
            return None
        try:
            if isinstance(widget, QWidget):
                win = widget.window()
                if win is not None and win.isVisible():
                    return win
        except RuntimeError:
            pass
        return None

    @classmethod
    def close_target(cls, widget=None):
        """키를 받은(포커스된) 최상위 창을 닫습니다. 닫았으면 True."""
        app = QApplication.instance()
        if app is None:
            return False
        try:
            popup = QApplication.activePopupWidget()
        except Exception:
            popup = None
        if popup is not None:
            try:
                if popup.isVisible():
                    popup.close()      # 펼친 목록·드롭다운이 열려 있으면 그것만 먼저 닫기
                    return True
            except RuntimeError:
                pass
        win = cls._window_for(widget)
        if win is None:
            win = cls._window_for(QApplication.focusWidget())
        if win is None:
            try:
                fallback = QApplication.activeModalWidget() or QApplication.activeWindow()
            except Exception:
                fallback = None
            if fallback is not None and fallback.isVisible():
                win = fallback
        if win is None:
            return False
        try:
            if win.windowType() in (Qt.WindowType.Popup, Qt.WindowType.ToolTip):
                win.close()
                return True
        except Exception:
            pass
        dismiss = getattr(win, "dismiss", None)
        if callable(dismiss) and hasattr(win, "dismissed_by_user"):
            dismiss()      # 상주 알림창: × 버튼과 똑같이 닫고 복원 기록도 정리
        else:
            win.close()    # 메인 창(트레이 숨김) · 다이얼로그(reject) · 기타 창
        return True

    def eventFilter(self, obj, event):
        try:
            etype = event.type()
            if etype == QEvent.Type.ShortcutOverride:
                if self.is_ctrl_w_event(event):
                    event.accept()
                    return True
            elif etype == QEvent.Type.KeyPress:
                if self.is_ctrl_w_event(event):
                    event.accept()
                    self.close_target(obj)
                    return True
        except Exception as exc:
            log_error(f"Ctrl+W 닫기 오류: {type(exc).__name__}: {exc}")
        return False


def install_ctrl_w_close(app=None):
    """앱 전체에 Ctrl+W 창 닫기 필터를 한 번만 붙입니다."""
    app = app or QApplication.instance()
    if app is None:
        return None
    existing = getattr(app, "_sw_ctrl_w_filter", None)
    if existing is not None:
        return existing
    flt = CtrlWCloseFilter(app)
    app.installEventFilter(flt)
    try:
        app._sw_ctrl_w_filter = flt
    except Exception:
        pass
    return flt


def _rounded_mask(width, height, radius, top=False, bottom=False):
    """위쪽 / 아래쪽 모서리만 둥글게 자르는 영역.
    둥글게 하지 않을 쪽은 사각형을 바깥으로 넉넉히 늘려서 모서리가 생기지 않게 합니다."""
    path = QPainterPath()
    y0 = 0 if top else -2 * radius
    y1 = height if bottom else height + 2 * radius
    path.addRoundedRect(QRectF(0, y0, width, y1 - y0), radius, radius)
    return QRegion(path.toFillPolygon().toPolygon()).intersected(QRegion(0, 0, width, height))


class TableChrome(QObject):
    """표 꾸미기 도우미.
    ① 헤더(위)와 본문(아래)은 사각형이라 표의 둥근 테두리 밖으로 모서리가 튀어나옵니다.
       테두리 안쪽 곡선(반지름 = 테두리 반지름 12 - 선 두께 1 = 11)에 맞춰 잘라냅니다.
    ② 표 안쪽 스크롤바는 끄고, 표 오른쪽에 간격을 둔 별도 스크롤바를 달아 서로 연동합니다.
       스크롤바 위쪽은 헤더 아래에 맞춥니다."""

    def __init__(self, table, container, bar, holder, radius=11):
        super().__init__(container)
        self.table, self.bar, self.holder, self.radius = table, bar, holder, radius
        self.header = table.horizontalHeader()
        self.viewport = table.viewport()
        self.inner = table.verticalScrollBar()
        self._margins = None
        self._pending = False
        self.inner.rangeChanged.connect(self.sync_scroll)
        self.inner.valueChanged.connect(self._inner_changed)
        self.bar.valueChanged.connect(self.inner.setValue)
        for widget in (table, self.header, self.viewport):
            widget.installEventFilter(self)
        self.mask_corners()
        self.sync_scroll()

    def _inner_changed(self, value):
        if self.bar.value() != value:
            self.bar.setValue(value)

    def mask_corners(self):
        if self.header.width() > 0 and self.header.height() > 0:
            self.header.setMask(_rounded_mask(self.header.width(), self.header.height(), self.radius, top=True))
        if self.viewport.width() > 0 and self.viewport.height() > 0:
            self.viewport.setMask(_rounded_mask(self.viewport.width(), self.viewport.height(), self.radius, bottom=True))

    def sync_scroll(self, *_args):
        inner, bar = self.inner, self.bar
        bar.blockSignals(True)  # 서로 값을 되돌려 보내는 것을 막음
        bar.setRange(inner.minimum(), inner.maximum())
        bar.setPageStep(inner.pageStep())
        bar.setSingleStep(inner.singleStep())
        bar.setValue(inner.value())
        bar.blockSignals(False)
        bar.setVisible(inner.maximum() > inner.minimum())  # 스크롤이 필요 없으면 숨김(자리는 유지)
        # 스크롤바 위쪽 = 헤더 아래(본문 시작), 아래쪽 = 본문 끝
        top = self.viewport.mapTo(self.table, QPoint(0, 0)).y()
        bottom = max(self.table.height() - top - self.viewport.height(), 0)
        margins = (0, top, 0, bottom)
        if margins != self._margins:
            self._margins = margins
            self.holder.setContentsMargins(*margins)

    def _deferred_sync(self):
        self._pending = False
        self.mask_corners()
        self.sync_scroll()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show):
            if obj is self.header or obj is self.viewport:
                self.mask_corners()          # 크기가 바뀌는 즉시 모서리를 다시 자름
            if not self._pending:            # 스크롤바 위치/크기는 레이아웃이 끝난 뒤에 맞춤
                self._pending = True
                QTimer.singleShot(0, self._deferred_sync)
        return False


TABLE_SCROLL_GAP = 10     # 표와 스크롤바 사이 간격
TABLE_SCROLL_WIDTH = 10   # 스크롤바 두께


def reserve_scrollbar_space(widget):
    """표 오른쪽 스크롤바가 차지하는 폭(간격 + 두께)만큼 이 위젯도 오른쪽을 비워 둡니다.
    표 바로 위/아래에 놓인 상자와 표의 좌우 폭(양쪽 끝선)을 맞출 때 사용합니다."""
    container = QWidget()
    container.setObjectName("plain")
    row = QHBoxLayout(container)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0)
    row.addWidget(widget, 1)
    row.addSpacing(TABLE_SCROLL_GAP + TABLE_SCROLL_WIDTH)
    return container


def wrap_table_with_scrollbar(table, gap=TABLE_SCROLL_GAP, bar_width=TABLE_SCROLL_WIDTH, radius=11):
    """표를 '표 + 간격 + 스크롤바' 컨테이너로 감싸서 반환합니다. 레이아웃에는 이 컨테이너를 넣으세요."""
    container = QWidget()
    container.setObjectName("plain")
    row = QHBoxLayout(container)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(gap)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # 표 안쪽 스크롤바는 끄고 바깥 것을 사용
    row.addWidget(table, 1)
    bar = QScrollBar(Qt.Vertical)
    bar.setObjectName("tableScroll")
    bar.setFixedWidth(bar_width)
    policy = bar.sizePolicy()
    policy.setRetainSizeWhenHidden(True)   # 숨겨도 자리를 유지해서 표 너비가 흔들리지 않게
    bar.setSizePolicy(policy)
    holder = QVBoxLayout()
    holder.setContentsMargins(0, 0, 0, 0)
    holder.setSpacing(0)
    holder.addWidget(bar)
    row.addLayout(holder)
    TableChrome(table, container, bar, holder, radius)
    return container


class ScrollBarLink(QObject):
    """스크롤 영역 안쪽 스크롤바를 끄고, 영역 오른쪽에 간격을 둔 별도 스크롤바를 달아 서로 연동합니다.
    (설정 탭 표의 스크롤바와 같은 모양 / 스크롤이 필요 없으면 숨기되 자리는 유지)"""

    def __init__(self, area, bar, container):
        super().__init__(container)
        self.bar = bar
        self.inner = area.verticalScrollBar()
        self.inner.rangeChanged.connect(self.sync)
        self.inner.valueChanged.connect(self._inner_changed)
        self.bar.valueChanged.connect(self.inner.setValue)
        self.sync()

    def _inner_changed(self, value):
        if self.bar.value() != value:
            self.bar.setValue(value)

    def sync(self, *_args):
        inner, bar = self.inner, self.bar
        bar.blockSignals(True)
        bar.setRange(inner.minimum(), inner.maximum())
        bar.setPageStep(inner.pageStep())
        bar.setSingleStep(inner.singleStep())
        bar.setValue(inner.value())
        bar.blockSignals(False)
        bar.setVisible(inner.maximum() > inner.minimum())


def wrap_scroll_area_with_scrollbar(area, gap=TABLE_SCROLL_GAP, bar_width=TABLE_SCROLL_WIDTH):
    """QScrollArea / QListWidget 을 '영역 + 간격 + 스크롤바' 컨테이너로 감싸 반환합니다.
    설정 탭의 표(wrap_table_with_scrollbar)와 같은 스크롤바 모양을 씁니다."""
    container = QWidget()
    container.setObjectName("plain")
    row = QHBoxLayout(container)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(gap)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # 안쪽 스크롤바는 끄고 바깥 것을 사용
    row.addWidget(area, 1)
    bar = QScrollBar(Qt.Vertical)
    bar.setObjectName("tableScroll")
    bar.setFixedWidth(bar_width)
    policy = bar.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    bar.setSizePolicy(policy)
    row.addWidget(bar)
    ScrollBarLink(area, bar, container)
    return container


class TaskTable(QTableWidget):
    """업무 1건이 2줄로 표시되는 표.
    - 업무와 업무 사이에 구분선을 그립니다.
    - 어느 칸을 눌러도 그 업무의 윗줄 + 아랫줄이 함께 선택됩니다."""

    def __init__(self, *args):
        super().__init__(*args)
        self._pair_guard = False
        self.currentCellChanged.connect(self._queue_pair_select)
        self.selectionModel().selectionChanged.connect(self._queue_pair_select)

    def _queue_pair_select(self, *_args):
        if not self._pair_guard:
            QTimer.singleShot(0, self.select_current_pair)  # 클릭 처리가 끝난 뒤에 선택 범위를 보정

    def select_current_pair(self):
        row = self.currentRow()
        if row < 0 or self.rowCount() < 2:
            return
        top = row - row % 2
        if {i.row() for i in self.selectionModel().selectedIndexes()} == {top, top + 1}:
            return
        model = self.model()
        selection = QItemSelection(model.index(top, 0), model.index(top + 1, self.columnCount() - 1))
        self._pair_guard = True
        try:
            self.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect)
        finally:
            self._pair_guard = False

    # ── 첫 칸(업무명 / 분류) 너비 조절 ─────────────────────────────
    # 첫 칸은 남는 폭을 자동으로 채우되, 첫 칸과 둘째 칸 사이 경계를 끌면
    # 둘째 칸이 반대로 늘고 줄어서 표 전체 폭은 그대로 유지됩니다.
    def enable_flexible_title_column(self, min_title=140, min_second=50):
        self._title_min = min_title
        self._second_min = min_second
        self._fitting = False
        header = self.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setMinimumSectionSize(min_second)
        header.sectionResized.connect(self._on_section_resized)
        self.verticalScrollBar().rangeChanged.connect(
            lambda *_args: QTimer.singleShot(0, self._fit_title_column))

    def column_widths(self):
        return [self.columnWidth(c) for c in range(self.columnCount())]

    def apply_column_widths(self, widths):
        """저장해 둔 열 너비를 적용합니다. 첫 칸(업무명 / 분류)은 남는 폭으로 자동 계산됩니다."""
        self._fitting = True
        try:
            for c in range(1, self.columnCount()):
                try:
                    width = int(widths[c])
                except (TypeError, ValueError, IndexError):
                    continue
                self.setColumnWidth(c, max(self._second_min, min(width, 1000)))
        finally:
            self._fitting = False
        self._fit_title_column()

    def _fit_title_column(self):
        if getattr(self, "_fitting", True):
            return
        avail = self.viewport().width()
        if avail <= 0:
            return
        others = sum(self.columnWidth(c) for c in range(1, self.columnCount()))
        width = max(self._title_min, avail - others)
        if width != self.columnWidth(0):
            self._fitting = True
            try:
                self.setColumnWidth(0, width)
            finally:
                self._fitting = False

    def _on_section_resized(self, index, old_size, new_size):
        """경계선을 끌면 왼쪽 칸이 늘어난 만큼 오른쪽 칸이 줄어듭니다(반대도 같음).
        그래서 표 전체 폭은 그대로이고, 끄는 경계선 양옆 칸만 바뀝니다."""
        if getattr(self, "_fitting", True):
            return
        last = self.columnCount() - 1
        if 0 <= index < last:
            nxt = index + 1
            delta = new_size - old_size
            next_w = self.columnWidth(nxt) - delta
            self._fitting = True
            try:
                if index == 0:
                    others = sum(self.columnWidth(c) for c in range(2, self.columnCount()))
                    max_next = max(self.viewport().width() - self._title_min - others, self._second_min)
                    next_w = max(self._second_min, min(next_w, max_next))
                    self.setColumnWidth(1, next_w)       # 첫 칸은 아래 _fit_title_column 이 맞춤
                else:
                    clamped = max(self._second_min, next_w)
                    if clamped != next_w:                  # 오른쪽 칸이 최소 폭에 닿으면 더 못 늘림
                        self.setColumnWidth(index, old_size + (self.columnWidth(nxt) - clamped))
                    self.setColumnWidth(nxt, clamped)
            finally:
                self._fitting = False
        self._fit_title_column()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_title_column()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(245, 197, 66, 150), 2))
        height = self.viewport().height()
        width = self.viewport().width()
        for row in range(1, self.rowCount(), 2):  # 각 업무의 아랫줄 아래쪽 가장자리
            y = self.rowViewportPosition(row) + self.rowHeight(row) - 1
            if 0 <= y <= height:
                painter.drawLine(0, y, width, y)
        painter.end()


class PrefixDelegate(QStyledItemDelegate):
    """칸 앞에 라벨(분류 / 상세)과 가는 세로 실선을 그려 값과 구분합니다.
    prefixes = {(줄 번호 0/1, 칸 번호): "라벨"}. 편집창은 세로선 오른쪽(값이 그려지는 자리)에서 열립니다.
    aligned  = 구분선을 '그 칸이 시작하는 열'의 오른쪽 경계에 맞출 칸 (열 너비를 바꾸면 같이 움직임)."""

    def __init__(self, prefixes, parent=None, aligned=()):
        super().__init__(parent)
        self.prefixes = dict(prefixes)
        self.aligned = set(aligned)
        self.column_delegates = {}  # {칸 번호: 델리게이트} - 줄 단위 델리게이트가 칸별 편집기를 가리는 문제 해결용
        self.cell_delegates = {}    # {(줄 번호 0/1, 칸 번호): 델리게이트} - 줄까지 구분해야 하는 칸(예: 아랫줄 분류)

    def _inner(self, index):
        inner = self.cell_delegates.get((index.row() % 2, index.column()))
        if inner is not None:
            return inner
        return self.column_delegates.get(index.column())

    def _finish_combo(self, combo):
        self.commitData.emit(combo)
        self.closeEditor.emit(combo, QAbstractItemDelegate.EndEditHint.NoHint)

    def createEditor(self, parent, option, index):
        inner = self._inner(index)
        if inner is not None:
            editor = inner.createEditor(parent, option, index)
            if isinstance(editor, QComboBox):  # 목록에서 고르면 바로 확정 (뷰와 연결된 이 델리게이트가 처리)
                editor.activated.connect(lambda _i=0, c=editor: self._finish_combo(c))
            return editor
        return super().createEditor(parent, option, index)

    def setEditorData(self, editor, index):
        inner = self._inner(index)
        if inner is not None:
            inner.setEditorData(editor, index)
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        inner = self._inner(index)
        if inner is not None:
            inner.setModelData(editor, model, index)
        else:
            super().setModelData(editor, model, index)

    def _separator_x(self, rect, widget, index, fm):
        """paint()가 그리는 세로 구분선의 x 좌표. 라벨이 없는 칸이면 None. (paint()와 같은 계산)"""
        key = (index.row() % 2, index.column())
        label = self.prefixes.get(key)
        if not label:
            return None
        if key in self.aligned and hasattr(widget, "columnWidth"):
            return rect.left() + widget.columnWidth(index.column()) - 1
        return rect.left() + 7 + fm.horizontalAdvance(label) + 8

    def updateEditorGeometry(self, editor, option, index):
        """편집창을 칸 전체가 아니라 '값이 표시되던 자리'(구분선 오른쪽)에 맞춥니다.
        기본값은 칸 왼쪽 끝에서 시작해서, 라벨(상세/분류) 자리까지 글자가 당겨져 보였습니다."""
        super().updateEditorGeometry(editor, option, index)
        x = self._separator_x(option.rect, option.widget, index, option.fontMetrics)
        if x is None:
            return
        # 값은 구분선에서 8px 떨어져 그려집니다. 편집창 안쪽 여백(테두리 1 + padding 6 + 내부 2 = 9px)을
        # 빼서, 편집할 때도 글자가 표시되던 위치에서 그대로 시작하도록 합니다.
        left = x + 8 - 9
        geo = editor.geometry()
        if geo.right() - left >= 40 and left > geo.left():
            geo.setLeft(left)
            editor.setGeometry(geo)

    def paint(self, painter, option, index):
        key = (index.row() % 2, index.column())
        label = self.prefixes.get(key)
        if not label:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)  # 배경 / 선택 표시만

        fm = opt.fontMetrics
        selected = bool(opt.state & QStyle.State_Selected)
        brush = index.data(Qt.ForegroundRole)
        value_color = QColor("#ffffff") if selected else (brush.color() if brush else QColor("#f2f2f2"))
        painter.save()
        if key in self.aligned and hasattr(opt.widget, "columnWidth"):
            # 라벨은 열 폭 안에서 가운데, 실선은 열의 오른쪽 경계(= 아래 칸 격자선과 같은 위치)
            col_w = opt.widget.columnWidth(index.column())
            label_rect = QRect(opt.rect.left(), opt.rect.top(), col_w, opt.rect.height())
            painter.setPen(QColor("#8f8f8f"))
            painter.drawText(label_rect, int(Qt.AlignCenter), label)
            x = opt.rect.left() + col_w - 1
            painter.setPen(QPen(QColor("#4a4a4a"), 1))
            painter.drawLine(x, opt.rect.top(), x, opt.rect.bottom())
            value_rect = QRect(x + 8, opt.rect.top(), max(opt.rect.right() - x - 15, 0), opt.rect.height())
        else:
            rect = opt.rect.adjusted(7, 0, -7, 0)
            painter.setPen(QColor("#8f8f8f"))
            painter.drawText(rect, int(Qt.AlignVCenter | Qt.AlignLeft), label)
            x = rect.left() + fm.horizontalAdvance(label) + 8
            painter.setPen(QPen(QColor("#6a6a6a"), 1))
            painter.drawLine(x, rect.top() + 7, x, rect.bottom() - 7)
            value_rect = QRect(x + 8, rect.top(), max(rect.right() - x - 8, 0), rect.height())
        painter.setPen(value_color)
        painter.drawText(value_rect, int(Qt.AlignVCenter | Qt.AlignLeft),
                         fm.elidedText(text, Qt.ElideRight, value_rect.width()))
        painter.restore()


ACCENT = "#F5C542"
GREEN = "#5ed08a"
ORANGE = "#ffb454"
BLUE = "#8ab4ff"

NAV_ITEMS = [
    ("▤", "캘린더"),
    ("▦", "오늘의 업무"),
    ("✚", "당일 업무 설정"),
    ("↻", "반복 업무 설정"),
    ("◎", "업무 검색"),
    ("▣", "단계별 업무 관리"),
    ("⟳", "온라인 동기화"),
    ("✎", "메모"),
]
PAGE_CALENDAR, PAGE_TODAY, PAGE_DAILY, PAGE_TASKS = 0, 1, 2, 3
PAGE_SEARCH = 4
PAGE_SYNC = 5
PAGE_STAGES = 6
PAGE_STAGE_TASKS = 6
PAGE_MEMO = 7
NAV_PAGES = [PAGE_CALENDAR, PAGE_TODAY, PAGE_DAILY, PAGE_TASKS, PAGE_SEARCH, PAGE_STAGES, PAGE_SYNC, PAGE_MEMO]


def rgba(hex_color, alpha):
    c = QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


def short_text(text, limit=70):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def add_field(layout, label_text, widget, first=False):
    """한 줄 안에 '라벨 + 입력칸' 묶음을 일정한 간격으로 추가합니다."""
    if not first:
        layout.addSpacing(22)
    label = QLabel(label_text)
    label.setObjectName("fieldLabel")
    layout.addWidget(label)
    layout.addSpacing(2)
    layout.addWidget(widget)


def make_field_grid(rows, label_width=84, field_width=130):
    """[(라벨, 입력칸), (라벨, 입력칸)] 를 한 줄로 하는 행 목록을 받아,
    라벨 열과 입력칸 열이 위아래로 정확히 맞는 2단 격자를 만듭니다. (None 이면 빈 칸)"""
    grid = QGridLayout()
    grid.setHorizontalSpacing(10)
    grid.setVerticalSpacing(8)
    grid.setColumnMinimumWidth(0, label_width)
    grid.setColumnMinimumWidth(2, label_width)
    grid.setColumnMinimumWidth(1, field_width)
    grid.setColumnMinimumWidth(3, field_width)
    grid.setColumnStretch(4, 1)
    for r, pairs in enumerate(rows):
        for c, pair in enumerate(pairs):
            if pair is None:
                continue
            text, widget = pair
            label = QLabel(text)
            label.setObjectName("fieldLabel")
            widget.setFixedWidth(field_width)
            grid.addWidget(label, r, c * 2)
            grid.addWidget(widget, r, c * 2 + 1)
    return grid


def build_app_style():
    """콤보박스·스핀박스 화살표와 체크 표시를 그려 스타일시트에 연결합니다."""
    paths = {"@ARROW_DOWN@": "", "@ARROW_UP@": "", "@CHECK@": ""}
    try:
        ui_dir = os.path.join(tempfile.gettempdir(), "SmartWorkManager_ui")
        os.makedirs(ui_dir, exist_ok=True)

        def save(name, color, width, points):
            img = QImage(48, 48, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            painter = QPainter(img)
            painter.setRenderHint(QPainter.Antialiasing)
            pen = QPen(QColor(color), width)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline([QPointF(x, y) for x, y in points])
            painter.end()
            path = os.path.join(ui_dir, name)
            img.save(path, "PNG")
            return path.replace("\\", "/")

        def save_check():
            logical = 18  # 체크 표시 칸의 기본 크기(px)
            base_path = ""
            for scale in (1, 2, 3, 4):
                size = logical * scale
                img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
                img.fill(Qt.transparent)
                painter = QPainter(img)
                painter.setRenderHint(QPainter.Antialiasing)
                pen = QPen(QColor("#161616"), size * 0.125)
                pen.setCapStyle(Qt.RoundCap)
                pen.setJoinStyle(Qt.RoundJoin)
                painter.setPen(pen)
                pts = [(0.22, 0.52), (0.42, 0.72), (0.79, 0.31)]
                path = QPainterPath(QPointF(pts[0][0] * size, pts[0][1] * size))
                for x, y in pts[1:]:
                    path.lineTo(QPointF(x * size, y * size))
                painter.drawPath(path)
                painter.end()
                file = os.path.join(ui_dir, "check.png" if scale == 1 else f"check@{scale}x.png")
                img.save(file, "PNG")
                if scale == 1:
                    base_path = file.replace("\\", "/")
            return base_path

        paths["@ARROW_DOWN@"] = save("arrow_down.png", "#bdbdbd", 5, [(11, 18), (24, 31), (37, 18)])
        paths["@ARROW_UP@"] = save("arrow_up.png", "#bdbdbd", 5, [(11, 31), (24, 18), (37, 31)])
        paths["@CHECK@"] = save_check()
    except Exception as exc:
        log_error(f"UI 아이콘 생성 오류: {type(exc).__name__}: {exc}")
    style = APP_STYLE
    for token, path in paths.items():
        style = style.replace(token, path)
    return style


def make_more_button(actions, parent=None):
    """카드 오른쪽의 ⋯ 메뉴 버튼. actions = [(글자, 실행할 함수), ...]"""
    button = QPushButton("⋯", parent)
    button.setObjectName("moreBtn")
    button.setFixedSize(32, 32)
    button.setCursor(Qt.PointingHandCursor)
    button.setToolTip("메뉴")
    menu = QMenu(button)
    for label, callback in actions:
        action = menu.addAction(label)
        action.triggered.connect(lambda _checked=False, cb=callback: cb())
    button.setMenu(menu)
    return button


def _wrap_label(label):
    """줄바꿈되는 라벨이 칸 너비에 맞춰 줄어들 수 있게 합니다 (높이 계산 설정은 유지)."""
    label.setWordWrap(True)
    policy = label.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Ignored)
    label.setSizePolicy(policy)
    label.setMinimumWidth(0)


class DragOutListWidget(QListWidget):
    """목록 항목을 프로그램 바깥으로 끌어 놓으면 해당 업무 알림을 만드는 목록."""

    def __init__(self, on_drag_out, parent=None):
        super().__init__(parent)
        self.on_drag_out = on_drag_out
        self._drag_key = None
        self._drag_press_global = None
        self._drag_in_progress = False
        self.viewport().installEventFilter(self)
        self.setToolTip("업무 항목을 누른 채 프로그램 바깥으로 끌어 놓으면 알림창에 추가됩니다.")

    def eventFilter(self, watched, event):
        if watched is self.viewport():
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                item = self.itemAt(event.position().toPoint())
                self._drag_key = item.data(Qt.UserRole) if item is not None else None
                self._drag_press_global = event.globalPosition().toPoint() if self._drag_key else None
                self._drag_in_progress = False
            elif event.type() == QEvent.MouseMove and self._drag_press_global is not None \
                    and (event.buttons() & Qt.LeftButton):
                distance = (event.globalPosition().toPoint() - self._drag_press_global).manhattanLength()
                if distance >= QApplication.startDragDistance():
                    self._drag_in_progress = True
                    self.viewport().setCursor(Qt.ClosedHandCursor)
                    return True
            elif event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                if self._drag_press_global is not None:
                    key = self._drag_key
                    was_dragging = self._drag_in_progress
                    global_pos = event.globalPosition().toPoint()
                    self._drag_key = None
                    self._drag_press_global = None
                    self._drag_in_progress = False
                    self.viewport().unsetCursor()
                    if was_dragging:
                        outside_main = not self.window().frameGeometry().contains(global_pos)
                        if outside_main and key is not None and self.on_drag_out is not None:
                            QTimer.singleShot(0, lambda k=key: self.on_drag_out(k))
                        event.accept()
                        return True
        return super().eventFilter(watched, event)


ORDER_SORT_MODES = ("order", "time", "title", "category")
ORDER_SORT_LABELS = {"order": "순서 번호순 (자동)", "time": "시간순", "title": "제목순", "category": "분류순"}


def sort_number(value):
    """저장된 업무 순서 번호(1,2,3…)를 정수로 읽습니다. 없거나 잘못된 값이면 None."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _order_item_time(item):
    return str(item.get("time") or item.get("due_time") or "")


def _order_legacy_key(item):
    """기존 정책: 미완료 먼저, 알림 시간순, 제목순."""
    return (item.get("status") == "완료", _order_item_time(item), str(item.get("title") or ""))


def ordered_dashboard_items(rows, mode="order"):
    """오늘의 업무 목록(row dict)을 정렬 방식에 맞게 정렬한 새 목록을 돌려줍니다.

    - order(기본): 미완료 업무를 먼저(높은 우선순위 sort=1 이 맨 위, 번호 없는 미완료 업무는
      기존 기준 순서로 뒤), 완료 업무는 맨 아래로 정렬합니다.
    - time: 기존 기준, title/category: 미완료 먼저 + 제목/분류순.
    """
    rows = list(rows)
    if mode == "time":
        return sorted(rows, key=_order_legacy_key)
    if mode == "title":
        return sorted(rows, key=lambda r: (r.get("status") == "완료", str(r.get("title") or ""), _order_item_time(r)))
    if mode == "category":
        return sorted(rows, key=lambda r: (r.get("status") == "완료", str(r.get("category") or ""),
                                            _order_item_time(r), str(r.get("title") or "")))
    incomplete = [r for r in rows if r.get("status") != "완료"]
    completed = [r for r in rows if r.get("status") == "완료"]
    inc_numbered = [r for r in incomplete if sort_number(r.get("sort")) is not None]
    inc_rest = [r for r in incomplete if sort_number(r.get("sort")) is None]
    inc_numbered.sort(key=lambda r: (sort_number(r.get("sort")), _order_legacy_key(r)))
    inc_rest.sort(key=_order_legacy_key)
    completed.sort(key=lambda r: (
        sort_number(r.get("sort")) is None,
        sort_number(r.get("sort")) or 0,
        _order_legacy_key(r),
    ))
    return inc_numbered + inc_rest + completed


def compute_compacted_sort_updates(rows, uncompleted_ident=None):
    """중간 우선순위 업무가 완료·비활성·삭제되었을 때 남은 미완료 업무의 순위를 1..K로 당깁니다.

    - 미완료 + sort 가 있는 업무: 기존 sort 오름차순으로 1..K 재부여
    - 방금 미완료로 되돌린 당일 업무(sort=None)가 있고 기존 번호 업무가 있으면 K+1 부여
    - 완료된 당일 업무 / 비활성(영구 완료) 반복 업무: sort=None 으로 해제
    - 오늘 회차만 완료된 활성 반복 업무(sort 있음): K+1.. 로 밀어 두어 오늘 미완료 순위와 겹치지 않게 유지
    반환: 실제로 sort 값이 바뀌는 [(kind, rid, new_sort), ...] 목록 (멱등).
    """
    by_ident = {}
    for r in rows:
        kind = "daily" if r.get("kind") == "daily" else "occurrence"
        rid = int(r["rid"])
        ident = (kind, rid)
        prev = by_ident.get(ident)
        if prev is None or (prev.get("status") == "완료" and r.get("status") != "완료"):
            by_ident[ident] = {
                "kind": kind,
                "rid": rid,
                "status": r.get("status") or "미완료",
                "enabled": True if kind == "daily" else bool(r.get("enabled", True)),
                "sort": sort_number(r.get("sort")),
                "time": _order_item_time(r),
                "title": str(r.get("title") or ""),
                "completed_at": str(r.get("completed_at") or ""),
            }

    disabled_repeat = []
    completed_daily = []
    completed_repeat = []
    incomplete = []
    for item in by_ident.values():
        if item["kind"] != "daily" and not item["enabled"]:
            disabled_repeat.append(item)
        elif item["status"] == "완료":
            if item["kind"] == "daily":
                completed_daily.append(item)
            else:
                completed_repeat.append(item)
        else:
            incomplete.append(item)

    inc_numbered = [it for it in incomplete if it["sort"] is not None]
    inc_numbered.sort(key=lambda it: (it["sort"], it["time"], it["title"], it["rid"]))
    if uncompleted_ident is not None and inc_numbered:
        ukind = "daily" if uncompleted_ident[0] == "daily" else "occurrence"
        uid = int(uncompleted_ident[1])
        target = by_ident.get((ukind, uid))
        if target is not None and target in incomplete and target["sort"] is None:
            # 기존에 번호가 없던 다른 미완료 업무가 있으면 그 뒤로 배치해 새치기·빈틈을 막습니다.
            other_unnumbered = [it for it in incomplete if it["sort"] is None and it is not target]
            other_unnumbered.sort(key=lambda it: (it["time"], it["title"], it["rid"]))
            inc_numbered.extend(other_unnumbered)
            inc_numbered.append(target)

    updates = []
    for idx, it in enumerate(inc_numbered, start=1):
        if it["sort"] != idx:
            updates.append((it["kind"], it["rid"], idx))

    next_num = len(inc_numbered) + 1
    comp_rep_numbered = [it for it in completed_repeat if it["sort"] is not None]
    comp_rep_numbered.sort(key=lambda it: (it["completed_at"], it["sort"], it["time"], it["title"], it["rid"]))
    for it in comp_rep_numbered:
        if it["sort"] != next_num:
            updates.append((it["kind"], it["rid"], next_num))
        next_num += 1

    for it in completed_daily + disabled_repeat:
        if it["sort"] is not None:
            updates.append((it["kind"], it["rid"], None))
    return updates


def build_today_order_map(rows):
    """오늘의 미완료 업무에 대해 '오늘의 업무' 화면과 동일한 1..N 우선순위 번호 맵을 만듭니다.

    반환: {("daily", daily_id) 또는 ("occurrence", occurrence_id): rank(1..N)}
    """
    ordered = ordered_dashboard_items(rows, "order")
    rank_map = {}
    idx = 0
    for r in ordered:
        if r.get("status") == "완료":
            continue
        if r.get("kind") == "daily":
            task_key = ("daily", int(r["rid"]))
        else:
            occ_id = r.get("occurrence_id")
            if occ_id is None and str(r.get("key") or "").startswith("occ:"):
                try:
                    occ_id = int(str(r["key"]).split(":", 1)[1])
                except ValueError:
                    occ_id = None
            if occ_id is None:
                continue
            task_key = ("occurrence", int(occ_id))
        if task_key not in rank_map:
            idx += 1
            rank_map[task_key] = idx
    return rank_map


def compute_notification_order_numbers(top_to_bottom, rank_lookup, is_done_lookup):
    """알림창(위→아래 순서)에 표시할 우선순위 번호를 계산합니다.

    - 완료된 알림은 None(배지 숨김).
    - 오늘의 업무 순번(rank_lookup)이 있으면 그 번호를 그대로 써서 '오늘의 업무'와 일치시킵니다.
    - 순번 맵에 없는 미완료 알림(예: 이전 날짜부터 계속 알림 중인 반복 업무)은
      이미 쓰인 번호와 절대 겹치지 않도록 (지금까지 나온 최대 번호 + 1)부터 유일한 번호를 부여합니다.
    """
    known = []
    used = set()
    max_num = 0
    for toast in top_to_bottom:
        if is_done_lookup(toast):
            known.append(None)
            continue
        n = sort_number(rank_lookup(toast))
        if n is not None and n not in used:
            used.add(n)
            if n > max_num:
                max_num = n
            known.append(n)
        else:
            known.append(None)
    result = []
    next_fallback = max_num
    for toast, n in zip(top_to_bottom, known):
        if is_done_lookup(toast):
            result.append(None)
        elif n is not None:
            result.append(n)
        else:
            next_fallback += 1
            while next_fallback in used:
                next_fallback += 1
            used.add(next_fallback)
            result.append(next_fallback)
    return result


def order_notifications_top_to_bottom(toasts, sort_lookup, key_lookup, is_done_lookup, saved_keys=None):
    """알림창의 화면 위→아래 표시 순서를 정합니다.

    1) 미완료 알림을 완료 알림보다 항상 위에 놓습니다.
    2) 미완료 중 우선순위 번호(sort)가 있는 알림은 번호 오름차순(1이 맨 위)으로 놓습니다.
    3) 번호 없는 미완료 알림과 완료 알림은 저장된 사용자 순서(saved_keys)가 있으면 유지합니다.
    """
    if not toasts:
        return []
    incomplete = [t for t in toasts if not is_done_lookup(t)]
    done = [t for t in toasts if is_done_lookup(t)]

    sort_of = {id(t): sort_number(sort_lookup(t)) for t in incomplete}
    numbered = [t for t in incomplete if sort_of[id(t)] is not None]
    unnumbered = [t for t in incomplete if sort_of[id(t)] is None]
    numbered.sort(key=lambda t: sort_of[id(t)])

    if isinstance(saved_keys, list) and saved_keys:
        rank = {str(key): index for index, key in enumerate(saved_keys)}
        for group in (unnumbered, done):
            existing = [t for t in group if str(key_lookup(t)) in rank]
            new_items = [t for t in group if str(key_lookup(t)) not in rank]
            existing.sort(key=lambda t: rank[str(key_lookup(t))])
            group[:] = existing + new_items
    return numbered + unnumbered + done


def make_order_badge(number, small=False):
    """업무 순서 번호 배지(노란 원형 숫자)."""
    label = QLabel(str(number))
    label.setObjectName("orderBadge")
    label.setAlignment(Qt.AlignCenter)
    size = 18 if small else 22
    label.setFixedSize(size, size)
    label.setStyleSheet(
        f"QLabel#orderBadge {{ background: {ACCENT}; color: #1b1b1b; border-radius: {size // 2}px; "
        f"font-size: {'9pt' if small else '9.5pt'}; font-weight: 800; padding: 0px; }}"
    )
    label.setToolTip(f"업무 순서 {number}번")
    return label


class ReorderHandle(QLabel):
    """업무 카드 왼쪽의 ⠿ 손잡이. 누른 채 끌어 순서를 바꾸고, Alt+↑/↓ 로도 한 칸 이동합니다."""

    def __init__(self, on_start=None, on_move=None, on_end=None, on_step=None, parent=None):
        super().__init__("⠿", parent)
        self.setObjectName("dragHandle")
        self.setFixedSize(22, 34)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.OpenHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setToolTip("끌어서 업무 순서를 바꿉니다 (Alt+↑/↓ 로도 이동)")
        self.setStyleSheet(
            "QLabel#dragHandle { color: #9a9a9a; font-size: 14pt; background: transparent; border-radius: 6px; }"
            "QLabel#dragHandle:hover { color: %s; background: #333333; }" % ACCENT
        )
        self._on_start, self._on_move, self._on_end, self._on_step = on_start, on_move, on_end, on_step
        self._pressed = False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._on_start is not None and self.isEnabled():
            self._pressed = True
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            self._on_start(self)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pressed and (event.buttons() & Qt.LeftButton) and self._on_move is not None:
            event.accept()
            self._on_move(self, event.globalPosition().toPoint())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pressed and event.button() == Qt.LeftButton:
            self._pressed = False
            self.unsetCursor()
            event.accept()
            if self._on_end is not None:
                self._on_end(self, event.globalPosition().toPoint())
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if self._on_step is not None and (event.modifiers() & Qt.AltModifier) and event.key() in (Qt.Key_Up, Qt.Key_Down):
            event.accept()
            self._on_step(self, -1 if event.key() == Qt.Key_Up else 1)
        else:
            super().keyPressEvent(event)


class TaskRow(QFrame):
    """업무 한 줄 카드(웹 화면과 같은 모양): 체크 / 제목(줄바꿈)·분류·상세(한 줄) / 시간·상태 / ⋯ 메뉴."""

    def __init__(self, key, title, time_text, category, detail, status, completed_at,
                 on_set_status, on_detail=None, on_open=None, parent=None, on_permanent=None,
                 tag="", note="", menu_actions=None, tooltip=None, on_drag_out=None,
                 ordinal=None, on_reorder_start=None, on_reorder_move=None, on_reorder_end=None,
                 on_move_step=None, reorder_enabled=True):
        super().__init__(parent)
        self.key = key
        self.on_open = on_open
        self.on_drag_out = on_drag_out
        self.ordinal = ordinal
        self.handle = None
        self._drag_press_global = None
        self._drag_in_progress = False
        base_tip = tooltip or "더블클릭하면 해당 업무 설정으로 이동합니다"
        if on_drag_out is not None:
            base_tip += "\n업무 카드를 누른 채 프로그램 바깥으로 끌어 놓으면 알림창에 추가됩니다."
        self.setToolTip(base_tip)
        self.setObjectName("taskRow")
        # 텍스트/여백 영역에서 드래그를 시작할 수 있게 합니다.
        # 완료 버튼·메뉴 버튼은 기존 클릭 동작을 그대로 유지합니다.
        self.installEventFilter(self)
        self.setAttribute(Qt.WA_StyledBackground, True)
        done = (status == "완료")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)

        if on_reorder_start is not None:
            handle = ReorderHandle(on_start=on_reorder_start, on_move=on_reorder_move,
                                   on_end=on_reorder_end, on_step=on_move_step)
            handle.setEnabled(bool(reorder_enabled))
            if not reorder_enabled:
                handle.setToolTip("‘순서 번호순 (자동)’ 정렬의 ‘전체’ 보기에서 끌어 순서를 바꿀 수 있습니다")
            row.addWidget(handle, 0, Qt.AlignVCenter)
            self.handle = handle

        check = QPushButton("")
        if done:
            check.setIcon(make_symbol_icon("check", "#ffffff", 16))
            check.setIconSize(QSize(16, 16))
        check.setObjectName("checkDone" if done else "checkTodo")
        check.setFixedSize(26, 26)
        check.setCursor(Qt.PointingHandCursor)
        if on_permanent is not None:
            check.setToolTip("클릭하면 미완료로 되돌립니다" if done
                             else "클릭하면 이번 회차만 완료합니다 (다음 주기엔 알림이 다시 울림)")
        else:
            check.setToolTip("클릭하면 미완료로 되돌립니다" if done else "클릭하면 완료 처리합니다")
        check.clicked.connect(lambda: on_set_status(key, not done))
        row.addWidget(check, 0, Qt.AlignVCenter)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        text_box.setContentsMargins(0, 0, 0, 0)
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        title_row.setContentsMargins(0, 0, 0, 0)
        if ordinal is not None:
            title_row.addWidget(make_order_badge(ordinal), 0, Qt.AlignTop)
        if tag:
            tag_label = QLabel(tag)
            tag_label.setObjectName("rowTag")
            tag_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            title_row.addWidget(tag_label, 0, Qt.AlignTop)
        heading = QLabel()
        if done:
            heading.setTextFormat(Qt.RichText)
            heading.setText(f"<s>{html_escape(title)}</s>")
            heading.setObjectName("rowTitleDone")
        else:
            heading.setTextFormat(Qt.PlainText)
            heading.setText(title)
            heading.setObjectName("rowTitle")
        _wrap_label(heading)   # 창이 좁으면 제목이 잘리지 않고 줄바꿈됩니다
        title_row.addWidget(heading, 1)
        text_box.addLayout(title_row)
        sub = " · ".join(x for x in (note, category, short_text(detail)) if x)
        if sub:
            sub_label = ElideLabel(sub)   # 한 줄, 넘치면 …
            sub_label.setObjectName("rowSub")
            sub_label.setToolTip(sub)
            text_box.addWidget(sub_label)
        row.addLayout(text_box, 1)

        meta = QVBoxLayout()
        meta.setSpacing(4)
        meta.setContentsMargins(0, 0, 0, 0)
        time_label = QLabel(time_text or "")
        time_label.setObjectName("rowTime")
        time_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        meta.addWidget(time_label, 0, Qt.AlignRight)

        if done:
            suffix = ""
            if completed_at:
                try:
                    suffix = f" {datetime.fromisoformat(completed_at).strftime('%H:%M')}"
                except ValueError:
                    pass
            pill_text, fg, symbol = f"완료{suffix}", GREEN, "check"
        else:
            pill_text, fg, symbol = "미완료", ORANGE, "dot"
        pill = QFrame()
        pill.setObjectName("statusPill")
        pill.setStyleSheet(
            f"QFrame#statusPill {{ background: {rgba(fg, 40)}; border-radius: 10px; }}"
            f"QLabel {{ background: transparent; color: {fg}; font-weight: 700; font-size: 9pt; }}"
        )
        pill_layout = QHBoxLayout(pill)
        pill_layout.setContentsMargins(10, 2, 10, 2)
        pill_layout.setSpacing(5)
        pill_icon = QLabel()
        pill_icon.setFixedSize(12, 12)
        pill_icon.setPixmap(make_symbol_pixmap(symbol, fg, 12))
        pill_layout.addWidget(pill_icon)
        pill_layout.addWidget(QLabel(pill_text))
        meta.addWidget(pill, 0, Qt.AlignRight)

        if on_move_step is not None:
            move_row = QHBoxLayout()
            move_row.setContentsMargins(0, 0, 0, 0)
            move_row.setSpacing(4)
            move_row.setAlignment(Qt.AlignRight)
            for arrow, delta, tip in (("▲", -1, "위로 이동 (Alt+↑)"), ("▼", 1, "아래로 이동 (Alt+↓)")):
                mv = QPushButton(arrow)
                mv.setObjectName("orderMoveBtn")
                mv.setFixedSize(28, 22)
                mv.setCursor(Qt.PointingHandCursor)
                mv.setToolTip(tip)
                mv.setStyleSheet(
                    "QPushButton#orderMoveBtn { background: transparent; border: 1px solid #444444; "
                    "border-radius: 6px; color: #bbbbbb; font-size: 8pt; padding: 0px; }"
                    f"QPushButton#orderMoveBtn:hover {{ border-color: {ACCENT}; color: {ACCENT}; }}"
                )
                mv.clicked.connect(lambda _=False, d=delta: on_move_step(key, d))
                move_row.addWidget(mv)
            meta.addLayout(move_row)
        row.addLayout(meta)
        row.setAlignment(meta, Qt.AlignVCenter)

        if menu_actions is not None:
            actions = list(menu_actions)
        else:
            actions = []
            if on_detail is not None:
                actions.append(("상세 보기", lambda: on_detail(key)))
            if on_permanent is not None:
                actions.append(("영구 완료 (이 반복 업무 끝내기)", lambda: on_permanent(key)))
        if actions:
            row.addWidget(make_more_button(actions), 0, Qt.AlignVCenter)

        if self.on_drag_out is not None:
            for child in self.findChildren(QWidget):
                if isinstance(child, QAbstractButton) or child is self.handle:
                    continue
                child.installEventFilter(self)

    def _drag_press(self, global_pos):
        if self.on_drag_out is None:
            return
        self._drag_press_global = QPoint(global_pos)
        self._drag_in_progress = False

    def _drag_move(self, global_pos, buttons):
        if self._drag_press_global is None or not (buttons & Qt.LeftButton):
            return False
        if not self._drag_in_progress:
            distance = (QPoint(global_pos) - self._drag_press_global).manhattanLength()
            if distance < QApplication.startDragDistance():
                return False
            self._drag_in_progress = True
            self.setCursor(Qt.ClosedHandCursor)
        return True

    def _drag_release(self, global_pos):
        if self._drag_press_global is None:
            return False
        was_dragging = self._drag_in_progress
        self._drag_press_global = None
        self._drag_in_progress = False
        self.unsetCursor()
        if not was_dragging:
            return False

        # 메인 창의 바깥에서 마우스를 놓았을 때만 알림을 생성합니다.
        main_window = self.window()
        outside_main = not main_window.frameGeometry().contains(QPoint(global_pos))
        if outside_main and self.on_drag_out is not None:
            key = self.key
            QTimer.singleShot(0, lambda k=key: self.on_drag_out(k))
        return True

    def mousePressEvent(self, event):
        if self.on_drag_out is not None and event.button() == Qt.LeftButton:
            self._drag_press(event.globalPosition().toPoint())
            # 부모 카드가 마우스를 잡도록 해 창 바깥으로 이동해도 release 이벤트를 받습니다.
            event.accept()
            return
        super().mousePressEvent(event)

    def eventFilter(self, watched, event):
        if self.on_drag_out is None:
            return super().eventFilter(watched, event)
        if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._drag_press(event.globalPosition().toPoint())
        elif event.type() == QEvent.MouseMove:
            if self._drag_move(event.globalPosition().toPoint(), event.buttons()):
                return True
        elif event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            if self._drag_release(event.globalPosition().toPoint()):
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.on_open is not None:
            try:
                self.on_open(self.key)
            except Exception as exc:
                log_error(f"업무 행 더블클릭 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class ClickableMiniRow(QFrame):
    """'남은 업무' 한 줄. 한 번 누르면 on_click(key), 더블클릭하면 on_open(key)를 부릅니다."""

    def __init__(self, key, on_click, on_open=None, parent=None):
        super().__init__(parent)
        self.key = key
        self.on_click = on_click
        self.on_open = on_open
        self._skip_release = False   # 더블클릭 직후의 버튼 뗌은 '한 번 누름'으로 세지 않음
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("누르면 업무 목록의 해당 업무로 이동 / 더블클릭하면 해당 업무 설정으로 이동")

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if self._skip_release:
            self._skip_release = False
            event.accept()
            return
        if self.rect().contains(event.position().toPoint()):
            try:
                self.on_click(self.key)
            except Exception as exc:
                log_error(f"남은 업무 이동 오류: {type(exc).__name__}: {exc}")
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.on_open is not None:
            self._skip_release = True
            try:
                self.on_open(self.key)
            except Exception as exc:
                log_error(f"남은 업무 설정 이동 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class ToggleSwitch(QAbstractButton):
    """웹의 켜기/끄기 스위치와 같은 모양의 버튼."""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(46, 26)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#287D4B" if self.isChecked() else "#555555"))
        painter.drawRoundedRect(QRectF(0, 0, 46, 26), 13, 13)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(23 if self.isChecked() else 3, 3, 20, 20))
        painter.end()


class RecurringCard(QFrame):
    """반복 업무 한 줄 카드(웹과 같은 모양): 제목 / 일정 요약 / 분류·상세 + 사용 스위치 + ⋯ 메뉴."""

    def __init__(self, key, title, info, sub, enabled, on_toggle, on_open, menu_actions,
                 tooltip="", occ_state=None, holiday_state=None, compact=False, parent=None, ordinal=None):
        super().__init__(parent)
        self.key = key
        self.on_open = on_open
        self.ordinal = ordinal
        self.setObjectName("taskRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        if tooltip:
            self.setToolTip(tooltip)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        text_box.setContentsMargins(0, 0, 0, 0)
        heading = QLabel()
        heading.setTextFormat(Qt.PlainText)
        heading.setText(title)
        heading.setObjectName("rowTitle" if enabled else "rowTitleDone")
        _wrap_label(heading)
        if ordinal is not None:
            head_row = QHBoxLayout()
            head_row.setContentsMargins(0, 0, 0, 0)
            head_row.setSpacing(6)
            head_row.addWidget(make_order_badge(ordinal, small=True), 0, Qt.AlignTop)
            head_row.addWidget(heading, 1)
            text_box.addLayout(head_row)
        else:
            text_box.addWidget(heading)
        for text in (info, sub):
            if text:
                label = ElideLabel(text)
                label.setObjectName("rowSub")
                label.setToolTip(text)
                text_box.addWidget(label)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(8 if compact else 10)
        if compact:
            controls.addStretch(1)

        button_base = ("QPushButton {{ background: {bg}; color: {fg}; border: 1px solid {border}; border-radius: 8px;"
                       " padding: 4px 9px; font-weight: 700; font-size: 9pt; }}"
                       "QPushButton:hover {{ background: {hover}; border-color: {hover_border}; color: #ffffff; }}")
        if occ_state is not None:   # (완료 여부, 회차 날짜 글자, 실행할 함수(새 완료 여부))
            occ_done, occ_day, occ_callback = occ_state
            occ_btn = QPushButton("✔ 이번 회차 완료" if occ_done else "○ 이번 회차 완료")
            occ_btn.setCursor(Qt.PointingHandCursor)
            occ_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            occ_btn.setFixedHeight(30)
            if occ_done:
                occ_btn.setStyleSheet(button_base.format(bg="#287D4B", fg="#ffffff", border="#287D4B",
                                                         hover="#32945B", hover_border="#32945B"))
                occ_btn.setToolTip(f"{occ_day} 회차 완료됨 (클릭하면 미완료로 되돌림)")
            else:
                occ_btn.setStyleSheet(button_base.format(bg="transparent", fg="#cfcfcf", border="#5a5a5a",
                                                         hover="#3a3a3a", hover_border="#F5C542"))
                occ_btn.setToolTip(f"{occ_day} 회차만 완료 처리 (다음 주기엔 알림이 다시 울림)")
            occ_btn.clicked.connect(lambda: occ_callback(not occ_done))
            controls.addWidget(occ_btn, 0, Qt.AlignVCenter)
        if holiday_state is not None:   # (켜짐 여부, 실행할 함수(새 켜짐 여부))
            holiday_on, holiday_callback = holiday_state
            holiday_btn = QPushButton("휴일 알림 ON" if holiday_on else "휴일 알림 OFF")
            holiday_btn.setCursor(Qt.PointingHandCursor)
            holiday_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            holiday_btn.setFixedHeight(30)
            if holiday_on:
                holiday_btn.setStyleSheet(button_base.format(bg="#2F6FB5", fg="#ffffff", border="#2F6FB5",
                                                             hover="#3A82CF", hover_border="#3A82CF"))
                holiday_btn.setToolTip("주말·공휴일에도 예정일 당일에 알림 (클릭하면 직전 평일로 앞당김)")
            else:
                holiday_btn.setStyleSheet(button_base.format(bg="#444444", fg="#cfcfcf", border="#555555",
                                                             hover="#5a5a5a", hover_border="#6a6a6a"))
                holiday_btn.setToolTip("주말·공휴일이면 직전 평일로 앞당겨 알림 (클릭하면 휴일 당일에도 알림)")
            holiday_btn.clicked.connect(lambda: holiday_callback(not holiday_on))
            controls.addWidget(holiday_btn, 0, Qt.AlignVCenter)

        switch = ToggleSwitch(enabled)
        switch.setToolTip("알림 사용 중 (클릭하면 중지)" if enabled else "알림 중지됨 (클릭하면 사용)")
        switch.clicked.connect(lambda: on_toggle(key, switch.isChecked()))
        controls.addWidget(switch, 0, Qt.AlignVCenter)
        controls.addWidget(make_more_button(menu_actions), 0, Qt.AlignVCenter)

        if compact:
            outer = QVBoxLayout(self)
            outer.setContentsMargins(14, 11, 14, 11)
            outer.setSpacing(8)
            outer.addLayout(text_box)
            outer.addLayout(controls)
        else:
            row = QHBoxLayout(self)
            row.setContentsMargins(14, 12, 14, 12)
            row.setSpacing(12)
            row.addLayout(text_box, 1)
            row.addLayout(controls)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.on_open is not None:
            try:
                self.on_open(self.key)
            except Exception as exc:
                log_error(f"반복 업무 카드 더블클릭 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class CardList(QWidget):
    """카드를 세로로 쌓아 보여주는 스크롤 목록 (키로 카드를 찾아 이동할 수 있음)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("plain")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.host = QWidget()
        self.host.setObjectName("plain")
        self.box = QVBoxLayout(self.host)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(8)
        self.scroll.setWidget(self.host)
        outer.addWidget(wrap_scroll_area_with_scrollbar(self.scroll), 1)
        self._cards = {}
        self._picked = None

    def set_cards(self, cards, empty_text=""):
        """cards = [(키, 카드 위젯), ...]"""
        scroll_value = self.scroll.verticalScrollBar().value()
        self.host.setUpdatesEnabled(False)
        while self.box.count():
            item = self.box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._cards = {}
        self._picked = None
        for key, widget in cards:
            self.box.addWidget(widget)
            self._cards[key] = widget
        if not cards and empty_text:
            empty = QLabel(empty_text)
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet("font-size: 12pt; color: #9a9a9a; padding: 50px;")
            self.box.addWidget(empty)
        self.box.addStretch(1)
        self.host.setUpdatesEnabled(True)
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(scroll_value))

    @staticmethod
    def _mark(widget, on):
        try:
            widget.setProperty("picked", "true" if on else "false")
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        except RuntimeError:
            pass

    def pick(self, key):
        """키에 해당하는 카드를 강조하고 화면에 보이도록 스크롤합니다."""
        card = self._cards.get(key)
        if card is None:
            return
        if self._picked is not None and self._picked is not card:
            self._mark(self._picked, False)
        self._mark(card, True)
        self._picked = card

        def reveal():
            try:
                self.scroll.ensureWidgetVisible(card, 0, 24)
            except RuntimeError:
                pass
        QTimer.singleShot(60, reveal)


class StatCard(QFrame):
    """상단 요약 카드 (제목 / 큰 숫자 / 하단 설명)."""

    def __init__(self, title, glyph, accent, parent=None):
        super().__init__(parent)
        self.setObjectName("statCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumHeight(122)
        self.setMinimumWidth(0)
        self.accent = accent
        self._compact = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(4)
        self._outer = outer
        top = QHBoxLayout()
        top.setSpacing(6)
        self.title_label = ElideLabel(title)
        self.title_label.setObjectName("statTitle")
        self.title_label.setToolTip(title)
        top.addWidget(self.title_label, 1)
        badge = QLabel(glyph)
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(30, 30)
        badge.setStyleSheet(
            f"background: {rgba(accent, 40)}; color: {accent}; "
            "border-radius: 15px; font-weight: 800;"
        )
        self._badge = badge
        top.addWidget(badge)
        outer.addLayout(top)
        self.value_label = QLabel("0")
        self.value_label.setObjectName("statValue")
        outer.addWidget(self.value_label)
        outer.addStretch(1)
        self.foot_label = ElideLabel("")
        self.foot_label.setObjectName("statFoot")
        self.foot_label.setStyleSheet(f"color: {accent}; font-size: 9pt; font-weight: 600;")
        outer.addWidget(self.foot_label)

    def set_compact(self, compact):
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        if compact:
            self.setMinimumHeight(94)
            self._outer.setContentsMargins(13, 10, 13, 10)
            self._outer.setSpacing(2)
            self._badge.setFixedSize(24, 24)
            self._badge.setStyleSheet(
                f"background: {rgba(self.accent, 40)}; color: {self.accent}; "
                "border-radius: 12px; font-weight: 800; font-size: 8.5pt;"
            )
            self.foot_label.setStyleSheet(f"color: {self.accent}; font-size: 8.5pt; font-weight: 600;")
        else:
            self.setMinimumHeight(122)
            self._outer.setContentsMargins(18, 14, 18, 14)
            self._outer.setSpacing(4)
            self._badge.setFixedSize(30, 30)
            self._badge.setStyleSheet(
                f"background: {rgba(self.accent, 40)}; color: {self.accent}; "
                "border-radius: 15px; font-weight: 800;"
            )
            self.foot_label.setStyleSheet(f"color: {self.accent}; font-size: 9pt; font-weight: 600;")
        self.value_label.setProperty("compact", "true" if compact else "false")
        self.value_label.style().unpolish(self.value_label)
        self.value_label.style().polish(self.value_label)

    def set_title(self, title):
        self.title_label.setText(title)
        self.title_label.setToolTip(title)

    def set_values(self, value, foot):
        self.value_label.setText(value)
        self.foot_label.setText(foot)
        self.foot_label.setToolTip(foot)


class RingProgress(QWidget):
    """완료율 도넛 차트."""

    def __init__(self, size=150, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.percent = 0
        self.main_text = "0%"
        self.sub_text = ""

    def set_ring_size(self, size):
        size = max(72, int(size))
        if self.width() != size or self.height() != size:
            self.setFixedSize(size, size)
            self.update()

    def set_progress(self, percent, main_text, sub_text):
        self.percent = max(0, min(100, percent))
        self.main_text = main_text
        self.sub_text = sub_text
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        dim = min(self.width(), self.height())
        scale = dim / 150.0
        thickness = max(7, round(13 * scale))
        rect = QRectF(thickness, thickness, self.width() - 2 * thickness, self.height() - 2 * thickness)
        pen = QPen(QColor("#3a3a3a"), thickness)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawArc(rect, 0, 360 * 16)
        if self.percent > 0:
            pen = QPen(QColor(ACCENT), thickness)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.drawArc(rect, 90 * 16, -int(360 * 16 * self.percent / 100))
        painter.setPen(QColor("#ffffff"))
        big_pt = max(11, round(20 * scale))
        sub_pt = max(7, round(9 * scale))
        big = QFont("Malgun Gothic", big_pt, QFont.Bold)
        painter.setFont(big)
        main_h = max(18, round(34 * scale))
        sub_h = max(14, round(22 * scale))
        painter.drawText(QRectF(0, self.height() / 2 - main_h * 0.82, self.width(), main_h),
                         Qt.AlignCenter, self.main_text)
        painter.setPen(QColor("#9a9a9a"))
        painter.setFont(QFont("Malgun Gothic", sub_pt))
        painter.drawText(QRectF(0, self.height() / 2 + round(6 * scale), self.width(), sub_h),
                         Qt.AlignCenter, self.sub_text)
        painter.end()


APP_STYLE = """
* { font-family: 'Malgun Gothic'; font-size: 10pt; }
QWidget { color: #ececec; background-color: #222222; }
QLabel { background: transparent; color: #ececec; }
QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QWidget#page, QWidget#plain, QStackedWidget { background: transparent; }

/* ---------- 사이드바 ---------- */
QFrame#sidebar { background: #1a1a1a; border-right: 1px solid #2c2c2c; }
QLabel#logoMark {
    background: #F5C542; color: #1a1a1a; border-radius: 10px;
    font-size: 14pt; font-weight: 900;
}
QLabel#logoText { font-size: 14pt; font-weight: 800; color: #ffffff; }
QPushButton#navBtn, QPushButton#sideBtn {
    background: transparent; color: #9a9a9a; border: none; border-radius: 10px;
    text-align: left; padding: 12px 16px; font-weight: 600;
}
QPushButton#navBtn:hover, QPushButton#sideBtn:hover { background: #262626; color: #ffffff; }
QPushButton#navBtn:checked {
    background: #2a2a2a; color: #ffffff; font-weight: 800;
    border-left: 3px solid #F5C542; padding-left: 13px;
}
QFrame#profile { background: #242424; border: 1px solid #2f2f2f; border-radius: 12px; }
QLabel#avatar { background: #F5C542; color: #1a1a1a; border-radius: 18px; font-weight: 800; }
QLabel#profileName { font-weight: 700; color: #ffffff; }
QLabel#profileSub { color: #5ed08a; font-size: 8pt; }
QLabel#credit { color: #5f5f5f; font-size: 8pt; }

/* ---------- 본문 ---------- */
QFrame#content { background: #222222; }
QLabel#pageTitle { font-size: 20pt; font-weight: 800; color: #ffffff; }
QLabel#pageTitle[headerMode="compact"] { font-size: 16pt; }
QLabel#pageTitle[headerMode="tight"] { font-size: 14pt; }
QLabel#datePill, QPushButton#datePill {
    background: #2c2c2c; border: 1px solid #3d3d3d; border-radius: 10px;
    padding: 8px 14px; font-weight: 700;
}
QPushButton#datePill[headerMode="compact"] { padding: 7px 10px; font-size: 9pt; }
QPushButton#datePill[headerMode="tight"] { padding: 6px 8px; font-size: 8.5pt; }
QPushButton#datePill:hover { background: #363636; border-color: #555555; }
QPushButton#datePill:pressed { background: #242424; }
QFrame#divider { background: #333333; border: none; }

QFrame#panel, QFrame#statCard {
    background: #2a2a2a; border: 1px solid #343434; border-radius: 14px;
}
QLabel#panelTitle { font-size: 12pt; font-weight: 800; color: #ffffff; }
QLabel#panelSub { color: #9a9a9a; font-size: 9pt; }
QLabel#statTitle { color: #9a9a9a; font-size: 9pt; font-weight: 600; }
QLabel#statValue { font-size: 24pt; font-weight: 800; color: #ffffff; }
QLabel#statValue[compact="true"] { font-size: 19pt; }

QFrame#segment { background: #222222; border: 1px solid #3a3a3a; border-radius: 10px; }
QPushButton#segBtn {
    background: transparent; color: #9a9a9a; border: none; border-radius: 7px;
    padding: 5px 11px; font-weight: 700;
}
QPushButton#segBtn:hover { color: #ffffff; }
QPushButton#segBtn:checked { background: #3a3a3a; color: #ffffff; }

QFrame#taskRow { background: #303030; border: 1px solid #3a3a3a; border-radius: 12px; }
QFrame#taskRow:hover { border-color: #5a5a5a; }
QLabel#rowTitle { font-size: 11pt; font-weight: 700; color: #ffffff; }
QLabel#rowTitleDone { font-size: 11pt; font-weight: 700; color: #8a8a8a; }
QLabel#rowSub { color: #9a9a9a; font-size: 9pt; }
QLabel#rowTime { color: #cfcfcf; font-weight: 700; font-size: 9pt; }
QLabel#rowTag {
    color: #F5C542; font-size: 8pt; font-weight: 700; padding: 0px 6px;
    border: 1px solid rgba(245, 197, 66, 115); border-radius: 6px; background: transparent;
}
QFrame#taskRow[picked="true"] { border-color: #F5C542; }
QPushButton#moreBtn {
    background: transparent; color: #bdbdbd; border: 1px solid transparent; border-radius: 8px;
    font-size: 14pt; font-weight: 800; padding: 0px 0px 4px 0px;
}
QPushButton#moreBtn:hover { background: #3a3a3a; color: #ffffff; }
QPushButton#moreBtn::menu-indicator { image: none; width: 0px; }
QPushButton#checkTodo {
    background: transparent; border: 2px solid #6a6a6a; border-radius: 13px; padding: 0px;
}
QPushButton#checkTodo:hover { border-color: #F5C542; }
QPushButton#checkDone {
    background: #287D4B; border: 2px solid #287D4B; border-radius: 13px;
    color: #ffffff; padding: 0px; font-weight: 800;
}
QPushButton#checkDone:hover { background: #32945B; border-color: #32945B; }
QPushButton#ghostBtn {
    background: transparent; color: #cfcfcf; border: 1px solid #484848;
    border-radius: 8px; padding: 5px 12px; font-weight: 600;
}
QPushButton#ghostBtn:hover { background: #3a3a3a; color: #ffffff; }
QFrame#miniRow { background: #303030; border-radius: 10px; }
QLabel#miniTitle { font-weight: 600; color: #ffffff; }
QLabel#miniTime { color: #9a9a9a; font-weight: 700; }

/* ---------- 버튼 / 입력 ---------- */
QPushButton {
    background: #3a3a3a; color: #ffffff; border: 1px solid #4a4a4a;
    border-radius: 8px; padding: 8px 15px; font-weight: 700;
}
QPushButton:hover { background: #484848; border-color: #5e5e5e; }
QPushButton:pressed { background: #333333; }
QPushButton:disabled { color: #8a8a8a; background: #333333; border-color: #333333; }
QPushButton#primary {
    background: #F5C542; color: #1a1a1a; border: none; padding: 9px 18px; font-weight: 800;
}
QPushButton#primary[headerMode="compact"] { padding: 7px 12px; font-size: 9.5pt; }
QPushButton#primary[headerMode="tight"] { padding: 6px 10px; font-size: 9pt; }
QPushButton#primary:hover { background: #ffd35c; }
QPushButton#primary:pressed { background: #d9ab32; }
QPushButton#headerRefreshBtn[headerMode="compact"] { padding: 7px 10px; }
QPushButton#headerRefreshBtn[headerMode="tight"] { padding: 6px 9px; }
QPushButton#aiToggleBtn {
    background: #2c2c2c; color: #F5C542; border: 1px solid #4a4024;
    border-radius: 8px; padding: 8px 14px; font-weight: 800;
}
QPushButton#aiToggleBtn[headerMode="compact"] { padding: 7px 11px; font-size: 9.5pt; }
QPushButton#aiToggleBtn[headerMode="tight"] { padding: 6px 9px; font-size: 9pt; }
QPushButton#aiToggleBtn:hover { background: #383324; border-color: #F5C542; }
QPushButton#aiToggleBtn:checked {
    background: #F5C542; color: #1a1a1a; border: 1px solid #F5C542;
}
QPushButton#danger { background: transparent; color: #ff8a8a; border: 1px solid #6a3a3a; }
QPushButton#danger:hover { background: #3a2626; border-color: #8a4a4a; }
QPushButton#calNavBtn {
    background: #333333; color: #f0f0f0; border: 1px solid #454545;
    border-radius: 8px; padding: 0px; font-size: 10pt; font-weight: 800;
}
QPushButton#calNavBtn:hover { background: #444444; border-color: #5c5c5c; }
QPushButton#calNavBtn:pressed { background: #2b2b2b; }
QPushButton#calTodayBtn {
    background: #333333; color: #f0f0f0; border: 1px solid #454545;
    border-radius: 8px; padding: 0px 12px; font-size: 9.5pt; font-weight: 700;
}
QPushButton#calTodayBtn:hover { background: #444444; border-color: #5c5c5c; }
QPushButton#calTodayBtn:pressed { background: #2b2b2b; }
QPushButton#calToggleBtn {
    background: #323232; color: #dcdcdc; border: 1px solid #454545;
    border-radius: 7px; padding: 3px 10px; font-size: 8.5pt; font-weight: 700;
}
QPushButton#calToggleBtn:hover { background: #3d3724; border-color: #F5C542; color: #F5C542; }
QSplitter::handle { background: transparent; }
QSplitter::handle:horizontal { width: 5px; background: #262626; }
QSplitter::handle:vertical { height: 6px; background: #262626; border-radius: 3px; }
QSplitter::handle:hover { background: #F5C542; }

QGroupBox {
    background: #2a2a2a; border: 1px solid #343434; border-radius: 14px;
    margin-top: 16px; padding: 16px 14px 12px; font-weight: 700;
}
QGroupBox::title { subcontrol-origin: margin; left: 16px; padding: 0 8px; color: #ffffff; }
QLineEdit, QTextEdit, QComboBox, QSpinBox, QDateEdit {
    background: #202020; color: #f2f2f2; border: 1px solid #3f3f3f;
    border-radius: 8px; padding: 7px 10px; selection-background-color: #8a6d14;
}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDateEdit:focus {
    border: 1px solid #F5C542;
}
QLineEdit, QComboBox, QSpinBox, QDateEdit { min-height: 22px; }
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDateEdit:hover { border-color: #5a5a5a; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDateEdit:disabled {
    color: #6a6a6a; background: #262626; border-color: #323232;
}
QLabel#fieldLabel { color: #9a9a9a; font-weight: 600; }
QLabel#hintLabel { color: #9a9a9a; font-size: 9pt; }

QComboBox, QDateEdit { padding-right: 34px; }
QSpinBox { padding-right: 30px; }
QComboBox::drop-down, QDateEdit::drop-down {
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 30px; border: none; background: transparent;
}
QComboBox::down-arrow, QDateEdit::down-arrow, QSpinBox::down-arrow {
    image: url("@ARROW_DOWN@"); width: 12px; height: 12px;
}
QSpinBox::up-arrow { image: url("@ARROW_UP@"); width: 12px; height: 12px; }
QSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    width: 24px; margin: 3px 3px 0px 0px; border: none; border-radius: 5px; background: transparent;
}
QSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: 24px; margin: 0px 3px 3px 0px; border: none; border-radius: 5px; background: transparent;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: #3a3a3a; }
QComboBox QAbstractItemView {
    background: #2a2a2a; color: #f2f2f2; border: 1px solid #444444; border-radius: 8px;
    padding: 4px; outline: 0; selection-background-color: #8a6d14; selection-color: #ffffff;
}

QCheckBox { spacing: 8px; background: transparent; }
QCheckBox::indicator {
    width: 18px; height: 18px; border: 1px solid #5a5a5a; border-radius: 5px; background: #202020;
}
QCheckBox::indicator:hover { border-color: #F5C542; }
QCheckBox::indicator:checked { image: url("@CHECK@"); background: #F5C542; border-color: #F5C542; }

QTableWidget {
    background: #262626; alternate-background-color: #2a2a2a; color: #f2f2f2;
    gridline-color: #303030; border: 1px solid #343434; border-radius: 12px;
    selection-background-color: #3b3520; selection-color: #ffffff;
}
QTableWidget::item { padding: 0px 7px; border: none; }
QTableWidget::item:selected { background: #3b3520; }
QHeaderView::section {
    background: #2f2f2f; color: #bdbdbd; padding: 10px 7px; border: none;
    border-bottom: 1px solid #3a3a3a; font-weight: 700;
}
QTableView QLineEdit, QTableView QDateEdit, QTableView QComboBox, QTableView QSpinBox {
    padding: 0px 6px; margin: 0px; min-height: 0px;
    border: 1px solid #F5C542; border-radius: 4px; background: #1f1f1f;
}
QTableView QSpinBox, QTableView QComboBox, QTableView QDateEdit { padding-right: 28px; }

QScrollBar:vertical { background: transparent; width: 12px; margin: 3px; }
QScrollBar::handle:vertical { background: #555555; min-height: 26px; border-radius: 6px; }
QScrollBar::handle:vertical:hover { background: #7a7a7a; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 3px; }
QScrollBar::handle:horizontal { background: #555555; min-width: 26px; border-radius: 6px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
QScrollBar#tableScroll:vertical { background: rgba(255,255,255,10); width: 10px; margin: 0px; border-radius: 5px; }
QScrollBar#tableScroll::handle:vertical { background: #5a5a5a; min-height: 30px; border-radius: 5px; }
QScrollBar#tableScroll::handle:vertical:hover { background: #8a8a8a; }
QScrollBar#tableScroll::handle:vertical:pressed { background: #F5C542; }
QScrollBar#tableScroll::add-line:vertical, QScrollBar#tableScroll::sub-line:vertical { height: 0px; }
QScrollBar#tableScroll::add-page:vertical, QScrollBar#tableScroll::sub-page:vertical { background: transparent; }
QMenu {
    background: #2a2a2a; color: #f2f2f2; border: 1px solid #3f3f3f;
    border-radius: 8px; padding: 5px;
}
QMenu::item { padding: 8px 24px; border-radius: 5px; }
QMenu::item:selected { background: #8a6d14; }
QMessageBox { background: #2a2a2a; }
"""


# ---------------------------------------------------------------------------
# 캘린더 탭
# ---------------------------------------------------------------------------
CAL_COLORS = {"done": GREEN, "overdue": "#ff7b7b", "pending": ORANGE, "upcoming": BLUE}
CAL_STATE_LABELS = {"done": "완료", "overdue": "미완료 (기한 지남)", "pending": "미완료", "upcoming": "예정"}
CAL_WEEKDAY_NAMES = ["일", "월", "화", "수", "목", "금", "토"]


def holiday_name(day):
    if holidays_lib is None:
        return ""
    if day.year not in HOLIDAY_CACHE:
        HOLIDAY_CACHE[day.year] = holidays_lib.country_holidays("KR", years=[day.year], observed=True)
    return str(HOLIDAY_CACHE[day.year].get(day) or "")


def _short_day(day):
    return f"{day.month}/{day.day}({WEEKDAYS[day.weekday()][0]})"


def _calendar_state(status, alert_day, today):
    if status == "완료":
        return "done"
    if alert_day < today:
        return "overdue"
    if alert_day == today:
        return "pending"
    return "upcoming"


def calendar_entries(start, end):
    """start~end(포함) 기간의 날짜별 알림 목록 {date: [항목, ...]} 을 만듭니다.
    - 반복 업무: 실제 알림이 울리는 날(휴일이면 앞당겨진 날 / 업무별 휴일 알림 설정 반영)에 표시
    - 아직 회차가 만들어지지 않은 먼 미래는 반복 규칙으로 계산해 '예정'으로 표시
    - 같은 날 같은 업무의 여러 회차(휴일 앞당김)는 한 항목으로 합쳐 '×N' 으로 표시"""
    today = date.today()
    horizon = end + timedelta(days=14)  # 휴일 앞당김 때문에 예정일이 더 뒤일 수 있음
    with db_session() as con:
        tasks = {r["id"]: r for r in con.execute("SELECT * FROM tasks").fetchall()}
        occs = con.execute(
            "SELECT id, task_id, due_date, status FROM occurrences WHERE due_date BETWEEN ? AND ?",
            (start.isoformat(), horizon.isoformat())).fetchall()
        dailies = con.execute(
            "SELECT * FROM daily_tasks WHERE due_date<=? AND COALESCE(NULLIF(end_date,''),due_date)>=?",
            (end.isoformat(), start.isoformat())).fetchall()

    merged = {}  # (알림 날짜, 업무 id) -> 항목

    def add_occurrence(task, due_day, status, key):
        alert_day = alert_date_for(due_day, bool(task["holiday_alert"]))
        if not (start <= alert_day <= end):
            return
        k = (alert_day, task["id"])
        entry = merged.get(k)
        if entry is None:
            entry = {
                "alert_day": alert_day, "time": safe_hm(task["due_time"], "09:00"),
                "title": str(task["title"] or ""), "category": str(task["category"] or ""),
                "tag": f"[{task_schedule_text(task) if task['frequency'] == 'interval' else FREQ_LABELS.get(task['frequency'], '반복')}]", "key": key,
                "count": 0, "all_done": True, "origs": [],
            }
            merged[k] = entry
        entry["count"] += 1
        entry["all_done"] = entry["all_done"] and status == "완료"
        if entry["key"] is None:
            entry["key"] = key
        if due_day != alert_day:
            entry["origs"].append(due_day)

    seen = set()
    for o in occs:
        task = tasks.get(o["task_id"])
        if task is None:
            continue
        seen.add((o["task_id"], o["due_date"]))
        end_text = str(task["end_date"] or "")
        if end_text and o["due_date"] > end_text:
            continue
        if not task["enabled"] and o["status"] != "완료":
            continue
        try:
            due_day = date.fromisoformat(o["due_date"])
        except ValueError:
            continue
        if o["status"] != "완료" and task_skips_day(task, due_day):
            continue
        add_occurrence(task, due_day, o["status"], f"occ:{o['id']}")

    day = max(start, today)
    while day <= horizon:
        for task in tasks.values():
            if not task["enabled"] or (task["id"], day.isoformat()) in seen:
                continue
            end_text = str(task["end_date"] or "")
            if end_text and day.isoformat() > end_text:
                continue
            if task_is_due(task, day) and not task_skips_day(task, day):
                add_occurrence(task, day, "미완료", None)
        day += timedelta(days=1)

    result = {}
    for entry in merged.values():
        entry["state"] = "done" if entry["all_done"] else _calendar_state("미완료", entry["alert_day"], today)
        result.setdefault(entry["alert_day"], []).append(entry)
    for r in dailies:
        span = daily_span(r)
        if span is None:
            continue
        first, last = span
        is_range = last > first
        if not is_range:
            state = _calendar_state(r["status"], first, today)
        elif r["status"] == "완료":
            state = "done"
        elif last < today:
            state = "overdue"      # 종료 날짜까지 지났는데 미완료
        elif first <= today:
            state = "pending"      # 진행 중
        else:
            state = "upcoming"
        day = max(first, start)
        stop = min(last, end)
        while day <= stop:   # 기간 업무는 기간에 속한 모든 날짜에 같은 항목을 넣습니다
            entry = {
                "alert_day": day, "time": safe_hm(r["due_time"], "09:00"), "title": str(r["title"] or ""),
                "category": str(r["category"] or ""), "tag": "[기간]" if is_range else "[당일]",
                "key": f"daily:{r['id']}", "count": 1, "origs": [], "state": state,
            }
            if is_range:
                entry["span"] = (first, last)
            result.setdefault(day, []).append(entry)
            day += timedelta(days=1)
    for items in result.values():
        items.sort(key=lambda e: (e["time"], e["title"]))
    return result


CAL_CHIP_H = 18  # 달력 칸 안의 업무 한 줄(칩 / 기간 띠)의 높이(px)


def layout_calendar_week(week, entries_by_day, max_chips):
    """한 주(7일)에서 기간 업무 띠가 놓일 줄(lane)을 정합니다.
    반환: (배치된 띠 목록, 칸마다 비워 둘 줄 수, {날짜: 줄이 모자라 숨겨진 기간 업무 수})
    - 같은 업무는 한 주 안에서 모든 날짜에 같은 줄을 써서 끊김 없이 이어집니다.
    - 일반 업무 칩이 보일 자리를 위해, 그 주에 일반 업무가 있으면 줄 하나를 남겨 둡니다."""
    segments = {}
    has_regular = False
    for day in week:
        for e in entries_by_day.get(day, []):
            span = e.get("span")
            if not span:
                has_regular = True
                continue
            seg = segments.setdefault(e["key"], {"entry": e, "first": day, "last": day, "span": span})
            seg["last"] = day
    max_lanes = max(1, max_chips - 1) if has_regular else max_chips
    ordered = sorted(
        segments.values(),
        key=lambda s: (s["first"], 0 if s["span"][0] < week[0] else 1,
                       -(s["span"][1] - s["span"][0]).days, s["entry"]["title"]))
    lane_end = []   # 각 줄이 마지막으로 쓰인 날짜
    placed = []
    hidden = {}
    for seg in ordered:
        lane = None
        for i, used_until in enumerate(lane_end):
            if used_until < seg["first"]:
                lane = i
                break
        if lane is None and len(lane_end) < max_lanes:
            lane = len(lane_end)
            lane_end.append(seg["last"])
        elif lane is not None:
            lane_end[lane] = seg["last"]
        if lane is None:
            day = seg["first"]
            while day <= seg["last"]:
                hidden[day] = hidden.get(day, 0) + 1
                day += timedelta(days=1)
        else:
            seg["lane"] = lane
            placed.append(seg)
    return placed, len(lane_end), hidden


def blend_color(hex_color, alpha, background="#2a2a2a"):
    """배경색 위에 alpha 만큼 색을 섞은 '불투명' 색 (겹쳐 그려도 진해지지 않게)."""
    fg, bg = QColor(hex_color), QColor(background)
    mix = lambda a, b: int(round(b + (a - b) * alpha))
    return QColor(mix(fg.red(), bg.red()), mix(fg.green(), bg.green()), mix(fg.blue(), bg.blue()))


class CalendarSpanOverlay(QWidget):
    """달력 위에 얹혀, 기간 업무를 여러 날짜 칸을 가로지르는 '한 줄 띠'로 그립니다.
    마우스 입력은 아래의 날짜 칸으로 그대로 통과합니다."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.segments = []
        parent.installEventFilter(self)
        self.setGeometry(0, 0, parent.width(), parent.height())

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self.setGeometry(0, 0, obj.width(), obj.height())
            self.update()
        return False

    def set_segments(self, segments):
        self.segments = segments
        self.update()

    def paintEvent(self, event):
        parent = self.parentWidget()
        if parent is None or not self.segments:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont(self.font())
        font.setPointSize(8)
        font.setBold(True)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        radius = 4
        for seg in self.segments:
            try:
                first_cell, last_cell, lane = seg["first_cell"], seg["last_cell"], seg["lane"]
                a = first_cell.lane_widgets[lane]
                b = last_cell.lane_widgets[lane]
                x0 = a.mapTo(parent, QPoint(0, 0)).x()
                x1 = b.mapTo(parent, QPoint(b.width(), 0)).x()
                y = a.mapTo(parent, QPoint(0, 0)).y()
                height = a.height()
                if not seg["starts"]:   # 지난주에서 이어지는 띠: 칸의 왼쪽 끝까지
                    x0 = first_cell.mapTo(parent, QPoint(0, 0)).x()
                if not seg["ends"]:     # 다음 주로 이어지는 띠: 칸의 오른쪽 끝까지
                    x1 = last_cell.mapTo(parent, QPoint(last_cell.width(), 0)).x()
            except (IndexError, KeyError, RuntimeError):
                continue  # 이미 지워진 칸
            state = seg["entry"]["state"]
            color = CAL_COLORS[state]
            fill = blend_color(color, 0.16 if state == "done" else 0.34)
            rect = QRectF(x0, y, max(4, x1 - x0), height)
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, radius, radius)
            if not seg["starts"]:
                painter.drawRect(QRectF(rect.left(), rect.top(), radius + 2, rect.height()))
            if not seg["ends"]:
                painter.drawRect(QRectF(rect.right() - radius - 2, rect.top(), radius + 2, rect.height()))
            painter.setPen(QColor(color))
            pad = 6
            left_text = rect.left() + pad
            right_text = rect.right() - pad
            if not seg["starts"]:
                painter.drawText(QRectF(rect.left() + 3, rect.top(), 12, rect.height()), int(Qt.AlignCenter), "◀")
                left_text += 10
            if not seg["ends"]:
                painter.drawText(QRectF(rect.right() - 15, rect.top(), 12, rect.height()), int(Qt.AlignCenter), "▶")
                right_text -= 10
            avail = int(right_text - left_text)
            if avail > 12:
                text = metrics.elidedText(seg["entry"]["title"], Qt.ElideRight, avail)
                painter.drawText(QRectF(left_text, rect.top(), avail, rect.height()),
                                 int(Qt.AlignVCenter | Qt.AlignLeft), text)
        painter.end()


class ElideLabel(QLabel):
    """칸 너비를 넘는 글자는 …로 줄여 보여주는 라벨 (칸이 글자 때문에 넓어지지 않음)."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = str(text or "")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)
        self._apply()

    def setText(self, text):
        self._full = str(text or "")
        self._apply()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply()

    def _apply(self):
        cw = self.contentsRect().width()
        width = max(10, (cw if cw > 0 else self.width()) - 4)
        super().setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, width))


class CalendarDayCell(QFrame):
    """달력의 하루 칸: 날짜 숫자, 공휴일 이름, 그날의 알림 업무명(시간 제외, 최대 3개)을 보여줍니다."""
    def __init__(self, day, in_month, entries, is_today, is_selected, holiday, on_select,
                 max_chips=3, parent=None, on_open=None, lanes=0, hidden_spans=0,
                 min_height=70, chip_h=CAL_CHIP_H, compact=False):
        super().__init__(parent)
        self.day = day
        self.lane_widgets = []  # 기간 업무 띠가 놓일 자리(오버레이가 이 위치를 보고 그림)
        self.on_open = on_open
        self.max_chips = max_chips
        self.on_select = on_select
        self.setObjectName("calCell")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(min_height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        bg = "#2a2a2a" if in_month else "#232323"
        if is_selected:
            border = "2px solid #F5C542"
        else:
            border = "1px solid #343434"
        self.setStyleSheet(f"QFrame#calCell {{ background: {bg}; border: {border}; border-radius: 8px; }}")

        lay = QVBoxLayout(self)
        if compact:
            lay.setContentsMargins(5, 3, 5, 3)
            lay.setSpacing(1)
        else:
            lay.setContentsMargins(6, 5, 6, 4)
            lay.setSpacing(2)

        off_day = day.weekday() >= 5 or bool(holiday)
        if day.weekday() == 5 and not holiday:
            num_color = "#6ea8ff"
        elif off_day:
            num_color = "#ff7b7b"
        else:
            num_color = "#f2f2f2"
        if not in_month:
            num_color = "#6a6a6a"

        regular = [e for e in entries if not e.get("span")]
        slots = max(0, self.max_chips - lanes)
        extra = len(regular) - slots + hidden_spans

        top = QHBoxLayout()
        top.setSpacing(4 if compact else 6)
        number = QLabel(str(day.day))
        if is_today:
            pad = "0px 6px" if compact else "1px 7px"
            number.setStyleSheet(f"background: #F5C542; color: #1a1a1a; border-radius: 8px; "
                                 f"padding: {pad}; font-weight: 800;")
        else:
            number.setStyleSheet(f"background: transparent; color: {num_color}; font-weight: 700;")
        top.addWidget(number)
        if holiday and in_month:
            h_label = ElideLabel(holiday)
            h_label.setStyleSheet("background: transparent; color: #ff9a9a; font-size: 8pt;")
            top.addWidget(h_label, 1)
        else:
            top.addStretch(1)
        if compact and extra > 0:
            more_badge = QLabel(f"+{extra}")
            more_badge.setStyleSheet(
                "background: #353535; color: #cfcfcf; border-radius: 6px; "
                "padding: 0px 5px; font-size: 7.5pt; font-weight: 700;")
            top.addWidget(more_badge)
        lay.addLayout(top)

        for _lane in range(lanes):   # 기간 업무 띠 자리 (비어 있어도 높이를 맞춰 줄이 이어지게 함)
            slot = QWidget()
            slot.setFixedHeight(chip_h)
            slot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            slot.setStyleSheet("background: transparent;")
            lay.addWidget(slot)
            self.lane_widgets.append(slot)

        chip_pad = "0px 4px" if compact else "1px 4px"
        for e in regular[:slots]:
            color = CAL_COLORS[e["state"]]
            suffix = f" ×{e['count']}" if e["count"] > 1 else ""
            chip = ElideLabel(f"{e['title']}{suffix}")
            alpha = 0.10 if e["state"] == "done" else 0.20
            chip.setFixedHeight(chip_h)
            chip.setStyleSheet(
                f"background: {rgba(color, alpha)}; color: {color}; border-radius: 4px; "
                f"padding: {chip_pad}; font-size: 8pt; font-weight: 600;")
            lay.addWidget(chip)
        if not compact and extra > 0:
            more = QLabel(f"+{extra}건 더")
            more.setStyleSheet("background: transparent; color: #9a9a9a; font-size: 8pt;")
            lay.addWidget(more)
        lay.addStretch(1)
        if entries:
            self.setToolTip("\n".join(
                f"{e['tag']} {e['title']}"
                + (f" ({_short_day(e['span'][0])}~{_short_day(e['span'][1])})" if e.get("span") else "")
                + f" — {CAL_STATE_LABELS[e['state']]}"
                for e in entries))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.on_select(self.day)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.on_open is not None:
            self.on_open(self.day)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)



LAYER_POPUP_STYLE = """
QFrame#layerPopup { background: transparent; border: none; }
QFrame#layerPopupBody { background: #262626; border: 1px solid #3c3c3c; border-radius: 14px; }
QLabel#layerPopupTitle { color: #8a8a8a; font-size: 8pt; font-weight: 700; padding: 4px 8px 2px 8px; background: transparent; }
QPushButton#layerRow { background: transparent; border: 1px solid transparent; border-radius: 10px; text-align: left; }
QPushButton#layerRow:hover { background: #313131; }
QPushButton#layerRow[active="true"] { background: #3a3320; border: 1px solid rgba(245, 197, 66, 90); }
QLabel#layerRowName { color: #ffffff; font-weight: 700; background: transparent; }
QLabel#layerRowSub { color: #8f8f8f; font-size: 8pt; background: transparent; }
QLabel#layerRowCheck { color: #F5C542; font-weight: 900; background: transparent; }
QFrame#layerPopupLine { background: #363636; border: none; min-height: 1px; max-height: 1px; }
QPushButton#layerFootBtn { background: transparent; color: #cfcfcf; border: none; border-radius: 10px;
    text-align: left; padding: 10px 12px; font-weight: 700; }
QPushButton#layerFootBtn:hover { background: #313131; color: #ffffff; }
QPushButton#layerFootBtn[accent="true"] { color: #F5C542; }
"""

LAYER_MANAGER_STYLE = """
QFrame#layerMgrRow { background: #2a2a2a; border: 1px solid #343434; border-radius: 12px; }
QFrame#layerMgrRow[current="true"] { border: 1px solid rgba(245, 197, 66, 120); }
QLabel#layerMgrSub { color: #8f8f8f; font-size: 8pt; background: transparent; }
QLabel#layerMgrBadge { color: #1a1a1a; background: #F5C542; border-radius: 7px; padding: 1px 8px;
    font-size: 8pt; font-weight: 800; }
"""


class LayerRow(QPushButton):
    """레이어 선택 팝업의 한 줄: 색 점 · 이름 · 로그인 계정 · 선택 표시."""

    def __init__(self, layer, info, active, parent=None):
        super().__init__(parent)
        self.setObjectName("layerRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setProperty("active", bool(active))
        self.setFixedHeight(54)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(10)
        dot = QLabel()
        dot.setFixedSize(12, 12)
        dot.setStyleSheet(f"background: {layer['color']}; border-radius: 6px;")
        texts = QVBoxLayout()
        texts.setSpacing(1)
        name = QLabel(layer["name"])
        name.setObjectName("layerRowName")
        sub = QLabel(info)
        sub.setObjectName("layerRowSub")
        texts.addStretch(1)
        texts.addWidget(name)
        texts.addWidget(sub)
        texts.addStretch(1)
        check = QLabel("✓" if active else "")
        check.setObjectName("layerRowCheck")
        check.setFixedWidth(16)
        row.addWidget(dot)
        row.addLayout(texts, 1)
        row.addWidget(check)
        for child in (dot, name, sub, check):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)


class LayerPopup(QFrame):
    """레이어 선택 상자를 누르면 펼쳐지는 둥근 목록."""

    def __init__(self, layers, infos, active_id, on_choose, on_add, on_manage, on_closed, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.on_closed = on_closed
        self.setObjectName("layerPopup")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setStyleSheet(LAYER_POPUP_STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 16)   # 그림자가 번질 여백
        body = QFrame()
        body.setObjectName("layerPopupBody")
        shadow = QGraphicsDropShadowEffect(body)
        shadow.setBlurRadius(26)
        shadow.setOffset(0, 5)
        shadow.setColor(QColor(0, 0, 0, 170))
        body.setGraphicsEffect(shadow)
        outer.addWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(2)
        title = QLabel("레이어 선택")
        title.setObjectName("layerPopupTitle")
        lay.addWidget(title)
        for layer in layers:
            row = LayerRow(layer, infos.get(layer["id"], ""), layer["id"] == active_id)
            row.clicked.connect(lambda _=False, lid=layer["id"]: self._pick(on_choose, lid))
            lay.addWidget(row)
        line = QFrame()
        line.setObjectName("layerPopupLine")
        lay.addSpacing(4)
        lay.addWidget(line)
        lay.addSpacing(4)
        add_btn = QPushButton("＋    새 레이어 추가")
        add_btn.setObjectName("layerFootBtn")
        add_btn.setProperty("accent", True)
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(lambda _=False: self._pick(lambda _lid: on_add(), None))
        manage_btn = QPushButton("⚙    레이어 이름 · 색 · 계정 관리")
        manage_btn.setObjectName("layerFootBtn")
        manage_btn.setCursor(Qt.PointingHandCursor)
        manage_btn.clicked.connect(lambda _=False: self._pick(lambda _lid: on_manage(), None))
        lay.addWidget(add_btn)
        lay.addWidget(manage_btn)
        self.setFixedWidth(284)

    def _pick(self, callback, layer_id):
        self.close()
        QTimer.singleShot(0, lambda: callback(layer_id))   # 팝업이 닫힌 뒤에 처리

    def hideEvent(self, event):
        super().hideEvent(event)
        try:
            self.on_closed()
        except Exception:
            pass


class LayerSelector(QPushButton):
    """사이드바의 레이어 선택 상자. 눌러서 목록에서 고릅니다."""

    def __init__(self, on_choose, on_add, on_manage, parent=None):
        super().__init__(parent)
        self.on_choose, self.on_add, self.on_manage = on_choose, on_add, on_manage
        self._layers = [{"id": DEFAULT_LAYER_ID, "name": DEFAULT_LAYER_NAME, "color": LAYER_COLORS[0]}]
        self._infos = {}
        self._active = DEFAULT_LAYER_ID
        self._popup = None
        self._popup_open = False
        self.setObjectName("layerSelect")
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(50)
        self.setToolTip("업무를 테마별로 나눈 '레이어'를 고릅니다.\n레이어마다 업무와 동기화 계정(캘린더)이 따로입니다.")
        self.clicked.connect(self._open_popup)

    def set_data(self, layers, infos, active_id):
        self._layers = list(layers)
        self._infos = dict(infos)
        self._active = active_id
        self.update()

    def _active_layer(self):
        for layer in self._layers:
            if layer["id"] == self._active:
                return layer
        return self._layers[0]

    def _popup_closed(self):
        self._popup_open = False
        self.update()

    def _open_popup(self):
        if self._popup_open:
            return
        self._popup = LayerPopup(self._layers, self._infos, self._active, self.on_choose, self.on_add,
                                 self.on_manage, self._popup_closed, parent=self)
        self._popup_open = True
        self.update()
        self._popup.adjustSize()
        pos = self.mapToGlobal(QPoint(-12, self.height() - 6))
        screen = self.screen()
        if screen is not None:
            area = screen.availableGeometry()
            if pos.y() + self._popup.height() > area.bottom():
                pos.setY(max(area.top(), area.bottom() - self._popup.height()))
        self._popup.move(pos)
        self._popup.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        layer = self._active_layer()
        w, h = self.width(), self.height()
        hot = self.underMouse() or self._popup_open
        border = "#F5C542" if self._popup_open else ("#4a4a4a" if hot else "#363636")
        painter.setPen(QPen(QColor(border), 1.2))
        painter.setBrush(QColor("#2b2b2b" if hot else "#242424"))
        painter.drawRoundedRect(QRectF(0.6, 0.6, w - 1.2, h - 1.2), 13, 13)
        color = QColor(layer["color"])
        ring = QColor(color)
        ring.setAlpha(60)
        cx, cy = 24.0, h / 2.0
        painter.setPen(Qt.NoPen)
        painter.setBrush(ring)
        painter.drawEllipse(QPointF(cx, cy), 10, 10)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(cx, cy), 6, 6)
        small = QFont("Malgun Gothic")
        small.setPixelSize(11)
        painter.setFont(small)
        painter.setPen(QColor("#8a8a8a"))
        painter.drawText(QRectF(44, 7, w - 76, 15), Qt.AlignLeft | Qt.AlignVCenter, "레이어")
        big = QFont("Malgun Gothic")
        big.setPixelSize(15)
        big.setBold(True)
        painter.setFont(big)
        painter.setPen(QColor("#ffffff"))
        text = QFontMetrics(big).elidedText(layer["name"], Qt.ElideRight, int(w - 76))
        painter.drawText(QRectF(44, 22, w - 76, 21), Qt.AlignLeft | Qt.AlignVCenter, text)
        pen = QPen(QColor("#bdbdbd"), 2)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        ax, ay = w - 22.0, h / 2.0
        arrow = QPainterPath()
        arrow.moveTo(ax - 5, ay - 2)
        arrow.lineTo(ax, ay + 3)
        arrow.lineTo(ax + 5, ay - 2)
        painter.drawPath(arrow)
        painter.end()


class LayerManagerDialog(QDialog):
    """레이어를 추가 / 이름 변경 / 색 변경 / 삭제하고, 레이어별 로그인 계정을 한눈에 보는 창."""

    def __init__(self, manager, focus_add=False, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.setWindowTitle("레이어 관리")
        self.setMinimumSize(560, 540)
        self.setStyleSheet(LAYER_MANAGER_STYLE)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        info = QLabel(
            "레이어는 테마별로 업무를 나누는 작업 공간입니다. (예: 회사 / 집안일 / 공부)\n"
            "레이어마다 업무 데이터와 로그인 계정(동기화되는 캘린더)이 따로 관리되고,\n"
            "알림창은 선택한 레이어의 것만 보입니다. 이름은 칸을 눌러 바로 고칠 수 있습니다.")
        info.setObjectName("hintLabel")
        info.setWordWrap(True)
        layout.addWidget(info)
        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("새 레이어 이름 입력 후 Enter")
        self.name_edit.setMaxLength(20)
        self.name_edit.returnPressed.connect(self.add_layer)
        add_btn = QPushButton("추가")
        add_btn.setObjectName("primary")
        add_btn.setAutoDefault(False)
        add_btn.clicked.connect(lambda _=False: self.add_layer())
        add_row.addWidget(self.name_edit, 1)
        add_row.addWidget(add_btn)
        layout.addLayout(add_row)
        self.status_label = QLabel("")
        self.status_label.setObjectName("hintLabel")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("plain")
        self.rows_layout = QVBoxLayout(host)
        self.rows_layout.setContentsMargins(0, 0, 4, 0)
        self.rows_layout.setSpacing(8)
        scroll.setWidget(host)
        layout.addWidget(scroll, 1)
        close_btn = QPushButton("닫기")
        close_btn.setAutoDefault(False)
        close_btn.clicked.connect(self.accept)
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(close_btn)
        layout.addLayout(foot)
        self.rebuild()
        if focus_add:
            self.name_edit.setFocus()

    def _later_rebuild(self):
        QTimer.singleShot(0, self.rebuild)   # 입력칸이 신호를 보내는 도중에 지우지 않도록 잠시 뒤에

    def rebuild(self):
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        for layer in self.manager.layers:
            self.rows_layout.addWidget(self._make_row(layer))
        self.rows_layout.addStretch(1)

    def _make_row(self, layer):
        lid = layer["id"]
        current = lid == ACTIVE_LAYER_ID
        row = QFrame()
        row.setObjectName("layerMgrRow")
        row.setProperty("current", current)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)
        color_btn = QPushButton()
        color_btn.setFixedSize(26, 26)
        color_btn.setCursor(Qt.PointingHandCursor)
        color_btn.setToolTip("눌러서 레이어 색을 바꿉니다")
        color_btn.setStyleSheet(f"QPushButton {{ background: {layer['color']}; border: 2px solid #1a1a1a; border-radius: 13px; }}"
                                "QPushButton:hover { border: 2px solid #ffffff; }")
        color_btn.clicked.connect(lambda _=False, i=lid: self._pick_color(i))
        lay.addWidget(color_btn)
        mid = QVBoxLayout()
        mid.setSpacing(3)
        name_edit = QLineEdit(layer["name"])
        name_edit.setMaxLength(20)
        name_edit.editingFinished.connect(lambda i=lid, e=name_edit: self._rename(i, e))
        sub = QLabel(self.manager.layer_account_text(lid))
        sub.setObjectName("layerMgrSub")
        mid.addWidget(name_edit)
        mid.addWidget(sub)
        lay.addLayout(mid, 1)
        if current:
            badge = QLabel("사용 중")
            badge.setObjectName("layerMgrBadge")
            lay.addWidget(badge)
        else:
            open_btn = QPushButton("열기")
            open_btn.setAutoDefault(False)
            open_btn.clicked.connect(lambda _=False, i=lid: self._open(i))
            lay.addWidget(open_btn)
        if lid != DEFAULT_LAYER_ID:
            del_btn = QPushButton("삭제")
            del_btn.setAutoDefault(False)
            del_btn.clicked.connect(lambda _=False, i=lid: self._delete(i))
            lay.addWidget(del_btn)
        return row

    def add_layer(self):
        name = self.name_edit.text()
        lid = self.manager.add_layer(name, parent=self)
        if lid is None:
            return
        self.name_edit.clear()
        self.status_label.setText(
            f"'{self.manager.layer_name(lid)}' 레이어를 만들었습니다. [열기]로 이동한 뒤 '동기화' 탭에서 "
            "이 레이어에서 쓸 계정으로 로그인하세요.")
        self.rebuild()

    def _rename(self, lid, edit):
        current = self.manager.layer_name(lid)
        text = clean_layer_name(edit.text())
        if text == current:
            return
        edit.setText(current)   # 먼저 되돌려 두면 경고창 때문에 이 칸이 다시 신호를 보내도 반복되지 않음
        if self.manager.rename_layer(lid, text, parent=self):
            self._later_rebuild()

    def _pick_color(self, lid):
        layer = self.manager.layer_by_id(lid)
        if layer is None:
            return
        picked = QColorDialog.getColor(QColor(layer["color"]), self, "레이어 색 선택")
        if picked.isValid():
            self.manager.recolor_layer(lid, picked.name())
            self._later_rebuild()

    def _open(self, lid):
        self.manager.switch_layer(lid)
        self.accept()

    def _delete(self, lid):
        if self.manager.delete_layer(lid, parent=self):
            self._later_rebuild()


# ===========================================================================
# 단계별 업무 (당일 업무와 별개로 등록하고, 별도 알림창으로 단계 확인/완료)
#   - 업무 정보: stage_tasks / 단계 목록: task_stages(task_kind='stage' 세트) / 단계 메모: task_stages.memo
#   - '업무 전체 완료'(task_stage_sets.task_completed)는 단계 체크와 별도로 저장됩니다.
#   - 기존 당일/반복 업무와 알림 테이블은 건드리지 않습니다.
# ===========================================================================
STAGE_TOAST_WIDTH = 372
STAGE_TOAST_GAP = 10


def _stage_now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def stage_progress(stages):
    """(완료 수, 전체 수, 퍼센트)"""
    total = len(stages)
    done = sum(1 for s in stages if s.get("completed"))
    return done, total, (int(done * 100 / total) if total else 0)


STAGE_FILES_DIR = os.path.join(APP_DIR, "stage_files")


def stage_file_path(stage_id, stored_name):
    return os.path.join(STAGE_FILES_DIR, str(stage_id), str(stored_name))


def _stage_safe_filename(name):
    name = os.path.basename(str(name or "")).strip()
    for ch in '<>:"/\\|?*':
        name = name.replace(ch, "_")
    return name or "file"


def _stage_unique_name(folder, name):
    base, ext = os.path.splitext(name)
    cand, n = name, 1
    while os.path.exists(os.path.join(folder, cand)):
        n += 1
        cand = f"{base} ({n}){ext}"
    return cand


def stage_substeps_load(con, stage_id):
    return [{"id": str(r["id"]), "title": str(r["title"] or ""), "completed": bool(r["completed"])}
            for r in con.execute("SELECT * FROM stage_substeps WHERE stage_id=? ORDER BY sort_order, rowid",
                                 (str(stage_id),)).fetchall()]


def stage_files_load(con, stage_id):
    out = []
    for r in con.execute("SELECT * FROM stage_attachments WHERE stage_id=? ORDER BY created_at, rowid",
                         (str(stage_id),)).fetchall():
        path = stage_file_path(stage_id, r["stored_name"])
        out.append({"id": str(r["id"]), "name": str(r["file_name"] or ""), "path": path,
                    "size": int(r["size"] or 0), "exists": os.path.isfile(path)})
    return out


def _stage_sub_titles(subs):
    out = []
    for sub in subs or []:
        t = sub.get("title") if isinstance(sub, dict) else sub
        t = str(t or "").strip()
        if t:
            out.append(t)
    return out


def _stage_save_substeps(con, stage_id, subs, now):
    """소단계 저장. subs 가 None 이면 건드리지 않습니다. 기존 소단계의 체크 상태는 id 로 유지합니다."""
    if subs is None:
        return
    existing = {str(r["id"]) for r in con.execute("SELECT id FROM stage_substeps WHERE stage_id=?",
                                                  (stage_id,)).fetchall()}
    keep = set()
    order = 0
    for sub in subs:
        title = str(sub.get("title") or "").strip()
        if not title:
            continue
        sid = str(sub.get("id") or "")
        if sid and sid in existing:
            con.execute("UPDATE stage_substeps SET title=?, sort_order=?, updated_at=? WHERE id=?",
                        (title, order, now, sid))
        else:
            sid = str(uuid.uuid4())
            con.execute("INSERT INTO stage_substeps(id,stage_id,title,sort_order,completed,completed_at,created_at,updated_at) "
                        "VALUES(?,?,?,?,0,NULL,?,?)", (sid, stage_id, title, order, now, now))
        keep.add(sid)
        order += 1
    for sid in existing - keep:
        con.execute("DELETE FROM stage_substeps WHERE id=?", (sid,))


def _stage_remove_file(stage_id, stored_name):
    try:
        path = stage_file_path(stage_id, stored_name)
        if os.path.isfile(path):
            os.remove(path)
        folder = os.path.dirname(path)
        if os.path.isdir(folder) and not os.listdir(folder):
            os.rmdir(folder)
    except OSError as exc:
        log_error(f"단계 첨부파일 삭제 오류: {type(exc).__name__}: {exc}")


def _stage_save_files(con, stage_id, files, now):
    """첨부파일 저장. files 가 None 이면 건드리지 않습니다.
    id 가 있는 항목은 유지, src(원본 경로)만 있는 항목은 stage_files 폴더로 복사해 새로 등록, 빠진 항목은 삭제."""
    if files is None:
        return
    rows = {str(r["id"]): r for r in con.execute("SELECT * FROM stage_attachments WHERE stage_id=?",
                                                 (stage_id,)).fetchall()}
    keep = set()
    for f in files:
        fid = str(f.get("id") or "")
        if fid and fid in rows:
            keep.add(fid)
            continue
        src = str(f.get("src") or "")
        if not src or not os.path.isfile(src):
            continue
        try:
            folder = os.path.join(STAGE_FILES_DIR, stage_id)
            os.makedirs(folder, exist_ok=True)
            name = _stage_safe_filename(f.get("name") or src)
            stored = _stage_unique_name(folder, name)
            shutil.copy2(src, os.path.join(folder, stored))
            new_id = str(uuid.uuid4())
            con.execute("INSERT INTO stage_attachments(id,stage_id,file_name,stored_name,size,created_at) VALUES(?,?,?,?,?,?)",
                        (new_id, stage_id, name, stored, os.path.getsize(os.path.join(folder, stored)), now))
            keep.add(new_id)
        except (OSError, shutil.Error) as exc:
            log_error(f"단계 첨부파일 복사 오류: {type(exc).__name__}: {exc}")
    for fid, r in rows.items():
        if fid not in keep:
            con.execute("DELETE FROM stage_attachments WHERE id=?", (fid,))
            _stage_remove_file(stage_id, r["stored_name"])


def _stage_purge_children(con, stage_id):
    """단계가 삭제될 때 그 단계의 소단계와 첨부파일(디스크 파일 포함)도 함께 지웁니다."""
    stage_id = str(stage_id)
    for r in con.execute("SELECT stored_name FROM stage_attachments WHERE stage_id=?", (stage_id,)).fetchall():
        _stage_remove_file(stage_id, r["stored_name"])
    con.execute("DELETE FROM stage_attachments WHERE stage_id=?", (stage_id,))
    con.execute("DELETE FROM stage_substeps WHERE stage_id=?", (stage_id,))


def stage_sub_set_completed(con, sub_id, checked):
    """소단계 하나의 체크/해제. 단계 완료 여부는 건드리지 않습니다."""
    now = _stage_now()
    cur = con.execute("UPDATE stage_substeps SET completed=?, completed_at=?, updated_at=? WHERE id=?",
                      (int(bool(checked)), now if checked else None, now, str(sub_id)))
    return cur.rowcount > 0


def open_local_file(path):
    """첨부파일을 PC의 기본 프로그램으로 엽니다."""
    try:
        if not path or not os.path.isfile(path):
            return False
        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(path)))
    except Exception as exc:
        log_error(f"첨부파일 열기 오류: {type(exc).__name__}: {exc}")
        return False


def stage_task_load(con, task_id):
    """단계별 업무 한 건(업무 정보 + 단계 목록 + 전체 완료 여부)을 dict 로. 없으면 None."""
    row = con.execute("SELECT * FROM stage_tasks WHERE id=?", (str(task_id),)).fetchone()
    if row is None:
        return None
    sset = con.execute("SELECT * FROM task_stage_sets WHERE task_kind='stage' AND task_uuid=?",
                       (str(task_id),)).fetchone()
    stages = []
    if sset is not None:
        for s in con.execute("SELECT * FROM task_stages WHERE stage_set_id=? ORDER BY sort_order, rowid",
                             (str(sset["id"]),)).fetchall():
            stages.append({"id": str(s["id"]), "title": str(s["title"] or ""), "memo": str(s["memo"] or ""),
                           "completed": bool(s["completed"]), "completed_at": s["completed_at"],
                           "substeps": stage_substeps_load(con, s["id"]),
                           "files": stage_files_load(con, s["id"])})
    task = dict(row)
    task["set_id"] = str(sset["id"]) if sset is not None else ""
    task["task_completed"] = bool(sset["task_completed"]) if sset is not None else False
    task["task_completed_at"] = sset["task_completed_at"] if sset is not None else None
    task["stages"] = stages
    return task


def stage_task_list(con):
    """목록 화면용: 업무별 단계 진행(done/total)과 전체 완료 여부."""
    return con.execute("""
        SELECT t.*, COALESCE(ss.task_completed, 0) AS task_completed,
               ss.task_completed_at AS task_completed_at,
               COUNT(ts.id) AS total,
               COALESCE(SUM(CASE WHEN ts.completed=1 THEN 1 ELSE 0 END), 0) AS done
        FROM stage_tasks t
        LEFT JOIN task_stage_sets ss ON ss.task_kind='stage' AND ss.task_uuid=t.id
        LEFT JOIN task_stages ts ON ts.stage_set_id=ss.id
        GROUP BY t.id
        ORDER BY COALESCE(ss.task_completed, 0), t.due_date, t.due_time, t.created_at
    """).fetchall()


def stage_task_save(con, task_id, fields, stages):
    """단계별 업무를 새로 저장하거나(task_id 없음) 수정합니다.

    fields : title, detail, category, due_date, end_date, due_time,
             reminder_interval, reminder_until, notify_enabled, (template_id, template_name)
    stages : [{"id": 기존 단계 id 또는 "", "title": ..., "memo": ...}, ...]  (화면 순서 그대로)
    수정할 때 기존 단계의 완료 상태·이력은 그대로 유지하고, 빠진 단계만 삭제합니다.
    """
    now = _stage_now()
    values = (fields["title"], fields.get("detail", ""), fields.get("category", ""),
              fields["due_date"], fields.get("end_date", ""), fields.get("due_time", "09:00"),
              int(fields.get("reminder_interval", 0)), fields.get("reminder_until", "18:00"),
              1 if fields.get("notify_enabled", True) else 0)
    if task_id:
        task_id = str(task_id)
        con.execute("""UPDATE stage_tasks SET title=?, detail=?, category=?, due_date=?, end_date=?, due_time=?,
                       reminder_interval=?, reminder_until=?, notify_enabled=?,
                       last_reminded_at=NULL, updated_at=? WHERE id=?""", values + (now, task_id))
    else:
        task_id = str(uuid.uuid4())
        con.execute("""INSERT INTO stage_tasks
                       (id,title,detail,category,due_date,end_date,due_time,reminder_interval,reminder_until,
                        notify_enabled,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (task_id,) + values + (now, now))
    sset = con.execute("SELECT id FROM task_stage_sets WHERE task_kind='stage' AND task_uuid=?",
                       (task_id,)).fetchone()
    if sset is None:
        set_id = str(uuid.uuid4())
        con.execute("""INSERT INTO task_stage_sets
                       (id,task_kind,task_uuid,task_local_id,template_id,template_name,task_completed,
                        task_completed_at,created_at,updated_at) VALUES(?,?,?,?,?,?,0,NULL,?,?)""",
                    (set_id, "stage", task_id, task_id, str(fields.get("template_id", "") or ""),
                     str(fields.get("template_name", "") or ""), now, now))
    else:
        set_id = str(sset["id"])
    existing = {str(r["id"]) for r in con.execute(
        "SELECT id FROM task_stages WHERE stage_set_id=?", (set_id,)).fetchall()}
    keep = set()
    for order, st in enumerate(stages):
        sid = str(st.get("id") or "")
        title = str(st.get("title") or "").strip()
        memo = str(st.get("memo") or "").strip()
        if sid and sid in existing:
            con.execute("UPDATE task_stages SET title=?, memo=?, sort_order=?, updated_at=? WHERE id=?",
                        (title, memo, order, now, sid))
        else:
            sid = str(uuid.uuid4())
            con.execute("""INSERT INTO task_stages
                           (id,stage_set_id,parent_id,title,memo,sort_order,completed,completed_at,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,0,NULL,?,?)""", (sid, set_id, "", title, memo, order, now, now))
        keep.add(sid)
        _stage_save_substeps(con, sid, st.get("substeps"), now)
        _stage_save_files(con, sid, st.get("files"), now)
    for sid in existing - keep:
        _stage_purge_children(con, sid)
        con.execute("DELETE FROM task_stages WHERE id=?", (sid,))
        con.execute("DELETE FROM stage_history WHERE stage_id=?", (sid,))
    return task_id


def stage_set_completed(con, stage_id, checked):
    """단계 하나의 완료/완료 취소. 변경 이력도 남깁니다. 업무 전체 완료는 건드리지 않습니다."""
    row = con.execute("SELECT stage_set_id FROM task_stages WHERE id=?", (str(stage_id),)).fetchone()
    if row is None:
        return False
    now = _stage_now()
    con.execute("UPDATE task_stages SET completed=?, completed_at=?, updated_at=? WHERE id=?",
                (int(bool(checked)), now if checked else None, now, str(stage_id)))
    con.execute("INSERT INTO stage_history(id,stage_set_id,stage_id,action,changed_at,note) VALUES(?,?,?,?,?,?)",
                (str(uuid.uuid4()), str(row["stage_set_id"]), str(stage_id),
                 "completed" if checked else "reopened", now, ""))
    return True


def stage_task_set_done(con, task_id, checked):
    """'업무 전체 완료' 처리(단계 완료와 별도). 완료하면 알림이 멈추고, 취소하면 다시 알림 대상이 됩니다."""
    now = _stage_now()
    con.execute("""UPDATE task_stage_sets SET task_completed=?, task_completed_at=?, updated_at=?
                   WHERE task_kind='stage' AND task_uuid=?""",
                (int(bool(checked)), now if checked else None, now, str(task_id)))
    if not checked:
        con.execute("UPDATE stage_tasks SET last_reminded_at=NULL WHERE id=?", (str(task_id),))


def stage_task_delete(con, task_id):
    task_id = str(task_id)
    sset = con.execute("SELECT id FROM task_stage_sets WHERE task_kind='stage' AND task_uuid=?",
                       (task_id,)).fetchone()
    if sset is not None:
        set_id = str(sset["id"])
        for r in con.execute("SELECT id FROM task_stages WHERE stage_set_id=?", (set_id,)).fetchall():
            _stage_purge_children(con, r["id"])
        con.execute("DELETE FROM stage_history WHERE stage_set_id=?", (set_id,))
        con.execute("DELETE FROM task_stages WHERE stage_set_id=?", (set_id,))
        con.execute("DELETE FROM task_stage_sets WHERE id=?", (set_id,))
    con.execute("DELETE FROM stage_active_notifications WHERE stage_task_id=?", (task_id,))
    con.execute("DELETE FROM stage_tasks WHERE id=?", (task_id,))


def stage_due_reminders(con, now):
    """지금 (재)알림을 울려야 하는 단계별 업무 id 목록. 당일 업무와 같은 규칙(reminder_is_due)을 씁니다.
    업무 전체 완료가 되면 멈추고, 단계만 체크한 것으로는 멈추지 않습니다."""
    today_text = now.date().isoformat()
    rows = con.execute("""
        SELECT t.* FROM stage_tasks t
        LEFT JOIN task_stage_sets ss ON ss.task_kind='stage' AND ss.task_uuid=t.id
        WHERE t.notify_enabled=1 AND t.due_date<=? AND COALESCE(NULLIF(t.end_date,''),t.due_date)>=?
          AND COALESCE(ss.task_completed, 0)=0
    """, (today_text, today_text)).fetchall()
    due = []
    for r in rows:
        check = dict(r)
        if str(check.get("last_reminded_at") or "")[:10] != today_text:
            check["last_reminded_at"] = None   # 어제까지의 알림 기록은 오늘 알림에 영향 없음
        if reminder_is_due(check, now):
            due.append(str(r["id"]))
    for task_id in due:
        con.execute("UPDATE stage_tasks SET last_reminded_at=? WHERE id=?",
                    (now.isoformat(timespec="seconds"), task_id))
    return due


# ---- 알림창 기록(떠 있는 알림창 복원용) ----
def stage_active_ensure(con, task_id, index=0):
    con.execute("INSERT OR IGNORE INTO stage_active_notifications(stage_task_id,current_index,created_at) "
                "VALUES(?,?,?)", (str(task_id), int(index), _stage_now()))


def stage_active_index(con, task_id):
    row = con.execute("SELECT current_index FROM stage_active_notifications WHERE stage_task_id=?",
                      (str(task_id),)).fetchone()
    return int(row["current_index"] or 0) if row else 0


def stage_active_set_index(con, task_id, index):
    con.execute("UPDATE stage_active_notifications SET current_index=? WHERE stage_task_id=?",
                (int(index), str(task_id)))


def stage_active_set_pos(con, task_id, x, y):
    con.execute("UPDATE stage_active_notifications SET pos_x=?, pos_y=? WHERE stage_task_id=?",
                (x, y, str(task_id)))


def stage_active_delete(con, task_id):
    con.execute("DELETE FROM stage_active_notifications WHERE stage_task_id=?", (str(task_id),))


def stage_active_load(con):
    return con.execute("SELECT * FROM stage_active_notifications ORDER BY created_at").fetchall()


# ---- 템플릿 (단계 이름 + 메모) ----
def stage_template_list(con):
    return con.execute("SELECT id, category, name FROM stage_templates WHERE active=1 "
                       "ORDER BY category, sort_order, name").fetchall()


def _stage_subs_from_json(text):
    try:
        data = json.loads(text) if text else []
    except (ValueError, TypeError):
        data = []
    return [{"id": "", "title": str(t), "completed": False} for t in data if str(t).strip()]


def stage_template_items(con, template_id):
    return [{"id": "", "title": str(r["title"] or ""), "memo": str(r["memo"] or ""),
             "substeps": _stage_subs_from_json(r["substeps"])}
            for r in con.execute("SELECT title, memo, substeps FROM stage_template_items WHERE template_id=? "
                                 "ORDER BY sort_order, rowid", (str(template_id),)).fetchall()]


def stage_template_save(con, category, name, stages):
    """같은 카테고리·이름의 템플릿이 있으면 덮어쓰고, 없으면 새로 만듭니다. 템플릿 id 반환."""
    now = _stage_now()
    row = con.execute("SELECT id FROM stage_templates WHERE category=? AND name=?", (category, name)).fetchone()
    if row:
        tid = str(row["id"])
        con.execute("UPDATE stage_templates SET active=1, updated_at=? WHERE id=?", (now, tid))
        con.execute("DELETE FROM stage_template_items WHERE template_id=?", (tid,))
    else:
        tid = str(uuid.uuid4())
        con.execute("INSERT INTO stage_templates(id,category,name,created_at,updated_at) VALUES(?,?,?,?,?)",
                    (tid, category, name, now, now))
    for i, st in enumerate(stages):
        con.execute("INSERT INTO stage_template_items(id,template_id,parent_id,title,memo,substeps,sort_order,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (str(uuid.uuid4()), tid, "", str(st.get("title") or "").strip(),
                     str(st.get("memo") or "").strip(),
                     json.dumps(_stage_sub_titles(st.get("substeps")), ensure_ascii=False), i, now, now))
    return tid


# ---------------------------------------------------------------------------
# 알림창: 단계 점 / 단계 카드 / 옆으로 넘기는 캐러셀 / 알림창 본체
# ---------------------------------------------------------------------------
class StageDots(QWidget):
    """단계 점 표시. 완료=초록, 미완료=회색, 지금 보고 있는 단계=흰 테두리. 점을 누르면 그 단계로 이동합니다."""

    def __init__(self, on_pick, parent=None):
        super().__init__(parent)
        self.on_pick = on_pick
        self._flags = []
        self._index = 0
        self.setFixedHeight(18)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("점을 누르면 해당 단계로 이동합니다 (초록=완료, 회색=미완료)")

    def set_state(self, flags, index):
        self._flags = list(flags)
        self._index = index
        self.update()

    def _rects(self):
        n = len(self._flags)
        if n == 0:
            return []
        gap = 6 if n <= 20 else 3
        d = max(7, min(13, int((self.width() - gap * (n - 1)) / n)))
        total = n * d + (n - 1) * gap
        x0 = (self.width() - total) / 2
        y = (self.height() - d) / 2
        return [QRectF(x0 + i * (d + gap), y, d, d) for i in range(n)]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        for i, rect in enumerate(self._rects()):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(GREEN if self._flags[i] else "#5a5a5a"))
            painter.drawEllipse(rect)
            if i == self._index:
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor("#ffffff"), 1.6))
                painter.drawEllipse(rect.adjusted(-2.5, -2.5, 2.5, 2.5))
        painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pos = event.position()
            for i, rect in enumerate(self._rects()):
                if rect.adjusted(-3, -4, 3, 4).contains(pos):
                    self.on_pick(i)
                    break
            event.accept()
        else:
            super().mousePressEvent(event)


class StageCard(QFrame):
    """캐러셀의 단계 카드 한 장: 단계 번호·완료 표시 / 단계명 / (메모 · 소단계 체크리스트 · 첨부파일)."""

    HEAD_CSS = "font-size: 10px; font-weight: 700; color: {c}; background: transparent; border: none;"
    CHECK_CSS = ("QCheckBox { color: #e6e6e6; font-size: 12px; spacing: 7px; background: transparent; border: none; }"
                 "QCheckBox:checked { color: #8fcfa8; }"
                 "QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #8a8a8a; border-radius: 3px; background: #262626; }"
                 "QCheckBox::indicator:checked { background: #32945B; border: 1px solid #32945B; }")
    FILE_CSS = ("QPushButton { color: #ffffff; background: #454545; border: none; border-radius: 5px; "
                "padding: 4px 8px; font-size: 12px; text-align: left; }"
                "QPushButton:hover { background: #5a5a5a; }")
    BODY_TEXT_W = 262

    def __init__(self, index, total, stage, on_sub=None, on_file=None, watcher=None, parent=None):
        super().__init__(parent)
        self.stage_id = stage["id"]
        self._on_sub = on_sub
        self._on_file = on_file or open_local_file
        self._watcher = watcher
        self._sig = None
        self._sub_boxes = {}
        self._sub_head = None
        self.setObjectName("stageCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("QFrame#stageCard { background: #3a3a3a; border: 1px solid #4c4c4c; border-radius: 10px; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(5)
        head = QHBoxLayout()
        self.step_label = QLabel()
        self.step_label.setStyleSheet(self.HEAD_CSS.format(c="#bdbdbd"))
        self.state_label = QLabel()
        head.addWidget(self.step_label)
        head.addStretch(1)
        head.addWidget(self.state_label)
        lay.addLayout(head)
        self.title_label = QLabel()
        self.title_label.setWordWrap(True)
        self.title_label.setTextFormat(Qt.PlainText)
        lay.addWidget(self.title_label)
        self.body_area = QScrollArea()
        self.body_area.setWidgetResizable(True)
        self.body_area.setFrameShape(QFrame.NoFrame)
        self.body_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body_area.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.body_area.viewport().setAutoFillBackground(False)
        lay.addWidget(self.body_area, 1)
        self.update_stage(index, total, stage)

    def update_stage(self, index, total, stage):
        done = bool(stage["completed"])
        self.step_label.setText(f"STEP {index + 1} / {total}")
        self.state_label.setText("✓ 완료" if done else "미완료")
        self.state_label.setStyleSheet(self.HEAD_CSS.format(c=GREEN if done else ORANGE))
        self.title_label.setText(stage["title"] or "(이름 없는 단계)")
        self.title_label.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {'#9fd9b5' if done else '#ffffff'}; "
            "background: transparent; border: none;")
        subs = stage.get("substeps") or []
        files = stage.get("files") or []
        sig = ((stage.get("memo") or "").strip(),
               tuple((x["id"], x["title"]) for x in subs),
               tuple((f["id"], f["name"], bool(f.get("exists", True))) for f in files))
        if sig != self._sig:
            self._sig = sig
            self._rebuild_body(stage)
        else:
            self._sync_checks(stage)

    # ---- 본문(메모 / 소단계 / 첨부파일) ----
    def _elide(self, text, width=None):
        return QFontMetrics(self.font()).elidedText(str(text), Qt.ElideMiddle, width or self.BODY_TEXT_W)

    def _rebuild_body(self, stage):
        old = self.body_area.takeWidget()
        if old is not None:
            old.hide()
            old.setParent(None)
            old.deleteLater()
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 4, 0)
        v.setSpacing(4)

        memo = (stage.get("memo") or "").strip()
        memo_head = QLabel("메모 · 챙길 서류 / 행동")
        memo_head.setStyleSheet(self.HEAD_CSS.format(c="#F5C542"))
        v.addWidget(memo_head)
        memo_label = QLabel(memo if memo else "등록된 메모가 없습니다.")
        memo_label.setWordWrap(True)
        memo_label.setTextFormat(Qt.PlainText)
        memo_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        memo_label.setStyleSheet(
            f"font-size: 12px; color: {'#e6e6e6' if memo else '#8a8a8a'}; background: transparent; border: none;")
        v.addWidget(memo_label)

        self._sub_boxes = {}
        self._sub_head = None
        subs = stage.get("substeps") or []
        if subs:
            self._sub_head = QLabel()
            v.addSpacing(3)
            v.addWidget(self._sub_head)
            for sub in subs:
                cb = QCheckBox(self._elide(sub["title"]))
                cb.setToolTip(sub["title"])
                cb.setCursor(Qt.PointingHandCursor)
                cb.setStyleSheet(self.CHECK_CSS)
                cb.toggled.connect(lambda checked, sid=sub["id"]: self._sub_clicked(sid, checked))
                v.addWidget(cb)
                self._sub_boxes[sub["id"]] = cb

        files = stage.get("files") or []
        if files:
            fh = QLabel(f"첨부파일 · 챙길 파일 {len(files)}개")
            fh.setStyleSheet(self.HEAD_CSS.format(c="#7FB8F5"))
            v.addSpacing(3)
            v.addWidget(fh)
            for f in files:
                missing = not f.get("exists", True)
                btn = QPushButton(("⚠ " if missing else "📎 ") + self._elide(f["name"], self.BODY_TEXT_W - 20))
                btn.setCursor(Qt.PointingHandCursor)
                btn.setStyleSheet(self.FILE_CSS if not missing else self.FILE_CSS.replace("#454545", "#4a3535"))
                btn.setToolTip("파일을 찾을 수 없습니다" if missing else f"{f['name']}\n눌러서 파일 열기")
                btn.setFocusPolicy(Qt.NoFocus)
                btn.clicked.connect(lambda _=False, p=f["path"]: self._file_clicked(p))
                v.addWidget(btn)
        v.addStretch(1)
        self.body_area.setWidget(body)
        if self._watcher is not None:
            self._watcher(body)
        self._sync_checks(stage)

    def _sync_checks(self, stage):
        subs = stage.get("substeps") or []
        for sub in subs:
            cb = self._sub_boxes.get(sub["id"])
            if cb is not None and cb.isChecked() != bool(sub["completed"]):
                cb.blockSignals(True)
                cb.setChecked(bool(sub["completed"]))
                cb.blockSignals(False)
        if self._sub_head is not None:
            n_done = sum(1 for x in subs if x["completed"])
            all_done = subs and n_done == len(subs)
            self._sub_head.setText(f"소단계 체크리스트 · {n_done}/{len(subs)}" + ("  ✓" if all_done else ""))
            self._sub_head.setStyleSheet(self.HEAD_CSS.format(c=GREEN if all_done else "#d6d6d6"))

    def _sub_clicked(self, sub_id, checked):
        if self._on_sub is not None:
            try:
                self._on_sub(sub_id, bool(checked))
            except Exception as exc:
                log_error(f"소단계 체크 오류: {type(exc).__name__}: {exc}")

    def _file_clicked(self, path):
        if not self._on_file(path):
            QMessageBox.information(self.window(), "첨부파일", "파일을 열 수 없습니다.\n(파일이 이동되었거나 삭제되었을 수 있습니다)")


class StageCarousel(QWidget):
    """단계 카드를 옆으로 밀거나(마우스로 끌기) 좌우 화살표로 넘겨 보는 영역.

    끌다가 놓으면 항상 카드 한 장이 영역에 딱 맞게 들어오도록 자리를 잡습니다.
      - 20% 이상 밀었거나 빠르게 튕기면 다음/이전 단계, 모자라면 원래 단계로 되돌아옵니다.
      - 끄는 동안에는 마우스를 이 영역이 붙잡고(grab) 있어서, 놓는 신호가 카드 안쪽 위젯(체크박스·버튼)으로
        새어 나가 멈추는 일이 없습니다. 놓는 신호를 놓쳐도 40ms 점검으로 버튼이 떼어진 것을 감지해 마무리합니다.
    """
    PAGE_GAP = 10
    CARD_H = 236

    def __init__(self, on_index_changed, on_sub=None, on_file=None, parent=None):
        super().__init__(parent)
        self.on_index_changed = on_index_changed
        self._on_sub = on_sub
        self._on_file = on_file
        self.cards = []
        self.index = 0
        self._offset = 0.0
        self._press = None
        self._press_ts = None
        self._press_widget = None
        self._dragging = False
        self._grabbed = False
        self._last_dx = 0
        self._samples = []
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(lambda v: self._set_offset(float(v)))
        self._anim.finished.connect(lambda: self._set_offset(0.0))
        self._poll = QTimer(self)
        self._poll.setInterval(40)
        self._poll.timeout.connect(self._poll_buttons)
        self.setFixedHeight(self.CARD_H)
        self.empty_label = QLabel("등록된 단계가 없습니다.", self)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setStyleSheet("font-size: 12px; color: #8a8a8a; background: transparent;")
        self.empty_label.hide()
        self.installEventFilter(self)

    # ---- 카드 구성 ----
    def stage_count(self):
        return len(self.cards)

    def current_card(self):
        return self.cards[self.index] if 0 <= self.index < len(self.cards) else None

    def set_stages(self, stages, index=None):
        ids = [s["id"] for s in stages]
        if ids == [c.stage_id for c in self.cards]:
            for i, (card, st) in enumerate(zip(self.cards, stages)):
                card.update_stage(i, len(stages), st)
        else:
            self._finish_drag(snap=False)
            for card in self.cards:
                card.hide()
                card.setParent(None)
                card.deleteLater()
            self.cards = []
            for i, st in enumerate(stages):
                card = StageCard(i, len(stages), st, self._on_sub, None, self._watch, self)
                self._watch(card)
                self.cards.append(card)
            self._anim.stop()
            self._offset = 0.0
            if index is not None:
                self.index = index
            self.index = max(0, min(self.index, len(self.cards) - 1)) if self.cards else 0
        self.empty_label.setVisible(not self.cards)
        self._relayout()

    def _watch(self, widget):
        widget.installEventFilter(self)
        for child in widget.findChildren(QWidget):
            if isinstance(child, QScrollBar):
                continue
            child.installEventFilter(self)

    # ---- 배치 / 이동 ----
    def _step(self):
        return self.width() + self.PAGE_GAP

    def _relayout(self):
        w, h = self.width(), self.height()
        self.empty_label.setGeometry(0, 0, w, h)
        step = self._step()
        for i, card in enumerate(self.cards):
            x = int(round((i - self.index) * step + self._offset))
            card.setGeometry(x, 0, w, h)
            card.setVisible(-w < x < w)

    def _set_offset(self, value):
        self._offset = value
        self._relayout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def hideEvent(self, event):
        self._finish_drag(snap=False)
        super().hideEvent(event)

    def goto(self, new_index, animate=True):
        if not self.cards:
            return
        new_index = max(0, min(new_index, len(self.cards) - 1))
        old = self.index
        step = self._step()
        start = (self._offset + (new_index - old) * step) if animate else 0.0
        self._anim.stop()
        self.index = new_index
        self._set_offset(start)
        if animate and abs(start) > 0.5:
            self._anim.setStartValue(start)
            self._anim.setEndValue(0.0)
            self._anim.start()
        else:
            self._set_offset(0.0)
        if new_index != old:
            try:
                self.on_index_changed(new_index)
            except Exception as exc:
                log_error(f"단계 알림창 이동 오류: {type(exc).__name__}: {exc}")

    def prev(self):
        self.goto(self.index - 1)

    def next(self):
        self.goto(self.index + 1)

    # ---- 마우스로 옆으로 밀기 ----
    def _rubber(self, dx):
        if (self.index == 0 and dx > 0) or (self.index >= len(self.cards) - 1 and dx < 0):
            return dx * 0.3     # 맨 앞/맨 뒤에서는 살짝만 따라오다 되돌아옵니다
        return dx

    def _begin_drag(self):
        self._dragging = True
        self._anim.stop()
        w = self._press_widget
        if isinstance(w, QAbstractButton):      # 누르고 있던 체크박스/버튼이 눌린 채로 남지 않게
            w.setDown(False)
        try:
            self.grabMouse()
            self._grabbed = True
        except Exception as exc:
            log_error(f"단계 카드 마우스 잡기 오류: {type(exc).__name__}: {exc}")
        self._poll.start()

    def _track(self, gx):
        now = time.monotonic()
        self._samples.append((now, gx))
        self._samples = [p for p in self._samples if now - p[0] <= 0.15]

    def _velocity(self):
        """놓기 직전 속도(px/초). 오른쪽이 +"""
        if len(self._samples) < 2:
            return 0.0
        t0, x0 = self._samples[0]
        t1, x1 = self._samples[-1]
        if time.monotonic() - t1 > 0.08 or t1 - t0 < 0.01:
            return 0.0
        return (x1 - x0) / (t1 - t0)

    def _poll_buttons(self):
        if self._press is None:
            self._poll.stop()
        elif not (QApplication.mouseButtons() & Qt.LeftButton):
            self._finish_drag()

    def _finish_drag(self, snap=True):
        """끌기를 마무리합니다. snap=True 이면 카드 한 장이 영역에 딱 맞도록 자리를 잡습니다."""
        was = self._dragging
        self._poll.stop()
        if self._grabbed:
            self._grabbed = False
            try:
                self.releaseMouse()
            except Exception:
                pass
        dx, vel = self._last_dx, self._velocity()
        self._press = None
        self._press_widget = None
        self._dragging = False
        self._samples = []
        if not was:
            return
        if not snap:
            self._anim.stop()
            self._set_offset(0.0)
            return
        n = len(self.cards)
        limit = max(40, self.width() * 0.18)
        go_next = dx <= -limit or (dx < -12 and vel <= -600)
        go_prev = dx >= limit or (dx > 12 and vel >= 600)
        if go_next and self.index < n - 1:
            self.goto(self.index + 1)
        elif go_prev and self.index > 0:
            self.goto(self.index - 1)
        else:
            self.goto(self.index)       # 제자리로 복귀

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            if event.timestamp() != self._press_ts or self._press is None:
                self._press_ts = event.timestamp()
                self._press_widget = obj
            if self._dragging:
                self._finish_drag()
            self._press = event.globalPosition().toPoint()
            self._last_dx = 0
            self._samples = []
            return False
        if et == QEvent.MouseMove and self._press is not None:
            if not (event.buttons() & Qt.LeftButton):
                self._finish_drag()         # 이미 버튼이 떼어졌는데 놓음 신호를 놓친 경우
                return False
            pos = event.globalPosition().toPoint()
            delta = pos - self._press
            if not self._dragging and abs(delta.x()) > 8 and abs(delta.x()) > abs(delta.y()):
                self._begin_drag()
            if self._dragging:
                self._last_dx = delta.x()
                self._track(pos.x())
                self._set_offset(self._rubber(delta.x()))
                return True
            return False
        if et == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self._press is not None:
            was_dragging = self._dragging
            self._finish_drag()
            return was_dragging             # 끌었다면 클릭으로 처리되지 않게 이벤트를 먹습니다
        return False


class StageNotification(QWidget):
    """단계별 업무 전용 알림창. (당일/반복 업무 알림창과 따로 동작)

    - 위: 업무명 / 진행률 / 단계 점
    - 가운데: 단계 카드(단계명 + 메모). ‹ › 버튼이나 옆으로 밀어서 전·후 단계를 넘겨 봅니다.
    - 아래: 이 단계 완료 · 업무 전체 완료(단계 완료와 별개)
    제목 줄을 끌면 창이 움직이고, × 로 닫기 전까지 유지됩니다.
    """
    HEADER_H = 36

    def __init__(self, task, on_toggle_stage, on_toggle_task, on_closed, on_open=None,
                 on_moved=None, on_index=None, index=0, on_toggle_sub=None, parent=None):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.task = task
        self.task_id = str(task["id"])
        self.on_toggle_stage = on_toggle_stage
        self.on_toggle_task = on_toggle_task
        self.on_toggle_sub = on_toggle_sub
        self.on_closed = on_closed
        self.on_open = on_open
        self.on_moved = on_moved
        self.on_index = on_index
        self.dismissed_by_user = False
        self.user_moved = False
        self.layer_id = None
        self.layer_hidden = False
        self._drag_offset = None
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle(str(task["title"]))
        self.setObjectName("stageNotification")
        self.setFixedWidth(STAGE_TOAST_WIDTH)
        self.setFocusPolicy(Qt.ClickFocus)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 12)
        outer.setSpacing(7)

        # 제목 줄 (여기를 끌면 알림창 이동)
        head = QHBoxLayout()
        head.setSpacing(6)
        tag = QLabel("단계 업무")
        tag.setStyleSheet("font-size: 10px; font-weight: 800; color: #1c1c1c; background: #F5C542; "
                          "border-radius: 4px; padding: 1px 6px;")
        head.addWidget(tag)
        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-size: 12px; font-weight: 700; color: #ffffff; background: transparent;")
        head.addWidget(self.title_label, 1)
        close_button = QPushButton("×")
        close_button.setFixedSize(20, 20)
        close_button.setToolTip("알림 닫기")
        close_button.setCursor(Qt.PointingHandCursor)
        close_button.setStyleSheet(
            "QPushButton { color: #ffffff; background: transparent; border: none; font-size: 16px; font-weight: bold; padding: 0px; }"
            "QPushButton:hover { background: #555555; border-radius: 4px; }")
        close_button.clicked.connect(self.dismiss)
        head.addWidget(close_button, 0, Qt.AlignTop)
        outer.addLayout(head)

        # 진행률
        prog = QHBoxLayout()
        prog.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setStyleSheet(
            "QProgressBar { background: #4a4a4a; border: none; border-radius: 3px; }"
            f"QProgressBar::chunk {{ background: {GREEN}; border-radius: 3px; }}")
        prog.addWidget(self.bar, 1)
        self.progress_label = QLabel()
        self.progress_label.setStyleSheet("font-size: 11px; font-weight: 700; color: #d6d6d6; background: transparent;")
        prog.addWidget(self.progress_label)
        outer.addLayout(prog)

        # 단계 점
        self.dots = StageDots(lambda i: self.carousel.goto(i))
        outer.addWidget(self.dots)

        # ‹ 카드 ›
        mid = QHBoxLayout()
        mid.setSpacing(4)
        self.prev_button = self._arrow_button("‹", "이전 단계 (카드를 오른쪽으로 밀어도 됩니다)")
        self.next_button = self._arrow_button("›", "다음 단계 (카드를 왼쪽으로 밀어도 됩니다)")
        self.carousel = StageCarousel(self._carousel_moved, self._sub_toggled)
        self.prev_button.clicked.connect(lambda: self.carousel.prev())
        self.next_button.clicked.connect(lambda: self.carousel.next())
        mid.addWidget(self.prev_button)
        mid.addWidget(self.carousel, 1)
        mid.addWidget(self.next_button)
        outer.addLayout(mid)

        # 이 단계 완료
        self.stage_button = QPushButton()
        self.stage_button.setCursor(Qt.PointingHandCursor)
        self.stage_button.setFixedHeight(30)
        self.stage_button.clicked.connect(self._toggle_current_stage)
        outer.addWidget(self.stage_button)

        # 업무 전체 완료 (단계 완료와 별개)
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        self.hint_label.setMinimumHeight(28)   # 안내 문구가 두 줄이 되어도 창 높이가 변하지 않게
        self.hint_label.setStyleSheet("font-size: 10px; color: #bdbdbd; background: transparent;")
        bottom.addWidget(self.hint_label, 1)
        self.task_button = QPushButton()
        self.task_button.setCursor(Qt.PointingHandCursor)
        self.task_button.setFixedHeight(26)
        self.task_button.clicked.connect(self._toggle_task)
        bottom.addWidget(self.task_button)
        outer.addLayout(bottom)

        self.carousel.set_stages(task["stages"], index)
        self.set_task(task, keep_index=True)
        self.adjustSize()
        self.setFixedHeight(self.sizeHint().height())

    @staticmethod
    def _arrow_button(text, tip):
        b = QPushButton(text)
        b.setFixedWidth(24)
        b.setCursor(Qt.PointingHandCursor)
        b.setToolTip(tip)
        b.setStyleSheet(
            "QPushButton { color: #ffffff; background: #3d3d3d; border: none; border-radius: 6px; "
            "font-size: 20px; font-weight: 700; padding: 0px 0px 3px 0px; }"
            "QPushButton:hover { background: #555555; }"
            "QPushButton:disabled { color: #6a6a6a; background: #333333; }")
        return b

    @staticmethod
    def _btn_style(background, hover, text="#ffffff"):
        return (f"QPushButton {{ color: {text}; background: {background}; border: none; border-radius: 6px; "
                "padding: 3px 12px; font-size: 12px; font-weight: 700; }"
                f"QPushButton:hover {{ background: {hover}; }}"
                "QPushButton:disabled { color: #bdbdbd; background: #4a4a4a; }")

    # ---- 내용 갱신 ----
    def set_task(self, task, keep_index=True):
        self.task = task
        stages = task["stages"]
        self.carousel.set_stages(stages)
        done, total, pct = stage_progress(stages)
        metrics = QFontMetrics(self.title_label.font())
        self.title_label.setText(metrics.elidedText(str(task["title"]), Qt.ElideRight, 230))
        self.title_label.setToolTip(str(task["title"]))
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        self.progress_label.setText(f"{done}/{total} · {pct}%")
        self._refresh_controls()
        self.update()

    def _refresh_controls(self):
        stages = self.task["stages"]
        idx = self.carousel.index
        n = len(stages)
        self.dots.set_state([bool(s["completed"]) for s in stages], idx)
        self.prev_button.setEnabled(idx > 0)
        self.next_button.setEnabled(idx < n - 1)
        all_done_task = bool(self.task["task_completed"])
        if n == 0:
            self.stage_button.setEnabled(False)
            self.stage_button.setText("단계가 없습니다")
            self.stage_button.setStyleSheet(self._btn_style("#4a4a4a", "#4a4a4a"))
        else:
            self.stage_button.setEnabled(True)
            cur = stages[idx]
            if cur["completed"]:
                self.stage_button.setText(f"↺  {idx + 1}단계 완료 취소")
                self.stage_button.setStyleSheet(self._btn_style("#9A6A1E", "#B37D26"))
            else:
                self.stage_button.setText(f"✓  {idx + 1}단계 완료")
                self.stage_button.setStyleSheet(self._btn_style("#287D4B", "#32945B"))
        done, total, _pct = stage_progress(stages)
        if all_done_task:
            self.task_button.setText("전체 완료 취소")
            self.task_button.setStyleSheet(self._btn_style("#9A6A1E", "#B37D26"))
            self.hint_label.setText("업무 전체가 완료 처리되었습니다.")
        else:
            self.task_button.setText("업무 전체 완료")
            ready = total > 0 and done == total
            self.task_button.setStyleSheet(
                self._btn_style("#F5C542", "#ffd75e", "#1c1c1c") if ready else self._btn_style("#4a4a4a", "#5a5a5a"))
            self.hint_label.setText("모든 단계를 마쳤어요. 업무 전체 완료로 마무리할까요?" if ready
                                    else f"남은 단계 {total - done}개 · 전체 완료는 단계와 따로 처리됩니다.")

    def set_deleted(self):
        self.stage_button.setEnabled(False)
        self.task_button.setEnabled(False)
        self.hint_label.setText("삭제된 업무입니다.")

    # ---- 동작 ----
    def _carousel_moved(self, index):
        self._refresh_controls()
        if self.on_index is not None:
            self.on_index(self, index)

    def _sub_toggled(self, sub_id, checked):
        if self.on_toggle_sub is not None:
            self.on_toggle_sub(sub_id, checked)

    def _toggle_current_stage(self):
        stages = self.task["stages"]
        idx = self.carousel.index
        if not (0 <= idx < len(stages)):
            return
        cur = stages[idx]
        pending = [x for x in (cur.get("substeps") or []) if not x["completed"]]
        if not cur["completed"] and pending:      # 소단계를 다 챙기지 않고 단계를 완료하려는 경우 한 번 확인
            answer = QMessageBox.question(
                self, "단계 완료", f"체크하지 않은 소단계가 {len(pending)}개 남아 있어요.\n그래도 {idx + 1}단계를 완료할까요?")
            if answer != QMessageBox.Yes:
                return
        try:
            self.on_toggle_stage(stages[idx]["id"], not stages[idx]["completed"])
        except Exception as exc:
            log_error(f"단계 완료 처리 오류: {type(exc).__name__}: {exc}")

    def _toggle_task(self):
        try:
            self.on_toggle_task(not bool(self.task["task_completed"]))
        except Exception as exc:
            log_error(f"업무 전체 완료 처리 오류: {type(exc).__name__}: {exc}")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Left:
            self.carousel.prev()
        elif event.key() == Qt.Key_Right:
            self.carousel.next()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        dx = event.angleDelta().x()
        if dx != 0 and abs(dx) > abs(event.angleDelta().y()):   # 터치패드 가로 스크롤
            (self.carousel.next if dx < 0 else self.carousel.prev)()
            event.accept()
        else:
            super().wheelEvent(event)

    # ---- 창 이동(제목 줄) / 더블클릭으로 프로그램 열기 ----
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() <= self.HEADER_H:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            if new_pos != self.pos():
                self.move(new_pos)
                self.user_moved = True
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            self.unsetCursor()
            if self.user_moved and self.on_moved is not None:
                try:
                    self.on_moved(self)
                except Exception as exc:
                    log_error(f"단계 알림창 위치 저장 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() <= self.HEADER_H and self.on_open is not None:
            try:
                self.on_open()
            except Exception as exc:
                log_error(f"단계 알림창 더블클릭 오류: {type(exc).__name__}: {exc}")
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.fillPath(path, QColor("#303030"))
        done = bool(self.task.get("task_completed"))
        painter.setPen(QPen(QColor("#3f8f5f" if done else "#555555"), 1.4 if done else 1))
        painter.drawPath(path)
        painter.end()

    def showEvent(self, event):
        super().showEvent(event)
        force_topmost(self)
        QTimer.singleShot(150, lambda: force_topmost(self))

    def dismiss(self):
        self.dismissed_by_user = True
        self.close()

    def closeEvent(self, event):
        super().closeEvent(event)
        self.on_closed(self)


# ---------------------------------------------------------------------------
# 등록/수정 창: 단계 편집기(단계명 + 메모) + 업무 정보/알림 설정
# ---------------------------------------------------------------------------
class StageEditor(QWidget):
    """왼쪽: 단계 목록(끌어서 순서 변경) / 오른쪽: 선택한 단계의 이름 + [메모 | 소단계 | 첨부파일] 탭."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        left = QVBoxLayout()
        left.setSpacing(6)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setMinimumWidth(210)
        left.addWidget(self.list, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        self.add_btn = QPushButton("＋ 단계")
        self.del_btn = QPushButton("－ 삭제")
        self.up_btn = QPushButton("↑")
        self.down_btn = QPushButton("↓")
        for b in (self.add_btn, self.del_btn, self.up_btn, self.down_btn):
            b.setAutoDefault(False)
            buttons.addWidget(b)
        self.up_btn.setFixedWidth(36)
        self.down_btn.setFixedWidth(36)
        left.addLayout(buttons)
        root.addLayout(left, 2)

        right = QVBoxLayout()
        right.setSpacing(6)
        name_label = QLabel("단계 이름")
        name_label.setObjectName("dlgLabel")
        right.addWidget(name_label)
        self.title_edit = QLineEdit()
        self.title_edit.setMaxLength(200)
        self.title_edit.setPlaceholderText("예: 착공 서류 접수")
        right.addWidget(self.title_edit)

        self.tabs = QTabWidget()
        # --- 메모 탭 ---
        memo_page = QWidget()
        ml = QVBoxLayout(memo_page)
        ml.setContentsMargins(0, 8, 0, 0)
        ml.setSpacing(5)
        memo_label = QLabel("메모 (챙길 서류 · 해야 할 행동)")
        memo_label.setObjectName("dlgLabel")
        ml.addWidget(memo_label)
        self.memo_edit = QTextEdit()
        self.memo_edit.setAcceptRichText(False)
        self.memo_edit.setPlaceholderText("이 단계에서 챙길 서류나 행동을 적어 두면 알림창의 단계 카드에 보입니다.\n예) 착공신고서 / 안전관리계획서 / 감독관 확인 전화")
        ml.addWidget(self.memo_edit, 1)
        self.tabs.addTab(memo_page, "메모")
        # --- 소단계 탭 ---
        sub_page = QWidget()
        sl = QVBoxLayout(sub_page)
        sl.setContentsMargins(0, 8, 0, 0)
        sl.setSpacing(5)
        sub_hint = QLabel("단계 안에서 하나씩 확인할 소단계(체크리스트)를 적어 주세요.\n알림창의 단계 카드에서 체크할 수 있습니다. 더블클릭하면 이름을 고칠 수 있어요.")
        sub_hint.setObjectName("panelSub")
        sub_hint.setWordWrap(True)
        sl.addWidget(sub_hint)
        self.sub_list = QListWidget()
        self.sub_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.sub_list.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        sl.addWidget(self.sub_list, 1)
        sub_row = QHBoxLayout()
        sub_row.setSpacing(4)
        self.sub_add_btn = QPushButton("＋ 소단계")
        self.sub_del_btn = QPushButton("－ 삭제")
        self.sub_up_btn = QPushButton("↑")
        self.sub_down_btn = QPushButton("↓")
        for b in (self.sub_add_btn, self.sub_del_btn, self.sub_up_btn, self.sub_down_btn):
            b.setAutoDefault(False)
            sub_row.addWidget(b)
        self.sub_up_btn.setFixedWidth(36)
        self.sub_down_btn.setFixedWidth(36)
        sl.addLayout(sub_row)
        self.tabs.addTab(sub_page, "소단계")
        # --- 첨부파일 탭 ---
        file_page = QWidget()
        fl = QVBoxLayout(file_page)
        fl.setContentsMargins(0, 8, 0, 0)
        fl.setSpacing(5)
        file_hint = QLabel("이 단계에서 챙겨야 할 파일을 첨부해 두세요. 저장하면 프로그램 폴더(stage_files)에 복사해 보관하고,\n알림창의 단계 카드에서 눌러 바로 열 수 있습니다.")
        file_hint.setObjectName("panelSub")
        file_hint.setWordWrap(True)
        fl.addWidget(file_hint)
        self.file_list = QListWidget()
        fl.addWidget(self.file_list, 1)
        file_row = QHBoxLayout()
        file_row.setSpacing(4)
        self.file_add_btn = QPushButton("＋ 파일 추가")
        self.file_del_btn = QPushButton("－ 제거")
        self.file_open_btn = QPushButton("열기")
        for b in (self.file_add_btn, self.file_del_btn, self.file_open_btn):
            b.setAutoDefault(False)
            file_row.addWidget(b)
        fl.addLayout(file_row)
        self.tabs.addTab(file_page, "첨부파일")
        right.addWidget(self.tabs, 1)
        root.addLayout(right, 3)

        self.add_btn.clicked.connect(self.add_stage)
        self.del_btn.clicked.connect(self.remove_stage)
        self.up_btn.clicked.connect(lambda: self.move_stage(-1))
        self.down_btn.clicked.connect(lambda: self.move_stage(1))
        self.list.currentItemChanged.connect(self._current_changed)
        self.title_edit.textChanged.connect(self._title_changed)
        self.memo_edit.textChanged.connect(self._memo_changed)
        self.sub_add_btn.clicked.connect(self.add_sub)
        self.sub_del_btn.clicked.connect(self.remove_sub)
        self.sub_up_btn.clicked.connect(lambda: self.move_sub(-1))
        self.sub_down_btn.clicked.connect(lambda: self.move_sub(1))
        self.sub_list.itemChanged.connect(lambda _item: self._sync_subs())
        sub_model = self.sub_list.model()       # 끌어서 순서를 바꾸는 경우도 반영
        sub_model.rowsInserted.connect(lambda *_: QTimer.singleShot(0, self._sync_subs))
        sub_model.rowsRemoved.connect(lambda *_: QTimer.singleShot(0, self._sync_subs))
        sub_model.rowsMoved.connect(lambda *_: QTimer.singleShot(0, self._sync_subs))
        self.file_add_btn.clicked.connect(self.add_files)
        self.file_del_btn.clicked.connect(self.remove_file)
        self.file_open_btn.clicked.connect(self.open_file)
        self.file_list.itemDoubleClicked.connect(lambda _item: self.open_file())
        self._set_editable(False)

    # ---- 목록 표시 ----
    @staticmethod
    def _label(data):
        text = data.get("title") or "(이름 없음)"
        out = ("✓ " if data.get("completed") else "") + text
        if (data.get("memo") or "").strip():
            out += "  ✎"
        subs = [x for x in (data.get("substeps") or []) if str(x.get("title") or "").strip()]
        if subs:
            out += f"  ☑{len(subs)}"
        if data.get("files"):
            out += f"  📎{len(data['files'])}"
        return out

    @staticmethod
    def _normalize(st):
        subs = []
        for x in st.get("substeps") or []:
            if isinstance(x, dict):
                subs.append({"id": str(x.get("id") or ""), "title": str(x.get("title") or ""),
                             "completed": bool(x.get("completed"))})
            else:
                subs.append({"id": "", "title": str(x), "completed": False})
        files = [{"id": str(f.get("id") or ""), "name": str(f.get("name") or ""), "path": str(f.get("path") or ""),
                  "src": str(f.get("src") or ""), "size": int(f.get("size") or 0), "exists": bool(f.get("exists", True))}
                 for f in (st.get("files") or [])]
        return {"id": str(st.get("id") or ""), "title": str(st.get("title") or ""),
                "memo": str(st.get("memo") or ""), "completed": bool(st.get("completed")),
                "substeps": subs, "files": files}

    def _add_item(self, data):
        item = QListWidgetItem(self._label(data))
        item.setData(Qt.UserRole, data)
        self.list.addItem(item)
        return item

    def set_stages(self, stages):
        self._loading = True
        self.list.clear()
        for st in stages:
            self._add_item(self._normalize(st))
        self._loading = False
        if self.list.count():
            self.list.setCurrentRow(0)
        else:
            self._current_changed(None, None)

    def stages(self):
        out = []
        for i in range(self.list.count()):
            d = self.list.item(i).data(Qt.UserRole) or {}
            out.append({"id": d.get("id", ""), "title": str(d.get("title") or "").strip(),
                        "memo": str(d.get("memo") or "").strip(),
                        "substeps": [dict(x) for x in (d.get("substeps") or []) if str(x.get("title") or "").strip()],
                        "files": [dict(f) for f in (d.get("files") or [])]})
        return out

    def _set_editable(self, on):
        self.title_edit.setEnabled(on)
        self.memo_edit.setEnabled(on)
        self.tabs.setEnabled(on)
        self.title_edit.setEnabled(on)

    def _update_tab_titles(self, d=None):
        d = d or {}
        subs = [x for x in (d.get("substeps") or []) if str(x.get("title") or "").strip()]
        files = d.get("files") or []
        self.tabs.setTabText(0, "메모" + (" ✎" if (d.get("memo") or "").strip() else ""))
        self.tabs.setTabText(1, f"소단계 ({len(subs)})" if subs else "소단계")
        self.tabs.setTabText(2, f"첨부파일 ({len(files)})" if files else "첨부파일")

    def _current_changed(self, current, _previous):
        self._loading = True
        if current is None:
            self.title_edit.clear()
            self.memo_edit.clear()
            self.sub_list.clear()
            self.file_list.clear()
            self._set_editable(False)
            self._update_tab_titles()
        else:
            d = current.data(Qt.UserRole) or {}
            self.title_edit.setText(str(d.get("title") or ""))
            self.memo_edit.setPlainText(str(d.get("memo") or ""))
            self.sub_list.clear()
            for x in d.get("substeps") or []:
                self._add_sub_item(x)
            self.file_list.clear()
            for f in d.get("files") or []:
                self._add_file_item(f)
            self._set_editable(True)
            self._update_tab_titles(d)
        self._loading = False

    def _update_current(self, key, value):
        item = self.list.currentItem()
        if item is None or self._loading:
            return
        d = dict(item.data(Qt.UserRole) or {})
        d[key] = value
        item.setData(Qt.UserRole, d)
        item.setText(self._label(d))
        self._update_tab_titles(d)

    def _title_changed(self, text):
        self._update_current("title", text)

    def _memo_changed(self):
        self._update_current("memo", self.memo_edit.toPlainText())

    def add_stage(self):
        item = self._add_item(self._normalize({"id": "", "title": f"{self.list.count() + 1}단계"}))
        self.list.setCurrentItem(item)
        self.tabs.setCurrentIndex(0)
        self.title_edit.setFocus()
        self.title_edit.selectAll()

    def remove_stage(self):
        row = self.list.currentRow()
        if row < 0:
            return
        self.list.takeItem(row)
        if self.list.count():
            self.list.setCurrentRow(min(row, self.list.count() - 1))

    def move_stage(self, delta):
        row = self.list.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)

    # ---- 소단계 ----
    def _add_sub_item(self, x):
        it = QListWidgetItem(str(x.get("title") or ""))
        it.setFlags(it.flags() | Qt.ItemIsEditable)
        it.setData(Qt.UserRole, {"id": str(x.get("id") or ""), "completed": bool(x.get("completed"))})
        self.sub_list.addItem(it)
        return it

    def _sync_subs(self):
        if self._loading:
            return
        subs = []
        for i in range(self.sub_list.count()):
            it = self.sub_list.item(i)
            d = it.data(Qt.UserRole) or {}
            subs.append({"id": str(d.get("id") or ""), "title": it.text().strip(),
                         "completed": bool(d.get("completed"))})
        self._update_current("substeps", subs)

    def add_sub(self):
        if self.list.currentItem() is None:
            return
        it = self._add_sub_item({"id": "", "title": f"소단계 {self.sub_list.count() + 1}"})
        self.sub_list.setCurrentItem(it)
        self._sync_subs()
        self.sub_list.editItem(it)

    def remove_sub(self):
        row = self.sub_list.currentRow()
        if row < 0:
            return
        self.sub_list.takeItem(row)
        if self.sub_list.count():
            self.sub_list.setCurrentRow(min(row, self.sub_list.count() - 1))
        self._sync_subs()

    def move_sub(self, delta):
        row = self.sub_list.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self.sub_list.count():
            return
        it = self.sub_list.takeItem(row)
        self.sub_list.insertItem(target, it)
        self.sub_list.setCurrentRow(target)
        self._sync_subs()

    # ---- 첨부파일 ----
    @staticmethod
    def _size_text(size):
        size = int(size or 0)
        if size >= 1024 * 1024:
            return f"{size / (1024 * 1024):.1f} MB"
        if size >= 1024:
            return f"{size / 1024:.0f} KB"
        return f"{size} B" if size else ""

    def _add_file_item(self, f):
        extra = self._size_text(f.get("size"))
        warn = "" if f.get("exists", True) else "  ⚠ 파일 없음"
        it = QListWidgetItem(f"📎 {f.get('name')}" + (f"   ({extra})" if extra else "") + warn)
        it.setData(Qt.UserRole, dict(f))
        it.setToolTip(str(f.get("path") or f.get("src") or ""))
        self.file_list.addItem(it)
        return it

    def _sync_files(self):
        if self._loading:
            return
        files = []
        for i in range(self.file_list.count()):
            files.append(dict(self.file_list.item(i).data(Qt.UserRole) or {}))
        self._update_current("files", files)

    def add_files(self):
        if self.list.currentItem() is None:
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "이 단계에 첨부할 파일 선택")
        have = {str((self.file_list.item(i).data(Qt.UserRole) or {}).get("src") or "") for i in range(self.file_list.count())}
        for p in paths:
            if not p or p in have or not os.path.isfile(p):
                continue
            self._add_file_item({"id": "", "name": os.path.basename(p), "src": p, "path": p,
                                 "size": os.path.getsize(p), "exists": True})
        self._sync_files()

    def remove_file(self):
        row = self.file_list.currentRow()
        if row < 0:
            return
        self.file_list.takeItem(row)
        self._sync_files()

    def open_file(self):
        it = self.file_list.currentItem()
        if it is None:
            return
        d = it.data(Qt.UserRole) or {}
        if not open_local_file(str(d.get("path") or d.get("src") or "")):
            QMessageBox.information(self, "첨부파일", "파일을 열 수 없습니다.")


class StageTaskDialog(QDialog):
    """단계별 업무 등록/수정 창. 당일 업무 등록과 별개이고, 알림 설정만 같은 방식(시간·재알림·종료 시각)을 씁니다."""

    def __init__(self, parent, task=None):
        super().__init__(parent)
        self.task = task
        self.setWindowTitle("단계별 업무 수정" if task else "단계별 업무 등록")
        self.setMinimumSize(780, 700)
        root = QVBoxLayout(self)
        root.setSpacing(10)

        def label(text):
            lb = QLabel(text)
            lb.setObjectName("dlgLabel")
            return lb

        def field(text, widget):
            wrap = QWidget()
            wrap.setObjectName("plain")
            v = QVBoxLayout(wrap)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(5)
            v.addWidget(label(text))
            v.addWidget(widget)
            return wrap

        self.title_edit = QLineEdit()
        self.title_edit.setMaxLength(200)
        root.addWidget(field("업무명", self.title_edit))

        self.category_combo = CategoryCombo()
        self.category_combo.setMinimumWidth(0)
        self.start_edit = QDateEdit()
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd")
        self.start_edit.setDate(QDate.currentDate())
        self.end_check = QCheckBox("마감일 지정 (시작일~마감일 동안 알림)")
        self.end_edit = QDateEdit()
        self.end_edit.setCalendarPopup(True)
        self.end_edit.setDisplayFormat("yyyy-MM-dd")
        self.end_edit.setDate(QDate.currentDate().addDays(7))
        self.end_edit.setEnabled(False)
        self.end_check.toggled.connect(self.end_edit.setEnabled)
        row1 = QHBoxLayout()
        row1.setSpacing(12)
        row1.addWidget(field("분류", self.category_combo), 1)
        row1.addWidget(field("시작일", self.start_edit), 1)
        end_wrap = QWidget()
        end_wrap.setObjectName("plain")
        ev = QVBoxLayout(end_wrap)
        ev.setContentsMargins(0, 0, 0, 0)
        ev.setSpacing(5)
        ev.addWidget(self.end_check)
        ev.addWidget(self.end_edit)
        row1.addWidget(end_wrap, 1)
        root.addLayout(row1)

        self.detail_edit = QTextEdit()
        self.detail_edit.setAcceptRichText(False)
        self.detail_edit.setFixedHeight(60)
        root.addWidget(field("상세 내용", self.detail_edit))

        self.notify_check = QCheckBox("알림 사용")
        self.notify_check.setChecked(True)
        self.time_edit = TimeEdit("09:00")
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(0, 240)
        self.interval_spin.setSingleStep(5)
        self.interval_spin.setSuffix(" 분 (0 = 재알림 없음)")
        self.until_edit = TimeEdit("18:00")
        row2 = QHBoxLayout()
        row2.setSpacing(12)
        notify_wrap = QWidget()
        notify_wrap.setObjectName("plain")
        nv = QVBoxLayout(notify_wrap)
        nv.setContentsMargins(0, 0, 0, 0)
        nv.setSpacing(5)
        nv.addWidget(label("알림"))
        nv.addWidget(self.notify_check)
        row2.addWidget(notify_wrap, 1)
        row2.addWidget(field("알림 시간", self.time_edit), 1)
        row2.addWidget(field("재알림 간격", self.interval_spin), 2)
        row2.addWidget(field("재알림 종료 시각", self.until_edit), 1)
        root.addLayout(row2)

        # 단계 구성: 템플릿 불러오기 + 단계 편집기
        tpl_row = QHBoxLayout()
        tpl_row.setSpacing(8)
        tpl_row.addWidget(label("단계 구성"))
        tpl_row.addStretch(1)
        self.template_combo = QComboBox()
        self.template_combo.setMinimumWidth(220)
        self.template_combo.addItem("템플릿 선택…", "")
        self.template_load_btn = QPushButton("템플릿 불러오기")
        self.template_save_btn = QPushButton("현재 단계를 템플릿으로 저장")
        for b in (self.template_load_btn, self.template_save_btn):
            b.setAutoDefault(False)
        tpl_row.addWidget(self.template_combo)
        tpl_row.addWidget(self.template_load_btn)
        tpl_row.addWidget(self.template_save_btn)
        root.addLayout(tpl_row)
        self.editor = StageEditor()
        root.addWidget(self.editor, 1)
        self.template_load_btn.clicked.connect(self._load_template)
        self.template_save_btn.clicked.connect(self._save_template)
        self._template_id = ""
        self._template_name = ""

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("저장")
        buttons.button(QDialogButtonBox.Cancel).setText("취소")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._refresh_templates()
        if task:
            self._fill(task)
        else:
            self.editor.set_stages([])
            self.editor.add_stage()

    def _fill(self, task):
        self.title_edit.setText(str(task["title"]))
        self.category_combo.set_value(str(task.get("category") or ""))
        self.detail_edit.setPlainText(str(task.get("detail") or ""))
        d = QDate.fromString(str(task["due_date"]), "yyyy-MM-dd")
        if d.isValid():
            self.start_edit.setDate(d)
        end = QDate.fromString(str(task.get("end_date") or ""), "yyyy-MM-dd")
        if end.isValid():
            self.end_check.setChecked(True)
            self.end_edit.setDate(end)
        self.notify_check.setChecked(bool(task.get("notify_enabled", 1)))
        self.time_edit.setText(safe_hm(task.get("due_time"), "09:00"))
        self.interval_spin.setValue(int(task.get("reminder_interval") or 0))
        self.until_edit.setText(safe_hm(task.get("reminder_until"), "18:00"))
        self.editor.set_stages(task["stages"])

    def _refresh_templates(self):
        self.template_combo.clear()
        self.template_combo.addItem("템플릿 선택…", "")
        with db_session() as con:
            for r in stage_template_list(con):
                self.template_combo.addItem(f'{r["category"]} · {r["name"]}', str(r["id"]))

    def _load_template(self):
        tid = self.template_combo.currentData()
        if not tid:
            QMessageBox.information(self, "단계 템플릿", "불러올 템플릿을 먼저 선택해 주세요.")
            return
        if self.editor.list.count() and any(s["title"] for s in self.editor.stages()):
            if QMessageBox.question(self, "단계 템플릿", "지금 입력한 단계를 템플릿 내용으로 바꿀까요?\n(완료 표시는 새 단계로 초기화됩니다)") != QMessageBox.Yes:
                return
        with db_session() as con:
            items = stage_template_items(con, tid)
        self.editor.set_stages(items)
        self._template_id = str(tid)
        self._template_name = self.template_combo.currentText().split(" · ", 1)[-1]

    def _save_template(self):
        stages = [s for s in self.editor.stages() if s["title"]]
        if not stages:
            QMessageBox.information(self, "단계 템플릿", "저장할 단계를 먼저 입력해 주세요.")
            return
        name, ok = QInputDialog.getText(self, "단계 템플릿 저장", "템플릿 이름 (같은 분류·이름이 있으면 덮어씁니다):",
                                        text=self.title_edit.text().strip())
        name = name.strip()
        if not ok or not name:
            return
        category = self.category_combo.value() or "기본"
        with db_session() as con:
            stage_template_save(con, category, name, stages)
        self._refresh_templates()
        QMessageBox.information(self, "단계 템플릿", f"'{category} · {name}' 템플릿으로 저장했습니다.\n"
                                                      "이미 등록한 업무의 단계에는 영향을 주지 않습니다.")

    def _accept(self):
        title = self.title_edit.text().strip()
        if not title:
            QMessageBox.warning(self, "입력 확인", "업무명을 입력해 주세요.")
            return
        try:
            time_text = normalize_hm(self.time_edit.text())
            until_text = normalize_hm(self.until_edit.text())
        except ValueError:
            QMessageBox.warning(self, "입력 확인", "알림 시간과 종료 시각은 HH:MM 형식으로 입력해 주세요.")
            return
        if self.interval_spin.value() > 0 and until_text < time_text:
            QMessageBox.warning(self, "입력 확인", "재알림 종료 시각은 최초 알림 이후로 설정해 주세요.")
            return
        end_text = ""
        if self.end_check.isChecked():
            if self.end_edit.date() < self.start_edit.date():
                QMessageBox.warning(self, "입력 확인", "마감일은 시작일 이후로 설정해 주세요.")
                return
            if self.end_edit.date() > self.start_edit.date():
                end_text = self.end_edit.date().toString("yyyy-MM-dd")
        stages = [s for s in self.editor.stages() if s["title"]]
        if not stages:
            QMessageBox.warning(self, "입력 확인", "단계를 1개 이상 입력해 주세요. (이름이 빈 단계는 저장되지 않습니다)")
            return
        self._fields = {
            "title": title, "detail": self.detail_edit.toPlainText().strip(),
            "category": self.category_combo.value(),
            "due_date": self.start_edit.date().toString("yyyy-MM-dd"), "end_date": end_text,
            "due_time": time_text, "reminder_interval": self.interval_spin.value(),
            "reminder_until": until_text, "notify_enabled": self.notify_check.isChecked(),
            "template_id": self._template_id, "template_name": self._template_name,
        }
        self._stages = stages
        self.accept()

    def values(self):
        return self._fields, self._stages


class StageTaskCard(QFrame):
    """'단계별 업무' 목록의 카드: 업무 정보 / 단계 진행률 / 알림창 열기·수정·삭제·전체 완료."""

    def __init__(self, row, on_toast, on_edit, on_delete, on_done, compact=False, parent=None):
        super().__init__(parent)
        self.setObjectName("taskRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        total = int(row["total"] or 0)
        done = int(row["done"] or 0)
        pct = int(done * 100 / total) if total else 0
        all_done = bool(row["task_completed"])
        tid = str(row["id"])

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(3)
        title = QLabel(("✓ " if all_done else "") + str(row["title"]))
        title.setMinimumWidth(0)
        title.setWordWrap(True)
        title.setStyleSheet(f"font-size: 11pt; font-weight: 700; color: {'#8fbf9f' if all_done else '#ffffff'}; background: transparent;")
        left.addWidget(title)
        period = str(row["due_date"])
        if row["end_date"]:
            period += f" ~ {row['end_date']}"
        parts = []
        if row["category"]:
            parts.append(str(row["category"]))
        parts.append(period)
        parts.append(f"알림 {row['due_time']}" if row["notify_enabled"] else "알림 꺼짐")
        meta_text = " · ".join(parts)
        meta = ElideLabel(meta_text)
        meta.setToolTip(meta_text)
        meta.setStyleSheet("font-size: 9pt; color: #9a9a9a; background: transparent;")
        left.addWidget(meta)

        bar = QProgressBar()
        bar.setRange(0, max(total, 1))
        bar.setValue(done)
        bar.setFormat(f"단계 {pct}% ({done}/{total})")
        bar.setAlignment(Qt.AlignCenter)
        bar.setFixedSize(156 if compact else 172, 20)

        btn_style = "QPushButton { padding: 5px 11px; font-size: 9pt; }" if compact else "QPushButton { padding: 6px 12px; font-size: 9.5pt; }"
        action_btns = []
        for text, cb, tip in (
                ("알림창 열기", on_toast, "단계 알림창을 띄워 단계별로 확인·완료합니다."),
                ("수정", on_edit, ""), ("삭제", on_delete, "")):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            b.setStyleSheet(btn_style)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=cb: f(tid))
            action_btns.append(b)
        done_btn = QPushButton("전체 완료 취소" if all_done else "업무 전체 완료")
        done_btn.setCursor(Qt.PointingHandCursor)
        done_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        done_btn.setStyleSheet(btn_style)
        done_btn.setToolTip("단계 완료와 별도로 업무 전체를 완료 처리합니다. 완료하면 알림이 멈춥니다.")
        done_btn.clicked.connect(lambda _=False: on_done(tid, not all_done))
        action_btns.append(done_btn)

        if compact:
            outer = QVBoxLayout(self)
            outer.setContentsMargins(14, 11, 14, 11)
            outer.setSpacing(8)
            top = QHBoxLayout()
            top.setContentsMargins(0, 0, 0, 0)
            top.setSpacing(10)
            top.addLayout(left, 1)
            top.addWidget(bar, 0, Qt.AlignVCenter)
            outer.addLayout(top)
            bottom = QHBoxLayout()
            bottom.setContentsMargins(0, 0, 0, 0)
            bottom.setSpacing(7)
            bottom.addStretch(1)
            for b in action_btns:
                bottom.addWidget(b)
            outer.addLayout(bottom)
        else:
            lay = QHBoxLayout(self)
            lay.setContentsMargins(14, 12, 14, 12)
            lay.setSpacing(10)
            lay.addLayout(left, 1)
            lay.addWidget(bar)
            for b in action_btns:
                lay.addWidget(b)


def memo_time_text(value):
    """메모의 수정/생성 시각(로컬 ISO 문자열)을 웹과 같은 '오늘 HH:MM' 모양으로 보여줍니다."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
    except ValueError:
        return text
    now = datetime.now()
    hm = f"{dt.hour:02d}:{dt.minute:02d}"
    if dt.date() == now.date():
        return f"오늘 {hm}"
    if dt.year == now.year:
        return f"{dt.month}월 {dt.day}일 {hm}"
    return f"{dt.year}. {dt.month}. {dt.day}. {hm}"


class MemoClickArea(QFrame):
    """메모 카드에서 제목·미리보기 부분. 누르면 메모 편집 창을 엽니다."""

    def __init__(self, memo_id, on_open, parent=None):
        super().__init__(parent)
        self.memo_id = str(memo_id)
        self.on_open = on_open
        self.setObjectName("plain")
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_StyledBackground, True)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.on_open is not None:
            try:
                self.on_open(self.memo_id)
            except Exception as exc:
                log_error(f"메모 열기 오류: {type(exc).__name__}: {exc}")
            event.accept()
            return
        super().mousePressEvent(event)


class MemoCard(QFrame):
    """메모 목록의 한 줄 카드: 핀 버튼 / 제목·본문 미리보기·수정 시각."""

    def __init__(self, memo, on_open, on_pin, parent=None):
        super().__init__(parent)
        self.memo_id = str(memo["id"])
        self.setObjectName("taskRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        pinned = bool(memo["pinned"])
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 14, 10)
        row.setSpacing(10)
        pin_btn = QPushButton("📌" if pinned else "📍")
        pin_btn.setCursor(Qt.PointingHandCursor)
        pin_btn.setFixedSize(34, 34)
        pin_btn.setToolTip("고정 해제" if pinned else "위에 고정")
        pin_btn.setStyleSheet(
            "QPushButton { background: transparent; border: 1px solid transparent; border-radius: 8px;"
            " font-size: 13pt; padding: 0px; }"
            "QPushButton:hover { background: #3a3a3a; border-color: #5a5a5a; }")
        pin_btn.clicked.connect(lambda _=False: on_pin(self.memo_id))
        row.addWidget(pin_btn, 0, Qt.AlignTop)

        main = MemoClickArea(self.memo_id, on_open)
        main.setToolTip("클릭하면 메모를 수정합니다")
        box = QVBoxLayout(main)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(3)
        title_text = str(memo["title"] or "").strip()
        title = QLabel(title_text or "제목 없는 메모")
        title.setWordWrap(True)
        title.setStyleSheet(
            "font-size: 11pt; font-weight: 700; background: transparent; "
            + ("color: #ffffff;" if title_text else "color: #8a8a8a; font-style: italic;"))
        box.addWidget(title)
        body_text = str(memo["body"] or "").strip()
        if body_text:
            lines = body_text.splitlines()
            preview = "\n".join(lines[:3])
            if len(lines) > 3 or len(preview) > 260:
                preview = preview[:260].rstrip() + "…"
            preview_label = QLabel(preview)
            preview_label.setWordWrap(True)
            preview_label.setStyleSheet("font-size: 9.5pt; color: #c8c8c8; background: transparent;")
            box.addWidget(preview_label)
        meta_parts = [memo_time_text(memo["edited_at"]), "고정됨" if pinned else ""]
        meta_text = " · ".join(p for p in meta_parts if p)
        meta = ElideLabel(meta_text)
        meta.setToolTip(meta_text)
        meta.setStyleSheet("font-size: 8.5pt; color: #8a8a8a; background: transparent;")
        box.addWidget(meta)
        row.addWidget(main, 1)


class MemoDialog(QDialog):
    """메모 새로 쓰기 / 편집 창. 제목·내용·위에 고정, 기존 메모는 삭제할 수 있습니다."""

    def __init__(self, parent=None, memo=None):
        super().__init__(parent)
        self.memo = memo
        self.deleted = False
        self._values = None
        self.setWindowTitle("메모 수정" if memo else "새 메모")
        self.setMinimumSize(560, 520)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(10)

        heading = QLabel("메모 수정" if memo else "새 메모")
        heading.setObjectName("panelTitle")
        root.addWidget(heading)

        title_label = QLabel("제목")
        title_label.setObjectName("dlgLabel")
        root.addWidget(title_label)
        self.title_edit = QLineEdit()
        self.title_edit.setMaxLength(200)
        self.title_edit.setPlaceholderText("제목 (선택)")
        if memo:
            self.title_edit.setText(str(memo["title"] or ""))
        root.addWidget(self.title_edit)

        body_label = QLabel("내용")
        body_label.setObjectName("dlgLabel")
        root.addWidget(body_label)
        self.body_edit = QTextEdit()
        self.body_edit.setAcceptRichText(False)
        self.body_edit.setPlaceholderText("메모를 입력하세요")
        if memo:
            self.body_edit.setPlainText(str(memo["body"] or ""))
        root.addWidget(self.body_edit, 1)

        self.pin_check = QCheckBox("📌 위에 고정")
        self.pin_check.setChecked(bool(memo["pinned"]) if memo else False)
        root.addWidget(self.pin_check)

        hint_parts = []
        if memo:
            hint_parts.append(f"마지막 수정 {memo_time_text(memo['edited_at'])}")
        hint_parts.append("Ctrl+Enter로 저장")
        hint = QLabel(" · ".join(hint_parts))
        hint.setObjectName("hintLabel")
        root.addWidget(hint)

        self.err_label = QLabel("")
        self.err_label.setStyleSheet("color: #ff8a8a; font-size: 9.5pt; background: transparent;")
        self.err_label.setWordWrap(True)
        self.err_label.hide()
        root.addWidget(self.err_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        if memo:
            delete_btn = QPushButton("삭제")
            delete_btn.setObjectName("danger")
            delete_btn.setAutoDefault(False)
            delete_btn.clicked.connect(self._delete)
            buttons.addWidget(delete_btn)
        buttons.addStretch(1)
        cancel_btn = QPushButton("취소")
        cancel_btn.setAutoDefault(False)
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("저장")
        save_btn.setObjectName("primary")
        save_btn.setAutoDefault(False)
        save_btn.clicked.connect(self._save)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(save_btn)
        root.addLayout(buttons)

        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self._save)
        if memo:
            self.body_edit.setFocus()
        else:
            self.title_edit.setFocus()

    def values(self):
        return dict(self._values or {})

    def _save(self):
        title = self.title_edit.text().strip()
        body = self.body_edit.toPlainText()
        if len(body) > 20000:
            body = body[:20000]
        if not title and not body.strip():
            self.err_label.setText("제목이나 내용을 입력해 주세요.")
            self.err_label.show()
            self.title_edit.setFocus()
            return
        self._values = {"title": title, "body": body, "pinned": 1 if self.pin_check.isChecked() else 0}
        self.accept()

    def _delete(self):
        if not self.memo:
            return
        answer = QMessageBox.question(
            self, "메모 삭제", "이 메모를 삭제할까요?\n삭제한 메모는 되돌릴 수 없습니다.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            with db_session() as con:
                con.execute("DELETE FROM memo WHERE id=?", (str(self.memo["id"]),))
        except Exception as exc:
            log_error(f"메모 삭제 오류: {type(exc).__name__}: {exc}")
            self.err_label.setText(f"메모를 삭제하지 못했습니다: {exc}")
            self.err_label.show()
            return
        self.deleted = True
        self.accept()


class SmartWorkManager(QMainWindow):
    sync_finished = Signal(object)   # 동기화/로그인 스레드 → 화면(메인 스레드) 전달용

    def __init__(self):
        super().__init__()
        self.setWindowTitle("SmartWorkManager - 주간 업무 관리")
        self._size_fitted = False
        self._fit_to_screen()                # 화면(해상도·배율)에 맞춰 창 크기를 정합니다
        self.last_reminder_minute = None
        self.persistent_notifications = []
        self.stage_notifications = []        # 단계별 업무 전용 알림창
        saved_orders = load_ui_settings().get("notification_orders", {})
        self.notification_orders = {}
        if isinstance(saved_orders, dict):
            for layer_key, order_values in saved_orders.items():
                if isinstance(order_values, list):
                    self.notification_orders[str(layer_key)] = [str(value) for value in order_values]
        self.toast_collapsed = False         # 알림창을 모두 숨긴 상태
        self._toast_animating = False        # 접기/펼치기 애니메이션 진행 중
        self._toast_pending_expand = False   # 숨긴 상태에서 새 알림이 오면 다시 펼칩니다
        self.toast_lined = bool(load_ui_settings().get("notifications_lined", False))   # 한 줄 정리 상태
        self.toast_hub = NotificationHub(self.toggle_notifications, self.on_hub_moved, self.toggle_line_mode)
        saved_hub = load_ui_settings().get("notification_hub")
        self.toast_hub.place(saved_hub if isinstance(saved_hub, dict) else None)
        # 다른 프로그램 창(역시 '항상 위' 인 창 등)이 알림창을 덮으면 1.5초 안에 다시 맨 앞으로 올립니다
        self._topmost_timer = QTimer(self)
        self._topmost_timer.setInterval(1500)
        self._topmost_timer.timeout.connect(self.keep_notifications_on_top)
        self._topmost_timer.start()
        self.tray = QSystemTrayIcon(self)
        self._build_tray()
        self._init_layers()
        self._init_sync()
        self._build_ui()
        self._restore_column_widths()
        QApplication.instance().aboutToQuit.connect(self.save_column_widths)
        self.refresh_all()
        self.restore_notifications()
        self.restore_stage_notifications()
        log_error(f"프로그램 시작: script={os.path.abspath(sys.argv[0])}, DB={DB_PATH}")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.timer_tick)
        self.timer.start(15000)
        self._reminder_clock_timer = QTimer(self)
        self._reminder_clock_timer.timeout.connect(self._reminder_clock_tick)
        self._reminder_clock_timer.start(1000)
        log_error("알림 타이머 시작: 1초 분경계 확인 + 15초 주기 확인")
        QTimer.singleShot(0, self.timer_tick)
        self._start_sync_timers()

    def _fit_to_screen(self):
        """창이 지금 화면의 사용 가능 영역(작업 표시줄 제외)보다 커지지 않게 크기·최소 크기·위치를 맞춥니다.
        (65인치 TV 처럼 배율이 큰 화면에서는 논리 해상도가 작아 1360x760 이 화면을 넘칠 수 있습니다.)"""
        screen = None
        try:
            if self.isVisible():
                screen = self.screen()
            if screen is None:
                screen = QApplication.primaryScreen()
        except Exception:
            screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        if area is None:
            self.resize(1360, 760)
            self.setMinimumSize(1080, 660)
            return
        margin = 0.94                                   # 화면 가장자리에 조금 여유를 둡니다
        max_w, max_h = int(area.width() * margin), int(area.height() * margin)
        self.setMinimumSize(min(1080, max_w), min(660, max_h))
        width = max(self.minimumWidth(), min(1360, max_w))
        height = max(self.minimumHeight(), min(760, max_h))
        if self.isVisible():                            # 이미 떠 있으면 현재 크기를 화면 안으로 줄입니다
            width, height = min(self.width(), width), min(self.height(), height)
        self.resize(width, height)
        if not self.isMaximized() and not self.isFullScreen():
            x = min(max(self.x(), area.left()), max(area.left(), area.right() - width + 1))
            y = min(max(self.y(), area.top()), max(area.top(), area.bottom() - height + 1))
            if not self.isVisible():                    # 처음 열릴 때는 화면 가운데에
                x = area.left() + (area.width() - width) // 2
                y = area.top() + (area.height() - height) // 2
            self.move(x, y)

    def _column_tables(self):
        return {}   # 설정 탭이 카드 목록으로 바뀌어 표 열 너비 저장은 더 이상 없음

    def _restore_column_widths(self):
        """지난번에 조정해 둔 표 열 너비를 불러오고, 이후 바뀔 때마다 자동 저장하도록 연결합니다."""
        saved = load_ui_settings().get("column_widths", {})
        for key, table in self._column_tables().items():
            widths = saved.get(key) if isinstance(saved, dict) else None
            if isinstance(widths, list) and len(widths) == table.columnCount():
                table.apply_column_widths(widths)
        self._save_widths_timer = QTimer(self)
        self._save_widths_timer.setSingleShot(True)
        self._save_widths_timer.setInterval(800)  # 드래그가 끝난 뒤 한 번만 저장
        self._save_widths_timer.timeout.connect(self.save_column_widths)
        for table in self._column_tables().values():
            table.horizontalHeader().sectionResized.connect(lambda *_args: self._save_widths_timer.start())

    def save_column_widths(self):
        if not self._column_tables():
            return
        try:
            settings = load_ui_settings()
            settings["column_widths"] = {key: table.column_widths() for key, table in self._column_tables().items()}
            save_ui_settings(settings)
        except Exception as exc:
            log_error(f"열 너비 저장 오류: {type(exc).__name__}: {exc}")

    def check_for_update(self, manual=False):
        """새 버전 확인. manual=True(버튼/메뉴)면 '최신 버전입니다' 같은 결과도 알려 줍니다."""
        if sw_update is None:
            if manual:
                QMessageBox.information(self, "업데이트", "smartwork_update.py 파일이 없어 업데이트를 확인할 수 없습니다.")
            return
        sw_update.check(self, APP_VERSION, UPDATE_INFO_URL, log_error, manual)

    def _build_tray(self):
        icon = make_app_icon()
        self.setWindowIcon(icon)
        self.tray.setIcon(icon)
        self.tray.setToolTip(f"나의 업무 관리 · Made by 말하는 감자 · v{APP_VERSION}")
        menu = QMenu()
        self.tray_menu = menu  # 가비지 컬렉션 방지
        show_action = QAction("업무 관리 창 열기", self)
        show_action.triggered.connect(self.show_window)
        toggle_action = QAction("알림 모두 숨기기 / 펼치기", self)
        toggle_action.triggered.connect(lambda *_args: self.toggle_notifications())
        update_action = QAction("업데이트 확인", self)
        update_action.triggered.connect(lambda *_args: self.check_for_update(True))
        exit_action = QAction("프로그램 완전히 종료", self)
        exit_action.triggered.connect(QApplication.quit)
        menu.addAction(show_action)
        menu.addAction(toggle_action)
        menu.addAction(update_action)
        menu.addSeparator()
        menu.addAction(exit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.show_window() if reason == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar())

        content = QFrame()
        content.setObjectName("content")
        self._content_frame = content
        body = QVBoxLayout(content)
        body.setContentsMargins(28, 22, 28, 22)
        body.setSpacing(16)
        self._content_layout = body
        self._openclaw_drawer_width = 360
        self._header_mode = "wide"

        header = QHBoxLayout()
        header.setSpacing(10)
        self._header_layout = header
        self.page_title = QLabel(NAV_ITEMS[0][1])
        self.page_title.setObjectName("pageTitle")
        self.page_title.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        header.addWidget(self.page_title)
        header.addStretch(1)
        self.today_label = QPushButton()
        self.today_label.setObjectName("datePill")
        self.today_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.today_label.setCursor(Qt.PointingHandCursor)
        self.today_label.setToolTip("날짜를 선택해 해당 날짜의 업무를 엽니다")
        self.today_label.clicked.connect(self._choose_dashboard_date)
        header.addWidget(self.today_label)
        refresh_btn = QPushButton("↻  새로고침")
        refresh_btn.setObjectName("headerRefreshBtn")
        refresh_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        refresh_btn.setToolTip("새로고침")
        refresh_btn.clicked.connect(self.refresh_manual)
        self.refresh_btn = refresh_btn
        header.addWidget(refresh_btn)
        self.openclaw_btn = QPushButton("🤖  AI 비서")
        self.openclaw_btn.setObjectName("aiToggleBtn")
        self.openclaw_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.openclaw_btn.setCheckable(True)
        self.openclaw_btn.setCursor(Qt.PointingHandCursor)
        self.openclaw_btn.setToolTip("OpenClaw AI 업무 비서 열기/닫기")
        self.openclaw_btn.toggled.connect(self._toggle_openclaw_drawer)
        header.addWidget(self.openclaw_btn)
        add_btn = QPushButton("＋  당일 업무 추가")
        add_btn.setObjectName("primary")
        add_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        add_btn.setToolTip("당일 업무 추가")
        add_btn.clicked.connect(lambda: (self.go_page(PAGE_DAILY), self.open_daily_dialog()))
        self.add_header_btn = add_btn
        header.addWidget(add_btn)
        body.addLayout(header)

        line = QFrame()
        line.setObjectName("divider")
        line.setFixedHeight(1)
        body.addWidget(line)

        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self.calendar_tab = QWidget()
        self.dashboard_tab = QWidget()
        self.daily_tab = QWidget()
        self.tasks_tab = QWidget()
        self.search_tab = QWidget()
        self.sync_tab = QWidget()
        self.stages_tab = QWidget()
        self.stage_tasks_tab = QWidget()
        self.stage_management_tab = QWidget()
        self.memo_tab = QWidget()
        for page in (self.calendar_tab, self.dashboard_tab, self.daily_tab, self.tasks_tab,
                     self.search_tab, self.sync_tab, self.stage_management_tab, self.memo_tab):
            page.setObjectName("page")
            self.stack.addWidget(page)
        self._build_calendar()
        self._build_dashboard()
        self._build_daily_tasks()
        self._build_tasks()
        self._build_search()
        self._build_sync_tab()
        self._build_stages_page()
        self._build_stage_tasks_page()
        self._build_memo()
        stage_tabs = QTabWidget()
        stage_tabs.addTab(self.stage_tasks_tab, "단계별 업무")
        stage_tabs.addTab(self.stages_tab, "단계 템플릿 관리")
        stage_layout = QVBoxLayout(self.stage_management_tab)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.addWidget(stage_tabs)
        self.stage_tabs = stage_tabs
        # 업무명·분류·상세 내용은 물론 날짜·시간·재알림 등 어느 입력 칸에서든 엔터를 누르면 업무 등록
        enter_to_submit(
            self.save_daily_task,
            self.daily_title_edit, self.daily_category_combo,
            self.daily_date_edit, self.daily_range_check, self.daily_end_date_edit,
            self.daily_time_edit, self.daily_interval_spin, self.daily_until_edit)
        enter_to_submit(
            self.save_task,
            self.title_edit, self.category_combo, self.detail_edit,
            self.freq_combo, self.weekday_combo, self.monthday_spin,
            self.interval_days_spin, self.start_date_edit,
            self.end_check, self.end_date_edit,
            self.time_edit, self.reminder_interval_spin, self.reminder_until_edit,
            self.repeat_reminder_combo, self.enabled_check, self.holiday_check)
        self._layout_update_timer = QTimer(self)
        self._layout_update_timer.setSingleShot(True)
        self._layout_update_timer.setInterval(25)
        self._layout_update_timer.timeout.connect(self._on_layout_geometry_changed)

        self.main_splitter = QSplitter(Qt.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setHandleWidth(5)
        self.main_splitter.addWidget(content)
        self.main_splitter.setStretchFactor(0, 1)
        self.openclaw_drawer = None
        if sw_openclaw is not None:
            self.openclaw_drawer = sw_openclaw.OpenClawDrawer(
                get_remote=lambda: self.sync_remote,
                get_layer_info=lambda: (ACTIVE_LAYER_ID, self.layer_name(ACTIVE_LAYER_ID) or DEFAULT_LAYER_NAME),
                get_db_connector=lambda lid: (lambda _p=layer_db_path(lid): connect_db_at(_p)),
                on_tasks_changed=self._on_openclaw_tasks_changed,
                on_open_sync=lambda: self.go_page(PAGE_SYNC),
                get_default_times=lambda lid: load_last_reminder_times(lid),
                log=log_error,
                stage_files_dir=STAGE_FILES_DIR,
                parent=self.main_splitter,
            )
            self.openclaw_drawer.closed.connect(lambda: self.openclaw_btn.setChecked(False))
            self.openclaw_drawer.hide()
            self.main_splitter.addWidget(self.openclaw_drawer)
            self.main_splitter.setStretchFactor(1, 0)
        else:
            self.openclaw_btn.setVisible(False)
        self.main_splitter.splitterMoved.connect(self._on_main_splitter_moved)
        root.addWidget(self.main_splitter, 1)
        self.setStyleSheet(build_app_style())
        self.go_page(0)

    def _toggle_openclaw_drawer(self, checked):
        if self.openclaw_drawer is None:
            return
        if checked:
            self._content_layout.setContentsMargins(18, 18, 18, 18)
            self.openclaw_drawer.show()
            total_w = self.main_splitter.width()
            if total_w <= 0:
                total_w = max(800, self.width() - 236)
            if sw_openclaw is not None:
                drawer_w = sw_openclaw.choose_drawer_width(total_w, self._openclaw_drawer_width)
            else:
                drawer_w = max(320, min(self._openclaw_drawer_width, int(total_w * 0.42)))
            self.main_splitter.setSizes([max(400, total_w - drawer_w), drawer_w])
            self.openclaw_drawer.refresh_account_state()
            self.openclaw_drawer.input_edit.setFocus()
        else:
            if self.openclaw_drawer.isVisible():
                cur_w = self.openclaw_drawer.width()
                if 320 <= cur_w <= 540:
                    self._openclaw_drawer_width = cur_w
            self.openclaw_drawer.hide()
            self._content_layout.setContentsMargins(28, 22, 28, 22)
        QTimer.singleShot(0, self._on_layout_geometry_changed)

    def _on_main_splitter_moved(self, _pos, _index):
        if self.openclaw_drawer is not None and self.openclaw_drawer.isVisible():
            cur_w = self.openclaw_drawer.width()
            if 320 <= cur_w <= 540:
                self._openclaw_drawer_width = cur_w
        self._schedule_layout_update()

    def _schedule_layout_update(self):
        if hasattr(self, "_layout_update_timer"):
            self._layout_update_timer.start()

    def _sync_header_date_label(self):
        if not hasattr(self, "dash_date") or not hasattr(self, "today_label"):
            return
        d = self.dash_date
        mode = getattr(self, "_header_mode", "wide")
        if mode == "tight":
            self.today_label.setText(f"{d.month:02d}.{d.day:02d} ({WEEKDAYS[d.weekday()][0]})")
        elif mode == "compact":
            self.today_label.setText(f"{d.year}.{d.month:02d}.{d.day:02d} ({WEEKDAYS[d.weekday()][0]})")
        else:
            self.today_label.setText(format_day(d))

    def _update_responsive_header(self):
        if not hasattr(self, "_content_frame"):
            return
        cw = self._content_frame.width()
        if cw <= 0:
            return
        cur = getattr(self, "_header_mode", "wide")
        if sw_openclaw is not None:
            mode = sw_openclaw.choose_header_mode(cw, cur)
        else:
            mode = "tight" if cw < 630 else ("compact" if cw < 880 else "wide")
        if mode == cur:
            return
        self._header_mode = mode
        if hasattr(self, "_header_layout"):
            self._header_layout.setSpacing(10 if mode == "wide" else (6 if mode == "compact" else 5))
        self._sync_header_date_label()
        if hasattr(self, "refresh_btn"):
            self.refresh_btn.setText("↻  새로고침" if mode == "wide" else "↻")
        if hasattr(self, "openclaw_btn"):
            self.openclaw_btn.setText("🤖  AI 비서" if mode == "wide" else ("🤖 AI 비서" if mode == "compact" else "🤖 AI"))
        if hasattr(self, "add_header_btn"):
            self.add_header_btn.setText(
                "＋  당일 업무 추가" if mode == "wide" else ("＋ 업무 추가" if mode == "compact" else "＋ 추가"))
        for w in (getattr(self, "page_title", None), getattr(self, "today_label", None),
                  getattr(self, "refresh_btn", None), getattr(self, "openclaw_btn", None),
                  getattr(self, "add_header_btn", None)):
            if w is not None:
                w.setProperty("headerMode", mode)
                w.style().unpolish(w)
                w.style().polish(w)

    def _on_layout_geometry_changed(self):
        self._update_responsive_header()
        self._update_calendar_layout()
        self._update_dashboard_layout()
        self._update_responsive_cards()
        self._update_search_layout()
        self._update_sync_layout()

    def _content_inner_width(self):
        if hasattr(self, "stack") and self.stack.width() > 0:
            return self.stack.width()
        if hasattr(self, "_content_frame") and self._content_frame.width() > 0:
            return max(0, self._content_frame.width() - 36)
        return 0

    def _update_responsive_cards(self):
        avail_w = self._content_inner_width()
        if avail_w <= 0:
            return
        cur_stage = getattr(self, "_stage_card_compact", False)
        if sw_openclaw is not None:
            want_stage = sw_openclaw.choose_card_compact(avail_w, threshold=860, hysteresis=30, current_compact=cur_stage)
        else:
            want_stage = avail_w < (890 if cur_stage else 860)
        if want_stage != cur_stage:
            self._stage_card_compact = want_stage
            if hasattr(self, "stage_task_cards"):
                self.refresh_stage_tasks()

        cur_tasks = getattr(self, "_tasks_card_compact", False)
        if sw_openclaw is not None:
            want_tasks = sw_openclaw.choose_card_compact(avail_w, threshold=640, hysteresis=30, current_compact=cur_tasks)
        else:
            want_tasks = avail_w < (670 if cur_tasks else 640)
        if want_tasks != cur_tasks:
            self._tasks_card_compact = want_tasks
            if hasattr(self, "task_cards"):
                self.refresh_tasks()

    def _update_search_layout(self):
        if not hasattr(self, "search_table"):
            return
        avail_w = self._content_inner_width()
        if avail_w <= 0:
            return
        cur = getattr(self, "_search_compact", False)
        if sw_openclaw is not None:
            want = sw_openclaw.choose_card_compact(avail_w, threshold=820, hysteresis=30, current_compact=cur)
        else:
            want = avail_w < (850 if cur else 820)
        if want == cur:
            return
        self._search_compact = want
        widths = ((0, 62), (2, 86), (3, 128), (4, 58), (5, 64)) if want else ((0, 80), (2, 110), (3, 160), (4, 70), (5, 80))
        for col, width in widths:
            self.search_table.setColumnWidth(col, width)
        if hasattr(self, "search_open_btn"):
            self.search_open_btn.setText("설정 열기" if want else "설정 탭에서 열기")
        if hasattr(self, "search_detail_check"):
            self.search_detail_check.setText("상세 포함" if want else "상세 내용도 검색")

    def _update_sync_layout(self):
        if not hasattr(self, "_sync_login_box"):
            return
        avail_w = self._content_inner_width()
        if avail_w <= 0:
            return
        cur = getattr(self, "_sync_stacked", False)
        if sw_openclaw is not None:
            want = sw_openclaw.choose_card_compact(avail_w, threshold=760, hysteresis=30, current_compact=cur)
        else:
            want = avail_w < (790 if cur else 760)
        if want == cur:
            return
        self._sync_stacked = want
        self._sync_login_box.setDirection(QBoxLayout.TopToBottom if want else QBoxLayout.LeftToRight)

    def _on_openclaw_tasks_changed(self, layer_id):
        lid = layer_id or ACTIVE_LAYER_ID
        self.compact_day_order(target_date=date.today(), layer_id=lid)
        if not layer_id or layer_id == ACTIVE_LAYER_ID:
            self.refresh_all()
        if layer_id:
            self.refresh_stage_toasts(layer_id)
        self.check_reminders_now(layer_id=lid, ensure=True)

    def _build_sidebar(self):
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(236)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(16, 24, 16, 16)
        lay.setSpacing(4)

        logo = QHBoxLayout()
        logo.setSpacing(10)
        mark = QLabel("S")
        mark.setObjectName("logoMark")
        mark.setAlignment(Qt.AlignCenter)
        mark.setFixedSize(34, 34)
        logo.addWidget(mark)
        name = QLabel("SmartWork")
        name.setObjectName("logoText")
        logo.addWidget(name)
        logo.addStretch(1)
        lay.addLayout(logo)
        lay.addSpacing(18)
        self.layer_selector = LayerSelector(self.switch_layer, lambda: self.open_layer_manager(add=True),
                                            lambda: self.open_layer_manager())
        lay.addWidget(self.layer_selector)
        self.refresh_layer_selector()
        lay.addSpacing(16)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = []
        for index, (glyph, label) in enumerate(NAV_ITEMS):
            btn = QPushButton(f"{glyph}    {label}")
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=index: self.go_page(NAV_PAGES[i]))
            self.nav_group.addButton(btn, index)
            self.nav_buttons.append(btn)
            lay.addWidget(btn)

        lay.addStretch(1)

        self.startup_btn = QPushButton()
        self.startup_btn.setObjectName("sideBtn")
        self.startup_btn.setCursor(Qt.PointingHandCursor)
        self.startup_btn.clicked.connect(self.startup_info)
        lay.addWidget(self.startup_btn)
        update_btn = QPushButton(f"⟳    업데이트 확인 (v{APP_VERSION})")
        update_btn.setObjectName("sideBtn")
        update_btn.setCursor(Qt.PointingHandCursor)
        update_btn.clicked.connect(lambda *_args: self.check_for_update(True))
        lay.addWidget(update_btn)
        self._update_startup_button()
        lay.addSpacing(10)

        profile = QFrame()
        profile.setObjectName("profile")
        profile.setAttribute(Qt.WA_StyledBackground, True)
        prow = QHBoxLayout(profile)
        prow.setContentsMargins(12, 10, 12, 10)
        prow.setSpacing(10)
        avatar = QLabel("업")
        avatar.setObjectName("avatar")
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setFixedSize(36, 36)
        prow.addWidget(avatar)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        pname = QLabel("나의 업무 관리")
        pname.setObjectName("profileName")
        psub = QLabel("● 알림 실행 중")
        psub.setObjectName("profileSub")
        texts.addWidget(pname)
        texts.addWidget(psub)
        prow.addLayout(texts, 1)
        lay.addWidget(profile)
        credit = QLabel("Made by 말하는 감자")
        credit.setObjectName("credit")
        credit.setAlignment(Qt.AlignCenter)
        lay.addSpacing(2)
        lay.addWidget(credit)
        return side

    # ---------------- 레이어 ----------------
    def _init_layers(self):
        """레이어 목록을 읽고, 화면에 보이는 레이어 말고도 모든 레이어의 DB 를 준비합니다."""
        self.layers = load_layers()
        for layer in self.layers:
            if layer["id"] != ACTIVE_LAYER_ID:
                try:
                    self._prepare_layer_db(layer["id"])
                except Exception as exc:
                    log_error(f"레이어 DB 준비 오류({layer['id']}): {type(exc).__name__}: {exc}")

    def _prepare_layer_db(self, layer_id):
        """레이어의 DB 파일(없으면 새로 만들기)과 동기화용 구조를 준비합니다."""
        with layer_context(layer_id):
            init_db()
            if sw_sync is not None:
                with db_session() as con:
                    sw_sync.ensure_sync_schema(con)

    def layer_by_id(self, layer_id):
        for layer in self.layers:
            if layer["id"] == layer_id:
                return layer
        return None

    def layer_name(self, layer_id):
        layer = self.layer_by_id(layer_id)
        return layer["name"] if layer else ""

    def layer_account_text(self, layer_id):
        remote = getattr(self, "layer_remotes", {}).get(layer_id)
        if sw_sync is None or remote is None:
            return "동기화 사용 안 함"
        if remote.has_session():
            return f"● {remote.email or '로그인됨'}"
        return "○ 로그인 안 됨"

    def refresh_layer_selector(self):
        infos = {l["id"]: self.layer_account_text(l["id"]) for l in self.layers}
        self.layer_selector.set_data(self.layers, infos, ACTIVE_LAYER_ID)
        title = "SmartWorkManager - 주간 업무 관리"
        if len(self.layers) > 1:
            title += f"  [{self.layer_name(ACTIVE_LAYER_ID)}]"
        self.setWindowTitle(title)
        if hasattr(self, "sync_layer_label"):
            self._update_sync_ui()

    def open_layer_manager(self, add=False):
        LayerManagerDialog(self, focus_add=add, parent=self).exec()
        self.refresh_layer_selector()

    def switch_layer(self, layer_id):
        """화면에 보이는 레이어를 바꿉니다. (알림창은 선택한 레이어의 것만 보입니다)"""
        if layer_id == ACTIVE_LAYER_ID or self.layer_by_id(layer_id) is None:
            return
        if self._login_pending:
            QMessageBox.information(self, "레이어", "로그인 처리 중에는 레이어를 바꿀 수 없습니다. 잠시 뒤에 다시 시도해 주세요.")
            return
        if getattr(self, "openclaw_drawer", None) is not None and self.openclaw_drawer.is_busy:
            QMessageBox.information(self, "레이어", "OpenClaw AI 요청 처리 중에는 레이어를 바꿀 수 없습니다. 잠시 뒤에 다시 시도해 주세요.")
            return
        set_active_layer_id(layer_id)
        save_active_layer_id(layer_id)
        self.sync_remote = self.layer_remotes.get(layer_id)
        self._load_sync_options_into_widgets()
        self.sync_result_label.setText("")
        self.last_reminder_minute = None
        try:
            self.clear_task_form()
            self.clear_daily_form()
            self.refresh_category_widgets()
            if hasattr(self, "memo_search_edit"):
                self.memo_search_edit.clear()
        except Exception as exc:
            log_error(f"레이어 전환 중 입력칸 정리 오류: {type(exc).__name__}: {exc}")
        self.refresh_all()
        self.refresh_layer_selector()
        self._update_sync_ui()
        if getattr(self, "openclaw_drawer", None) is not None:
            self.openclaw_drawer.on_layer_switched()
        self.apply_layer_to_notifications()
        self.check_reminders_now(layer_id=layer_id, ensure=True)
        log_error(f"레이어 전환: {layer_id} ({self.layer_name(layer_id)})")

    def add_layer(self, name, parent=None):
        name = clean_layer_name(name)
        if not name:
            QMessageBox.information(parent or self, "레이어", "레이어 이름을 입력해 주세요.")
            return None
        if any(l["name"].lower() == name.lower() for l in self.layers):
            QMessageBox.information(parent or self, "레이어", f"'{name}' 이름의 레이어가 이미 있습니다.")
            return None
        if len(self.layers) >= MAX_LAYERS:
            QMessageBox.information(parent or self, "레이어", f"레이어는 최대 {MAX_LAYERS}개까지 만들 수 있습니다.")
            return None
        layer_id = uuid.uuid4().hex[:8]
        used = {l["color"].lower() for l in self.layers}
        color = next((c for c in LAYER_COLORS if c.lower() not in used), LAYER_COLORS[len(self.layers) % len(LAYER_COLORS)])
        try:
            self._prepare_layer_db(layer_id)
        except Exception as exc:
            log_error(f"레이어 만들기 오류: {type(exc).__name__}: {exc}")
            QMessageBox.warning(parent or self, "레이어", f"레이어를 만들지 못했습니다.\n{exc}")
            return None
        self.layers.append({"id": layer_id, "name": name, "color": color})
        save_layers(self.layers)
        self._ensure_layer_remote(layer_id)
        self.refresh_layer_selector()
        log_error(f"레이어 추가: {layer_id} ({name})")
        return layer_id

    def rename_layer(self, layer_id, name, parent=None):
        layer = self.layer_by_id(layer_id)
        name = clean_layer_name(name)
        if layer is None:
            return False
        if not name:
            return False
        if any(l["id"] != layer_id and l["name"].lower() == name.lower() for l in self.layers):
            QMessageBox.information(parent or self, "레이어", f"'{name}' 이름의 레이어가 이미 있습니다.")
            return False
        layer["name"] = name
        save_layers(self.layers)
        self.refresh_layer_selector()
        return True

    def recolor_layer(self, layer_id, color):
        layer = self.layer_by_id(layer_id)
        if layer is None or not _valid_color(color):
            return
        layer["color"] = color
        save_layers(self.layers)
        self.refresh_layer_selector()

    def delete_layer(self, layer_id, parent=None):
        layer = self.layer_by_id(layer_id)
        if layer is None or layer_id == DEFAULT_LAYER_ID:
            return False
        if layer_id in self.sync_busy_layers:
            QMessageBox.information(parent or self, "레이어", "이 레이어가 동기화 중입니다. 잠시 뒤에 다시 시도해 주세요.")
            return False
        answer = QMessageBox.question(
            parent or self, "레이어 삭제",
            f"'{layer['name']}' 레이어를 삭제할까요?\n\n"
            "· 이 PC의 레이어 데이터 파일은 지우지 않고, 이름을 바꿔 같은 폴더에 보관합니다.\n"
            "· 서버(계정)에 올라간 업무는 그대로 남아 있습니다.\n"
            "· 이 레이어의 알림은 더 이상 울리지 않습니다.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return False
        if layer_id == ACTIVE_LAYER_ID:
            self.switch_layer(DEFAULT_LAYER_ID)
            if ACTIVE_LAYER_ID == layer_id:
                return False   # 로그인 처리 중 등으로 이동하지 못함
        for toast in list(self.persistent_notifications):
            try:
                if getattr(toast, "layer_id", None) == layer_id:
                    toast.close()   # 기록은 보관 파일에 남도록 dismissed_by_user 는 켜지 않음
            except RuntimeError:
                continue
        remote = self.layer_remotes.pop(layer_id, None)
        if remote is not None and remote.has_session():
            remote.on_session = None   # 설정 파일을 다시 만들지 않게 하고, 서버 로그아웃만 조용히 시도
            threading.Thread(target=remote.sign_out, daemon=True).start()
        path = layer_db_path(layer_id)
        try:
            if os.path.exists(path):
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                os.replace(path, os.path.splitext(path)[0] + f"_removed_{stamp}.db")
        except OSError as exc:
            log_error(f"레이어 DB 보관 이동 실패({layer_id}): {exc}")
        remove_layer_sync_settings(layer_id)
        self.layers = [l for l in self.layers if l["id"] != layer_id]
        save_layers(self.layers)
        self.refresh_layer_selector()
        self.update_hub()
        log_error(f"레이어 삭제: {layer_id} ({layer['name']})")
        return True

    def _email_used_by_other_layer(self, layer_id, email):
        """같은 계정을 다른 레이어에서 이미 쓰고 있으면 그 레이어 이름을 돌려줍니다."""
        target = str(email or "").strip().lower()
        if not target:
            return ""
        for layer in self.layers:
            if layer["id"] == layer_id:
                continue
            remote = self.layer_remotes.get(layer["id"])
            if remote is not None and remote.has_session() and str(remote.email or "").lower() == target:
                return layer["name"]
        return ""

    # ---- 온라인 동기화 ----
    def _init_sync(self):
        self.sync_remote = None
        self.sync_busy_layers = set()          # 동기화/로그인 중인 레이어 id
        self.layer_remotes = {}                # 레이어 id → 그 레이어 계정의 서버 연결
        self.sync_last_ts_by_layer = {}
        self._login_pending = False
        if sw_sync is None:
            return
        for layer in self.layers:
            self._ensure_layer_remote(layer["id"])
        self.sync_remote = self.layer_remotes.get(ACTIVE_LAYER_ID)

    def _ensure_layer_remote(self, layer_id):
        if sw_sync is None:
            return None
        remote = self.layer_remotes.get(layer_id)
        if remote is None:
            saved = load_sync_settings(layer_id)
            session = saved.get("session") if isinstance(saved.get("session"), dict) else {}
            remote = sw_sync.ApiRemote(
                API_URL, session=session,
                on_session=lambda new_session, _lid=layer_id: update_sync_settings(layer_id=_lid, session=new_session))
            self.layer_remotes[layer_id] = remote
        return remote

    @property
    def sync_busy(self):
        return ACTIVE_LAYER_ID in self.sync_busy_layers

    def _sync_ready(self, layer_id=None):
        remote = self.layer_remotes.get(layer_id or ACTIVE_LAYER_ID)
        return sw_sync is not None and remote is not None and remote.has_session()

    def _build_sync_tab(self):
        saved = load_sync_settings()
        lay = QVBoxLayout(self.sync_tab)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        box = QGroupBox("온라인 동기화 계정")
        form = QVBoxLayout(box)
        form.setSpacing(10)
        self.sync_layer_label = QLabel()
        self.sync_layer_label.setWordWrap(True)
        form.addWidget(self.sync_layer_label)
        self.sync_status_label = QLabel()
        self.sync_status_label.setWordWrap(True)
        form.addWidget(self.sync_status_label)

        self._sync_stacked = False
        login_box = QBoxLayout(QBoxLayout.LeftToRight)
        login_box.setSpacing(8)
        self._sync_login_box = login_box

        fields_wrap = QWidget()
        fields_wrap.setObjectName("plain")
        fields_row = QHBoxLayout(fields_wrap)
        fields_row.setContentsMargins(0, 0, 0, 0)
        fields_row.setSpacing(8)
        self.sync_email_edit = QLineEdit(str(saved.get("email", "")))
        self.sync_email_edit.setPlaceholderText("이메일")
        self.sync_password_edit = QLineEdit()
        self.sync_password_edit.setPlaceholderText("비밀번호")
        self.sync_password_edit.setEchoMode(QLineEdit.Password)
        fields_row.addWidget(self.sync_email_edit, 3)
        fields_row.addWidget(self.sync_password_edit, 2)

        btns_wrap = QWidget()
        btns_wrap.setObjectName("plain")
        btns_row = QHBoxLayout(btns_wrap)
        btns_row.setContentsMargins(0, 0, 0, 0)
        btns_row.setSpacing(8)
        self.sync_login_btn = QPushButton("로그인")
        self.sync_login_btn.setObjectName("primary")
        self.sync_login_btn.setAutoDefault(False)
        self.sync_register_btn = QPushButton("회원가입")
        self.sync_register_btn.setAutoDefault(False)
        self.sync_logout_btn = QPushButton("로그아웃")
        self.sync_logout_btn.setAutoDefault(False)
        btns_row.addWidget(self.sync_login_btn)
        btns_row.addWidget(self.sync_register_btn)
        btns_row.addWidget(self.sync_logout_btn)
        btns_row.addStretch(1)

        login_box.addWidget(fields_wrap, 1)
        login_box.addWidget(btns_wrap, 0)
        form.addLayout(login_box)

        option_row = QHBoxLayout()
        option_row.setSpacing(10)
        self.sync_auto_check = QCheckBox("자동으로 동기화")
        self.sync_auto_check.setChecked(bool(saved.get("auto", True)))
        self.sync_interval_spin = QSpinBox()
        self.sync_interval_spin.setRange(1, 60)
        self.sync_interval_spin.setSuffix(" 분마다")
        try:
            self.sync_interval_spin.setValue(int(saved.get("interval", 5)))
        except (TypeError, ValueError):
            self.sync_interval_spin.setValue(5)
        self.sync_now_btn = QPushButton("지금 동기화")
        self.sync_now_btn.setAutoDefault(False)
        option_row.addWidget(self.sync_auto_check)
        option_row.addWidget(self.sync_interval_spin)
        option_row.addStretch(1)
        option_row.addWidget(self.sync_now_btn)
        form.addLayout(option_row)

        self.sync_result_label = QLabel("")
        self.sync_result_label.setWordWrap(True)
        form.addWidget(self.sync_result_label)
        lay.addWidget(box)

        info = QLabel(
            "· 이 PC의 업무는 항상 이 PC에 먼저 저장되므로 인터넷이 끊겨도 알림은 그대로 동작합니다.\n"
            "· 로그인하면 이 PC에서 바꾼 업무는 서버로 올라가고, 웹(index.html)이나 다른 기기에서 바꾼 내용은 내려받습니다.\n"
            "· 같은 업무를 양쪽에서 동시에 고치면 이 PC의 변경이 우선합니다.\n"
            "· 처음 쓰는 이메일이면 [회원가입]을 누르세요. (비밀번호는 8자 이상)")
        info.setWordWrap(True)
        info.setObjectName("hintLabel")
        lay.addWidget(info)
        lay.addStretch(1)

        self.sync_login_btn.clicked.connect(self.sync_login)
        self.sync_password_edit.returnPressed.connect(self.sync_login)
        self.sync_email_edit.returnPressed.connect(self.sync_login)
        self.sync_register_btn.clicked.connect(lambda: self.sync_login(register=True))
        self.sync_logout_btn.clicked.connect(self.sync_logout)
        self.sync_now_btn.clicked.connect(lambda: self.start_sync(manual=True))
        self.sync_auto_check.toggled.connect(self._save_sync_options)
        self.sync_interval_spin.valueChanged.connect(self._save_sync_options)
        self.sync_finished.connect(self._on_sync_finished)
        self._update_sync_ui()

    def _save_sync_options(self, *_args):
        update_sync_settings(auto=self.sync_auto_check.isChecked(), interval=self.sync_interval_spin.value())

    def _load_sync_options_into_widgets(self):
        """레이어를 바꿨을 때 그 레이어의 이메일 / 자동 동기화 설정을 입력칸에 채웁니다."""
        saved = load_sync_settings()
        widgets = (self.sync_auto_check, self.sync_interval_spin)
        for w in widgets:
            w.blockSignals(True)
        try:
            self.sync_auto_check.setChecked(bool(saved.get("auto", True)))
            try:
                self.sync_interval_spin.setValue(int(saved.get("interval", 5)))
            except (TypeError, ValueError):
                self.sync_interval_spin.setValue(5)
        finally:
            for w in widgets:
                w.blockSignals(False)
        self.sync_email_edit.setText(str(saved.get("email", "")))
        self.sync_password_edit.clear()

    def _update_sync_ui(self):
        layer_name = self.layer_name(ACTIVE_LAYER_ID) or DEFAULT_LAYER_NAME
        if hasattr(self, "sync_layer_label"):
            self.sync_layer_label.setText(
                f"현재 레이어: {layer_name} · 이 로그인과 동기화는 이 레이어에만 적용됩니다. "
                "다른 레이어는 왼쪽 위 선택 상자에서 바꿔 각각 다른 계정으로 로그인할 수 있습니다.")
        if sw_sync is None:
            self.sync_status_label.setText("smartwork_sync.py 파일을 이 프로그램과 같은 폴더에 넣은 뒤 다시 실행해 주세요.")
            for w in (self.sync_email_edit, self.sync_password_edit, self.sync_login_btn, self.sync_register_btn, self.sync_logout_btn,
                      self.sync_now_btn, self.sync_auto_check, self.sync_interval_spin):
                w.setEnabled(False)
            return
        logged = self.sync_remote.has_session()
        busy = self.sync_busy
        if logged:
            self.sync_status_label.setText(f"● [{layer_name}] 로그인됨: {self.sync_remote.email or '(이메일 확인 중)'}")
        else:
            self.sync_status_label.setText(f"○ [{layer_name}] 로그인되지 않음 - 이메일과 비밀번호로 로그인하면 이 레이어의 동기화가 시작됩니다.")
        self.sync_email_edit.setEnabled(not logged and not busy)
        self.sync_password_edit.setEnabled(not logged and not busy)
        self.sync_login_btn.setEnabled(not logged and not busy)
        self.sync_register_btn.setEnabled(not logged and not busy)
        self.sync_logout_btn.setEnabled(logged and not busy)
        self.sync_now_btn.setEnabled(logged and not busy)
        self.sync_auto_check.setEnabled(True)
        self.sync_interval_spin.setEnabled(True)
        if getattr(self, "openclaw_drawer", None) is not None:
            self.openclaw_drawer.refresh_account_state()

    def _start_sync_timers(self):
        self.sync_timer = QTimer(self)
        self.sync_timer.timeout.connect(self._sync_tick)
        self.sync_timer.start(30000)   # 30초마다 '올릴 변경이 있는지 / 주기가 됐는지' 확인 (모든 레이어)
        if sw_sync is not None:
            QTimer.singleShot(4000, self._sync_on_startup)
        QTimer.singleShot(8000, self.check_for_update)   # 켜진 뒤 조용히 새 버전 확인

    def _sync_on_startup(self):
        for layer in list(self.layers):
            lid = layer["id"]
            if self._sync_ready(lid) and load_sync_settings(lid).get("auto", True):
                self.start_sync(layer_id=lid)

    def _sync_tick(self):
        if sw_sync is None:
            return
        for layer in list(self.layers):
            lid = layer["id"]
            if lid in self.sync_busy_layers or not self._sync_ready(lid):
                continue
            options = load_sync_settings(lid)
            if not options.get("auto", True):
                continue
            pending = False
            try:
                with layer_context(lid), db_session() as con:
                    pending = sw_sync.has_pending_changes(con)
            except Exception as exc:
                log_error(f"동기화 대기 변경 확인 오류({lid}): {type(exc).__name__}: {exc}")
            try:
                interval = max(1, int(options.get("interval", 5)))
            except (TypeError, ValueError):
                interval = 5
            due = time.time() - self.sync_last_ts_by_layer.get(lid, 0.0) >= interval * 60
            if pending or due:
                self.start_sync(layer_id=lid)

    def start_sync(self, manual=False, layer_id=None):
        lid = layer_id or ACTIVE_LAYER_ID
        if lid in self.sync_busy_layers or not self._sync_ready(lid):
            return
        self.sync_busy_layers.add(lid)
        self.sync_last_ts_by_layer[lid] = time.time()
        if lid == ACTIVE_LAYER_ID:
            self.sync_result_label.setText("동기화 중...")
            self._update_sync_ui()
        remote = self.layer_remotes[lid]
        db_path = layer_db_path(lid)   # 스레드는 화면의 레이어 전환과 상관없이 이 레이어의 DB 만 씁니다

        def work():
            try:
                stats = sw_sync.SyncEngine(lambda: connect_db_at(db_path), remote, log=log_error,
                                           stage_files_dir=STAGE_FILES_DIR).sync()
                result = {"kind": "sync", "ok": True, "manual": manual, "layer": lid,
                          "pulled": stats.get("pulled", 0), "pushed": stats.get("pushed", 0)}
            except sw_sync.SyncAuthError as exc:
                result = {"kind": "sync", "ok": False, "auth": True, "manual": manual, "layer": lid, "message": str(exc)}
            except Exception as exc:
                log_error(f"동기화 오류({lid}): {type(exc).__name__}: {exc}")
                result = {"kind": "sync", "ok": False, "auth": False, "manual": manual, "layer": lid, "message": str(exc)}
            self.sync_finished.emit(result)

        threading.Thread(target=work, daemon=True).start()

    def sync_login(self, register=False):
        if self.sync_busy or sw_sync is None or self.sync_remote is None or self.sync_remote.has_session():
            return
        email = self.sync_email_edit.text().strip()
        password = self.sync_password_edit.text()
        if not email or not password:
            QMessageBox.information(self, "온라인 동기화", "이메일과 비밀번호를 모두 입력해 주세요.")
            return
        lid = ACTIVE_LAYER_ID
        self.sync_busy_layers.add(lid)
        self._login_pending = True
        self.sync_result_label.setText("회원가입 중..." if register else "로그인 중...")
        self._update_sync_ui()
        remote = self.sync_remote

        def work():
            try:
                if register:
                    remote.sign_up(email, password)
                else:
                    remote.sign_in(email, password)
                result = {"kind": "login", "ok": True, "email": email, "layer": lid}
            except sw_sync.SyncError as exc:
                result = {"kind": "login", "ok": False, "message": str(exc), "layer": lid}
            except Exception as exc:
                log_error(f"로그인 오류: {type(exc).__name__}: {exc}")
                result = {"kind": "login", "ok": False, "message": str(exc), "layer": lid}
            self.sync_finished.emit(result)

        threading.Thread(target=work, daemon=True).start()

    def sync_logout(self):
        if self.sync_busy or sw_sync is None:
            return
        self.sync_remote.sign_out()
        self.sync_result_label.setText("로그아웃했습니다. 이 PC의 업무는 그대로 남아 있습니다.")
        self._update_sync_ui()
        self.refresh_layer_selector()

    def _backup_db_file(self, tag=""):
        """계정 전환 전에 현재 DB를 통째로 백업합니다. 백업 파일 경로를 돌려줍니다."""
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe = "".join(ch for ch in tag if ch.isalnum() or ch in "-_@.")[:40]
        path = os.path.join(APP_DIR, f"smartwork_backup_{stamp}{('_' + safe) if safe else ''}.db")
        src = connect_db()
        try:
            dst = sqlite3.connect(path)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        return path

    def _confirm_account_switch(self):
        """계정 전환 처리. 어떤 오류가 나도 조용히 넘어가지 않고 알려 준 뒤 로그아웃합니다."""
        try:
            if not hasattr(sw_sync, "wipe_local_data"):
                raise RuntimeError("smartwork_sync.py 가 예전 버전입니다. 새 smartwork_sync.py 로 교체해 주세요.")
            return self._confirm_account_switch_impl()
        except Exception as exc:
            log_error(f"계정 전환 오류: {type(exc).__name__}: {exc}")
            try:
                self.sync_remote.sign_out()
            except Exception:
                pass
            QMessageBox.warning(self, "계정 전환 실패",
                                f"계정 전환을 처리하지 못해 로그아웃했습니다. 데이터는 바뀌지 않았습니다.\n\n{exc}")
            return False

    def _confirm_account_switch_impl(self):
        """이 PC가 다른 계정과 동기화되어 있던 경우, 데이터가 섞이지 않게 처리 방법을 고르게 합니다."""
        try:
            with db_session() as con:
                owner = sw_sync.meta_get(con, "sync_user")
        except Exception as exc:
            log_error(f"동기화 계정 확인 오류: {type(exc).__name__}: {exc}")
            return True
        if not owner or owner == self.sync_remote.user_id:
            return True

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("다른 계정으로 로그인")
        box.setText("이 PC의 업무는 다른 계정과 동기화되어 있던 데이터입니다.")
        box.setInformativeText(
            "[새 계정 데이터만 사용] (권장)\n"
            "  이 PC의 기존 업무를 지우고, 새 계정의 업무만 서버에서 불러옵니다.\n"
            "  지우기 전에 DB 파일을 자동으로 백업합니다.\n\n"
            "[합치기]\n"
            "  이 PC의 기존 업무를 새 계정에 올려 두 계정의 업무가 섞입니다.")
        clean_btn = box.addButton("새 계정 데이터만 사용", QMessageBox.AcceptRole)
        merge_btn = box.addButton("합치기", QMessageBox.DestructiveRole)
        cancel_btn = box.addButton("취소", QMessageBox.RejectRole)
        box.setDefaultButton(clean_btn)
        box.exec()
        clicked = box.clickedButton()

        if clicked == clean_btn:
            try:
                backup_path = self._backup_db_file("prev_account")
            except Exception as exc:
                log_error(f"계정 전환 전 백업 실패: {type(exc).__name__}: {exc}")
                QMessageBox.warning(self, "백업 실패",
                                    f"백업에 실패해서 계정 전환을 취소했습니다.\n{exc}")
                self.sync_remote.sign_out()
                return False
            with db_session() as con:
                sw_sync.wipe_local_data(con)
            log_error(f"계정 전환: 이 PC 데이터 초기화 (백업: {backup_path})")
            self.last_reminder_minute = None
            self.refresh_all()
            self.sync_result_label.setText("이전 계정 데이터를 비웠습니다. 새 계정의 업무를 불러옵니다...")
            return True
        if clicked == merge_btn:
            with db_session() as con:
                sw_sync.reset_for_new_account(con)
            return True
        self.sync_remote.sign_out()
        return False

    def _on_sync_finished(self, result):
        lid = result.get("layer") or ACTIVE_LAYER_ID
        self.sync_busy_layers.discard(lid)
        active = lid == ACTIVE_LAYER_ID
        if result.get("kind") == "login":
            self._login_pending = False
            self.sync_password_edit.clear()
            if result.get("ok"):
                email = result.get("email", "")
                other = self._email_used_by_other_layer(lid, email)
                if other:
                    # 같은 계정을 두 레이어에 쓰면 두 레이어의 업무가 서버에서 섞이므로 막습니다.
                    self.sync_remote.sign_out()
                    self.sync_result_label.setText("로그인을 취소했습니다.")
                    QMessageBox.warning(self, "이미 사용 중인 계정",
                                        f"이 계정({email})은 '{other}' 레이어에서 이미 쓰고 있습니다.\n"
                                        "레이어마다 서로 다른 계정으로 로그인해 주세요.")
                    self._update_sync_ui()
                    self.refresh_layer_selector()
                    return
                update_sync_settings(layer_id=lid, email=email)
                if self._confirm_account_switch():
                    self._update_sync_ui()
                    self.refresh_layer_selector()
                    self.start_sync(manual=True, layer_id=lid)
                    return
                self.sync_result_label.setText("로그인을 취소했습니다.")
            else:
                message = result.get("message") or "로그인하지 못했습니다."
                self.sync_result_label.setText(f"로그인 실패: {message}")
                QMessageBox.warning(self, "로그인 실패", message)
            self._update_sync_ui()
            self.refresh_layer_selector()
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        if result.get("ok"):
            pulled, pushed = result.get("pulled", 0), result.get("pushed", 0)
            if active:
                self.sync_result_label.setText(f"마지막 동기화 {stamp} · 서버에서 {pulled}건 받음, 서버로 {pushed}건 올림")
            if pulled:
                self.compact_day_order(target_date=date.today(), layer_id=lid)
                if active:
                    self.refresh_all()   # 웹 등에서 바뀐 내용을 화면과 알림에 바로 반영
                self.refresh_stage_toasts(lid)   # 웹에서 바뀐 단계/완료를 떠 있는 단계 알림창에도 반영
                self.check_reminders_now(layer_id=lid, ensure=True)
        else:
            message = result.get("message") or "동기화에 실패했습니다."
            if active:
                self.sync_result_label.setText(f"동기화 실패 ({stamp}): {message}")
            if result.get("manual") or result.get("auth"):
                prefix = "" if active else f"[{self.layer_name(lid)}] "
                QMessageBox.warning(self, "온라인 동기화", prefix + message)
        self._update_sync_ui()
        if not result.get("ok"):
            self.refresh_layer_selector()

    def go_page(self, index):
        self.stack.setCurrentIndex(index)
        nav_index = NAV_PAGES.index(index)
        self.page_title.setText(NAV_ITEMS[nav_index][1])
        self.nav_buttons[nav_index].setChecked(True)
        if index == PAGE_CALENDAR:
            QTimer.singleShot(0, self._update_calendar_layout)
        elif index == PAGE_TODAY:
            QTimer.singleShot(0, self._update_dashboard_layout)
        elif index == PAGE_TASKS:
            QTimer.singleShot(0, self._update_responsive_cards)
        elif index == PAGE_SYNC:
            QTimer.singleShot(0, self._update_sync_layout)
        if index == PAGE_STAGE_TASKS:
            self.stage_tabs.setCurrentIndex(0)
            self._update_responsive_cards()
            self.refresh_stage_tasks()
        if index == PAGE_SEARCH:
            self._update_search_layout()
            self.refresh_search()
            self.search_edit.setFocus()
            self.search_edit.selectAll()
        if index == PAGE_MEMO:
            self.refresh_memos()
            QTimer.singleShot(0, self.memo_search_edit.setFocus)

    # ---- 분류 선택 목록 ----
    def _make_category_row(self, title_edit, combo):
        """'업무명 + 분류 선택 상자 + 분류 관리 버튼' 한 줄을 만듭니다."""
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(title_edit, 3)
        row.addWidget(combo, 1)
        manage = QPushButton("분류 관리")
        manage.setToolTip("분류 선택 목록에 나올 항목을 직접 추가 / 이름 변경 / 삭제합니다.")
        manage.setCursor(Qt.PointingHandCursor)
        manage.setAutoDefault(False)
        manage.clicked.connect(lambda _=False: self.open_category_manager())
        row.addWidget(manage)
        return row

    def open_category_manager(self):
        CategoryManagerDialog(on_changed=self.on_categories_changed, parent=self).exec()

    def on_categories_changed(self):
        self.refresh_category_widgets()
        self.refresh_all()   # 이름 변경이 표에도 바로 보이게 함

    def refresh_category_widgets(self):
        self.daily_category_combo.reload()
        self.category_combo.reload()


    # ---------------- 단계별 업무 설정 ----------------
    # ---------------- 단계별 업무 (당일 업무와 별개 · 별도 알림창) ----------------
    def _build_stage_tasks_page(self):
        root = QVBoxLayout(self.stage_tasks_tab)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.stage_task_info = QLabel("")
        self.stage_task_info.setStyleSheet("font-size: 10pt; color: #bdbdbd;")
        top.addWidget(self.stage_task_info, 1)
        self.stage_task_filter = QComboBox()
        self.stage_task_filter.addItem("진행 중", "active")
        self.stage_task_filter.addItem("전체 완료", "done")
        self.stage_task_filter.addItem("전체 보기", "all")
        top.addWidget(self.stage_task_filter)
        add_btn = QPushButton("＋  단계별 업무 등록")
        add_btn.setObjectName("primary")
        add_btn.clicked.connect(lambda _=False: self.open_stage_task_dialog())
        top.addWidget(add_btn)
        root.addLayout(top)
        self._stage_card_compact = False
        self._tasks_card_compact = False
        self.stage_task_cards = CardList()
        root.addWidget(self.stage_task_cards, 1)
        self.stage_task_filter.currentIndexChanged.connect(lambda _=0: self.refresh_stage_tasks())
        self.refresh_stage_tasks()

    def refresh_stage_tasks(self):
        if not hasattr(self, "stage_task_cards"):
            return
        view = self.stage_task_filter.currentData() or "active"
        try:
            with db_session() as con:
                rows = [dict(r) for r in stage_task_list(con)]
        except Exception as exc:
            log_error(f"단계별 업무 목록 오류: {type(exc).__name__}: {exc}")
            return
        active = sum(1 for r in rows if not r["task_completed"])
        shown = [r for r in rows if view == "all"
                 or (view == "active" and not r["task_completed"])
                 or (view == "done" and r["task_completed"])]
        self.stage_task_info.setText(
            f"진행 중 {active}건 · 전체 완료 {len(rows) - active}건" if rows else "등록된 단계별 업무가 없습니다.")
        compact = getattr(self, "_stage_card_compact", False)
        cards = [(str(r["id"]), StageTaskCard(
            r, on_toast=self.open_stage_toast, on_edit=self.open_stage_task_dialog,
            on_delete=self.delete_stage_task, on_done=self.toggle_stage_task_done,
            compact=compact)) for r in shown]
        self.stage_task_cards.set_cards(
            cards, "등록된 단계별 업무가 없습니다.\n오른쪽 위 [단계별 업무 등록]으로 추가해 보세요."
            if not rows else "이 보기에 해당하는 업무가 없습니다.")

    def open_stage_task_dialog(self, task_id=None):
        task = None
        if task_id:
            with db_session() as con:
                task = stage_task_load(con, task_id)
            if task is None:
                return
        dlg = StageTaskDialog(self, task)
        accepted = dlg.exec() == QDialog.Accepted
        self._stage_refresh_templates()      # 창 안에서 저장한 템플릿이 '단계별 업무 설정'에도 보이게
        if not accepted:
            return
        fields, stages = dlg.values()
        with db_session() as con:
            saved_id = stage_task_save(con, task_id, fields, stages)
            saved = stage_task_load(con, saved_id)
        self._stage_after_change(saved_id, current_layer_id(), saved)
        self.check_reminders_now(layer_id=current_layer_id())
        QMessageBox.information(self, "저장 완료",
                                "단계별 업무를 수정했습니다." if task_id else
                                "단계별 업무를 등록했습니다. 알림 시간이 되면 단계 알림창이 뜹니다.")

    def toggle_stage_task_done(self, task_id, done):
        with db_session() as con:
            stage_task_set_done(con, task_id, done)
            task = stage_task_load(con, task_id)
        self._stage_after_change(task_id, current_layer_id(), task)
        if not done:
            self.check_reminders_now(layer_id=current_layer_id())

    def delete_stage_task(self, task_id):
        if QMessageBox.question(self, "삭제 확인", "이 단계별 업무와 모든 단계·메모를 삭제할까요?") != QMessageBox.Yes:
            return
        toast = self._stage_toast_for(task_id, current_layer_id())
        with db_session() as con:
            stage_task_delete(con, task_id)
        if toast is not None:
            toast.dismissed_by_user = True
            toast.close()
        self.refresh_stage_tasks()

    def open_stage_toast(self, task_id):
        """목록의 [알림창 열기]: 닫아 둔 단계 알림창도 다시 띄웁니다."""
        self.show_stage_notification(task_id)
        toast = self._stage_toast_for(task_id, current_layer_id())
        if toast is not None:
            toast.show()
            force_topmost(toast)

    # ---- 단계 알림창 관리 ----
    @staticmethod
    def _stage_toast_alive(toast):
        try:
            toast.isVisible()
            return True
        except RuntimeError:
            return False

    def _stage_toast_for(self, task_id, layer_id):
        for toast in self.stage_notifications:
            try:
                if toast.task_id == str(task_id) and toast.layer_id == layer_id:
                    return toast
            except RuntimeError:
                continue
        return None

    def check_stage_task_reminders(self, now):
        """당일 업무와 같은 규칙으로 단계별 업무 알림 시각을 확인합니다. (업무 전체 완료 시 멈춤)"""
        with db_session() as con:
            due = stage_due_reminders(con, now)
        for task_id in due:
            log_error(f"단계업무 알림 대상: id={task_id}")
            self.show_stage_notification(task_id)

    def show_stage_notification(self, task_id):
        """단계 알림창을 띄웁니다. 이미 떠 있으면 내용만 새로 고칩니다."""
        try:
            lid = current_layer_id()
            with db_session() as con:
                task = stage_task_load(con, task_id)
                if task is None:
                    return
                stage_active_ensure(con, task_id)
                index = stage_active_index(con, task_id)
            toast = self._stage_toast_for(task_id, lid)
            if toast is not None:
                toast.set_task(task)
                if lid == ACTIVE_LAYER_ID and not toast.isVisible():
                    toast.show()
                    self.reposition_stage_notifications()
                return
            self._create_stage_toast(task, lid, index)
            self.reposition_stage_notifications()
        except Exception as exc:
            log_error(f"단계 알림창 생성 오류: {type(exc).__name__}: {exc}")

    def _create_stage_toast(self, task, lid, index):
        task_id = str(task["id"])
        toast = StageNotification(
            task, index=index,
            on_toggle_stage=lambda stage_id, done: self.stage_toast_toggle_stage(task_id, stage_id, done, lid),
            on_toggle_task=lambda done: self.stage_toast_toggle_task(task_id, done, lid),
            on_toggle_sub=lambda sub_id, done: self.stage_toast_toggle_sub(task_id, sub_id, done, lid),
            on_closed=self.stage_toast_closed,
            on_open=lambda: self.open_from_stage_notification(task_id, lid),
            on_moved=self.stage_toast_moved,
            on_index=self.stage_toast_index)
        toast.layer_id = lid
        self.stage_notifications.append(toast)
        if lid != ACTIVE_LAYER_ID:
            toast.layer_hidden = True      # 다른 레이어의 알림은 그 레이어를 선택했을 때 보입니다
        else:
            toast.show()
        return toast

    def refresh_stage_toasts(self, lid):
        """동기화로 단계별 업무가 바뀌었을 때 떠 있는 단계 알림창을 새 내용으로 고치거나(삭제/전체 완료 시) 닫습니다."""
        try:
            for toast in list(self.stage_notifications):
                try:
                    if toast.layer_id != lid:
                        continue
                    task_id = toast.task_id
                except RuntimeError:
                    continue
                with layer_context(lid), db_session() as con:
                    task = stage_task_load(con, task_id)
                if task is None or task.get("task_completed"):
                    toast.dismissed_by_user = True
                    toast.close()
                else:
                    toast.set_task(task)
            if lid == ACTIVE_LAYER_ID:
                self.refresh_stage_tasks()
        except Exception as exc:
            log_error(f"단계 알림창 새로고침 오류: {type(exc).__name__}: {exc}")

    def _stage_after_change(self, task_id, lid, task):
        toast = self._stage_toast_for(task_id, lid)
        if toast is not None and task is not None:
            toast.set_task(task)
        if lid == ACTIVE_LAYER_ID:
            self.refresh_stage_tasks()

    def stage_toast_toggle_stage(self, task_id, stage_id, done, lid):
        with layer_context(lid), db_session() as con:
            stage_set_completed(con, stage_id, done)
            task = stage_task_load(con, task_id)
        self._stage_after_change(task_id, lid, task)

    def stage_toast_toggle_sub(self, task_id, sub_id, done, lid):
        with layer_context(lid), db_session() as con:
            stage_sub_set_completed(con, sub_id, done)
            task = stage_task_load(con, task_id)
        self._stage_after_change(task_id, lid, task)

    def stage_toast_toggle_task(self, task_id, done, lid):
        with layer_context(lid), db_session() as con:
            stage_task_set_done(con, task_id, done)
            task = stage_task_load(con, task_id)
        self._stage_after_change(task_id, lid, task)

    def stage_toast_closed(self, toast):
        if toast in self.stage_notifications:
            self.stage_notifications.remove(toast)
        if getattr(toast, "dismissed_by_user", False):     # × 로 직접 닫으면 재실행 때 다시 뜨지 않게 기록 삭제
            try:
                with layer_context(toast.layer_id), db_session() as con:
                    stage_active_delete(con, toast.task_id)
            except Exception as exc:
                log_error(f"단계 알림창 기록 삭제 오류: {type(exc).__name__}: {exc}")
        self.reposition_stage_notifications()

    def stage_toast_moved(self, toast):
        with layer_context(toast.layer_id), db_session() as con:
            stage_active_set_pos(con, toast.task_id, int(toast.x()), int(toast.y()))

    def stage_toast_index(self, toast, index):
        with layer_context(toast.layer_id), db_session() as con:
            stage_active_set_index(con, toast.task_id, index)

    def open_from_stage_notification(self, task_id, lid):
        """단계 알림창 제목 줄을 더블클릭하면 해당 레이어의 '단계별 업무' 화면을 엽니다."""
        if lid and lid != ACTIVE_LAYER_ID:
            self.switch_layer(lid)
        self.go_page(PAGE_STAGE_TASKS)
        self.show_window()
        self.stage_task_cards.pick(str(task_id))

    def reposition_stage_notifications(self):
        """새 단계 알림창은 일반 알림 줄의 왼쪽에 아래에서 위로 쌓습니다. 직접 옮긴 알림창은 그 자리에 둡니다."""
        try:
            area = self._hub_area()
            if area is None:
                return
            toasts = []
            for toast in self.stage_notifications:
                try:
                    if toast.isVisible() and not toast.user_moved:
                        toasts.append(toast)
                except RuntimeError:
                    continue
            x = max(area.left() + 8, area.right() - 24 - 350 - 14 - STAGE_TOAST_WIDTH)
            y_bottom = area.bottom() - 70
            for toast in toasts:
                y = max(area.top() + 8, y_bottom - toast.height())
                toast.move(x, y)
                y_bottom = y - STAGE_TOAST_GAP
        except Exception as exc:
            log_error(f"단계 알림창 배치 오류: {type(exc).__name__}: {exc}")

    def apply_layer_to_stage_notifications(self):
        for toast in list(self.stage_notifications):
            try:
                if toast.layer_id == ACTIVE_LAYER_ID:
                    toast.layer_hidden = False
                    if not toast.isVisible():
                        toast.show()
                else:
                    toast.layer_hidden = True
                    toast.hide()
            except RuntimeError:
                continue
        self.reposition_stage_notifications()

    def restore_stage_notifications(self):
        """프로그램을 다시 실행했을 때, 닫지 않은 단계 알림창을 모든 레이어에서 그대로(보던 단계 위치까지) 다시 띄웁니다."""
        area = QApplication.primaryScreen().availableGeometry() if QApplication.primaryScreen() else None
        for layer in list(self.layers):
            lid = layer["id"]
            items = []
            try:
                with layer_context(lid), db_session() as con:
                    for r in stage_active_load(con):
                        task = stage_task_load(con, r["stage_task_id"])
                        if task is None:     # 삭제된 업무의 알림은 복원하지 않음
                            stage_active_delete(con, r["stage_task_id"])
                            continue
                        items.append((dict(r), task))
            except Exception as exc:
                log_error(f"단계 알림창 복원 목록 오류({lid}): {type(exc).__name__}: {exc}")
                continue
            for r, task in items:
                try:
                    toast = self._create_stage_toast(task, lid, int(r["current_index"] or 0))
                    if r["pos_x"] is not None and r["pos_y"] is not None:
                        x, y = int(r["pos_x"]), int(r["pos_y"])
                        if area is not None:
                            x = max(area.left(), min(x, area.right() - toast.width()))
                            y = max(area.top(), min(y, area.bottom() - toast.height()))
                        toast.move(x, y)
                        toast.user_moved = True
                except Exception as exc:
                    log_error(f"단계 알림창 복원 오류({lid}): {type(exc).__name__}: {exc}")
        self.reposition_stage_notifications()

    def _build_stages_page(self):
        root = QVBoxLayout(self.stages_tab)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        intro = QLabel("업무 카테고리별 진행 절차를 설정합니다. 템플릿 변경은 새로 적용하는 업무부터 반영됩니다.")
        intro.setWordWrap(True)
        intro.setObjectName("panelSub")
        root.addWidget(intro)

        row = QHBoxLayout()
        self.stage_category = QComboBox()
        self.stage_category.setEditable(True)
        self.stage_category.setPlaceholderText("카테고리 이름")
        self.stage_template_name = QLineEdit()
        self.stage_template_name.setPlaceholderText("단계 템플릿 이름 (예: 공사 업무)")
        row.addWidget(QLabel("카테고리"))
        row.addWidget(self.stage_category, 1)
        row.addWidget(self.stage_template_name, 2)
        root.addLayout(row)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.stage_add_btn = QPushButton("＋ 단계 추가")
        self.stage_remove_btn = QPushButton("－ 선택 삭제")
        self.stage_up_btn = QPushButton("↑ 올리기")
        self.stage_down_btn = QPushButton("↓ 내리기")
        self.stage_save_btn = QPushButton("템플릿 저장")
        self.stage_load_btn = QPushButton("불러오기")
        stage_btn_style = "QPushButton { padding: 6px 10px; font-size: 9pt; }"
        for b in (self.stage_add_btn, self.stage_remove_btn, self.stage_up_btn,
                  self.stage_down_btn, self.stage_load_btn, self.stage_save_btn):
            b.setStyleSheet(stage_btn_style)
            buttons.addWidget(b)
        root.addLayout(buttons)

        self.stage_list = QListWidget()
        self.stage_list.setAlternatingRowColors(True)
        self.stage_list.setDragDropMode(QAbstractItemView.InternalMove)
        root.addWidget(self.stage_list, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        self.stage_template_combo = QComboBox()
        self.stage_template_combo.setMinimumWidth(140)
        self.stage_new_template_btn = QPushButton("새 템플릿")
        self.stage_delete_template_btn = QPushButton("템플릿 삭제")
        self.stage_refresh_btn = QPushButton("새로고침")
        for b in (self.stage_new_template_btn, self.stage_delete_template_btn, self.stage_refresh_btn):
            b.setStyleSheet(stage_btn_style)
        bottom.addWidget(QLabel("저장된 템플릿"))
        bottom.addWidget(self.stage_template_combo, 1)
        bottom.addWidget(self.stage_new_template_btn)
        bottom.addWidget(self.stage_delete_template_btn)
        bottom.addWidget(self.stage_refresh_btn)
        root.addLayout(bottom)

        self.stage_add_btn.clicked.connect(self._stage_add_item)
        self.stage_remove_btn.clicked.connect(self._stage_remove_item)
        self.stage_up_btn.clicked.connect(lambda: self._stage_move_item(-1))
        self.stage_down_btn.clicked.connect(lambda: self._stage_move_item(1))
        self.stage_save_btn.clicked.connect(self._stage_save_template)
        self.stage_load_btn.clicked.connect(self._stage_load_template)
        self.stage_new_template_btn.clicked.connect(self._stage_new_template)
        self.stage_delete_template_btn.clicked.connect(self._stage_delete_template)
        self.stage_refresh_btn.clicked.connect(self._stage_refresh_templates)
        self._stage_refresh_templates()

    def _stage_refresh_templates(self):
        selected_id = self.stage_template_combo.currentData() if hasattr(self, "stage_template_combo") else None
        self.stage_template_combo.clear()
        with db_session() as con:
            rows = con.execute("SELECT id, category, name FROM stage_templates WHERE active=1 ORDER BY category, sort_order, name").fetchall()
            cats = con.execute("SELECT DISTINCT category FROM stage_templates WHERE active=1 ORDER BY category").fetchall()
        current = self.stage_category.currentText()
        self.stage_category.clear()
        self.stage_category.addItems([r["category"] for r in cats])
        if current:
            self.stage_category.setCurrentText(current)
        for r in rows:
            self.stage_template_combo.addItem(f'{r["category"]} · {r["name"]}', r["id"])
        if selected_id:
            index = self.stage_template_combo.findData(selected_id)
            if index >= 0:
                self.stage_template_combo.setCurrentIndex(index)

    def _stage_new_template(self):
        self.stage_template_combo.setCurrentIndex(0)
        self.stage_category.setCurrentIndex(-1)
        self.stage_category.setEditText("")
        self.stage_template_name.clear()
        self.stage_list.clear()

    def _stage_delete_template(self):
        template_id = self.stage_template_combo.currentData()
        if not template_id:
            QMessageBox.information(self, "단계 템플릿", "삭제할 템플릿을 선택해 주세요.")
            return
        answer = QMessageBox.question(
            self, "템플릿 삭제",
            "선택한 템플릿을 목록에서 삭제할까요? 기존 업무와 단계 데이터는 유지됩니다.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with db_session() as con:
            con.execute("UPDATE stage_templates SET active=0, updated_at=? WHERE id=?", (now, template_id))
        self.stage_template_name.clear()
        self.stage_list.clear()
        self._stage_refresh_templates()

    def _stage_add_item(self):
        title, ok = QInputDialog.getText(self, "단계 추가", "단계 이름")
        if ok and title.strip():
            self.stage_list.addItem(title.strip())

    def _stage_remove_item(self):
        row = self.stage_list.currentRow()
        if row >= 0:
            self.stage_list.takeItem(row)

    def _stage_move_item(self, delta):
        row = self.stage_list.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self.stage_list.count():
            return
        item = self.stage_list.takeItem(row)
        self.stage_list.insertItem(target, item)
        self.stage_list.setCurrentRow(target)

    def _stage_load_template(self):
        tid = self.stage_template_combo.currentData()
        if not tid:
            return
        with db_session() as con:
            head = con.execute("SELECT * FROM stage_templates WHERE id=?", (tid,)).fetchone()
            items = con.execute("SELECT title FROM stage_template_items WHERE template_id=? ORDER BY sort_order", (tid,)).fetchall()
        if not head:
            return
        self.stage_category.setCurrentText(head["category"])
        self.stage_template_name.setText(head["name"])
        self.stage_list.clear()
        for r in items:
            self.stage_list.addItem(r["title"])

    def _stage_save_template(self):
        category = self.stage_category.currentText().strip()
        name = self.stage_template_name.text().strip()
        if not category or not name or self.stage_list.count() == 0:
            QMessageBox.warning(self, "단계 템플릿", "카테고리, 템플릿 이름, 단계 1개 이상을 입력해 주세요.")
            return
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        tid = self.stage_template_combo.currentData()
        titles = [self.stage_list.item(i).text().strip() for i in range(self.stage_list.count())]
        with db_session() as con:
            if tid:
                con.execute("UPDATE stage_templates SET category=?, name=?, updated_at=? WHERE id=?", (category, name, now, tid))
                old_rows = con.execute(
                    "SELECT title, memo, substeps FROM stage_template_items WHERE template_id=?", (tid,)).fetchall()
                old_memos = {str(r["title"]): str(r["memo"] or "") for r in old_rows}
                old_subs = {str(r["title"]): str(r["substeps"] or "") for r in old_rows}
                con.execute("DELETE FROM stage_template_items WHERE template_id=?", (tid,))
            else:
                old_memos = {}
                old_subs = {}
                tid = str(uuid.uuid4())
                con.execute("INSERT INTO stage_templates(id,category,name,created_at,updated_at) VALUES(?,?,?,?,?)",
                            (tid, category, name, now, now))
            for i, title in enumerate(titles):
                con.execute("INSERT INTO stage_template_items(id,template_id,parent_id,title,memo,substeps,sort_order,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                            (str(uuid.uuid4()), tid, "", title, old_memos.get(title, ""), old_subs.get(title, ""), i, now, now))
        self._stage_refresh_templates()
        saved_index = self.stage_template_combo.findData(tid)
        if saved_index >= 0:
            self.stage_template_combo.setCurrentIndex(saved_index)
        QMessageBox.information(self, "단계 템플릿", "템플릿을 저장했습니다. 기존 업무의 단계에는 영향을 주지 않습니다.")

    def _build_calendar(self):
        today = date.today()
        self.cal_month = today.replace(day=1)
        self.cal_selected = today
        self._cal_cells = []
        self._cal_is_vertical = False
        self._cal_detail_collapsed = False
        self._cal_detail_items = []
        self._cal_detail_last_width = 0
        self._cal_legend_wrapped = False
        self._cal_detail_relayout_timer = QTimer(self)
        self._cal_detail_relayout_timer.setSingleShot(True)
        self._cal_detail_relayout_timer.setInterval(30)
        self._cal_detail_relayout_timer.timeout.connect(self._relayout_calendar_detail_if_needed)

        layout = QVBoxLayout(self.calendar_tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.cal_splitter = QSplitter(Qt.Horizontal)
        self.cal_splitter.setChildrenCollapsible(False)
        self.cal_splitter.setHandleWidth(6)
        self.cal_splitter.splitterMoved.connect(self._on_cal_splitter_moved)

        # ── 달력 영역 (상단 네비 + 월간 그리드) ──
        self.cal_main_pane = QWidget()
        self.cal_main_pane.setObjectName("plain")
        left = QVBoxLayout(self.cal_main_pane)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(8)

        nav_wrap = QVBoxLayout()
        nav_wrap.setContentsMargins(0, 0, 0, 0)
        nav_wrap.setSpacing(4)

        self.cal_nav_row = QHBoxLayout()
        self.cal_nav_row.setSpacing(6)
        prev_btn = QPushButton("◀")
        prev_btn.setObjectName("calNavBtn")
        prev_btn.setFixedSize(36, 34)
        prev_btn.setCursor(Qt.PointingHandCursor)
        prev_btn.setToolTip("이전 달")
        prev_btn.clicked.connect(lambda: self.shift_calendar_month(-1))
        next_btn = QPushButton("▶")
        next_btn.setObjectName("calNavBtn")
        next_btn.setFixedSize(36, 34)
        next_btn.setCursor(Qt.PointingHandCursor)
        next_btn.setToolTip("다음 달")
        next_btn.clicked.connect(lambda: self.shift_calendar_month(1))
        today_btn = QPushButton("오늘")
        today_btn.setObjectName("calTodayBtn")
        today_btn.setFixedHeight(34)
        today_btn.setCursor(Qt.PointingHandCursor)
        today_btn.clicked.connect(self.go_calendar_today)
        self.cal_title = QLabel()
        self.cal_title.setStyleSheet("font-size: 15pt; font-weight: 800; color: #ffffff;")
        self.cal_title.setMinimumWidth(124)
        self.cal_title.setAlignment(Qt.AlignCenter)
        self.cal_legend = QLabel(
            f'<span style="color:{CAL_COLORS["upcoming"]}">● 예정</span> &nbsp; '
            f'<span style="color:{CAL_COLORS["pending"]}">● 오늘 미완료</span> &nbsp; '
            f'<span style="color:{CAL_COLORS["overdue"]}">● 기한 지남</span> &nbsp; '
            f'<span style="color:{CAL_COLORS["done"]}">● 완료</span>')
        self.cal_legend.setTextFormat(Qt.RichText)
        self.cal_legend.setObjectName("hintLabel")
        self.cal_legend.setStyleSheet("font-size: 8.5pt; color: #a8a8a8;")
        self.cal_nav_row.addWidget(prev_btn)
        self.cal_nav_row.addWidget(self.cal_title)
        self.cal_nav_row.addWidget(next_btn)
        self.cal_nav_row.addSpacing(4)
        self.cal_nav_row.addWidget(today_btn)
        self.cal_nav_row.addStretch(1)
        self.cal_nav_row.addWidget(self.cal_legend)
        nav_wrap.addLayout(self.cal_nav_row)

        self.cal_legend_row = QHBoxLayout()
        self.cal_legend_row.setContentsMargins(2, 0, 0, 0)
        self.cal_legend_row.setSpacing(0)
        nav_wrap.addLayout(self.cal_legend_row)
        left.addLayout(nav_wrap)

        self.cal_grid_container = QWidget()
        self.cal_grid_container.setObjectName("plain")
        self.cal_grid = QGridLayout(self.cal_grid_container)
        self.cal_grid.setContentsMargins(0, 0, 0, 0)
        self.cal_grid.setSpacing(4)
        for col, name in enumerate(CAL_WEEKDAY_NAMES):
            head = QLabel(name)
            head.setAlignment(Qt.AlignCenter)
            color = "#ff7b7b" if col == 0 else ("#6ea8ff" if col == 6 else "#9a9a9a")
            head.setStyleSheet(f"background: transparent; color: {color}; font-weight: 700; padding: 2px;")
            self.cal_grid.addWidget(head, 0, col)
            self.cal_grid.setColumnStretch(col, 1)
        self.cal_grid.setRowStretch(0, 0)
        left.addWidget(self.cal_grid_container, 1)
        self.cal_splitter.addWidget(self.cal_main_pane)

        # ── 선택 날짜 상세 패널 (넓을 때는 우측, AI 열림 등 좁을 때는 달력 아래로 자동 이동) ──
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMinimumWidth(260)
        panel.setMaximumWidth(420)
        self.cal_detail_panel = panel
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(16, 14, 16, 14)
        pl.setSpacing(6)
        self.cal_detail_layout = pl

        head_top = QHBoxLayout()
        head_top.setContentsMargins(0, 0, 0, 0)
        head_top.setSpacing(8)
        self.cal_detail_title = QLabel()
        self.cal_detail_title.setObjectName("panelTitle")
        self.cal_detail_title.setWordWrap(False)
        head_top.addWidget(self.cal_detail_title)
        self.cal_detail_sub_inline = QLabel()
        self.cal_detail_sub_inline.setObjectName("panelSub")
        self.cal_detail_sub_inline.setMinimumWidth(0)
        self.cal_detail_sub_inline.setVisible(False)
        head_top.addWidget(self.cal_detail_sub_inline, 1)
        head_top.addStretch(0)
        self.cal_detail_toggle_btn = QPushButton("접기 ▾")
        self.cal_detail_toggle_btn.setObjectName("calToggleBtn")
        self.cal_detail_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.cal_detail_toggle_btn.setToolTip("선택 날짜 업무 목록 접기/펼치기")
        self.cal_detail_toggle_btn.setVisible(False)
        self.cal_detail_toggle_btn.clicked.connect(self._toggle_cal_detail_collapse)
        head_top.addWidget(self.cal_detail_toggle_btn)
        pl.addLayout(head_top)

        self.cal_detail_sub = QLabel()
        self.cal_detail_sub.setObjectName("panelSub")
        self.cal_detail_sub.setWordWrap(True)
        pl.addWidget(self.cal_detail_sub)

        self.cal_detail_list = DragOutListWidget(self.add_task_notification_from_drag)
        self.cal_detail_list.setFrameShape(QFrame.NoFrame)
        self.cal_detail_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.cal_detail_list.setFocusPolicy(Qt.NoFocus)
        self.cal_detail_list.setStyleSheet(
            "QListWidget { background: transparent; border: none; }"
            "QListWidget::item { border-bottom: 1px solid #343434; }")
        self.cal_detail_list.setToolTip("더블클릭하면 해당 업무 설정으로 이동합니다")
        self.cal_detail_list.itemDoubleClicked.connect(self.on_calendar_item_open)
        self.cal_detail_list_wrap = wrap_scroll_area_with_scrollbar(self.cal_detail_list)
        pl.addWidget(self.cal_detail_list_wrap, 1)

        self.cal_splitter.addWidget(panel)
        self.cal_splitter.setStretchFactor(0, 1)
        self.cal_splitter.setStretchFactor(1, 0)
        layout.addWidget(self.cal_splitter, 1)

        self.cal_overlay = CalendarSpanOverlay(self.cal_grid_container)  # 기간 업무 연결 띠
        self.refresh_calendar()

    def _toggle_cal_detail_collapse(self):
        self._cal_detail_collapsed = not self._cal_detail_collapsed
        self._apply_cal_detail_collapse()

    def _apply_cal_detail_collapse(self):
        if not hasattr(self, "cal_detail_panel") or not self._cal_is_vertical:
            return
        if self._cal_detail_collapsed:
            self.cal_detail_list_wrap.setVisible(False)
            self.cal_detail_layout.setContentsMargins(14, 8, 14, 8)
            self.cal_detail_panel.setMinimumHeight(48)
            self.cal_detail_panel.setMaximumHeight(48)
            self.cal_detail_toggle_btn.setText("펼치기 ▴")
        else:
            self.cal_detail_list_wrap.setVisible(True)
            self.cal_detail_layout.setContentsMargins(14, 9, 14, 10)
            self.cal_detail_panel.setMinimumHeight(135)
            self.cal_detail_panel.setMaximumHeight(16777215)
            self.cal_detail_toggle_btn.setText("접기 ▾")
            total_h = self.cal_splitter.height()
            if total_h > 260:
                cal_h = max(280, int(total_h * 0.65))
                det_h = max(145, total_h - cal_h)
                self.cal_splitter.setSizes([cal_h, det_h])
                self._cal_vertical_sized = True
            else:
                self._cal_vertical_sized = False
        QTimer.singleShot(0, self.cal_overlay.update)
        self._cal_detail_relayout_timer.start()

    def _update_calendar_legend_wrap(self):
        if not hasattr(self, "cal_main_pane") or not hasattr(self, "cal_legend"):
            return
        pane_w = self.cal_main_pane.width()
        if pane_w <= 0:
            return
        want_wrap = pane_w < 580
        if want_wrap == self._cal_legend_wrapped:
            return
        self._cal_legend_wrapped = want_wrap
        if want_wrap:
            self.cal_nav_row.removeWidget(self.cal_legend)
            self.cal_legend_row.addWidget(self.cal_legend)
        else:
            self.cal_legend_row.removeWidget(self.cal_legend)
            self.cal_nav_row.addWidget(self.cal_legend)

    def _update_calendar_layout(self, force=False):
        if not hasattr(self, "cal_splitter"):
            return
        avail_w = self.calendar_tab.width()
        if avail_w <= 0 and hasattr(self, "_content_frame"):
            avail_w = max(0, self._content_frame.width() - 40)
        if avail_w <= 0:
            return
        if sw_openclaw is not None:
            want_vertical = sw_openclaw.choose_calendar_vertical(avail_w, self._cal_is_vertical)
        else:
            want_vertical = avail_w < (900 if self._cal_is_vertical else 860)

        orientation_changed = force or (want_vertical != self._cal_is_vertical)
        if orientation_changed:
            self._cal_is_vertical = want_vertical
            if want_vertical:
                self.cal_splitter.setOrientation(Qt.Vertical)
                self.cal_detail_panel.setMinimumWidth(0)
                self.cal_detail_panel.setMaximumWidth(16777215)
                self.cal_detail_layout.setContentsMargins(14, 9, 14, 10)
                self.cal_detail_title.setWordWrap(False)
                self.cal_detail_sub.setVisible(False)
                self.cal_detail_sub_inline.setVisible(True)
                self.cal_detail_toggle_btn.setVisible(True)
                self._apply_cal_detail_collapse()
            else:
                self.cal_splitter.setOrientation(Qt.Horizontal)
                self.cal_detail_list_wrap.setVisible(True)
                self.cal_detail_panel.setMinimumHeight(0)
                self.cal_detail_panel.setMaximumHeight(16777215)
                self.cal_detail_panel.setMinimumWidth(260)
                self.cal_detail_panel.setMaximumWidth(420)
                self.cal_detail_layout.setContentsMargins(16, 14, 16, 14)
                self.cal_detail_title.setWordWrap(True)
                self.cal_detail_sub.setVisible(True)
                self.cal_detail_sub_inline.setVisible(False)
                self.cal_detail_toggle_btn.setVisible(False)
                self._cal_vertical_sized = False
                self.cal_splitter.setSizes([max(480, avail_w - 320), 320])
            self.refresh_calendar()
        elif want_vertical and not self._cal_detail_collapsed and not getattr(self, "_cal_vertical_sized", False):
            self._apply_cal_detail_collapse()
        self._update_calendar_legend_wrap()
        self._cal_detail_relayout_timer.start()
        if hasattr(self, "cal_overlay"):
            QTimer.singleShot(0, self.cal_overlay.update)

    def _on_cal_splitter_moved(self, _pos, _index):
        self._update_calendar_legend_wrap()
        self._cal_detail_relayout_timer.start()
        if hasattr(self, "cal_overlay"):
            QTimer.singleShot(0, self.cal_overlay.update)

    def _relayout_calendar_detail_if_needed(self):
        if not hasattr(self, "cal_detail_list") or not self.cal_detail_list_wrap.isVisible():
            return
        vp_w = self.cal_detail_list.viewport().width()
        if vp_w < 120:
            return
        if abs(vp_w - self._cal_detail_last_width) >= 16:
            self._render_calendar_detail(self._cal_detail_items)

    def shift_calendar_month(self, delta):
        y, m = self.cal_month.year, self.cal_month.month + delta
        if m < 1:
            y, m = y - 1, 12
        elif m > 12:
            y, m = y + 1, 1
        self.cal_month = date(y, m, 1)
        today = date.today()
        self.cal_selected = today if (today.year, today.month) == (y, m) else self.cal_month
        self.refresh_calendar()

    def go_calendar_today(self):
        today = date.today()
        self.cal_month = today.replace(day=1)
        self.cal_selected = today
        self.refresh_calendar()

    def select_calendar_day(self, day):
        self.cal_selected = day
        if (day.year, day.month) != (self.cal_month.year, self.cal_month.month):
            self.cal_month = day.replace(day=1)
        self.refresh_calendar()

    def refresh_calendar(self):
        if not hasattr(self, "cal_grid"):
            return
        try:
            today = date.today()
            weeks = calendar.Calendar(firstweekday=6).monthdatescalendar(self.cal_month.year, self.cal_month.month)
            start, end = weeks[0][0], weeks[-1][-1]
            if not (start <= self.cal_selected <= end):
                self.cal_selected = self.cal_month
            entries = calendar_entries(start, end)
            for cell in self._cal_cells:
                self.cal_grid.removeWidget(cell)
                cell.hide()
                cell.deleteLater()
            self._cal_cells = []
            if hasattr(self, "cal_overlay"):
                self.cal_overlay.segments = []   # 지워진 칸을 가리키지 않게 먼저 비움
            if sw_openclaw is not None:
                cell_metrics = sw_openclaw.compute_calendar_cell_metrics(len(weeks), self._cal_is_vertical)
            else:
                cell_metrics = {
                    "max_chips": 2 if (self._cal_is_vertical or len(weeks) >= 6) else 3,
                    "min_height": 50 if self._cal_is_vertical else 70,
                    "chip_h": 16 if self._cal_is_vertical else CAL_CHIP_H,
                    "compact": bool(self._cal_is_vertical),
                }
            max_chips = cell_metrics["max_chips"]
            segments = []
            for row, week in enumerate(weeks, start=1):
                placed, lane_count, hidden = layout_calendar_week(week, entries, max_chips)
                # 기간 업무 띠는 그 띠가 실제로 걸친 날짜의 칸에만 자리를 비워 둡니다.
                # (주 전체에 lane_count 만큼 빈 줄을 넣으면 띠가 없는 날의 일정 칩이 아래로 밀리고
                #  위 두 줄이 빈 채로 1개만 보이는 문제가 생깁니다.)
                day_lanes = {}
                for seg in placed:
                    need = seg["lane"] + 1   # 앞 줄이 비어 있어도 띠 높이가 어긋나지 않게 0번 줄부터 확보
                    day = seg["first"]
                    while day <= seg["last"]:
                        day_lanes[day] = max(day_lanes.get(day, 0), need)
                        day += timedelta(days=1)
                week_cells = {}
                for col, day in enumerate(week):
                    cell = CalendarDayCell(
                        day, day.month == self.cal_month.month, entries.get(day, []), day == today,
                        day == self.cal_selected, holiday_name(day), self.select_calendar_day,
                        max_chips=max_chips, on_open=self.open_dashboard_for_day,
                        lanes=day_lanes.get(day, 0), hidden_spans=hidden.get(day, 0),
                        min_height=cell_metrics["min_height"],
                        chip_h=cell_metrics["chip_h"],
                        compact=cell_metrics["compact"])
                    self.cal_grid.addWidget(cell, row, col)
                    self._cal_cells.append(cell)
                    week_cells[day] = cell
                for seg in placed:   # 기간 업무: 한 주 안에서 이어지는 한 줄 띠
                    segments.append({
                        "entry": seg["entry"], "lane": seg["lane"],
                        "first_cell": week_cells[seg["first"]], "last_cell": week_cells[seg["last"]],
                        "starts": seg["first"] == seg["span"][0], "ends": seg["last"] == seg["span"][1],
                    })
            if hasattr(self, "cal_overlay"):
                self.cal_overlay.set_segments(segments)
                self.cal_overlay.raise_()
                QTimer.singleShot(0, self.cal_overlay.update)  # 칸 배치가 끝난 뒤 한 번 더 그림
            for row in range(1, 7):
                self.cal_grid.setRowStretch(row, 1 if row <= len(weeks) else 0)
            self.cal_title.setText(f"{self.cal_month.year}년 {self.cal_month.month}월")
            self._render_calendar_detail(entries.get(self.cal_selected, []))
        except Exception as exc:
            log_error(f"캘린더 갱신 오류: {type(exc).__name__}: {exc}")

    def _render_calendar_detail(self, items):
        self._cal_detail_items = list(items)
        day = self.cal_selected
        holiday = holiday_name(day)
        title = f"{day.month}월 {day.day}일 ({WEEKDAYS[day.weekday()][0]})"
        if holiday:
            title += f" · {holiday}"
        elif day.weekday() >= 5:
            title += " · 주말"
        self.cal_detail_title.setText(title)
        done = sum(1 for e in items if e["state"] == "done")
        sub_text = f"알림 {len(items)}건 · 완료 {done}건 · 미완료 {len(items) - done}건" if items else "알림이 없습니다."
        self.cal_detail_sub.setText(sub_text)
        if hasattr(self, "cal_detail_sub_inline"):
            self.cal_detail_sub_inline.setText(f"·  {sub_text}")
        lst = self.cal_detail_list
        lst.clear()
        vp_w = lst.viewport().width()
        if vp_w < 120:
            panel_w = self.cal_detail_panel.width() if hasattr(self, "cal_detail_panel") else 320
            vp_w = max(250, panel_w - 56)
        self._cal_detail_last_width = vp_w
        width = max(200, vp_w - 14)
        # 상세 목록에서는 완료 업무를 항상 맨 아래에 배치합니다.
        ordered_items = sorted(
            items,
            key=lambda e: (e.get("state") == "done", e.get("time", ""),
                           str(e.get("title", "")).casefold())
        )
        for e in ordered_items:
            color = CAL_COLORS[e["state"]]
            suffix = f" ×{e['count']}" if e["count"] > 1 else ""
            meta = [CAL_STATE_LABELS[e["state"]]]
            if e["category"]:
                meta.append(e["category"])
            if e["origs"]:
                meta.append("원래 예정일 " + ", ".join(_short_day(d) for d in sorted(set(e["origs"]))))
            if e.get("span"):
                meta.append(f"기간 {_short_day(e['span'][0])} ~ {_short_day(e['span'][1])}")
            label = QLabel(
                f'<span style="color:{color}; font-weight:700">{html_escape(e["time"])}</span>'
                f' &nbsp;<b>{html_escape(e["tag"])} {html_escape(e["title"])}{suffix}</b><br>'
                f'<span style="color:#9a9a9a; font-size:9pt">{html_escape(" · ".join(meta))}</span>')
            label.setTextFormat(Qt.RichText)
            label.setWordWrap(True)
            label.setFixedWidth(width)
            label.setStyleSheet("background: transparent;")
            label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            item = QListWidgetItem()
            item.setData(Qt.UserRole, e["key"])
            item.setSizeHint(QSize(width, label.heightForWidth(width) + 16))
            lst.addItem(item)
            lst.setItemWidget(item, label)

    def open_dashboard_for_day(self, day):
        """선택한 날짜를 오늘의 업무 화면에서 엽니다."""
        self.set_dashboard_date(day, refresh=False)
        self.go_page(PAGE_TODAY)
        self.refresh_dashboard()

    def _choose_dashboard_date(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("날짜 선택")
        dialog.setModal(True)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        date_edit = QDateEdit()
        date_edit.setCalendarPopup(True)
        date_edit.setDisplayFormat("yyyy-MM-dd")
        date_edit.setDate(QDate(self.dash_date.year, self.dash_date.month, self.dash_date.day))
        date_edit.setMinimumDate(QDate(1900, 1, 1))
        date_edit.setMaximumDate(QDate(9999, 12, 31))
        layout.addWidget(date_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("확인")
        buttons.button(QDialogButtonBox.Cancel).setText("취소")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            selected = date_edit.date()
            self.open_dashboard_for_day(date(selected.year(), selected.month(), selected.day()))

    def on_calendar_item_open(self, item):
        key = item.data(Qt.UserRole)
        if key:
            self.open_task_settings(key)

    def _build_dashboard(self):
        layout = QVBoxLayout(self.dashboard_tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        self._dash_root_layout = layout
        self._dash_stacked = False
        self._dash_side_collapsed = False

        self.dash_date = date.today()
        self.dash_follow_today = True  # 오늘을 보고 있으면 자정에 새 오늘로 자동 이동
        nav = QHBoxLayout()
        nav.setSpacing(6)
        nav_label = QLabel("조회 날짜")
        nav_label.setObjectName("fieldLabel")
        dprev = QPushButton("◀")
        dprev.setObjectName("calNavBtn")
        dprev.setFixedSize(36, 34)
        dprev.setCursor(Qt.PointingHandCursor)
        dprev.setToolTip("하루 전")
        dprev.clicked.connect(lambda: self.set_dashboard_date(self.dash_date - timedelta(days=1)))
        self.dash_date_edit = QDateEdit()
        self.dash_date_edit.setCalendarPopup(True)
        self.dash_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.dash_date_edit.setDate(QDate.currentDate())
        self.dash_date_edit.setFixedWidth(136)
        self.dash_date_edit.dateChanged.connect(
            lambda q: self.set_dashboard_date(date(q.year(), q.month(), q.day())))
        dnext = QPushButton("▶")
        dnext.setObjectName("calNavBtn")
        dnext.setFixedSize(36, 34)
        dnext.setCursor(Qt.PointingHandCursor)
        dnext.setToolTip("하루 뒤")
        dnext.clicked.connect(lambda: self.set_dashboard_date(self.dash_date + timedelta(days=1)))
        dtoday = QPushButton("오늘")
        dtoday.setObjectName("calTodayBtn")
        dtoday.setFixedHeight(34)
        dtoday.setCursor(Qt.PointingHandCursor)
        dtoday.clicked.connect(lambda: self.set_dashboard_date(date.today()))
        self.dash_date_info = ElideLabel("")
        self.dash_date_info.setObjectName("hintLabel")
        for w in (nav_label, dprev, self.dash_date_edit, dnext, dtoday):
            nav.addWidget(w)
        nav.addSpacing(8)
        nav.addWidget(self.dash_date_info, 1)
        layout.addLayout(nav)

        stats = QHBoxLayout()
        stats.setSpacing(12)
        self._dash_stats_layout = stats
        self.stat_total = StatCard("오늘 전체 업무", "▦", BLUE)
        self.stat_done = StatCard("완료", "✔", GREEN)
        self.stat_pending = StatCard("미완료", "●", ORANGE)
        self.stat_rate = StatCard("완료율", "%", ACCENT)
        self._dash_stat_cards = (self.stat_total, self.stat_done, self.stat_pending, self.stat_rate)
        for card in self._dash_stat_cards:
            stats.addWidget(card, 1)
        layout.addLayout(stats)

        self.dash_splitter = QSplitter(Qt.Horizontal)
        self.dash_splitter.setChildrenCollapsible(False)
        self.dash_splitter.setHandleWidth(6)

        list_panel = QFrame()
        list_panel.setObjectName("panel")
        list_panel.setAttribute(Qt.WA_StyledBackground, True)
        list_panel.setMinimumWidth(0)
        self.dash_list_panel = list_panel
        lp = QVBoxLayout(list_panel)
        lp.setContentsMargins(16, 14, 16, 14)
        lp.setSpacing(10)
        self.dash_list_layout = lp
        head = QHBoxLayout()
        head.setSpacing(8)
        self.dash_list_title = QLabel("오늘의 업무 목록")
        self.dash_list_title.setObjectName("panelTitle")
        head.addWidget(self.dash_list_title)
        self.list_count = QLabel("")
        self.list_count.setObjectName("panelSub")
        head.addWidget(self.list_count)
        head.addStretch(1)
        seg = QFrame()
        seg.setObjectName("segment")
        seg.setAttribute(Qt.WA_StyledBackground, True)
        seg.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        seg_layout = QHBoxLayout(seg)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(2)
        self.dash_filter = "all"
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        for key, label in (("all", "전체"), ("pending", "미완료"), ("done", "완료")):
            b = QPushButton(label)
            b.setObjectName("segBtn")
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.set_dashboard_filter(k))
            self.filter_group.addButton(b)
            seg_layout.addWidget(b)
        head.addWidget(seg)
        lp.addLayout(head)

        # 정렬 방식: 기본은 사용자가 매긴 순서 번호순(자동)이고, 자동 정렬 버튼으로 1..N 번호를 다시 매깁니다.
        sbar = QHBoxLayout()
        sbar.setSpacing(8)
        slabel = QLabel("정렬")
        slabel.setObjectName("panelSub")
        sbar.addWidget(slabel)
        self.dash_sort_combo = QComboBox()
        for key in ORDER_SORT_MODES:
            self.dash_sort_combo.addItem(ORDER_SORT_LABELS[key], key)
        saved_mode = str(load_ui_settings().get("dash_sort_mode", "order"))
        self.dash_sort_mode = saved_mode if saved_mode in ORDER_SORT_MODES else "order"
        self.dash_sort_combo.setCurrentIndex(ORDER_SORT_MODES.index(self.dash_sort_mode))
        self.dash_sort_combo.setFixedWidth(200)
        self.dash_sort_combo.setToolTip("오늘의 업무 목록 정렬 방식 (기본: 순서 번호순)")
        self.dash_sort_combo.currentIndexChanged.connect(
            lambda _i: self.set_dash_sort_mode(self.dash_sort_combo.currentData()))
        sbar.addWidget(self.dash_sort_combo)
        self.dash_auto_sort_btn = QPushButton("↕ 자동 정렬")
        self.dash_auto_sort_btn.setObjectName("calToggleBtn")
        self.dash_auto_sort_btn.setCursor(Qt.PointingHandCursor)
        self.dash_auto_sort_btn.setToolTip("업무 순서 번호를 1번부터 빈틈없이 다시 매기고 순서 번호순으로 정렬합니다")
        self.dash_auto_sort_btn.clicked.connect(lambda _=False: self.auto_sort_dashboard())
        sbar.addWidget(self.dash_auto_sort_btn)
        self.dash_sort_hint = QLabel("⠿ 손잡이를 끌어 순서를 바꾸세요")
        self.dash_sort_hint.setObjectName("panelSub")
        sbar.addWidget(self.dash_sort_hint)
        sbar.addStretch(1)
        lp.addLayout(sbar)

        # 오늘의 업무(당일 + 반복) 하나의 순서 목록 박스: 순서 번호대로 위에서 아래로 보여 줍니다.
        self.dash_groups = {}
        for gkey, gtitle, gcolor in (("all", "오늘의 업무", BLUE),):
            box = QFrame()
            box.setObjectName("taskGroup")
            box.setAttribute(Qt.WA_StyledBackground, True)
            box.setStyleSheet(
                "QFrame#taskGroup { background: rgba(255,255,255,0.025);"
                " border: 1px solid #3a3a3a; border-radius: 12px; }")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 9, 12, 10)
            bl.setSpacing(6)
            gh = QHBoxLayout()
            gh.setSpacing(8)
            bar = QLabel()
            bar.setFixedSize(4, 16)
            bar.setStyleSheet(f"background: {gcolor}; border-radius: 2px;")
            gh.addWidget(bar)
            gt = QLabel(gtitle)
            gt.setStyleSheet("font-size: 11pt; font-weight: 800; color: #ffffff; background: transparent;")
            gh.addWidget(gt)
            gc = QLabel("")
            gc.setObjectName("panelSub")
            gc.setStyleSheet("background: transparent;")
            gh.addWidget(gc)
            gh.addStretch(1)
            bl.addLayout(gh)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            host = QWidget()
            host.setObjectName("plain")
            host_layout = QVBoxLayout(host)
            host_layout.setContentsMargins(0, 0, 0, 0)
            host_layout.setSpacing(8)
            scroll.setWidget(host)
            bl.addWidget(wrap_scroll_area_with_scrollbar(scroll), 1)
            lp.addWidget(box, 1)
            self.dash_groups[gkey] = {"title": gtitle, "count": gc, "scroll": scroll,
                                      "host": host, "layout": host_layout}
        self.dash_splitter.addWidget(list_panel)

        side_panel = QFrame()
        side_panel.setObjectName("panel")
        side_panel.setAttribute(Qt.WA_StyledBackground, True)
        side_panel.setMinimumWidth(260)
        side_panel.setMaximumWidth(340)
        self.dash_side_panel = side_panel
        sp = QVBoxLayout(side_panel)
        sp.setContentsMargins(16, 14, 16, 14)
        sp.setSpacing(10)
        self.dash_side_layout = sp

        side_head = QHBoxLayout()
        side_head.setContentsMargins(0, 0, 0, 0)
        side_head.setSpacing(8)
        self.dash_ring_title = QLabel("오늘의 진행")
        self.dash_ring_title.setObjectName("panelTitle")
        side_head.addWidget(self.dash_ring_title)
        self.dash_side_inline = ElideLabel("")
        self.dash_side_inline.setObjectName("panelSub")
        self.dash_side_inline.setVisible(False)
        side_head.addWidget(self.dash_side_inline, 1)
        self.dash_side_toggle_btn = QPushButton("접기 ▾")
        self.dash_side_toggle_btn.setObjectName("calToggleBtn")
        self.dash_side_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.dash_side_toggle_btn.setToolTip("진행률·남은 업무 영역 접기/펼치기")
        self.dash_side_toggle_btn.setVisible(False)
        self.dash_side_toggle_btn.clicked.connect(self._toggle_dash_side_collapse)
        side_head.addWidget(self.dash_side_toggle_btn)
        sp.addLayout(side_head)

        self.dash_side_body = QWidget()
        self.dash_side_body.setObjectName("plain")
        body_box = QBoxLayout(QBoxLayout.TopToBottom, self.dash_side_body)
        body_box.setContentsMargins(0, 0, 0, 0)
        body_box.setSpacing(10)
        self.dash_side_body_layout = body_box

        self.ring = RingProgress(150)
        body_box.addWidget(self.ring, 0, Qt.AlignCenter)

        upcoming_wrap = QWidget()
        upcoming_wrap.setObjectName("plain")
        uw_lay = QVBoxLayout(upcoming_wrap)
        uw_lay.setContentsMargins(0, 0, 0, 0)
        uw_lay.setSpacing(6)
        self.dash_left_title = QLabel("남은 업무")
        self.dash_left_title.setObjectName("panelTitle")
        uw_lay.addWidget(self.dash_left_title)

        self.upcoming_scroll = QScrollArea()
        self.upcoming_scroll.setWidgetResizable(True)
        self.upcoming_scroll.setFrameShape(QFrame.NoFrame)
        self.upcoming_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.upcoming_host = QWidget()
        self.upcoming_host.setObjectName("plain")
        self.upcoming_layout = QVBoxLayout(self.upcoming_host)
        self.upcoming_layout.setContentsMargins(0, 0, 0, 0)
        self.upcoming_layout.setSpacing(6)
        self.upcoming_scroll.setWidget(self.upcoming_host)
        uw_lay.addWidget(wrap_scroll_area_with_scrollbar(self.upcoming_scroll), 1)
        body_box.addWidget(upcoming_wrap, 1)

        sp.addWidget(self.dash_side_body, 1)
        self.dash_splitter.addWidget(side_panel)
        self.dash_splitter.setStretchFactor(0, 1)
        self.dash_splitter.setStretchFactor(1, 0)

        layout.addWidget(self.dash_splitter, 1)
        self._dash_rows = []
        self._dash_task_rows = {}
        self._dash_picked = None

    def _toggle_dash_side_collapse(self):
        self._dash_side_collapsed = not self._dash_side_collapsed
        self._apply_dash_side_collapse()

    def _apply_dash_side_collapse(self):
        if not hasattr(self, "dash_side_panel") or not self._dash_stacked:
            return
        if self._dash_side_collapsed:
            self.dash_side_body.setVisible(False)
            self.dash_side_layout.setContentsMargins(14, 8, 14, 8)
            self.dash_side_panel.setMinimumHeight(46)
            self.dash_side_panel.setMaximumHeight(46)
            self.dash_side_toggle_btn.setText("펼치기 ▴")
        else:
            self.dash_side_body.setVisible(True)
            self.dash_side_layout.setContentsMargins(14, 10, 14, 10)
            self.dash_side_panel.setMinimumHeight(132)
            self.dash_side_panel.setMaximumHeight(240)
            self.dash_side_toggle_btn.setText("접기 ▾")
            total_h = self.dash_splitter.height()
            if total_h > 260:
                side_h = max(136, min(162, int(total_h * 0.30)))
                self.dash_splitter.setSizes([max(220, total_h - side_h), side_h])
                self._dash_vertical_sized = True
            else:
                self._dash_vertical_sized = False

    def _update_dashboard_layout(self, force=False):
        if not hasattr(self, "dash_splitter"):
            return
        avail_w = self.dashboard_tab.width()
        if avail_w <= 0 and hasattr(self, "_content_frame"):
            avail_w = max(0, self._content_frame.width() - 36)
        if avail_w <= 0:
            return
        if sw_openclaw is not None:
            want_stacked = sw_openclaw.choose_dashboard_stacked(avail_w, self._dash_stacked)
        else:
            want_stacked = avail_w < (900 if self._dash_stacked else 860)
        if not force and want_stacked == self._dash_stacked:
            if want_stacked and not self._dash_side_collapsed and not getattr(self, "_dash_vertical_sized", False):
                self._apply_dash_side_collapse()
            return
        self._dash_stacked = want_stacked
        for card in getattr(self, "_dash_stat_cards", ()):
            card.set_compact(want_stacked)
        if hasattr(self, "_dash_root_layout"):
            self._dash_root_layout.setSpacing(10 if want_stacked else 14)
        if hasattr(self, "_dash_stats_layout"):
            self._dash_stats_layout.setSpacing(8 if want_stacked else 12)
        if want_stacked:
            self.dash_splitter.setOrientation(Qt.Vertical)
            self.dash_side_panel.setMinimumWidth(0)
            self.dash_side_panel.setMaximumWidth(16777215)
            self.dash_side_body_layout.setDirection(QBoxLayout.LeftToRight)
            self.dash_side_body_layout.setSpacing(14)
            self.ring.set_ring_size(88)
            self.dash_left_title.setVisible(False)
            self.dash_side_inline.setVisible(True)
            self.dash_side_toggle_btn.setVisible(True)
            self.dash_list_layout.setContentsMargins(14, 10, 14, 10)
            self.dash_list_layout.setSpacing(8)
            self._apply_dash_side_collapse()
        else:
            self.dash_splitter.setOrientation(Qt.Horizontal)
            self.dash_side_body.setVisible(True)
            self.dash_side_panel.setMinimumHeight(0)
            self.dash_side_panel.setMaximumHeight(16777215)
            self.dash_side_panel.setMinimumWidth(260)
            self.dash_side_panel.setMaximumWidth(320)
            self.dash_side_layout.setContentsMargins(16, 14, 16, 14)
            self.dash_side_body_layout.setDirection(QBoxLayout.TopToBottom)
            self.dash_side_body_layout.setSpacing(10)
            self.ring.set_ring_size(150)
            self.dash_left_title.setVisible(True)
            self.dash_side_inline.setVisible(False)
            self.dash_side_toggle_btn.setVisible(False)
            self.dash_list_layout.setContentsMargins(16, 14, 16, 14)
            self.dash_list_layout.setSpacing(10)
            self._dash_vertical_sized = False
            self.dash_splitter.setSizes([max(480, avail_w - 300), 300])

    @staticmethod
    def _clear_layout(layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def set_dashboard_date(self, day, refresh=True):
        """오늘의 업무 탭에서 보여줄 날짜를 바꿉니다."""
        self.dash_date = day
        self.dash_follow_today = (day == date.today())
        self._sync_header_date_label()
        self.dash_date_edit.blockSignals(True)
        self.dash_date_edit.setDate(QDate(day.year, day.month, day.day))
        self.dash_date_edit.blockSignals(False)
        if refresh:
            self.refresh_dashboard()

    def focus_dashboard_task(self, key):
        """'남은 업무'를 누르면 목록에서 그 업무를 찾아 강조하고, 해당 박스 안에서 바로 그 위치로 스크롤합니다."""
        if key not in self._dash_task_rows and self.dash_filter == "done":
            # '완료' 보기에서는 미완료 업무가 숨겨져 있으므로 '전체'로 바꿔서 보여줍니다.
            for button in self.filter_group.buttons():
                if button.text() == "전체":
                    button.setChecked(True)
            self.set_dashboard_filter("all")
        entry = self._dash_task_rows.get(key)
        if entry is None:
            return
        card, scroll = entry
        if self._dash_picked is not None and self._dash_picked is not card:
            CardList._mark(self._dash_picked, False)
        CardList._mark(card, True)
        self._dash_picked = card

        def reveal():
            try:
                scroll.ensureWidgetVisible(card, 0, 24)
            except RuntimeError:
                pass
        reveal()
        QTimer.singleShot(40, reveal)  # 레이아웃이 자리 잡은 뒤 한 번 더 맞춤

        def unmark():
            try:
                if self._dash_picked is card:
                    CardList._mark(card, False)
                    self._dash_picked = None
            except RuntimeError:
                pass
        QTimer.singleShot(3000, unmark)  # 3초 뒤 강조 해제

    def set_dashboard_filter(self, key):
        self.dash_filter = key
        self._render_dashboard()

    def _build_daily_tasks(self):
        self.daily_edit_id = None   # 수정 중인 당일 업무 id (새로 등록할 땐 None)
        layout = QVBoxLayout(self.daily_tab)
        # ── 웹(index.html)의 '당일 업무 추가' 창과 같은 모양: 라벨이 칸 위에 놓인 세로 배치
        box = QGroupBox("당일 업무 등록")
        form = QVBoxLayout(box)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(12)

        def dlg_label(text):
            label = QLabel(text)
            label.setObjectName("dlgLabel")
            return label

        def dlg_field(label, widget):
            wrap = QWidget()
            wrap.setObjectName("plain")
            v = QVBoxLayout(wrap)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(6)
            v.addWidget(label if isinstance(label, QWidget) else dlg_label(label))
            v.addWidget(widget)
            return wrap

        self.daily_title_edit = QLineEdit()
        self.daily_title_edit.setMaxLength(200)
        form.addWidget(dlg_field("업무명", self.daily_title_edit))

        # 분류(선택 상자) + 업무 날짜
        self.daily_category_combo = CategoryCombo()
        self.daily_category_combo.setMinimumWidth(0)
        cat_head = QWidget()
        cat_head.setObjectName("plain")
        cat_head_lay = QHBoxLayout(cat_head)
        cat_head_lay.setContentsMargins(0, 0, 0, 0)
        cat_head_lay.addWidget(dlg_label("분류"))
        cat_head_lay.addStretch(1)
        manage_btn = QPushButton("관리")
        manage_btn.setObjectName("ghostBtn")
        manage_btn.setToolTip("분류 선택 목록에 나올 항목을 직접 추가 / 이름 변경 / 삭제합니다.")
        manage_btn.setCursor(Qt.PointingHandCursor)
        manage_btn.setAutoDefault(False)
        manage_btn.setFixedHeight(20)
        manage_btn.setStyleSheet("QPushButton { padding: 0px 8px; font-size: 8pt; }")
        manage_btn.clicked.connect(lambda _=False: self.open_category_manager())
        cat_head_lay.addWidget(manage_btn)
        self.daily_date_edit = QDateEdit()
        self.daily_date_edit.setCalendarPopup(True)
        self.daily_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.daily_date_edit.setDate(QDate.currentDate())
        self.daily_date_label = dlg_label("업무 날짜")
        row_cat = QHBoxLayout()
        row_cat.setSpacing(12)
        row_cat.addWidget(dlg_field(cat_head, self.daily_category_combo), 1)
        row_cat.addWidget(dlg_field(self.daily_date_label, self.daily_date_edit), 1)
        form.addLayout(row_cat)

        # 단계별 업무 템플릿(선택 사항)
        self.daily_stage_template_combo = QComboBox()
        self.daily_stage_template_combo.addItem("단계 템플릿 사용 안 함", "")
        stage_template_row = QHBoxLayout()
        stage_template_row.setSpacing(12)
        stage_template_row.addWidget(dlg_field("단계 템플릿", self.daily_stage_template_combo), 1)
        form.addLayout(stage_template_row)

        self.daily_detail_edit = QTextEdit()
        self.daily_detail_edit.setAcceptRichText(False)
        self.daily_detail_edit.setFixedHeight(76)
        form.addWidget(dlg_field("상세 내용", self.daily_detail_edit))

        # 알림 시간 / 재알림(분) / 종료 시각
        self.daily_time_edit = TimeEdit("09:00")
        self.daily_interval_spin = QSpinBox()
        self.daily_interval_spin.setRange(0, 240)
        self.daily_interval_spin.setSingleStep(5)
        self.daily_until_edit = TimeEdit("18:00")
        row_time = QHBoxLayout()
        row_time.setSpacing(12)
        for label, widget in (("알림 시간", self.daily_time_edit), ("재알림(분)", self.daily_interval_spin),
                              ("종료 시각", self.daily_until_edit)):
            row_time.addWidget(dlg_field(label, widget), 1)
        form.addLayout(row_time)
        hint = QLabel("재알림 0분 = 재알림 안 함 / 종료 시각까지 미완료 시 설정한 간격마다 알림")
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        form.addWidget(hint)

        # 여러 날 진행되는 업무: 체크하면 종료 날짜 칸이 나타남
        self.daily_range_check = QCheckBox("여러 날 진행되는 업무 (기간 지정)")
        form.addWidget(self.daily_range_check)
        self.daily_end_date_edit = QDateEdit()
        self.daily_end_date_edit.setCalendarPopup(True)
        self.daily_end_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.daily_end_date_edit.setDate(QDate.currentDate())
        self.daily_end_date_edit.setEnabled(False)
        self.daily_end_wrap = dlg_field("종료 날짜", self.daily_end_date_edit)
        self.daily_end_wrap.setVisible(False)
        form.addWidget(self.daily_end_wrap)
        self.daily_range_check.toggled.connect(self.on_daily_range_toggled)

        # 계속 업무: 완료를 누를 때까지 주말·공휴일을 뺀 매 근무일 자동 등록 + 같은 시간 알림
        self.daily_carry_check = QCheckBox("계속 업무 (완료할 때까지 매 근무일 자동 등록 · 주말/공휴일 제외)")
        self.daily_carry_check.setToolTip(
            "체크하면 완료를 누를 때까지 다음 근무일마다 이 업무가 당일 업무로 다시 올라오고,\n"
            "같은 시간(재알림 설정 포함)에 알림이 울립니다. 주말·공휴일에는 건너뜁니다.")
        self.daily_carry_check.toggled.connect(self.on_daily_carry_toggled)
        form.addWidget(self.daily_carry_check)
        self.daily_date_edit.dateChanged.connect(self.on_daily_start_changed)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.setContentsMargins(0, 8, 0, 0)
        cancel_btn = QPushButton("취소")
        cancel_btn.setAutoDefault(False)
        cancel_btn.setObjectName("ghostBtn")
        cancel_btn.clicked.connect(lambda _=False: self.daily_dialog.reject())
        save_btn = QPushButton("저장")
        save_btn.setObjectName("primary")
        save_btn.setAutoDefault(False)
        save_btn.clicked.connect(self.save_daily_task)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(save_btn)
        buttons.addStretch()
        form.addLayout(buttons)
        self.daily_dialog = FormDialog("당일 업무 등록", box, self, min_width=520, head_text="당일 업무 추가")
        self.daily_dialog.setStyleSheet(DAILY_DIALOG_STYLE)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)
        register_btn = QPushButton("＋  당일 업무 등록")
        register_btn.setObjectName("primary")
        register_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        register_btn.clicked.connect(self.open_daily_dialog)
        toolbar.addWidget(register_btn)
        self.daily_view_info = ElideLabel("")
        self.daily_view_info.setObjectName("hintLabel")
        toolbar.addWidget(self.daily_view_info, 1)
        layout.addLayout(toolbar)

        # 업무 1건 = 카드 1장 (웹 화면과 같은 모양). 수정/삭제는 카드의 ⋯ 메뉴나 더블클릭으로 합니다.
        self.daily_cards = CardList()

        # 목록은 선택한 날짜(기본: 오늘)의 당일 업무만 보여줍니다.
        self.daily_view_date = date.today()
        self.daily_view_follow_today = True  # 오늘을 보고 있으면 자정에 새 오늘로 자동 이동
        view_bar = QHBoxLayout()
        view_bar.setSpacing(6)
        view_label = QLabel("목록 날짜")
        view_label.setObjectName("fieldLabel")
        prev_btn = QPushButton("◀")
        prev_btn.setObjectName("calNavBtn")
        prev_btn.setFixedSize(36, 34)
        prev_btn.setCursor(Qt.PointingHandCursor)
        prev_btn.setToolTip("하루 전")
        prev_btn.clicked.connect(lambda: self.shift_daily_view_date(-1))
        self.daily_view_edit = QDateEdit()
        self.daily_view_edit.setCalendarPopup(True)
        self.daily_view_edit.setDisplayFormat("yyyy-MM-dd")
        self.daily_view_edit.setDate(QDate.currentDate())
        self.daily_view_edit.setFixedWidth(136)
        self.daily_view_edit.dateChanged.connect(self.on_daily_view_date_changed)
        next_btn = QPushButton("▶")
        next_btn.setObjectName("calNavBtn")
        next_btn.setFixedSize(36, 34)
        next_btn.setCursor(Qt.PointingHandCursor)
        next_btn.setToolTip("하루 뒤")
        next_btn.clicked.connect(lambda: self.shift_daily_view_date(1))
        today_btn = QPushButton("오늘")
        today_btn.setObjectName("calTodayBtn")
        today_btn.setFixedHeight(34)
        today_btn.setCursor(Qt.PointingHandCursor)
        today_btn.clicked.connect(lambda: self.set_daily_view_date(date.today()))
        for w in (view_label, prev_btn, self.daily_view_edit, next_btn, today_btn):
            view_bar.addWidget(w)
        view_bar.addStretch(1)
        layout.addLayout(view_bar)
        layout.addWidget(self.daily_cards, 1)

    def set_daily_view_date(self, day, refresh=True):
        """당일 업무 목록에 보여줄 날짜를 바꿉니다."""
        self.daily_view_date = day
        self.daily_view_follow_today = (day == date.today())
        self.daily_view_edit.blockSignals(True)
        self.daily_view_edit.setDate(QDate(day.year, day.month, day.day))
        self.daily_view_edit.blockSignals(False)
        if refresh:
            self.refresh_daily_tasks()

    def on_daily_view_date_changed(self, qdate):
        self.set_daily_view_date(date(qdate.year(), qdate.month(), qdate.day()))

    def shift_daily_view_date(self, delta):
        self.set_daily_view_date(self.daily_view_date + timedelta(days=delta))

    def on_daily_range_toggled(self, checked):
        self.daily_end_date_edit.setEnabled(checked)
        self.daily_end_wrap.setVisible(checked)
        if checked:
            start = self.daily_date_edit.date()
            self.daily_end_date_edit.setMinimumDate(start)  # 종료 날짜가 시작보다 앞서지 않게
            if self.daily_end_date_edit.date() <= start:
                self.daily_end_date_edit.setDate(start.addDays(1))
        else:
            self.daily_end_date_edit.clearMinimumDate()
        if hasattr(self, "daily_dialog"):
            QTimer.singleShot(0, self.daily_dialog.adjustSize)

    def on_daily_carry_toggled(self, checked):
        # 계속 업무는 끝나는 날이 없으므로 '기간 지정'과 함께 쓸 수 없습니다.
        if checked and self.daily_range_check.isChecked():
            self.daily_range_check.setChecked(False)
        self.daily_range_check.setEnabled(not checked)

    def on_daily_start_changed(self, start):
        if self.daily_range_check.isChecked():
            self.daily_end_date_edit.setMinimumDate(start)

    def refresh_daily_stage_templates(self, selected_id=""):
        """저장된 단계 템플릿을 당일 업무 등록창에 표시합니다."""
        if not hasattr(self, "daily_stage_template_combo"):
            return
        self.daily_stage_template_combo.blockSignals(True)
        self.daily_stage_template_combo.clear()
        self.daily_stage_template_combo.addItem("단계 템플릿 사용 안 함", "")
        try:
            with db_session() as con:
                rows = con.execute(
                    "SELECT id, category, name FROM stage_templates WHERE active=1 ORDER BY category, sort_order, name"
                ).fetchall()
            for row in rows:
                label = f'{row["category"]} · {row["name"]}'
                self.daily_stage_template_combo.addItem(label, str(row["id"]))
            index = self.daily_stage_template_combo.findData(str(selected_id or ""))
            self.daily_stage_template_combo.setCurrentIndex(max(index, 0))
        except Exception as exc:
            log_error(f"단계 템플릿 목록 조회 오류: {type(exc).__name__}: {exc}")
        self.daily_stage_template_combo.blockSignals(False)

    def create_daily_task_stage_snapshot(self, con, task_id, template_id):
        """선택한 템플릿을 업무 생성 시점의 독립 단계 목록으로 복사합니다."""
        template_id = str(template_id or "")
        if not template_id:
            return
        template = con.execute(
            "SELECT id, name FROM stage_templates WHERE id=? AND active=1", (template_id,)
        ).fetchone()
        if template is None:
            return
        now = datetime.now().isoformat(timespec="seconds")
        stage_set_id = str(uuid.uuid4())
        con.execute(
            """INSERT OR REPLACE INTO task_stage_sets
               (id, task_kind, task_uuid, task_local_id, template_id, template_name,
                task_completed, task_completed_at, created_at, updated_at)
               VALUES (?, 'daily', ?, ?, ?, ?, 0, NULL, ?, ?)""",
            (stage_set_id, str(task_id), str(task_id), template_id, str(template["name"]), now, now)
        )
        items = con.execute(
            """SELECT id, parent_id, title, sort_order FROM stage_template_items
               WHERE template_id=? ORDER BY sort_order, rowid""", (template_id,)
        ).fetchall()
        id_map = {}
        for item in items:
            new_id = str(uuid.uuid4())
            id_map[str(item["id"])] = new_id
            con.execute(
                """INSERT INTO task_stages
                   (id, stage_set_id, parent_id, title, sort_order, completed, completed_at, created_at, updated_at)
                   VALUES (?, ?, '', ?, ?, 0, NULL, ?, ?)""",
                (new_id, stage_set_id, str(item["title"]), int(item["sort_order"] or 0), now, now)
            )
        # Restore parent-child relationships after all copied rows have IDs.
        for item in items:
            parent = id_map.get(str(item["parent_id"] or ""), "")
            if parent:
                con.execute("UPDATE task_stages SET parent_id=? WHERE id=?", (parent, id_map[str(item["id"])]))

    def open_daily_dialog(self):
        """당일 업무 등록 창을 띄웁니다. 날짜는 목록에서 보고 있는 날짜로 시작합니다."""
        self.clear_daily_form()
        self.refresh_daily_stage_templates()
        self.daily_dialog.set_heading("당일 업무 추가")
        view = self.daily_view_date
        self.daily_date_edit.setDate(QDate(view.year, view.month, view.day))
        self.daily_title_edit.setFocus()
        self.daily_dialog.exec()

    def open_daily_edit(self, task_id):
        """등록 창을 불러와 기존 당일 업무를 수정합니다."""
        with db_session() as con:
            r = con.execute("SELECT * FROM daily_tasks WHERE id=?", (task_id,)).fetchone()
        if r is None:
            return
        self.clear_daily_form()
        self.daily_edit_id = task_id
        self.daily_dialog.set_heading("당일 업무 수정")
        self.daily_title_edit.setText(str(r["title"] or ""))
        self.daily_category_combo.set_value(str(r["category"] or ""))
        self.daily_detail_edit.setPlainText(str(r["detail"] or ""))
        with db_session() as con:
            stage_set = con.execute(
                "SELECT template_id FROM task_stage_sets WHERE task_kind='daily' AND task_uuid=?",
                (str(task_id),)
            ).fetchone()
        self.refresh_daily_stage_templates(stage_set["template_id"] if stage_set else "")
        span = daily_span(r) or (date.today(), date.today())
        self.daily_date_edit.setDate(QDate(span[0].year, span[0].month, span[0].day))
        if span[1] > span[0]:
            self.daily_range_check.setChecked(True)
            self.daily_end_date_edit.setDate(QDate(span[1].year, span[1].month, span[1].day))
        self.daily_carry_check.setChecked(bool(r["carry_over"]))
        self.daily_time_edit.setText(safe_hm(r["due_time"], "09:00"))
        self.daily_interval_spin.setValue(int(r["reminder_interval"] or 0))
        self.daily_until_edit.setText(safe_hm(r["reminder_until"], "18:00"))
        self.daily_title_edit.setFocus()
        self.daily_dialog.exec()
        self.daily_edit_id = None

    def clear_daily_form(self):
        self.daily_edit_id = None
        self.daily_title_edit.clear()
        self.daily_category_combo.set_value("")
        self.daily_detail_edit.clear()
        if hasattr(self, "daily_stage_template_combo"):
            self.daily_stage_template_combo.setCurrentIndex(0)
        self.daily_carry_check.setChecked(False)
        self.daily_range_check.setChecked(False)
        self.daily_end_date_edit.setDate(QDate.currentDate())
        self.daily_date_edit.setDate(QDate.currentDate())
        last_times = load_last_reminder_times()
        self.daily_time_edit.setText(last_times["due_time"])
        self.daily_interval_spin.setValue(0)
        self.daily_until_edit.setText(last_times["reminder_until"])

    def save_daily_task(self):
        title = self.daily_title_edit.text().strip()
        if not title:
            QMessageBox.warning(self, "입력 확인", "당일 업무명을 입력해 주세요.")
            return
        try:
            time_text = normalize_hm(self.daily_time_edit.text())
            until_text = normalize_hm(self.daily_until_edit.text())
        except ValueError:
            QMessageBox.warning(self, "입력 확인", "알림 시간과 종료 시각은 HH:MM 형식으로 입력해 주세요.")
            return
        if self.daily_interval_spin.value() > 0 and until_text < time_text:
            QMessageBox.warning(self, "입력 확인", "재알림 종료 시각은 최초 알림 이후로 설정해 주세요.")
            return
        end_text = ""
        carry = 1 if self.daily_carry_check.isChecked() else 0
        if self.daily_range_check.isChecked() and not carry:
            start_qd = self.daily_date_edit.date()
            end_qd = self.daily_end_date_edit.date()
            if end_qd < start_qd:
                QMessageBox.warning(self, "입력 확인", "종료 날짜는 시작 날짜 이후로 설정해 주세요.")
                return
            if end_qd > start_qd:   # 시작과 같은 날이면 하루짜리 업무로 등록
                end_text = end_qd.toString("yyyy-MM-dd")
        values = (
            self.daily_date_edit.date().toString("yyyy-MM-dd"), title,
            self.daily_detail_edit.toPlainText().strip(), self.daily_category_combo.value(),
            time_text, self.daily_interval_spin.value(), until_text, end_text, carry
        )
        edit_id = self.daily_edit_id
        with db_session() as con:
            if edit_id:
                con.execute("""UPDATE daily_tasks SET due_date=?, title=?, detail=?, category=?, due_time=?,
                    reminder_interval=?, reminder_until=?, end_date=?, carry_over=?, last_reminded_at=NULL WHERE id=?""",
                    values + (edit_id,))
            else:
                cur = con.execute("""INSERT INTO daily_tasks
                    (due_date,title,detail,category,due_time,reminder_interval,reminder_until,end_date,carry_over,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    values + (datetime.now().isoformat(timespec="seconds"),))
                new_task_id = cur.lastrowid
                selected_template_id = self.daily_stage_template_combo.currentData()
                if selected_template_id:
                    self.create_daily_task_stage_snapshot(con, new_task_id, selected_template_id)
            # 기존 업무를 수정할 때 단계가 아직 연결되지 않았고 템플릿을 골랐다면 최초 연결합니다.
            if edit_id:
                existing_set = con.execute(
                    "SELECT id FROM task_stage_sets WHERE task_kind='daily' AND task_uuid=?",
                    (str(edit_id),)
                ).fetchone()
                selected_template_id = self.daily_stage_template_combo.currentData()
                if not existing_set and selected_template_id:
                    self.create_daily_task_stage_snapshot(con, edit_id, selected_template_id)
        save_last_reminder_times(time_text, until_text)
        saved_day = self.daily_date_edit.date()
        saved_date_obj = date(saved_day.year(), saved_day.month(), saved_day.day())
        if edit_id:
            if saved_date_obj > date.today():
                for toast in list(self.persistent_notifications):
                    try:
                        if getattr(toast, "task_key", None) == ("daily", int(edit_id)) \
                                and getattr(toast, "layer_id", ACTIVE_LAYER_ID) == ACTIVE_LAYER_ID:
                            toast.dismissed_by_user = True
                            toast.close()
                    except RuntimeError:
                        continue
                delete_active_notification("daily", int(edit_id))
            self.compact_day_order(target_date=date.today())
        self.clear_daily_form()
        self.set_daily_view_date(saved_date_obj, refresh=False)
        self.refresh_all()
        self.daily_dialog.accept()   # 등록 창 닫기
        self.check_reminders_now(layer_id=ACTIVE_LAYER_ID)
        QMessageBox.information(self, "저장 완료", "수정했습니다." if edit_id else
                                ("계속 업무를 등록했습니다. 완료할 때까지 매 근무일 자동으로 올라옵니다." if carry else
                                 "기간 업무를 등록했습니다." if end_text else "당일 업무를 등록했습니다."))

    def refresh_daily_tasks(self):
        today = date.today()
        if self.daily_view_follow_today and self.daily_view_date != today:
            self.set_daily_view_date(today, refresh=False)  # 자정이 지나면 새 오늘로 이동
        view_day = self.daily_view_date
        with db_session() as con:
            rows = con.execute("""SELECT * FROM daily_tasks
                WHERE due_date<=? AND COALESCE(NULLIF(end_date,''),due_date)>=?
                ORDER BY CASE WHEN status='미완료' THEN 0 ELSE 1 END,
                         CASE WHEN sort IS NULL THEN 1 ELSE 0 END, sort, due_time, id""",
                (view_day.isoformat(), view_day.isoformat())).fetchall()
        done_count = sum(1 for r in rows if r["status"] == "완료")
        day_text = f"{view_day.month}월 {view_day.day}일 ({WEEKDAYS[view_day.weekday()][0]})"
        if view_day == today:
            day_text = "오늘 · " + day_text
        daily_info_text = (
            f"{day_text} — 당일 업무 {len(rows)}건 (완료 {done_count}건)" if rows
            else f"{day_text} — 등록된 당일 업무가 없습니다.")
        self.daily_view_info.setText(daily_info_text)
        self.daily_view_info.setToolTip(daily_info_text)
        cards = []
        for r in rows:
            tid = r["id"]
            span = daily_span(r)
            note = ""
            if span and span[1] > span[0]:
                note = f"{span[0].month:02d}-{span[0].day:02d} ~ {span[1].month:02d}-{span[1].day:02d}"
            if r["carry_over"]:
                note = "🔁 계속 업무"
            with db_session() as con:
                stage_summary = con.execute(
                    """SELECT ss.id, ss.task_completed,
                              COUNT(ts.id) AS total,
                              SUM(CASE WHEN ts.completed=1 THEN 1 ELSE 0 END) AS done
                       FROM task_stage_sets ss
                       LEFT JOIN task_stages ts ON ts.stage_set_id=ss.id
                       WHERE ss.task_kind='daily' AND ss.task_uuid=?
                       GROUP BY ss.id""", (str(tid),)
                ).fetchone()
            if stage_summary:
                total = int(stage_summary["total"] or 0)
                done = int(stage_summary["done"] or 0)
                pct = int(done * 100 / total) if total else 0
                stage_note = f"단계 {pct}% ({done}/{total})"
                note = (note + " · " if note else "") + stage_note
                if stage_summary["task_completed"]:
                    note += " · 업무 전체 완료"
            card = TaskRow(
                tid, str(r["title"] or ""), r["due_time"], str(r["category"] or ""), str(r["detail"] or ""),
                r["status"], r["completed_at"],
                on_set_status=lambda key, done: self.set_daily_status(key, done),
                on_open=self.open_daily_edit, note=note,
                menu_actions=[("단계 진행", lambda t=tid: self.open_daily_stages(t)),
                              ("수정", lambda t=tid: self.open_daily_edit(t)),
                              ("삭제", lambda t=tid: self.delete_daily_task(t))],
                tooltip="더블클릭하면 수정 창이 열립니다",
                on_drag_out=self.add_task_notification_from_drag,
                ordinal=(sort_number(r["sort"]) if r["status"] != "완료" else None))
            cards.append((tid, card))
        self.daily_cards.set_cards(cards, "등록된 당일 업무가 없습니다.")

    def open_daily_stages(self, task_id):
        """업무별 단계 체크 및 전체 업무 완료를 별도로 관리합니다."""
        with db_session() as con:
            stage_set = con.execute(
                "SELECT * FROM task_stage_sets WHERE task_kind='daily' AND task_uuid=?",
                (str(task_id),)
            ).fetchone()
            task = con.execute("SELECT title FROM daily_tasks WHERE id=?", (task_id,)).fetchone()
            if stage_set is None:
                QMessageBox.information(self, "단계별 업무", "이 업무에는 단계 템플릿이 연결되어 있지 않습니다.")
                return
            stage_rows = con.execute(
                "SELECT * FROM task_stages WHERE stage_set_id=? ORDER BY sort_order, rowid",
                (stage_set["id"],)
            ).fetchall()

        dlg = QDialog(self)
        dlg.setWindowTitle("단계별 업무 진행")
        dlg.setMinimumWidth(520)
        layout = QVBoxLayout(dlg)
        heading = QLabel(str(task["title"] if task else "업무") + " — 단계 진행")
        heading.setStyleSheet("font-size: 15pt; font-weight: 700;")
        layout.addWidget(heading)
        checkboxes = []
        parent_boxes = {}
        for row in stage_rows:
            parent_id = str(row["parent_id"] or "")
            depth = 1 if parent_id else 0
            cb = QCheckBox(("　└ " if depth else "") + str(row["title"]))
            cb.setChecked(bool(row["completed"]))
            cb.setProperty("stage_id", str(row["id"]))
            if depth:
                cb.setStyleSheet("margin-left: 22px;")
            layout.addWidget(cb)
            checkboxes.append((row, cb))
            if not depth:
                parent_boxes[str(row["id"])] = cb

        progress = QProgressBar()
        layout.addWidget(progress)
        def update_progress():
            total = len(checkboxes)
            done = sum(1 for _, box in checkboxes if box.isChecked())
            progress.setRange(0, max(total, 1))
            progress.setValue(done)
            progress.setFormat(f"단계 진행률 {int(done * 100 / total) if total else 0}% ({done}/{total})")
        update_progress()

        def save_stage(row, checked):
            now = datetime.now().isoformat(timespec="seconds")
            with db_session() as con:
                con.execute(
                    "UPDATE task_stages SET completed=?, completed_at=?, updated_at=? WHERE id=?",
                    (int(checked), now if checked else None, now, str(row["id"]))
                )
                con.execute(
                    "INSERT INTO stage_history(id,stage_set_id,stage_id,action,changed_at,note) VALUES(?,?,?,?,?,?)",
                    (str(uuid.uuid4()), str(stage_set["id"]), str(row["id"]),
                     "completed" if checked else "reopened", now, "")
                )
            update_progress()

        for row, cb in checkboxes:
            cb.toggled.connect(lambda checked, r=row: save_stage(r, checked))

        overall = QCheckBox("업무 전체 완료")
        overall.setChecked(bool(stage_set["task_completed"]))
        layout.addWidget(overall)
        def set_overall(checked):
            now = datetime.now().isoformat(timespec="seconds")
            with db_session() as con:
                con.execute(
                    "UPDATE task_stage_sets SET task_completed=?, task_completed_at=?, updated_at=? WHERE id=?",
                    (int(checked), now if checked else None, now, str(stage_set["id"]))
                )
            # 단계 완료와 업무 전체 완료는 별개로 저장하며 알림 설정은 건드리지 않습니다.
        overall.toggled.connect(set_overall)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dlg.reject)
        buttons.accepted.connect(dlg.accept)
        layout.addWidget(buttons)
        dlg.exec()
        self.refresh_daily_tasks()

    def set_daily_status(self, task_id, done):
        with db_session() as con:
            if done:
                con.execute("UPDATE daily_tasks SET status='완료',completed_at=? WHERE id=?",
                            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), task_id))
            else:
                con.execute("UPDATE daily_tasks SET status='미완료',completed_at=NULL,last_reminded_at=NULL WHERE id=?",
                            (task_id,))
        self.compact_day_order(target_date=self.daily_view_date,
                               uncompleted_ident=(None if done else ("daily", int(task_id))))
        def _after():
            self.refresh_all()
            if not done:
                self.check_reminders_now(layer_id=ACTIVE_LAYER_ID)
        QTimer.singleShot(0, _after)

    def delete_daily_task(self, task_id):
        if QMessageBox.question(self, "삭제 확인", "이 당일 업무를 삭제할까요?") != QMessageBox.Yes:
            return
        with db_session() as con:
            con.execute("DELETE FROM daily_tasks WHERE id=?", (task_id,))
        self.compact_day_order(target_date=self.daily_view_date)
        self.clear_daily_form()
        self.refresh_all()

    def _build_tasks(self):
        self.task_edit_id = None   # 수정 중인 반복 업무 id (새로 등록할 땐 None)
        self.task_edit_end = ""
        layout = QVBoxLayout(self.tasks_tab)
        form_box = QGroupBox("반복 업무 등록")
        form_box.setStyleSheet("QGroupBox { padding: 8px 14px 4px; margin-top: 12px; }")  # 위아래 여백 축소
        form = QFormLayout(form_box)
        form.setVerticalSpacing(5)
        form.setContentsMargins(10, 6, 10, 4)
        form.setHorizontalSpacing(18)
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("업무명 입력")
        self.category_combo = CategoryCombo()
        row1 = self._make_category_row(self.title_edit, self.category_combo)
        form.addRow("업무명 / 분류", row1)
        self.detail_edit = QLineEdit()
        self.detail_edit.setPlaceholderText("상세 내용")
        form.addRow("상세 내용", self.detail_edit)

        self.freq_combo = QComboBox()
        self.freq_combo.addItems(list(LABEL_FREQS.keys()))
        self.freq_combo.currentTextChanged.connect(self.toggle_schedule_fields)
        self.freq_combo.setFixedWidth(120)
        self.weekday_combo = QComboBox()
        self.weekday_combo.addItems(WEEKDAYS)
        self.weekday_combo.setFixedWidth(120)
        self.monthday_spin = QSpinBox()
        self.monthday_spin.setRange(1, 31)
        self.monthday_spin.setSuffix(" 일")
        self.monthday_spin.setFixedWidth(104)
        self.interval_days_spin = QSpinBox()
        self.interval_days_spin.setRange(1, MAX_INTERVAL_DAYS)
        self.interval_days_spin.setValue(7)
        self.interval_days_spin.setSuffix(" 일마다")
        self.interval_days_spin.setToolTip("원하는 일수마다 반복합니다. (예: 4 → 4일마다, 19 → 19일마다)")
        self.interval_days_spin.setFixedWidth(116)
        self.start_date_edit = QDateEdit()
        self.start_date_edit.setCalendarPopup(True)
        self.start_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.start_date_edit.setDate(QDate.currentDate())
        self.start_date_edit.setToolTip("이 날짜가 첫 회차이고, 여기서부터 N일 간격으로 반복합니다.")
        self.start_date_edit.setFixedWidth(130)
        self.time_edit = TimeEdit("09:00")
        self.time_edit.setFixedWidth(84)
        self.reminder_interval_spin = QSpinBox()
        self.reminder_interval_spin.setRange(0, 240)
        self.reminder_interval_spin.setSingleStep(5)
        self.reminder_interval_spin.setSuffix(" 분")
        self.reminder_interval_spin.setToolTip("0분이면 재알림을 사용하지 않습니다.")
        self.reminder_interval_spin.setFixedWidth(108)
        self.reminder_until_edit = TimeEdit("18:00")
        self.reminder_until_edit.setFixedWidth(84)
        self.reminder_until_edit.setToolTip("당일 재알림 종료 시각 (HH:MM)")
        self.repeat_reminder_combo = QComboBox()
        self.repeat_reminder_combo.addItem("예정일에만 알림 (매일 반복 안 함)", 0)
        self.repeat_reminder_combo.addItem("완료할 때까지 매일 같은 시간 알림", 1)
        self.repeat_reminder_combo.setMinimumWidth(260)
        self.repeat_reminder_combo.setToolTip(
            "1회성: 예정일에 한 번 알립니다.\n"
            "완료할 때까지: 예정일 이후에도 완료를 누를 때까지 같은 시간에 매일 다시 알립니다.\n"
            "주말·공휴일 알림 여부는 아래 설정을 따릅니다.")
        self.enabled_check = QCheckBox("사용")
        self.enabled_check.setChecked(True)
        self.holiday_check = QCheckBox("주말·공휴일에도 알림")
        self.holiday_check.setToolTip("체크하면 예정일이 주말·공휴일이어도 그날 알림이 옵니다.\n"
                                      "체크하지 않으면 직전 평일로 앞당겨 알려줍니다.")

        self.start_date_edit.setToolTip("기준일(첫 회차): 이 날짜가 첫 회차이고, 여기서부터 N일 간격으로 반복합니다.")
        row2 = make_field_grid([
            [("반복", self.freq_combo), ("요일", self.weekday_combo)],
            [("매월 날짜", self.monthday_spin), ("간격", self.interval_days_spin)],
            [("기준일", self.start_date_edit), None],
        ])
        form.addRow("반복 일정", row2)

        self.end_check = QCheckBox("반복 종료일 지정")
        self.end_date_edit = QDateEdit()
        self.end_date_edit.setCalendarPopup(True)
        self.end_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.end_date_edit.setDate(QDate.currentDate().addMonths(1))
        self.end_date_edit.setFixedWidth(160)
        self.end_date_edit.setEnabled(False)
        self.end_check.toggled.connect(self.end_date_edit.setEnabled)
        end_row = QHBoxLayout()
        end_row.setSpacing(8)
        end_row.addWidget(self.end_check)
        end_row.addSpacing(14)
        end_row.addWidget(self.end_date_edit)
        end_row.addStretch(1)
        form.addRow("반복 기간", end_row)

        reminder_box = QVBoxLayout()
        reminder_box.setSpacing(8)
        reminder_box.addLayout(make_field_grid([
            [("최초 알림", self.time_edit), ("재알림 간격", self.reminder_interval_spin)],
            [("종료 시각", self.reminder_until_edit), None],
            [("반복 회차 알림", self.repeat_reminder_combo), None],
        ]))
        reminder_hint = QLabel(
            "재알림 간격은 같은 날 안에서 적용됩니다. 위 선택은 미완료 회차를 다음 날에도 같은 시간에 다시 알릴지 정합니다. "
            "주말·공휴일 알림은 아래 설정을 따릅니다.")
        reminder_hint.setObjectName("hintLabel")
        reminder_hint.setWordWrap(True)
        reminder_box.addWidget(reminder_hint)
        check_row = QHBoxLayout()
        check_row.setSpacing(18)
        check_row.addWidget(self.enabled_check)
        check_row.addWidget(self.holiday_check)
        check_row.addStretch(1)
        reminder_box.addLayout(check_row)
        form.addRow("알림 설정", reminder_box)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        for text, slot in [
            ("등록", self.save_task),
            ("입력 초기화", self.clear_task_form),
            ("취소", lambda _=False: self.task_dialog.reject()),
        ]:
            b = QPushButton(text)
            b.setAutoDefault(False)
            if text == "등록":
                b.setObjectName("primary")
                self.task_save_btn = b
            b.clicked.connect(slot)
            buttons.addWidget(b)
        buttons.addStretch()
        form.addRow(buttons)
        self.task_dialog = FormDialog("반복 업무 등록", form_box, self, min_width=600)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)
        register_btn = QPushButton("＋  반복 업무 등록")
        register_btn.setObjectName("primary")
        register_btn.clicked.connect(self.open_task_dialog)
        toolbar.addWidget(register_btn)
        self.task_count_label = QLabel("")
        self.task_count_label.setObjectName("hintLabel")
        toolbar.addWidget(self.task_count_label)
        toolbar.addStretch(1)
        layout.addLayout(toolbar)

        # 업무 1건 = 카드 1장 (웹 화면과 같은 모양). 수정/삭제 등은 카드의 ⋯ 메뉴나 더블클릭으로 합니다.
        self.task_cards = CardList()
        layout.addWidget(self.task_cards, 1)
        self.clear_task_form()

    # ---- 업무 검색 ----
    def _build_search(self):
        layout = QVBoxLayout(self.search_tab)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("검색어 입력 (업무명·분류·상세 내용, 띄어쓰기는 상관없이 찾아요)")
        self.search_edit.setClearButtonEnabled(True)
        bar.addWidget(self.search_edit, 1)
        self.search_scope_combo = QComboBox()
        self.search_scope_combo.addItems(["전체", "당일 업무", "반복 업무"])
        bar.addWidget(self.search_scope_combo)
        self.search_detail_check = QCheckBox("상세 내용도 검색")
        self.search_detail_check.setChecked(True)
        bar.addWidget(self.search_detail_check)
        self._search_compact = False
        open_btn = QPushButton("설정 탭에서 열기")
        open_btn.setToolTip("설정 탭에서 열기")
        open_btn.setAutoDefault(False)
        open_btn.clicked.connect(self.open_search_result)
        self.search_open_btn = open_btn
        bar.addWidget(open_btn)
        bar.addSpacing(TABLE_SCROLL_GAP + TABLE_SCROLL_WIDTH)  # 표 오른쪽 끝과 맞춤
        layout.addLayout(bar)

        self.search_count_label = QLabel("")
        self.search_count_label.setObjectName("hintLabel")
        layout.addWidget(self.search_count_label)

        self.search_table = QTableWidget(0, 7)
        self.search_table.setHorizontalHeaderLabels(["구분", "업무명", "분류", "일정", "시간", "상태", "상세 내용"])
        self.search_table.verticalHeader().setDefaultSectionSize(40)
        self.search_table.setAlternatingRowColors(True)
        self.search_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.search_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.search_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.search_table.setWordWrap(False)
        header = self.search_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(6, QHeaderView.Stretch)
        for col, width in ((0, 80), (2, 110), (3, 160), (4, 70), (5, 80)):
            self.search_table.setColumnWidth(col, width)
        self.search_table.cellDoubleClicked.connect(self.open_search_result)
        layout.addWidget(wrap_table_with_scrollbar(self.search_table), 1)

        # 글자를 칠 때마다 바로 찾되, 너무 자주 다시 그리지 않도록 잠깐 기다립니다.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self.refresh_search)
        self.search_edit.textChanged.connect(lambda *_a: self._search_timer.start())
        self.search_edit.returnPressed.connect(self.refresh_search)
        self.search_scope_combo.currentIndexChanged.connect(lambda *_a: self.refresh_search())
        self.search_detail_check.toggled.connect(lambda *_a: self.refresh_search())
        self.refresh_search()

    def refresh_search(self):
        self._search_timer.stop()
        query = self.search_edit.text()
        table = self.search_table
        selected_key = None
        current = table.currentRow()
        if current >= 0 and table.item(current, 0) is not None:
            selected_key = table.item(current, 0).data(Qt.UserRole)
        scroll = table.verticalScrollBar().value()
        table.setRowCount(0)
        if not normalize_search_text(query):
            self.search_count_label.setText("검색어를 입력하면 반복 업무와 당일 업무에서 찾아 보여 드려요.")
            return
        scope = self.search_scope_combo.currentText()
        use_detail = self.search_detail_check.isChecked()
        today = date.today().isoformat()
        rows = []
        with db_session() as con:
            recurring = con.execute("SELECT * FROM tasks ORDER BY title").fetchall() if scope != "당일 업무" else []
            daily = con.execute("SELECT * FROM daily_tasks ORDER BY due_date DESC, due_time, title").fetchall() \
                if scope != "반복 업무" else []
        recurring_count = daily_count = 0
        for r in recurring:
            fields = [r["title"], r["category"]] + ([r["detail"]] if use_detail else [])
            if not task_matches_query(query, fields):
                continue
            schedule = task_schedule_text(r)
            end_text = str(r["end_date"] or "")
            if end_text and end_text < today:
                status = "종료"
            else:
                status = "사용 중" if r["enabled"] else "중지"
            tip = f"종료일 {end_text}" if end_text else ""
            rows.append(("task:%d" % r["id"], ["반복", r["title"], r["category"], schedule,
                                                r["due_time"], status, r["detail"]], tip, r["detail"]))
            recurring_count += 1
        for r in daily:
            fields = [r["title"], r["category"]] + ([r["detail"]] if use_detail else [])
            if not task_matches_query(query, fields):
                continue
            span = daily_span(r)
            if span:
                schedule, tip = format_daily_period(span)
            else:
                schedule, tip = str(r["due_date"] or ""), ""
            rows.append(("daily:%d" % r["id"], ["당일", r["title"], r["category"], schedule,
                                                 r["due_time"], r["status"], r["detail"]], tip, r["detail"]))
            daily_count += 1
        restore_row = -1
        for key, values, tip, detail in rows:
            values = list(values)
            values[6] = " ".join(str(values[6] or "").split())        # 상세 내용은 한 줄로 보여줌
            self._append_row(table, values, key)
            row = table.rowCount() - 1
            if tip:
                table.item(row, 3).setToolTip(tip)
            if detail:
                full = str(detail)
                table.item(row, 1).setToolTip(full)
                table.item(row, 6).setToolTip(full)
            if key == selected_key:
                restore_row = row
        if restore_row >= 0:
            table.selectRow(restore_row)
        table.verticalScrollBar().setValue(scroll)
        if rows:
            self.search_count_label.setText(
                f"검색 결과 {len(rows)}건  (반복 업무 {recurring_count}건 · 당일 업무 {daily_count}건)  "
                "· 더블클릭하면 설정 탭에서 열립니다.")
        else:
            self.search_count_label.setText("검색 결과가 없습니다.")

    def open_search_result(self, *_args):
        """검색 결과를 더블클릭(또는 버튼)하면 해당 설정 탭으로 이동해 그 업무를 선택합니다."""
        row = self.search_table.currentRow()
        if row < 0 or self.search_table.item(row, 0) is None:
            QMessageBox.information(self, "업무 검색", "열어 볼 업무를 먼저 선택해 주세요.")
            return
        kind, raw_id = str(self.search_table.item(row, 0).data(Qt.UserRole)).split(":", 1)
        task_id = int(raw_id)
        if kind == "daily":
            with db_session() as con:
                drow = con.execute("SELECT due_date FROM daily_tasks WHERE id=?", (task_id,)).fetchone()
            if drow is None:
                self.refresh_search()
                return
            try:
                self.set_daily_view_date(date.fromisoformat(drow["due_date"]), refresh=False)
            except ValueError:
                pass
            page, cards = PAGE_DAILY, self.daily_cards
        else:
            page, cards = PAGE_TASKS, self.task_cards
        self.go_page(page)
        self.refresh_all()  # 최신 내용으로 목록을 맞춘 뒤 해당 카드로 이동
        cards.pick(task_id)

    # ---------------- 메모 ----------------
    def _build_memo(self):
        layout = QVBoxLayout(self.memo_tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.memo_search_edit = QLineEdit()
        self.memo_search_edit.setPlaceholderText("메모 검색 (제목·내용, 띄어쓰기는 상관없이 찾아요)")
        self.memo_search_edit.setClearButtonEnabled(True)
        bar.addWidget(self.memo_search_edit, 1)
        add_btn = QPushButton("＋  새 메모")
        add_btn.setObjectName("primary")
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.setToolTip("새 메모 쓰기")
        add_btn.clicked.connect(lambda _=False: self.open_memo_dialog())
        bar.addWidget(add_btn)
        bar.addSpacing(TABLE_SCROLL_GAP + TABLE_SCROLL_WIDTH)   # 카드 목록 오른쪽 스크롤바와 맞춤
        layout.addLayout(bar)

        self.memo_info_label = QLabel("")
        self.memo_info_label.setObjectName("hintLabel")
        layout.addWidget(self.memo_info_label)

        self.memo_cards = CardList()
        layout.addWidget(self.memo_cards, 1)

        self._memo_timer = QTimer(self)
        self._memo_timer.setSingleShot(True)
        self._memo_timer.setInterval(150)
        self._memo_timer.timeout.connect(self.refresh_memos)
        self.memo_search_edit.textChanged.connect(lambda *_a: self._memo_timer.start())
        self.refresh_memos()

    def refresh_memos(self):
        if not hasattr(self, "memo_cards"):
            return
        self._memo_timer.stop()
        query = self.memo_search_edit.text()
        try:
            with db_session() as con:
                rows = [dict(r) for r in con.execute(
                    "SELECT id, title, body, pinned, created_at, edited_at FROM memo "
                    "ORDER BY pinned DESC, edited_at DESC, created_at DESC").fetchall()]
        except Exception as exc:
            log_error(f"메모 목록 오류: {type(exc).__name__}: {exc}")
            return
        q = query.strip()
        pinned = sum(1 for r in rows if r["pinned"])
        shown = [r for r in rows if not q or task_matches_query(q, [r.get("title") or "", r.get("body") or ""])]
        if rows:
            info = f"메모 {len(rows)}개"
            if pinned:
                info += f" · 고정 {pinned}개"
            if q:
                info += f" · 검색 결과 {len(shown)}개"
        else:
            info = "검색 결과가 없습니다." if q else "저장된 메모가 없습니다."
        self.memo_info_label.setText(info)
        if shown:
            empty_text = ""
        elif rows:
            empty_text = "검색 결과가 없습니다.\n다른 검색어로 찾아보세요."
        else:
            empty_text = "저장된 메모가 없습니다.\n오른쪽 위 [＋ 새 메모]로 첫 메모를 적어 보세요."
        cards = [(str(r["id"]), MemoCard(r, on_open=self.open_memo_dialog, on_pin=self.toggle_memo_pin))
                 for r in shown]
        self.memo_cards.set_cards(cards, empty_text)

    def open_memo_dialog(self, memo_id=None):
        memo_id = str(memo_id) if memo_id else None
        memo = None
        if memo_id:
            with db_session() as con:
                memo = con.execute("SELECT * FROM memo WHERE id=?", (memo_id,)).fetchone()
            if memo is None:
                self.refresh_memos()
                return
        dlg = MemoDialog(self, memo)
        accepted = dlg.exec() == QDialog.Accepted
        if dlg.deleted:
            self.refresh_memos()
            return
        if not accepted:
            return
        values = dlg.values()
        now = datetime.now().isoformat(timespec="seconds")
        with db_session() as con:
            if memo_id:
                con.execute("UPDATE memo SET title=?, body=?, pinned=?, edited_at=?, dirty=1 WHERE id=?",
                            (values["title"], values["body"], values["pinned"], now, memo_id))
            else:
                con.execute("INSERT INTO memo(id, title, body, pinned, created_at, edited_at, dirty) "
                            "VALUES(?,?,?,?,?,?,1)",
                            (str(uuid.uuid4()), values["title"], values["body"], values["pinned"], now, now))
        self.refresh_memos()

    def toggle_memo_pin(self, memo_id):
        memo_id = str(memo_id)
        with db_session() as con:
            row = con.execute("SELECT pinned FROM memo WHERE id=?", (memo_id,)).fetchone()
            if row is None:
                return
            con.execute("UPDATE memo SET pinned=?, dirty=1 WHERE id=?", (0 if row["pinned"] else 1, memo_id))
        self.refresh_memos()

    def toggle_schedule_fields(self, text=None):
        freq = LABEL_FREQS.get(self.freq_combo.currentText(), "weekly")
        self.weekday_combo.setEnabled(freq == "weekly")
        self.monthday_spin.setEnabled(freq == "monthly")
        self.interval_days_spin.setEnabled(freq == "interval")
        self.start_date_edit.setEnabled(freq == "interval")

    def refresh_manual(self):
        """상단 새로고침 버튼: 화면·알림을 즉시 갱신하고, 온라인 동기화가 켜져 있으면 백그라운드로 동기화합니다."""
        self.refresh_all()
        self.check_reminders_now(layer_id=ACTIVE_LAYER_ID, ensure=True)
        if self._sync_ready() and not self.sync_busy:
            self.start_sync(manual=False)

    def refresh_all(self):
        ensure_occurrences(35)
        self._sync_header_date_label()
        self.refresh_dashboard()
        self.refresh_daily_tasks()
        self.refresh_tasks()
        self.refresh_calendar()
        if self.stack.currentIndex() == PAGE_SEARCH:
            self.refresh_search()
        self.refresh_notification_states()
        self.refresh_stage_tasks()
        self.refresh_memos()

    def refresh_dashboard(self):
        if self.dash_follow_today and self.dash_date != date.today():
            self.set_dashboard_date(date.today(), refresh=False)  # 자정이 지나면 새 오늘로 이동
        today = self.dash_date  # 아래 코드의 today 는 '조회 중인 날짜'
        if today > date.today():
            ensure_occurrences(days_ahead=14, start=today)  # 먼 미래 날짜도 회차를 만들어 보여줌
        with db_session() as con:
            recurring = con.execute("""
                SELECT o.id AS occurrence_id, o.status, o.due_date, o.completed_at, t.*
                FROM occurrences o JOIN tasks t ON t.id=o.task_id
                WHERE o.due_date BETWEEN ? AND ? AND (t.enabled=1 OR o.status='완료')
                  AND (COALESCE(t.end_date,'')='' OR o.due_date<=t.end_date)
                ORDER BY t.due_time, t.title
            """, (today.isoformat(), (today + timedelta(days=35)).isoformat())).fetchall()
            daily = con.execute(
                "SELECT * FROM daily_tasks WHERE due_date<=? AND COALESCE(NULLIF(end_date,''),due_date)>=? "
                "ORDER BY due_time, title", (today.isoformat(), today.isoformat())).fetchall()
        rows = []
        for r in recurring:
            due_day = date.fromisoformat(r["due_date"])
            if alert_date_for(due_day, bool(r["holiday_alert"])) == today:
                frequency = {
                    "daily": "[매일]",
                    "weekly": "[매주]",
                    "monthly": "[매월]",
                    "interval": f"[{task_interval_days(r)}일마다]",
                }.get(r["frequency"], "")
                note = f"예정일 {due_day.month}/{due_day.day}" if due_day != today else ""
                rows.append({
                    "time": r["due_time"], "title": r["title"], "category": r["category"],
                    "detail": r["detail"], "status": r["status"],
                    "key": f"occ:{r['occurrence_id']}", "display_title": r["title"],
                    "completed_at": r["completed_at"], "note": note,
                    "sort": sort_number(r["sort"]) if "sort" in r.keys() else None,
                    "kind": "occurrence", "rid": r["id"], "frequency": frequency,
                    "enabled": bool(r["enabled"]),
                })
        for r in daily:
            span = daily_span(r)
            note = ""
            if span and span[1] > span[0]:
                note = f"{span[0].month:02d}-{span[0].day:02d} ~ {span[1].month:02d}-{span[1].day:02d}"
            rows.append({
                "time": r["due_time"], "title": r["title"], "category": r["category"],
                "detail": r["detail"], "status": r["status"], "key": f"daily:{r['id']}",
                "display_title": r["title"], "completed_at": r["completed_at"], "note": note,
                "sort": sort_number(r["sort"]) if "sort" in r.keys() else None,
                "kind": "daily", "rid": r["id"], "frequency": "",
            })
        # 오늘 날짜의 미완료 우선순위에 빈틈이 있으면(이미 완료된 중간 업무 등) 1..K로 자동 정렬합니다.
        if today == date.today() and self.compact_day_order(target_date=today, rows_override=rows):
            with db_session() as con:
                sort_daily = {int(r["id"]): sort_number(r["sort"]) for r in con.execute(
                    "SELECT id, sort FROM daily_tasks WHERE due_date<=? AND COALESCE(NULLIF(end_date,''),due_date)>=?",
                    (today.isoformat(), today.isoformat())).fetchall()}
                sort_tasks = {int(r["id"]): sort_number(r["sort"]) for r in con.execute(
                    "SELECT id, sort FROM tasks").fetchall()}
            for row in rows:
                row["sort"] = sort_daily.get(int(row["rid"])) if row["kind"] == "daily" else sort_tasks.get(int(row["rid"]))
        # 기본은 미완료 먼저 + 사용자가 매긴 순서 번호순(번호 없는 항목은 시간순·제목순으로 뒤에, 완료는 맨 아래).
        rows = ordered_dashboard_items(rows, getattr(self, "dash_sort_mode", "order"))
        self._dash_rows = rows
        self._render_dashboard()

    def _query_day_rows_for_compaction(self, target_date, layer_id=None):
        """지정 날짜의 반복·당일 업무 목록을 우선순위 재계산용 dict 목록으로 조회합니다."""
        day = target_date or date.today()
        lid = layer_id or current_layer_id()
        rows = []
        with layer_context(lid), db_session() as con:
            recurring = con.execute("""
                SELECT o.id AS occurrence_id, o.status, o.due_date, o.completed_at, t.*
                FROM occurrences o JOIN tasks t ON t.id=o.task_id
                WHERE o.due_date BETWEEN ? AND ? AND (t.enabled=1 OR o.status='완료')
                  AND (COALESCE(t.end_date,'')='' OR o.due_date<=t.end_date)
                ORDER BY t.due_time, t.title
            """, (day.isoformat(), (day + timedelta(days=35)).isoformat())).fetchall()
            disabled_numbered = con.execute(
                "SELECT id, title, due_time, sort FROM tasks WHERE enabled=0 AND sort IS NOT NULL"
            ).fetchall()
            daily = con.execute(
                "SELECT * FROM daily_tasks WHERE due_date<=? AND COALESCE(NULLIF(end_date,''),due_date)>=? "
                "ORDER BY due_time, title", (day.isoformat(), day.isoformat())).fetchall()
        for r in recurring:
            due_day = date.fromisoformat(r["due_date"])
            if alert_date_for(due_day, bool(r["holiday_alert"])) == day:
                rows.append({
                    "kind": "occurrence", "rid": int(r["id"]),
                    "status": r["status"], "enabled": bool(r["enabled"]),
                    "sort": sort_number(r["sort"]) if "sort" in r.keys() else None,
                    "time": r["due_time"], "title": r["title"],
                    "completed_at": r["completed_at"],
                })
        for r in disabled_numbered:
            rows.append({
                "kind": "occurrence", "rid": int(r["id"]),
                "status": "완료", "enabled": False,
                "sort": sort_number(r["sort"]),
                "time": r["due_time"], "title": r["title"], "completed_at": "",
            })
        for r in daily:
            rows.append({
                "kind": "daily", "rid": int(r["id"]),
                "status": r["status"], "enabled": True,
                "sort": sort_number(r["sort"]) if "sort" in r.keys() else None,
                "time": r["due_time"], "title": r["title"],
                "completed_at": r["completed_at"],
            })
        return rows

    def compact_day_order(self, target_date=None, layer_id=None, uncompleted_ident=None, rows_override=None):
        """완료·비활성·삭제로 중간 우선순위가 빠졌을 때 남은 미완료 업무 순위를 1..K로 당겨 DB에 반영합니다."""
        lid = layer_id or current_layer_id()
        try:
            rows = rows_override if rows_override is not None else self._query_day_rows_for_compaction(target_date, lid)
            updates = compute_compacted_sort_updates(rows, uncompleted_ident=uncompleted_ident)
            if not updates:
                return 0
            changed = 0
            with layer_context(lid), db_session() as con:
                for kind, rid, new_sort in updates:
                    table = "daily_tasks" if kind == "daily" else "tasks"
                    cur = con.execute(f"SELECT sort FROM {table} WHERE id=?", (rid,)).fetchone()
                    if cur is None or sort_number(cur["sort"]) == new_sort:
                        continue
                    con.execute(f"UPDATE {table} SET sort=?, dirty=1 WHERE id=?", (new_sort, rid))
                    changed += 1
            if changed:
                log_error("우선순위 자동 재정렬: " + ", ".join(f"{k}:{r}={n}" for k, r, n in updates))
            return changed
        except Exception as exc:
            log_error(f"우선순위 자동 재정렬 오류: {type(exc).__name__}: {exc}")
            return 0

    def set_dash_sort_mode(self, mode):
        """오늘의 업무 정렬 방식을 바꾸고 ui_settings 에 저장합니다."""
        mode = str(mode or "order")
        if mode not in ORDER_SORT_MODES:
            return
        self.dash_sort_mode = mode
        try:
            settings = load_ui_settings()
            settings["dash_sort_mode"] = mode
            save_ui_settings(settings)
        except Exception as exc:
            log_error(f"정렬 방식 저장 오류: {type(exc).__name__}: {exc}")
        if hasattr(self, "dash_sort_combo"):
            idx = ORDER_SORT_MODES.index(mode)
            if self.dash_sort_combo.currentIndex() != idx:
                self.dash_sort_combo.blockSignals(True)
                self.dash_sort_combo.setCurrentIndex(idx)
                self.dash_sort_combo.blockSignals(False)
        self.refresh_dashboard()

    def auto_sort_dashboard(self):
        """업무 순서 번호를 위에서부터 1..N으로 빈틈없이 다시 매기고 순서 번호순으로 정렬합니다."""
        if getattr(self, "dash_sort_mode", "order") != "order":
            self.set_dash_sort_mode("order")
        else:
            self.refresh_dashboard()
        rows = list(getattr(self, "_dash_rows", []))
        if not rows:
            return
        self.apply_dashboard_order(rows)

    def move_dashboard_item(self, key, delta):
        """▲▼ 버튼·Alt+↑/↓: 오늘의 업무에서 미완료 항목을 위/아래로 한 칸 옮깁니다."""
        if getattr(self, "dash_sort_mode", "order") != "order":
            self.set_dash_sort_mode("order")
        rows = list(getattr(self, "_dash_rows", []))
        incomplete = [r for r in rows if r.get("status") != "완료"]
        completed = [r for r in rows if r.get("status") == "완료"]
        idx = next((i for i, r in enumerate(incomplete) if r["key"] == key), -1)
        target = idx + delta
        if idx < 0 or target < 0 or target >= len(incomplete):
            return
        item = incomplete.pop(idx)
        incomplete.insert(target, item)
        self.apply_dashboard_order(incomplete + completed)

    def apply_dashboard_order(self, ordered_rows):
        """ordered_rows 순서대로 미완료는 1..K, 완료 반복은 K+1.., 완료 당일은 None으로 저장합니다."""
        seen = set()
        incomplete_rows = []
        completed_repeat = []
        completed_daily = []
        for row in ordered_rows:
            ident = (row["kind"], int(row["rid"]))
            if ident in seen:
                continue
            seen.add(ident)
            if row.get("status") == "완료":
                if row["kind"] == "daily":
                    completed_daily.append(row)
                else:
                    completed_repeat.append(row)
            else:
                incomplete_rows.append(row)
        plan = []
        n = 0
        for row in incomplete_rows:
            n += 1
            plan.append((row["kind"], int(row["rid"]), n))
        for row in completed_repeat:
            if sort_number(row.get("sort")) is not None:
                n += 1
                plan.append((row["kind"], int(row["rid"]), n))
        for row in completed_daily:
            plan.append((row["kind"], int(row["rid"]), None))
        changed = 0
        try:
            with db_session() as con:
                for kind, rid, number in plan:
                    table = "daily_tasks" if kind == "daily" else "tasks"
                    cur = con.execute(f"SELECT sort FROM {table} WHERE id=?", (rid,)).fetchone()
                    if cur is None or sort_number(cur["sort"]) == number:
                        continue
                    con.execute(f"UPDATE {table} SET sort=?, dirty=1 WHERE id=?", (number, rid))
                    changed += 1
        except Exception as exc:
            log_error(f"업무 순서 저장 오류: {type(exc).__name__}: {exc}")
            return 0
        if changed:
            self.refresh_dashboard()
            self.refresh_daily_tasks()
            self.refresh_tasks()
            self.refresh_notification_states()
            log_error("업무 순서 저장: " + ", ".join(f"{k}:{r}={nn}" for k, r, nn in plan))
        return changed

    # ── 오늘의 업무 드래그 정렬(⠿ 손잡이) ──
    @staticmethod
    def _dash_row_css(row, css):
        try:
            row.setStyleSheet(css)
        except RuntimeError:
            pass

    def _dash_drag_clear_marks(self):
        for r in getattr(self, "_dash_order_rows", []):
            self._dash_row_css(r, "")

    def _dash_reorder_start(self, row):
        if getattr(self, "dash_sort_mode", "order") != "order" or self.dash_filter != "all":
            return
        self._dash_drag_row = row
        self._dash_drag_changed = False
        self._dash_row_css(row, f"QFrame#taskRow {{ border: 2px solid {ACCENT}; border-radius: 10px; }}")

    def _dash_reorder_move(self, row, global_pos):
        all_rows = list(getattr(self, "_dash_order_rows", []))
        if row not in all_rows:
            return
        others = [r for r in all_rows if r is not row]
        insert_at = len(others)
        for i, r in enumerate(others):
            try:
                center_y = r.mapToGlobal(QPoint(0, r.height() // 2)).y()
            except RuntimeError:
                continue
            if global_pos.y() < center_y:
                insert_at = i
                break
        new_order = others[:insert_at] + [row] + others[insert_at:]
        if new_order == all_rows:
            return
        g = self.dash_groups.get("all") if hasattr(self, "dash_groups") else None
        if g is not None:
            g["layout"].removeWidget(row)
            g["layout"].insertWidget(insert_at, row)
        self._dash_order_rows = new_order
        self._dash_drag_changed = True
        self._dash_drag_clear_marks()
        self._dash_row_css(row, f"QFrame#taskRow {{ border: 2px solid {ACCENT}; border-radius: 10px; }}")
        if insert_at < len(others):
            self._dash_row_css(others[insert_at], f"QFrame#taskRow {{ border-top: 2px solid {ACCENT}; border-radius: 10px; }}")

    def _dash_reorder_end(self, row, global_pos=None):
        if getattr(self, "_dash_drag_row", None) is None:
            return
        self._dash_drag_row = None
        self._dash_drag_clear_marks()
        self._dash_row_css(row, "")
        if not getattr(self, "_dash_drag_changed", False):
            return
        self._dash_drag_changed = False
        order_keys = [r.key for r in getattr(self, "_dash_order_rows", [])]
        by_key = {r["key"]: r for r in getattr(self, "_dash_rows", [])}
        ordered = [by_key[k] for k in order_keys if k in by_key]
        for r in getattr(self, "_dash_rows", []):
            if r["key"] not in order_keys:
                ordered.append(r)
        self.apply_dashboard_order(ordered)

    def _render_dashboard(self):
        view = self.dash_date
        is_today = (view == date.today())
        day_word = "오늘" if is_today else f"{view.month}/{view.day}({WEEKDAYS[view.weekday()][0]})"
        self.stat_total.set_title(f"{day_word} 전체 업무")
        self.dash_list_title.setText(f"{day_word}의 업무 목록")
        self.dash_ring_title.setText(f"{day_word}의 진행")
        holiday = holiday_name(view)
        date_info_text = (
            f"{view.year}년 {view.month}월 {view.day}일 ({WEEKDAYS[view.weekday()]})"
            + (f" · {holiday}" if holiday else (" · 주말" if view.weekday() >= 5 else "")))
        self.dash_date_info.setText(date_info_text)
        self.dash_date_info.setToolTip(date_info_text)
        rows = self._dash_rows
        total = len(rows)
        done = sum(1 for x in rows if x["status"] == "완료")
        pending = total - done
        percent = round(done * 100 / total) if total else 0
        recurring_n = sum(1 for x in rows if str(x["key"]).startswith("occ:"))
        pending_rows = [x for x in rows if x["status"] != "완료"]
        mode = getattr(self, "dash_sort_mode", "order")

        self.stat_total.set_values(f"{total}건", f"반복 {recurring_n}건 · 당일 {total - recurring_n}건")
        self.stat_done.set_values(f"{done}건", "처리한 업무" if done else "아직 완료한 업무가 없습니다")
        earliest = min((x["time"] or "" for x in pending_rows), default="")
        self.stat_pending.set_values(
            f"{pending}건",
            f"가장 이른 알림 {earliest}" if pending_rows else "모든 업무를 완료했습니다")
        self.stat_rate.set_values(f"{percent}%", f"{done} / {total} 완료")
        self.ring.set_progress(percent, f"{percent}%", f"{done}/{total} 완료")
        if hasattr(self, "dash_side_inline"):
            self.dash_side_inline.setText(
                f"·  완료 {percent}% ({done}/{total}) · 남은 업무 {len(pending_rows)}건")

        flt = self.dash_filter
        shown = [x for x in rows if flt == "all" or (flt == "done") == (x["status"] == "완료")]
        self.list_count.setText(f"{len(shown)}건")

        if hasattr(self, "dash_sort_combo") and self.dash_sort_combo.currentIndex() != ORDER_SORT_MODES.index(mode):
            self.dash_sort_combo.blockSignals(True)
            self.dash_sort_combo.setCurrentIndex(ORDER_SORT_MODES.index(mode))
            self.dash_sort_combo.blockSignals(False)
        if hasattr(self, "dash_sort_hint"):
            if mode == "order" and flt == "all":
                self.dash_sort_hint.setText("⠿ 손잡이를 끌어 순서를 바꾸세요 (Alt+↑/↓)")
            elif mode == "order":
                self.dash_sort_hint.setText("순서 변경은 ‘전체’ 보기에서")
            else:
                numbered_n = sum(1 for r in rows if sort_number(r.get("sort")) is not None)
                self.dash_sort_hint.setText(f"저장된 순서 번호 {numbered_n}건")

        ord_map = {row["key"]: idx + 1 for idx, row in enumerate(pending_rows)}
        self._dash_task_rows = {}   # 업무 key -> (카드 위젯, 그 카드가 들어 있는 스크롤 영역)
        self._dash_picked = None
        self._dash_order_rows = []
        can_drag = (mode == "order" and flt == "all")
        group_rows = shown
        g = self.dash_groups["all"]
        g_done = sum(1 for x in group_rows if x["status"] == "완료")
        g["count"].setText(f"{len(group_rows)}건" + (f" · 완료 {g_done}" if group_rows else ""))
        scroll_value = g["scroll"].verticalScrollBar().value()
        g["host"].setUpdatesEnabled(False)
        self._clear_layout(g["layout"])
        for row in group_rows:
            key = row["key"]
            is_done = row["status"] == "완료"
            display_ord = None if is_done else (ord_map.get(key) if mode == "order" else sort_number(row.get("sort")))
            row_can_drag = can_drag and not is_done
            task_row = TaskRow(
                key, row["display_title"], row["time"], row["category"], row["detail"],
                row["status"], row["completed_at"],
                on_set_status=self.set_status_from_card, on_detail=self.show_task_detail,
                on_open=self.open_task_settings,
                on_permanent=self.permanent_from_card if str(key).startswith("occ:") else None,
                tag="반복" if str(key).startswith("occ:") else "", note=row["note"],
                on_drag_out=self.add_task_notification_from_drag,
                ordinal=display_ord,
                on_reorder_start=self._dash_reorder_start if row_can_drag else None,
                on_reorder_move=self._dash_reorder_move, on_reorder_end=self._dash_reorder_end,
                on_move_step=(lambda k, d: self.move_dashboard_item(k, d)) if (mode == "order" and not is_done) else None,
                reorder_enabled=row_can_drag)
            g["layout"].addWidget(task_row)
            self._dash_task_rows[key] = (task_row, g["scroll"])
            if not is_done:
                self._dash_order_rows.append(task_row)
        if not group_rows:
            empty = QLabel(f"{day_word} 업무가 없습니다." if flt == "all" else "해당하는 업무가 없습니다.")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet("font-size: 10pt; color: #9a9a9a; padding: 18px; background: transparent;")
            g["layout"].addWidget(empty)
        g["layout"].addStretch(1)
        g["host"].setUpdatesEnabled(True)
        QTimer.singleShot(0, lambda sc=g["scroll"], v=scroll_value: sc.verticalScrollBar().setValue(v))

        self._clear_layout(self.upcoming_layout)
        if not pending_rows:
            none_label = QLabel("남은 업무가 없습니다.")
            none_label.setObjectName("panelSub")
            self.upcoming_layout.addWidget(none_label)
        for pending_row in pending_rows[:12]:
            key = pending_row["key"]
            title = pending_row["title"]
            item = ClickableMiniRow(key, self.focus_dashboard_task, self.open_task_settings)
            item.setObjectName("miniRow")
            item.setAttribute(Qt.WA_StyledBackground, True)
            h = QHBoxLayout(item)
            h.setContentsMargins(10, 6, 10, 6)
            h.setSpacing(8)
            num = ord_map.get(key) if mode == "order" else sort_number(pending_row.get("sort"))
            if num is not None:
                h.addWidget(make_order_badge(num, small=True))
            else:
                dot = QLabel("●")
                dot.setStyleSheet(f"color: {ORANGE}; font-size: 8pt;")
                h.addWidget(dot)
            t = ElideLabel(title)
            t.setObjectName("miniTitle")
            t.setToolTip(title)
            h.addWidget(t, 1)
            tm = QLabel(pending_row["time"] or "")
            tm.setObjectName("miniTime")
            h.addWidget(tm)
            self.upcoming_layout.addWidget(item)
        if len(pending_rows) > 12:
            more = QLabel(f"외 {len(pending_rows) - 12}건")
            more.setObjectName("panelSub")
            self.upcoming_layout.addWidget(more)
        self.upcoming_layout.addStretch(1)

    def refresh_tasks(self):
        today = date.today()
        with db_session() as con:
            rows = con.execute("SELECT * FROM tasks ORDER BY CASE WHEN sort IS NULL THEN 1 ELSE 0 END, sort, id ASC").fetchall()
            occ_rows = con.execute("""SELECT o.id, o.task_id, o.due_date, o.status, t.repeat_until_done
                FROM occurrences o JOIN tasks t ON t.id=o.task_id
                WHERE (o.due_date BETWEEN ? AND ? OR
                       (t.repeat_until_done=1 AND o.due_date<? AND o.status!='완료'))
                ORDER BY o.due_date, o.id""",
                (today.isoformat(), (today + timedelta(days=35)).isoformat(), today.isoformat())).fetchall()
        # 업무별 '이번 회차': 미완료 상태로 계속 알림 중인 과거 회차를 우선,
        # 없으면 오늘 알림 회차, 그다음 가장 가까운 예정 회차를 표시합니다.
        current_occ = {}
        end_dates = {r["id"]: str(r["end_date"] or "") for r in rows}
        holiday_flags = {r["id"]: bool(r["holiday_alert"]) for r in rows}
        for o in occ_rows:
            end_text = end_dates.get(o["task_id"], "")
            if end_text and o["due_date"] > end_text:
                continue  # 종료일 이후 회차는 '이번 회차'로 보지 않음
            alert_day = alert_date_for(date.fromisoformat(o["due_date"]),
                                       holiday_flags.get(o["task_id"], False))
            is_today_alert = alert_day == today
            is_continued = (bool(o["repeat_until_done"]) and o["status"] != "완료"
                            and alert_day < today)
            cur = current_occ.get(o["task_id"])
            if (cur is None
                    or (is_continued and not cur[2])
                    or (is_today_alert and not cur[1] and not cur[2])):
                current_occ[o["task_id"]] = (o, is_today_alert, is_continued)

        cards = []
        for r in rows:
            tid = r["id"]
            enabled = bool(r["enabled"])
            when = task_schedule_text(r)
            info = f"{when} {safe_hm(r['due_time'], '09:00')}"
            interval = int(r["reminder_interval"] or 0)
            if interval > 0:
                info += f", {interval}분마다 재알림(~{safe_hm(r['reminder_until'], '18:00')})"
            end_text = str(r["end_date"] or "")
            extras = []
            if end_text:
                extras.append(f"{end_text}까지" + (" (종료됨)" if end_text < today.isoformat() else ""))
            if r["holiday_alert"]:
                extras.append("휴일에도 알림")
            if r["repeat_until_done"]:
                extras.append("완료 전 매일 알림")
            if extras:
                info += " · " + " · ".join(extras)
            sub = " · ".join(x for x in (str(r["category"] or ""), short_text(str(r["detail"] or ""))) if x)

            occ = current_occ[tid][0] if enabled and tid in current_occ else None
            occ_state = None
            if occ is not None:
                due_day = date.fromisoformat(occ["due_date"])
                occ_state = (occ["status"] == "완료", f"{due_day.month}/{due_day.day}",
                             lambda new_done, o=occ["id"]: self.set_occurrence_status(o, new_done))
            holiday_on = bool(r["holiday_alert"])
            actions = [("수정", lambda t=tid: self.open_task_edit(t)),
                       ("삭제", lambda t=tid: self.delete_task(t))]
            card = RecurringCard(
                tid, str(r["title"] or ""), info, sub, enabled,
                on_toggle=lambda key, on: self.set_task_enabled(key, on),
                on_open=self.open_task_edit, menu_actions=actions,
                tooltip="더블클릭하면 수정 창이 열립니다",
                occ_state=occ_state,
                holiday_state=(holiday_on, lambda new_on, t=tid: self.set_task_holiday_alert(t, new_on)),
                compact=getattr(self, "_tasks_card_compact", False),
                ordinal=(sort_number(r["sort"]) if enabled and not (occ is not None and occ["status"] == "완료") else None))
            cards.append((tid, card))
        self.task_count_label.setText(f"{len(rows)}건")
        self.task_cards.set_cards(cards, "등록된 반복 업무가 없습니다.")

    def set_task_enabled(self, task_id, enabled):
        with db_session() as con:
            if enabled:
                con.execute("UPDATE tasks SET enabled=1 WHERE id=?", (task_id,))
                con.execute(
                    "UPDATE occurrences SET last_reminded_at=NULL "
                    "WHERE task_id=? AND status!='완료' AND due_date>=?",
                    (task_id, date.today().isoformat()),
                )
            else:
                con.execute("UPDATE tasks SET enabled=0, sort=NULL WHERE id=?", (task_id,))
        if not enabled:
            self.compact_day_order(target_date=date.today())
        def _after():
            self.refresh_all()
            if enabled:
                self.check_reminders_now(layer_id=ACTIVE_LAYER_ID, ensure=True)
        QTimer.singleShot(0, _after)

    def set_occurrence_status(self, occurrence_id, done):
        task_id = None
        with db_session() as con:
            row = con.execute("SELECT task_id FROM occurrences WHERE id=?", (occurrence_id,)).fetchone()
            if row is not None:
                task_id = int(row["task_id"])
            if done:
                con.execute("UPDATE occurrences SET status='완료', completed_at=? WHERE id=?",
                            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), occurrence_id))
            else:
                con.execute("UPDATE occurrences SET status='미완료', completed_at=NULL, last_reminded_at=NULL, "
                            "notify_done=0, notify_done_at=NULL WHERE id=?",
                            (occurrence_id,))
        self.compact_day_order(target_date=date.today(),
                               uncompleted_ident=(None if done or task_id is None else ("occurrence", task_id)))
        if not done:
            self.check_reminders_now(layer_id=ACTIVE_LAYER_ID)
        self.refresh_after_status_change()

    def _append_row(self, table, values, row_id):
        row = table.rowCount()
        table.insertRow(row)
        for col, value in enumerate(values):
            item = QTableWidgetItem(str(value or ""))
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            table.setItem(row, col, item)
        table.item(row, 0).setData(Qt.UserRole, row_id)

    def save_task(self):
        title = self.title_edit.text().strip()
        if not title:
            QMessageBox.warning(self, "입력 확인", "업무명을 입력해 주세요.")
            return
        try:
            time_text = normalize_hm(self.time_edit.text())
        except ValueError:
            QMessageBox.warning(self, "입력 확인", "알림 시간은 09:00 형식으로 입력해 주세요.")
            return
        try:
            until_text = normalize_hm(self.reminder_until_edit.text())
        except ValueError:
            QMessageBox.warning(self, "입력 확인", "재알림 종료 시각은 18:00 형식으로 입력해 주세요.")
            return
        if until_text < time_text and self.reminder_interval_spin.value() > 0:
            QMessageBox.warning(self, "입력 확인", "재알림 종료 시각은 최초 알림 시간 이후로 설정해 주세요.")
            return
        freq = LABEL_FREQS.get(self.freq_combo.currentText())
        if not freq:
            QMessageBox.warning(self, "입력 확인", "반복 주기를 선택해 주세요.")
            return
        end_text = ""
        if self.end_check.isChecked():
            end_text = self.end_date_edit.date().toString("yyyy-MM-dd")
            # 수정할 때 원래 종료일 그대로면(이미 지난 날짜여도) 그대로 둘 수 있게 합니다.
            if self.end_date_edit.date() < QDate.currentDate() and not (self.task_edit_id and end_text == self.task_edit_end):
                QMessageBox.warning(self, "입력 확인", "반복 종료일은 오늘 이후 날짜로 설정해 주세요.")
                return
        interval_days = self.interval_days_spin.value() if freq == "interval" else 1
        start_text = self.start_date_edit.date().toString("yyyy-MM-dd") if freq == "interval" else ""
        values = (
            title, self.detail_edit.text().strip(), self.category_combo.value(),
            freq, self.weekday_combo.currentIndex(), self.monthday_spin.value(),
            time_text, self.reminder_interval_spin.value(), until_text,
            int(self.enabled_check.isChecked()), end_text, int(self.holiday_check.isChecked()),
            interval_days, start_text, int(self.repeat_reminder_combo.currentData() or 0)
        )
        edit_id = self.task_edit_id
        with db_session() as con:
            if edit_id:
                old = con.execute("SELECT * FROM tasks WHERE id=?", (edit_id,)).fetchone()
                con.execute("""UPDATE tasks SET title=?, detail=?, category=?, frequency=?, weekday=?, monthday=?,
                    due_time=?, reminder_interval=?, reminder_until=?, enabled=?, end_date=?, holiday_alert=?,
                    interval_days=?, start_date=?, repeat_until_done=?
                    WHERE id=?""", values + (edit_id,))
                if old is not None:
                    old_sched = (old["frequency"], int(old["weekday"] or 0), int(old["monthday"] or 1), old["due_time"],
                                 int(old["interval_days"] or 1), str(old["start_date"] or ""))
                    if old_sched != (values[3], values[4], values[5], values[6], values[12], values[13]):
                        # 주기/일정/시간이 바뀌었으니 오늘 이후 미완료 예정은 지우고 다시 생성
                        con.execute("DELETE FROM occurrences WHERE task_id=? AND status!='완료' AND due_date>=?",
                                    (edit_id, date.today().isoformat()))
                    else:
                        old_remind = (int(old["reminder_interval"] or 0), str(old["reminder_until"] or ""),
                                      int(old["enabled"] or 0), int(old["holiday_alert"] or 0),
                                      int(old["repeat_until_done"] or 0))
                        if old_remind != (values[7], values[8], values[9], values[11], values[14]):
                            con.execute(
                                "UPDATE occurrences SET last_reminded_at=NULL "
                                "WHERE task_id=? AND status!='완료' AND due_date>=?",
                                (edit_id, date.today().isoformat()),
                            )
                    if end_text and end_text != str(old["end_date"] or ""):
                        # 종료일 이후의 미완료 예정 회차는 지움
                        con.execute("DELETE FROM occurrences WHERE task_id=? AND status!='완료' AND due_date>?",
                                    (edit_id, end_text))
                    if not values[9]:
                        con.execute("UPDATE tasks SET sort=NULL WHERE id=?", (edit_id,))
            else:
                con.execute("""INSERT INTO tasks(title,detail,category,frequency,weekday,monthday,due_time,
                    reminder_interval,reminder_until,enabled,end_date,holiday_alert,interval_days,start_date,
                    repeat_until_done,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", values + (datetime.now().isoformat(timespec="seconds"),))
        if edit_id:
            self.compact_day_order(target_date=date.today())
        save_last_reminder_times(time_text, until_text)
        self.clear_task_form()
        self.refresh_all()
        self.task_dialog.accept()   # 등록 창 닫기
        self.check_reminders_now(layer_id=ACTIVE_LAYER_ID, ensure=True)
        QMessageBox.information(self, "저장 완료", "수정했습니다." if edit_id else "업무를 등록했습니다.")

    def open_task_dialog(self):
        """반복 업무 등록 창을 띄웁니다."""
        self.clear_task_form()
        self.task_dialog.set_heading("반복 업무 등록")
        self.task_save_btn.setText("등록")
        self.title_edit.setFocus()
        self.task_dialog.exec()

    def open_task_edit(self, task_id):
        """등록 창을 불러와 기존 반복 업무를 수정합니다."""
        with db_session() as con:
            r = con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if r is None:
            return
        self.clear_task_form()
        self.task_edit_id = task_id
        self.task_edit_end = str(r["end_date"] or "")
        self.task_dialog.set_heading("반복 업무 수정")
        self.task_save_btn.setText("저장")
        self.title_edit.setText(str(r["title"] or ""))
        self.category_combo.set_value(str(r["category"] or ""))
        self.detail_edit.setText(str(r["detail"] or ""))
        self.freq_combo.setCurrentText(FREQ_LABELS.get(r["frequency"], "매주"))
        self.weekday_combo.setCurrentIndex(int(r["weekday"] or 0))
        self.monthday_spin.setValue(int(r["monthday"] or 1))
        self.interval_days_spin.setValue(task_interval_days(r))
        start_q = QDate.fromString(task_interval_anchor(r).isoformat(), "yyyy-MM-dd")
        self.start_date_edit.setDate(start_q if start_q.isValid() else QDate.currentDate())
        self.time_edit.setText(safe_hm(r["due_time"], "09:00"))
        self.reminder_interval_spin.setValue(int(r["reminder_interval"] or 0))
        self.reminder_until_edit.setText(safe_hm(r["reminder_until"], "18:00"))
        self.repeat_reminder_combo.setCurrentIndex(1 if bool(r["repeat_until_done"]) else 0)
        self.enabled_check.setChecked(bool(r["enabled"]))
        self.holiday_check.setChecked(bool(r["holiday_alert"]))
        if self.task_edit_end:
            self.end_check.setChecked(True)
            end_q = QDate.fromString(self.task_edit_end, "yyyy-MM-dd")
            if end_q.isValid():
                self.end_date_edit.setDate(end_q)
        self.toggle_schedule_fields()
        self.title_edit.setFocus()
        self.task_dialog.exec()
        self.task_edit_id = None
        self.task_save_btn.setText("등록")

    def clear_task_form(self):
        self.task_edit_id = None
        self.task_edit_end = ""
        self.title_edit.clear()
        self.detail_edit.clear()
        self.category_combo.set_value("")
        self.freq_combo.setCurrentText("매주")
        self.weekday_combo.setCurrentIndex(0)
        self.monthday_spin.setValue(1)
        self.interval_days_spin.setValue(7)
        self.start_date_edit.setDate(QDate.currentDate())
        last_times = load_last_reminder_times()
        self.time_edit.setText(last_times["due_time"])
        self.reminder_interval_spin.setValue(0)
        self.reminder_until_edit.setText(last_times["reminder_until"])
        self.repeat_reminder_combo.setCurrentIndex(0)
        self.enabled_check.setChecked(True)
        self.holiday_check.setChecked(False)
        self.end_check.setChecked(False)
        self.end_date_edit.setDate(QDate.currentDate().addMonths(1))
        self.toggle_schedule_fields()

    def delete_task(self, task_id):
        answer = QMessageBox.question(self, "삭제 확인", "이 업무와 연결된 완료 이력도 삭제됩니다. 계속할까요?")
        if answer != QMessageBox.Yes:
            return
        with db_session() as con:
            con.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        self.compact_day_order(target_date=date.today())
        self.refresh_all()

    def selected_occurrence_id(self, table):
        return current_row_id(table)

    def set_status_from_card(self, key, done):
        kind, raw_id = str(key).split(":", 1)
        table = "daily_tasks" if kind == "daily" else "occurrences"
        rid = int(raw_id)
        uncompleted_ident = None
        with db_session() as con:
            if done:
                con.execute(f"UPDATE {table} SET status='완료', completed_at=? WHERE id=?",
                            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), rid))
            else:
                reset_notify = ", notify_done=0, notify_done_at=NULL" if table == "occurrences" else ""
                con.execute(f"UPDATE {table} SET status='미완료', completed_at=NULL, last_reminded_at=NULL{reset_notify} WHERE id=?",
                            (rid,))
                if kind == "daily":
                    uncompleted_ident = ("daily", rid)
                else:
                    row = con.execute("SELECT task_id FROM occurrences WHERE id=?", (rid,)).fetchone()
                    if row is not None:
                        uncompleted_ident = ("occurrence", int(row["task_id"]))
        self.compact_day_order(target_date=self.dash_date, uncompleted_ident=uncompleted_ident)
        if not done:
            self.check_reminders_now(layer_id=ACTIVE_LAYER_ID)
        self.refresh_after_status_change()

    def open_task_settings(self, key):
        """오늘의 업무에서 업무를 더블클릭하면 해당 설정 탭으로 이동하고 그 업무를 선택합니다."""
        kind, raw_id = str(key).split(":", 1)
        if kind == "daily":
            task_id = int(raw_id)
            page, cards = PAGE_DAILY, self.daily_cards
            with db_session() as con:
                drow = con.execute("SELECT due_date FROM daily_tasks WHERE id=?", (task_id,)).fetchone()
            if drow is None:
                return
            try:
                self.set_daily_view_date(date.fromisoformat(drow["due_date"]), refresh=False)
            except ValueError:
                pass
        else:
            with db_session() as con:
                row = con.execute("SELECT task_id FROM occurrences WHERE id=?", (int(raw_id),)).fetchone()
            if row is None:
                return
            task_id = int(row["task_id"])
            page, cards = PAGE_TASKS, self.task_cards
        self.go_page(page)
        self.refresh_all()  # 최신 내용으로 목록을 맞춘 뒤 해당 카드로 이동
        cards.pick(task_id)

    def show_task_detail(self, key):
        kind, raw_id = str(key).split(":", 1)
        with db_session() as con:
            if kind == "daily":
                r = con.execute("SELECT * FROM daily_tasks WHERE id=?", (int(raw_id),)).fetchone()
            else:
                r = con.execute("SELECT t.*, o.due_date, o.status FROM occurrences o JOIN tasks t ON t.id=o.task_id WHERE o.id=?",
                                (int(raw_id),)).fetchone()
        if r:
            when = f"예정일: {r['due_date']}"
            if kind == "daily":
                span = daily_span(r)
                if span and span[1] > span[0]:
                    when = f"기간: {span[0].isoformat()} ~ {span[1].isoformat()}"
            QMessageBox.information(self, r["title"],
                f"{when}\n시간: {r['due_time']}\n분류: {r['category'] or ''}\n상태: {r['status']}\n\n{r['detail'] or ''}")

    def _reminder_clock_tick(self):
        """매초 시각을 확인해 분이 바뀌는 즉시(1초 이내) 예정 알림을 띄웁니다."""
        try:
            now = datetime.now()
            minute_key = now.strftime("%Y-%m-%d %H:%M")
            if self.last_reminder_minute != minute_key:
                self.timer_tick()
        except Exception as exc:
            log_error(f"분 경계 알림 확인 오류: {type(exc).__name__}: {exc}")

    def check_reminders_now(self, layer_id=None, now=None, ensure=False):
        """업무 생성·수정·미완료 전환·동기화 직후에 타이머를 기다리지 않고
        지금 알림 조건을 만족하는 반복/당일/단계별 업무 알림을 즉시 띄웁니다."""
        try:
            now = now or datetime.now()
            self.expire_past_notifications()
            layer_ids = [layer["id"] for layer in list(self.layers)] if layer_id is None else [layer_id]
            for lid in layer_ids:
                try:
                    with layer_context(lid):
                        self._layer_reminders(now, new_minute=False, ensure=ensure)
                except Exception as exc:
                    log_error(f"즉시 알림 확인 오류({lid}): {type(exc).__name__}: {exc}")
            self.refresh_notification_states()
        except Exception as exc:
            log_error(f"check_reminders_now 오류: {type(exc).__name__}: {exc}")

    def timer_tick(self):
        try:
            now = datetime.now()
            self.expire_past_notifications()
            minute_key = now.strftime("%Y-%m-%d %H:%M")
            new_minute = self.last_reminder_minute != minute_key
            if new_minute:
                self.last_reminder_minute = minute_key
                self._sync_header_date_label()  # 조회 기준 날짜를 표시
            for layer in list(self.layers):   # 화면에 보이지 않는 레이어의 알림도 놓치지 않도록 모두 확인
                lid = layer["id"]
                try:
                    with layer_context(lid):
                        self._layer_reminders(now, new_minute)
                except Exception as exc:
                    log_error(f"알림 확인 오류({lid}): {type(exc).__name__}: {exc}")
            if new_minute:
                self.refresh_calendar()
            self.refresh_dashboard()
            self.refresh_daily_tasks()
            self.refresh_notification_states()
        except Exception as exc:
            log_error(f"timer_tick 오류: {type(exc).__name__}: {exc}")
            print("Timer error:", exc)

    def _layer_reminders(self, now, new_minute, ensure=False):
        """지금 layer_context 로 선택된 레이어의 반복/당일/단계별 업무 알림을 확인합니다."""
        if new_minute or ensure:
            ensure_occurrences(35)
            self.close_rolled_carry_toasts()
            self.close_previous_day_continued_toasts(now.date())
        self.check_recurring_task_reminders(now)
        self.check_daily_task_reminders(now)
        self.check_stage_task_reminders(now)   # 단계별 업무: 당일 업무와 같은 규칙, 알림창은 별도

    def check_recurring_task_reminders(self, now):
        today = now.date()
        with db_session() as con:
            rows = con.execute("""
                SELECT o.id, o.due_date, o.status, o.last_reminded_at,
                       t.title, t.detail, t.frequency, t.due_time, t.reminder_interval, t.reminder_until,
                       t.holiday_alert, t.interval_days, t.repeat_until_done, t.sort AS sort
                FROM occurrences o JOIN tasks t ON t.id=o.task_id
                WHERE (o.due_date BETWEEN ? AND ? OR (t.repeat_until_done=1 AND o.due_date<?))
                  AND o.status!='완료' AND t.enabled=1 AND o.notify_done=0
                  AND (COALESCE(t.end_date,'')='' OR o.due_date<=t.end_date)
            """, (today.isoformat(), (today + timedelta(days=35)).isoformat(), today.isoformat())).fetchall()
            due_rows = []
            for r in rows:
                due_day = date.fromisoformat(r["due_date"])
                alert_day = alert_date_for(due_day, bool(r["holiday_alert"]))
                continuing = bool(r["repeat_until_done"])
                if alert_day > today:
                    continue
                if alert_day < today and not continuing:
                    continue
                # 주말·공휴일은 '주말·공휴일에도 알림'을 켠 업무만 계속 알립니다.
                if continuing and not r["holiday_alert"] and is_non_working_day(today):
                    continue
                if reminder_is_due(r, now, repeat_each_day=continuing):
                    due_rows.append(r)
            # 알림도 업무 순서 번호(sort) 순으로 울리도록 정렬합니다(번호 없는 업무는 뒤에).
            due_rows.sort(key=lambda r: (sort_number(r["sort"]) is None, sort_number(r["sort"]) or 0,
                                         str(r["due_time"] or ""), str(r["title"] or "")))
            if due_rows:
                log_error("반복업무 알림 대상: " + ", ".join(
                    f"id={r['id']} title={r['title']}" for r in due_rows
                ))
            for r in due_rows:
                con.execute("UPDATE occurrences SET last_reminded_at=? WHERE id=?",
                            (now.isoformat(timespec="seconds"), r["id"]))
        for r in due_rows:
            due_day = date.fromisoformat(r["due_date"])
            move_note = f"\n원래 예정일: {due_day.isoformat()}" if due_day != today else ""
            message = f"{r['title']}{move_note}"
            frequency_label = (f"{task_interval_days(r)}일마다" if r["frequency"] == "interval"
                               else FREQ_LABELS.get(r["frequency"], "반복"))
            self.show_persistent_notification(
                f"SmartWorkManager - {frequency_label} 업무 알림", message,
                "occurrence", int(r["id"])
            )

    def close_rolled_carry_toasts(self):
        """날짜가 넘어간 '계속 업무'의 어제 알림창은 닫아, 오늘 같은 시간에 새 알림이 울리게 합니다."""
        ids = set(CARRY_ROLLED)
        CARRY_ROLLED.clear()
        if not ids:
            return
        for toast in list(self.persistent_notifications):
            try:
                kind, tid = toast.task_key
                if kind == "daily" and (getattr(toast, "layer_id", ACTIVE_LAYER_ID), tid) in ids:
                    toast.dismissed_by_user = True
                    toast.close()
            except RuntimeError:
                continue

    def close_previous_day_continued_toasts(self, today):
        """완료 전 매일 알림 업무는 날짜가 바뀌면 전날 알림창만 닫고, 오늘 알림 때 다시 띄웁니다.
        dismissed_by_user 를 설정하지 않아 active_notifications 기록은 유지합니다."""
        lid = current_layer_id()
        today_text = today.isoformat()
        for toast in list(self.persistent_notifications):
            try:
                kind, occurrence_id = toast.task_key
                if kind != "occurrence" or getattr(toast, "layer_id", ACTIVE_LAYER_ID) != lid:
                    continue
                with db_session() as con:
                    row = con.execute(
                        "SELECT o.status, o.last_reminded_at, o.notify_done, t.repeat_until_done "
                        "FROM occurrences o JOIN tasks t ON t.id=o.task_id WHERE o.id=?",
                        (occurrence_id,)).fetchone()
                if (row and row["status"] != "완료" and not row["notify_done"]
                        and bool(row["repeat_until_done"])
                        and str(row["last_reminded_at"] or "")[:10] < today_text):
                    toast.close()
            except RuntimeError:
                continue
            except Exception as exc:
                log_error(f"매일 반복 알림창 날짜 갱신 오류: {type(exc).__name__}: {exc}")

    def expire_past_notifications(self):
        """알림 날짜가 오늘보다 이전인 알림창은 날짜가 바뀌는 시점에 닫고 기록도 지웁니다."""
        today = date.today()
        for toast in list(self.persistent_notifications):
            try:
                task_kind, task_id = toast.task_key
                with layer_context(getattr(toast, "layer_id", ACTIVE_LAYER_ID)):
                    alert_day = fetch_task_alert_day(task_kind, task_id)
                if alert_day is not None and alert_day < today:
                    toast.dismissed_by_user = True  # 닫으면서 저장된 기록도 삭제
                    toast.close()
            except RuntimeError:
                continue  # 이미 삭제된 위젯
            except Exception as exc:
                log_error(f"지난 알림 정리 오류: {type(exc).__name__}: {exc}")

    def check_daily_task_reminders(self, now):
        today = now.date()
        today_text = today.isoformat()
        with db_session() as con:
            rows = con.execute("""SELECT * FROM daily_tasks
                WHERE due_date<=? AND COALESCE(NULLIF(end_date,''),due_date)>=? AND status!='완료'""",
                (today_text, today_text)).fetchall()
            notify = []
            for r in rows:
                check = dict(r)
                if str(check.get("last_reminded_at") or "")[:10] != today_text:
                    check["last_reminded_at"] = None  # 기간 업무: 어제까지의 알림 기록은 오늘 알림에 영향 없음
                if reminder_is_due(check, now):
                    notify.append(r)
            # 알림도 업무 순서 번호(sort) 순으로 울리도록 정렬합니다(번호 없는 업무는 뒤에).
            notify.sort(key=lambda r: (sort_number(r["sort"]) is None, sort_number(r["sort"]) or 0,
                                       str(r["due_time"] or ""), str(r["title"] or ""), int(r["id"])))
            for r in notify:
                con.execute("UPDATE daily_tasks SET last_reminded_at=? WHERE id=?",
                            (now.isoformat(timespec="seconds"), r["id"]))
        if notify:
            log_error("당일업무 알림 대상: " + ", ".join(
                f"id={r['id']} title={r['title']}" for r in notify
            ))
        for r in notify:
            message = f"{r['title']}"
            span = daily_span(r)
            kind_label = "기간" if span and span[1] > span[0] else "당일"
            self.show_persistent_notification(
                f"SmartWorkManager - {kind_label} 업무 알림", message,
                "daily", int(r["id"])
            )

    def add_task_notification_from_drag(self, task_key):
        """당일/반복 업무 카드를 메인 창 바깥으로 끌어 놓으면 해당 알림을 표시합니다."""
        try:
            raw = str(task_key)
            if ":" in raw:
                kind, raw_id = raw.split(":", 1)
                task_kind = "daily" if kind == "daily" else "occurrence"
                task_id = int(raw_id)
            else:
                task_kind = "daily"
                task_id = int(task_key)

            lid = ACTIVE_LAYER_ID
            with layer_context(lid):
                state = fetch_task_status(task_kind, task_id)
                message = fetch_task_message(task_kind, task_id)
            if state is None or message is None:
                log_error(f"업무 드래그 알림 생성 취소: 업무를 찾을 수 없음 ({task_kind}:{task_id})")
                return

            label = "당일" if task_kind == "daily" else "반복"
            self.show_persistent_notification(
                f"SmartWorkManager - {label} 업무 알림", message,
                task_kind, task_id, status=state[0], completed_at=state[1]
            )
        except Exception as exc:
            log_error(f"업무 드래그 알림 생성 오류: {type(exc).__name__}: {exc}")

    def show_persistent_notification(self, title, message, task_kind, task_id,
                                     status="미완료", completed_at=None):
        try:
            lid = current_layer_id()   # layer_context 안에서 불렸다면 그 레이어, 아니면 화면의 레이어
            for existing in list(self.persistent_notifications):
                try:
                    same_task = (
                        getattr(existing, "task_key", None) == (task_kind, task_id)
                        and getattr(existing, "layer_id", ACTIVE_LAYER_ID) == lid
                    )
                except RuntimeError:
                    continue
                if same_task:
                    previous_status = existing.current_status
                    existing.set_status(status, completed_at)
                    if previous_status != status:
                        existing.user_moved = False
                        existing._free_pos = None
                        with layer_context(lid):
                            update_active_notification_pos(task_kind, task_id, None, None)
                        self._refresh_notification_order_numbers()
                        self.reposition_notifications()
                    if lid == ACTIVE_LAYER_ID and not existing.isVisible() \
                            and not getattr(existing, "collapsed", False) \
                            and not self.toast_collapsed and not self._toast_animating:
                        existing.layer_hidden = False
                        existing.show()
                    self.update_hub()
                    if lid == ACTIVE_LAYER_ID and getattr(existing, "collapsed", False):
                        self._toast_pending_expand = True
                        self._flush_pending_expand()
                    return
            if len(self.layers) > 1:
                title = f"[{self.layer_name(lid)}] {title}"   # 어느 레이어의 알림인지 표시
            save_active_notification(task_kind, task_id, title, message)
            self._create_toast(title, message, task_kind, task_id,
                               status=status, completed_at=completed_at, layer_id=lid)
            log_error(f"알림창 표시 요청: layer={lid}, kind={task_kind}, id={task_id}, title={title}")
            self._refresh_notification_order_numbers()
            self.reposition_notifications()
            self.update_hub()
            self._flush_pending_expand()   # 숨겨 둔 상태였다면 새 알림과 함께 촤라락 펼침
        except Exception as exc:
            log_error(f"알림창 생성 오류: {type(exc).__name__}: {exc}")

    def _create_toast(self, title, message, task_kind, task_id, status="미완료", completed_at=None, layer_id=None):
        lid = layer_id or current_layer_id()
        toast = PersistentNotification(
            title, message,
            on_set_status=lambda done: self.set_status_from_notification(task_kind, task_id, done, lid),
            on_closed=self.notification_closed,
            on_open=lambda: self.open_from_notification(lid),
            on_moved=self.notification_moved,
            status=status, completed_at=completed_at,
            on_permanent=((lambda: self.complete_permanently_from_notification(task_id, lid))
                          if task_kind != "daily" else None)
        )
        toast.task_key = (task_kind, task_id)
        toast.layer_id = lid
        toast.layer_hidden = False
        self.persistent_notifications.append(toast)
        if lid != ACTIVE_LAYER_ID:
            toast.layer_hidden = True            # 다른 레이어의 알림은 그 레이어를 선택했을 때 보입니다
        elif self.toast_collapsed or self._toast_animating:
            toast.collapsed = True               # 숨긴 상태면 일단 숨겨 두었다가 한꺼번에 펼칩니다
            self._toast_pending_expand = True
        else:
            toast.show()
        self.update_hub()
        return toast

    def restore_notifications(self):
        """프로그램을 다시 실행했을 때, 사용자가 닫지 않은 알림창을 모든 레이어에서 그대로 다시 띄웁니다.
        (스마트폰 푸시는 다시 보내지 않습니다.)"""
        area = QApplication.primaryScreen().availableGeometry() if QApplication.primaryScreen() else None
        for layer in list(self.layers):
            lid = layer["id"]
            self.compact_day_order(target_date=date.today(), layer_id=lid)
            try:
                with layer_context(lid):
                    rows = load_active_notifications()
            except Exception as exc:
                log_error(f"알림창 복원 목록 읽기 오류({lid}): {type(exc).__name__}: {exc}")
                continue
            for r in rows:
                try:
                    already_open = False
                    for existing in list(self.persistent_notifications):
                        try:
                            if getattr(existing, "task_key", None) == (r["task_kind"], r["task_id"]) \
                                    and getattr(existing, "layer_id", ACTIVE_LAYER_ID) == lid:
                                already_open = True
                                break
                        except RuntimeError:
                            continue
                    if already_open:
                        continue
                    with layer_context(lid):
                        state = fetch_task_status(r["task_kind"], r["task_id"])
                        if state is None:  # 삭제된 업무의 알림은 복원하지 않습니다
                            delete_active_notification(r["task_kind"], r["task_id"])
                            continue
                        alert_day = fetch_task_alert_day(r["task_kind"], r["task_id"])
                        if alert_day is not None and alert_day < date.today():  # 날짜가 지난 알림은 복원하지 않습니다
                            delete_active_notification(r["task_kind"], r["task_id"])
                            continue
                    toast = self._create_toast(r["title"], r["message"], r["task_kind"], r["task_id"],
                                               status=state[0], completed_at=state[1], layer_id=lid)
                    if state[0] != PersistentNotification.STATUS_DONE \
                            and r["pos_x"] is not None and r["pos_y"] is not None:
                        x, y = int(r["pos_x"]), int(r["pos_y"])
                        if area is not None:  # 해상도가 바뀌어도 화면 밖으로 나가지 않게 보정
                            x = max(area.left(), min(x, area.right() - toast.width()))
                            y = max(area.top(), min(y, area.bottom() - toast.height()))
                        toast.move(x, y)
                        toast.user_moved = True
                        toast._free_pos = QPoint(x, y)
                    elif state[0] == PersistentNotification.STATUS_DONE:
                        # 완료 알림은 재실행 후에도 자동 정렬 대상이 되도록 사용자 위치를 지웁니다.
                        with layer_context(lid):
                            update_active_notification_pos(r["task_kind"], r["task_id"], None, None)
                    log_error(f"알림창 복원: layer={lid}, kind={r['task_kind']}, id={r['task_id']}")
                except Exception as exc:
                    log_error(f"알림창 복원 오류({lid}): {type(exc).__name__}: {exc}")
        self.reposition_notifications()
        self.update_hub()
        self.refresh_notification_states()

    @staticmethod
    def _notification_order_key(toast):
        """레이어 안에서 알림 하나를 식별하는 저장용 키."""
        task_kind, task_id = toast.task_key
        return f"{task_kind}:{task_id}"

    def _save_notification_order(self, layer_id, toasts):
        """알림의 '알림 버튼에 가까운 순서'를 ui_settings.json 에 저장합니다."""
        layer_key = str(layer_id if layer_id is not None else ACTIVE_LAYER_ID)
        order = [self._notification_order_key(item) for item in toasts]
        self.notification_orders[layer_key] = order
        try:
            settings = load_ui_settings()
            all_orders = settings.get("notification_orders", {})
            if not isinstance(all_orders, dict):
                all_orders = {}
            all_orders[layer_key] = order
            settings["notification_orders"] = all_orders
            save_ui_settings(settings)
        except Exception as exc:
            log_error(f"알림 순서 저장 오류: {type(exc).__name__}: {exc}")

    def _try_reorder_notification(self, toast):
        """다른 알림창 위에 놓았을 때 해당 위치로 순서를 바꿉니다.

        빈 공간에 놓은 경우 False 를 반환해 기존의 자유 위치 이동 동작을 유지합니다.
        """
        if self._toast_animating or not toast.isVisible():
            return False
        layer_id = getattr(toast, "layer_id", ACTIVE_LAYER_ID)
        same_layer = []
        for item in self.persistent_notifications:
            try:
                if item is not toast and item.isVisible() \
                        and getattr(item, "layer_id", ACTIVE_LAYER_ID) == layer_id:
                    same_layer.append(item)
            except RuntimeError:
                continue
        if not same_layer:
            return False

        dragged_rect = toast.frameGeometry()
        target = None
        largest_overlap = 0
        for item in same_layer:
            overlap = dragged_rect.intersected(item.frameGeometry())
            overlap_area = max(0, overlap.width()) * max(0, overlap.height())
            if overlap_area > largest_overlap:
                largest_overlap = overlap_area
                target = item
        if target is None or largest_overlap <= 0:
            return False

        # 기존 순서(화면 위→아래 순서)에서 드래그한 알림을 제거한 뒤,
        # 놓은 위치가 대상 알림의 위/아래 어느 쪽인지에 따라 앞이나 뒤에 삽입합니다.
        visible_same_layer = [
            item for item in reversed(self.persistent_notifications)
            if item.isVisible() and getattr(item, "layer_id", ACTIVE_LAYER_ID) == layer_id
        ]
        current_top = self._order_notifications_top_to_bottom(visible_same_layer)
        ordered_top = [item for item in current_top if item is not toast]
        if target not in ordered_top:
            return False
        target_index = ordered_top.index(target)
        dragged_y = toast.geometry().center().y()
        target_y = target.geometry().center().y()
        insert_before = dragged_y < target_y
        insert_at = target_index if insert_before else target_index + 1
        ordered_top.insert(insert_at, toast)

        # 순서를 수동 지정했으므로 저장 순서를 위→아래(높은 우선순위가 위) 기준으로 기록합니다.
        self._save_notification_order(layer_id, ordered_top)
        # 업무 순서 번호가 있는 미완료 알림은 드래그로 바뀐 위→아래 순서를 업무 순서 번호에도 반영합니다.
        if self._apply_notification_order_to_tasks(ordered_top, layer_id):
            self.refresh_dashboard()
            self.refresh_daily_tasks()
            self.refresh_tasks()
        for item in ordered_top:
            item.user_moved = False
            item._free_pos = None
            task_kind, task_id = item.task_key
            try:
                with layer_context(layer_id):
                    update_active_notification_pos(task_kind, task_id, None, None)
            except Exception as exc:
                log_error(f"알림 사용자 위치 초기화 오류: {type(exc).__name__}: {exc}")
        self.reposition_notifications()
        self.update_hub()
        log_error(
            f"알림 순서 변경: layer={layer_id}, "
            f"order={[self._notification_order_key(item) for item in ordered_top]}"
        )
        return True

    def notification_moved(self, toast):
        # 다른 알림창 위에 놓으면 자유 배치가 아닌 순서 변경으로 처리합니다.
        if self._try_reorder_notification(toast):
            return
        if self.toast_lined:
            # 한 줄 정리 중에는 빈 공간에 놓아도 다시 줄로 돌아가고, 위치는 저장하지 않습니다.
            toast.user_moved = toast._free_pos is not None
            self.reposition_notifications()
            return
        toast._free_pos = QPoint(toast.pos())
        task_kind, task_id = toast.task_key
        with layer_context(getattr(toast, "layer_id", ACTIVE_LAYER_ID)):
            update_active_notification_pos(task_kind, task_id, toast.x(), toast.y())

    def set_status_from_notification(self, task_kind, task_id, done, layer_id=None):
        """알림창의 완료/미완료 버튼 처리. 알림창은 닫지 않고 상태만 갱신합니다.
        다른 레이어의 알림이어도 그 레이어의 DB 에 반영합니다."""
        table = "daily_tasks" if task_kind == "daily" else "occurrences"
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lid = layer_id or current_layer_id()
        uncompleted_ident = None
        with layer_context(lid), db_session() as con:
            if task_kind != "daily":
                # 반복 업무: '이번만 완료'는 이번 회차를 프로그램에서도 완료로 처리합니다(다음 주기엔 다시 알림).
                if done:
                    con.execute("UPDATE occurrences SET status='완료', completed_at=?, "
                                "notify_done=1, notify_done_at=? WHERE id=?",
                                (now_text, now_text, task_id))
                else:
                    con.execute("UPDATE occurrences SET status='미완료', completed_at=NULL, "
                                "notify_done=0, notify_done_at=NULL WHERE id=?", (task_id,))
                    row = con.execute("SELECT task_id FROM occurrences WHERE id=?", (task_id,)).fetchone()
                    if row is not None:
                        uncompleted_ident = ("occurrence", int(row["task_id"]))
            elif done:
                con.execute(
                    f"UPDATE {table} SET status='완료', completed_at=? WHERE id=?",
                    (now_text, task_id)
                )
            else:
                con.execute(
                    f"UPDATE {table} SET status='미완료', completed_at=NULL WHERE id=?",
                    (task_id,)
                )
                uncompleted_ident = ("daily", int(task_id))
        self.compact_day_order(target_date=date.today(), layer_id=lid, uncompleted_ident=uncompleted_ident)
        log_error(f"알림창 상태 변경: kind={task_kind}, id={task_id}, 상태={'완료' if done else '미완료'}")
        self.refresh_after_status_change()  # 알림창·오늘의 업무는 즉시, 나머지 탭은 잠시 뒤에 갱신

    # ---- 즉시 반응용 갱신 ----
    _refresh_pending = False   # 늦춰 둔 전체 갱신이 이미 예약돼 있는지
    _refresh_dirty = False     # 창이 숨겨진 동안 갱신이 밀렸는지

    def refresh_after_status_change(self):
        """완료/미완료를 누른 직후 화면이 멈칫하지 않도록, 눈에 보이는 곳부터 먼저 고칩니다.
        1) 열려 있는 알림창 모양(즉시 다시 그림)  2) 보이는 '오늘의 업무' 목록
        3) 달력·이력·통계 등 무거운 갱신은 잠시 뒤 한 번만(묶어서) 처리"""
        try:
            self.refresh_notification_states()
            for toast in list(self.persistent_notifications):
                try:
                    toast.repaint()
                except RuntimeError:
                    pass
            if self.isVisible():
                self.refresh_dashboard()
        except Exception as exc:
            log_error(f"즉시 갱신 오류: {type(exc).__name__}: {exc}")
        self.request_refresh_all()

    def request_refresh_all(self):
        """전체 갱신을 바로 하지 않고 잠시 뒤로 미룹니다. 연속으로 눌러도 한 번만 실행하고,
        프로그램 창이 숨겨져 있으면 다시 보일 때 갱신합니다."""
        if self._refresh_pending:
            return
        if not self.isVisible():
            self._refresh_dirty = True
            return
        self._refresh_pending = True
        QTimer.singleShot(60, self._run_deferred_refresh)

    def _run_deferred_refresh(self):
        self._refresh_pending = False
        try:
            self.refresh_all()
        except Exception as exc:
            log_error(f"늦춘 갱신 오류: {type(exc).__name__}: {exc}")

    def showEvent(self, event):
        super().showEvent(event)
        if not self._size_fitted:                       # 처음 보일 때, 창이 실제로 놓인 화면 기준으로 한 번 더 맞춤
            self._size_fitted = True
            QTimer.singleShot(0, self._fit_to_screen)
        if self._refresh_dirty:
            self._refresh_dirty = False
            QTimer.singleShot(0, self.refresh_all)
        QTimer.singleShot(20, self._on_layout_geometry_changed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_layout_update()

    def confirm_permanent_complete(self, occurrence_id):
        """영구 완료 확인창을 띄우고, 승인하면 처리합니다. 처리했으면 True."""
        with db_session() as con:
            row = con.execute(
                "SELECT t.title FROM occurrences o JOIN tasks t ON t.id=o.task_id WHERE o.id=?",
                (occurrence_id,)).fetchone()
        if row is None:
            return False
        answer = QMessageBox.question(
            self, "영구 완료 확인",
            f"'{row['title']}' 업무를 영구 완료할까요?\n\n"
            "· 이번 회차는 완료 처리됩니다.\n"
            "· 다음 주기부터는 알림이 울리지 않습니다.\n"
            "· 완료 이력은 그대로 남습니다.\n\n"
            "(나중에 반복 업무 설정 표의 '알림' ● 버튼으로 다시 켤 수 있습니다.)")
        if answer != QMessageBox.Yes:
            return False
        complete_occurrence_permanently(occurrence_id)
        self.compact_day_order(target_date=date.today())
        log_error(f"영구 완료: occurrence_id={occurrence_id}")
        self.last_reminder_minute = None
        self.refresh_after_status_change()
        return True

    def complete_permanently_from_notification(self, occurrence_id, layer_id=None):
        if layer_id and layer_id != ACTIVE_LAYER_ID:
            self.switch_layer(layer_id)   # 확인창이 그 레이어의 업무를 보여 주도록 먼저 이동
            if ACTIVE_LAYER_ID != layer_id:
                return
        self.confirm_permanent_complete(occurrence_id)

    def permanent_from_card(self, key):
        kind, raw_id = str(key).split(":", 1)
        if kind == "occ":
            self.confirm_permanent_complete(int(raw_id))

    @staticmethod
    def _is_urgent(task_kind, task_id, status):
        """미완료 업무(당일/반복)가 종료 시각 30분 전 ~ 종료 시각 사이면 True."""
        if status == PersistentNotification.STATUS_DONE:
            return False
        deadline = fetch_task_deadline(task_kind, task_id)
        if deadline is None:
            return False
        now = datetime.now()
        return deadline - timedelta(minutes=URGENT_BEFORE_MIN) <= now < deadline

    def refresh_notification_states(self):
        """메인 창 등 다른 곳에서 상태/내용이 바뀌어도 열려 있는 알림창에 반영합니다. (모든 레이어)"""
        resized = False
        reordered = False
        for toast in list(self.persistent_notifications):
            try:
                task_kind, task_id = toast.task_key
                lid = getattr(toast, "layer_id", ACTIVE_LAYER_ID)
                with layer_context(lid):
                    state = fetch_task_status(task_kind, task_id)
                    urgent, new_message = False, None
                    if state is not None:
                        urgent = self._is_urgent(task_kind, task_id, state[0])
                        new_message = fetch_task_message(task_kind, task_id)
                if state is None:
                    # 업무(또는 주말로 건너뛴 회차)가 사라졌으면 알림창도 자동으로 닫음
                    toast.dismissed_by_user = True
                    toast.close()
                else:
                    previous_status = toast.current_status
                    toast.set_status(state[0], state[1])
                    toast.set_urgent(urgent)
                    if previous_status != state[0]:
                        # 완료/미완료 상태가 바뀌면 수동 배치 위치를 해제하고 새 순서로 재정렬합니다.
                        toast.user_moved = False
                        toast._free_pos = None
                        with layer_context(lid):
                            update_active_notification_pos(task_kind, task_id, None, None)
                        reordered = True
                    if new_message is not None and toast.set_message(new_message):
                        with layer_context(lid):
                            update_active_notification_message(task_kind, task_id, new_message)
                        resized = True
            except RuntimeError:
                continue  # 이미 삭제된 위젯
            except Exception as exc:
                log_error(f"알림창 상태 동기화 오류: {type(exc).__name__}: {exc}")
        badge_changed = self._refresh_notification_order_numbers()
        if resized or reordered or badge_changed:  # 문구 높이·완료 상태·우선순위 번호가 바뀌면 다시 정렬
            self.reposition_notifications()
        self.update_hub()

    def open_from_notification(self, layer_id=None):
        """알림을 더블클릭하면 그 알림이 속한 레이어로 이동해 메인 창(오늘의 업무)을 엽니다."""
        if layer_id and layer_id != ACTIVE_LAYER_ID:
            self.switch_layer(layer_id)
        self.set_dashboard_date(date.today(), refresh=False)
        self.go_page(PAGE_TODAY)
        self.show_window()

    def notification_closed(self, toast):
        if toast in self.persistent_notifications:
            self.persistent_notifications.remove(toast)
        # 사용자가 × 로 직접 닫은 경우에만 저장된 순서 키를 정리합니다.
        # 프로그램 종료/레이어 전환으로 창이 닫힌 경우에는 다음 실행 복원을 위해 순서를 유지합니다.
        if getattr(toast, "dismissed_by_user", False):
            layer_key = str(getattr(toast, "layer_id", ACTIVE_LAYER_ID))
            saved_order = self.notification_orders.get(layer_key)
            if isinstance(saved_order, list):
                key = self._notification_order_key(toast)
                cleaned = [value for value in saved_order if value != key]
                if cleaned != saved_order:
                    self.notification_orders[layer_key] = cleaned
                    try:
                        settings = load_ui_settings()
                        all_orders = settings.get("notification_orders", {})
                        if not isinstance(all_orders, dict):
                            all_orders = {}
                        all_orders[layer_key] = cleaned
                        settings["notification_orders"] = all_orders
                        save_ui_settings(settings)
                    except Exception as exc:
                        log_error(f"닫힌 알림 순서 정리 오류: {type(exc).__name__}: {exc}")
            try:
                with layer_context(getattr(toast, "layer_id", ACTIVE_LAYER_ID)):
                    delete_active_notification(*toast.task_key)
            except Exception as exc:
                log_error(f"알림창 기록 삭제 오류: {type(exc).__name__}: {exc}")
        self.reposition_notifications()
        self.update_hub()

    # ---------------- 알림창 배치 / 접기 · 펼치기 ----------------
    def _layer_toasts(self):
        """지금 화면에 보이는 레이어에 속한 알림창들."""
        out = []
        for toast in self.persistent_notifications:
            try:
                if getattr(toast, "layer_id", ACTIVE_LAYER_ID) == ACTIVE_LAYER_ID:
                    out.append(toast)
            except RuntimeError:
                continue
        return out

    def apply_layer_to_notifications(self):
        """레이어를 바꾸면 선택한 레이어의 알림만 보이게 합니다. (다른 레이어 알림은 숨겨 두기만 함)"""
        if self._toast_animating:   # 접기/펼치기 애니메이션이 끝난 뒤에 적용
            QTimer.singleShot(200, self.apply_layer_to_notifications)
            return
        self._follow_stop()
        for toast in list(self.persistent_notifications):
            try:
                if getattr(toast, "layer_id", ACTIVE_LAYER_ID) == ACTIVE_LAYER_ID:
                    toast.layer_hidden = False
                    if self.toast_collapsed:
                        toast.hide()
                        toast.collapsed = True
                    elif not toast.isVisible():
                        toast.setWindowOpacity(1.0)
                        toast.collapsed = False
                        toast.show()
                else:
                    toast.layer_hidden = True
                    toast.collapsed = False
                    toast.hide()
            except RuntimeError:
                continue
        self._toast_pending_expand = False
        self.reposition_notifications()
        self.update_hub()
        self.apply_layer_to_stage_notifications()

    def _hub_area(self):
        """알림 버튼이 있는 화면의 사용 가능 영역."""
        center = self.toast_hub.geometry().center()
        screen = QApplication.screenAt(center) or QApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else None

    def _stack_targets(self, toasts):
        """알림 버튼 위치를 기준으로 쌓일 자리를 정합니다. toasts 는 버튼에 가까운 순서.

        - 버튼이 화면 아래쪽에 있으면 위로, 위쪽에 있으면 아래로 쌓입니다.
        - 버튼이 화면 오른쪽에 있으면 오른쪽 끝을, 왼쪽에 있으면 왼쪽 끝을 버튼에 맞춥니다.
        """
        area = self._hub_area()
        if area is None:
            return []
        hub = self.toast_hub.geometry()
        gap = 10
        up = hub.center().y() > area.center().y()
        right_align = hub.center().x() > area.center().x()
        cursor = hub.top() - gap if up else hub.bottom() + 1 + gap
        out = []
        for toast in toasts:
            w, h = toast.width(), toast.height()
            x = hub.right() + 1 - w if right_align else hub.left()
            x = max(area.left(), min(x, area.right() + 1 - w))
            y = cursor - h if up else cursor
            out.append((toast, QPoint(x, y)))
            cursor = y - gap if up else y + h + gap
        return out

    def _line_targets(self, toasts):
        """알림을 종 바로 옆에 세로 한 줄로 세웁니다. toasts 는 종에 가까운 순서.

        종이 화면 아래쪽에 있으면 위로, 위쪽에 있으면 아래로 늘어서고,
        종이 오른쪽에 있으면 오른쪽 끝을, 왼쪽에 있으면 왼쪽 끝을 종에 맞춥니다.
        화면 높이가 모자라면 서로 조금씩 겹쳐서(가까운 알림이 위) 한 줄을 유지합니다.
        """
        area = self._hub_area()
        if area is None or not toasts:
            return []
        hub = self.toast_hub.geometry()
        gap = 10
        up = hub.center().y() > area.center().y()
        right_align = hub.center().x() > area.center().x()
        edge = hub.top() - gap if up else hub.bottom() + 1 + gap
        avail = (edge - area.top()) if up else (area.bottom() + 1 - edge)
        heights = [t.height() for t in toasts]
        total = sum(heights) + gap * (len(toasts) - 1)
        advance = None
        if total > avail and len(toasts) > 1:
            advance = max(30, (avail - heights[-1]) // (len(toasts) - 1))   # 겹치는 간격
        out = []
        cursor = edge
        for i, toast in enumerate(toasts):
            w, h = toast.width(), heights[i]
            x = hub.right() + 1 - w if right_align else hub.left()
            x = max(area.left(), min(x, area.right() + 1 - w))
            y = cursor - h if up else cursor
            y = max(area.top(), min(y, area.bottom() + 1 - h))
            out.append((toast, QPoint(x, y)))
            step = advance if advance is not None else h + gap
            cursor = cursor - step if up else cursor + step
        return out

    def _today_order_rows(self, layer_id=None):
        """지정 레이어의 오늘 업무 목록을 '오늘의 업무'와 동일한 기준으로 조회합니다."""
        lid = layer_id or current_layer_id()
        today = date.today()
        rows = []
        try:
            with layer_context(lid), db_session() as con:
                recurring = con.execute("""
                    SELECT o.id AS occurrence_id, o.status, o.due_date, o.completed_at, t.*
                    FROM occurrences o JOIN tasks t ON t.id=o.task_id
                    WHERE o.due_date BETWEEN ? AND ? AND (t.enabled=1 OR o.status='완료')
                      AND (COALESCE(t.end_date,'')='' OR o.due_date<=t.end_date)
                    ORDER BY t.due_time, t.title
                """, (today.isoformat(), (today + timedelta(days=35)).isoformat())).fetchall()
                daily = con.execute(
                    "SELECT * FROM daily_tasks WHERE due_date<=? AND COALESCE(NULLIF(end_date,''),due_date)>=? "
                    "ORDER BY due_time, title", (today.isoformat(), today.isoformat())).fetchall()
            for r in recurring:
                due_day = date.fromisoformat(r["due_date"])
                if alert_date_for(due_day, bool(r["holiday_alert"])) == today:
                    rows.append({
                        "time": r["due_time"], "title": r["title"], "category": r["category"],
                        "status": r["status"], "key": f"occ:{r['occurrence_id']}",
                        "occurrence_id": int(r["occurrence_id"]),
                        "sort": sort_number(r["sort"]) if "sort" in r.keys() else None,
                        "kind": "occurrence", "rid": int(r["id"]), "enabled": bool(r["enabled"]),
                    })
            for r in daily:
                rows.append({
                    "time": r["due_time"], "title": r["title"], "category": r["category"],
                    "status": r["status"], "key": f"daily:{r['id']}",
                    "sort": sort_number(r["sort"]) if "sort" in r.keys() else None,
                    "kind": "daily", "rid": int(r["id"]), "enabled": True,
                })
        except Exception as exc:
            log_error(f"오늘 업무 순번 조회 오류({lid}): {type(exc).__name__}: {exc}")
        return rows

    def _today_order_map(self, layer_id=None):
        """지정 레이어의 오늘 미완료 업무 1..N 순번 맵을 반환합니다."""
        return build_today_order_map(self._today_order_rows(layer_id))

    def _toast_sort_number(self, toast):
        """알림이 가리키는 업무(반복 업무 task / 당일 업무)에 저장된 순서 번호(sort)."""
        try:
            kind, tid = toast.task_key
            lid = getattr(toast, "layer_id", ACTIVE_LAYER_ID)
            with layer_context(lid), db_session() as con:
                if kind == "daily":
                    row = con.execute("SELECT sort FROM daily_tasks WHERE id=?", (tid,)).fetchone()
                else:
                    row = con.execute(
                        "SELECT t.sort AS sort FROM occurrences o JOIN tasks t ON t.id=o.task_id WHERE o.id=?",
                        (tid,)).fetchone()
            return sort_number(row["sort"]) if row is not None else None
        except Exception:
            return None

    def _order_notifications_top_to_bottom(self, toasts, rank_map=None):
        """알림창의 화면 위→아래 표시 순서를 정합니다 (오늘의 업무 우선순위 1이 맨 위, 완료는 맨 아래)."""
        if not toasts:
            return []
        layer_id = getattr(toasts[0], "layer_id", ACTIVE_LAYER_ID)
        layer_key = str(layer_id)
        saved = self.notification_orders.get(layer_key)
        if rank_map is None:
            rank_map = self._today_order_map(layer_id)
        return order_notifications_top_to_bottom(
            toasts,
            sort_lookup=lambda t: rank_map.get(getattr(t, "task_key", None)),
            key_lookup=self._notification_order_key,
            is_done_lookup=lambda t: t.current_status == PersistentNotification.STATUS_DONE,
            saved_keys=saved,
        )

    def _refresh_notification_order_numbers(self):
        """보이는 레이어의 알림창마다 '오늘의 업무'와 일치하는 우선순위 번호 배지를 맞춥니다(완료 알림은 배지 숨김).

        반환: 하나라도 배지 번호가 바뀌었으면 True.
        """
        changed = False
        try:
            layer_toasts = [t for t in reversed(self.persistent_notifications)
                            if getattr(t, "layer_id", ACTIVE_LAYER_ID) == ACTIVE_LAYER_ID]
            rank_map = self._today_order_map(ACTIVE_LAYER_ID)
            top_to_bottom = self._order_notifications_top_to_bottom(layer_toasts, rank_map=rank_map)
            numbers = compute_notification_order_numbers(
                top_to_bottom,
                rank_lookup=lambda t: rank_map.get(getattr(t, "task_key", None)),
                is_done_lookup=lambda t: t.current_status == PersistentNotification.STATUS_DONE,
            )
            for toast, target_num in zip(top_to_bottom, numbers):
                try:
                    if toast.order_number != target_num:
                        changed = True
                    toast.set_order_number(target_num)
                except RuntimeError:
                    continue
        except Exception as exc:
            log_error(f"알림 순서 번호 표시 오류: {type(exc).__name__}: {exc}")
        return changed

    def _apply_notification_order_to_tasks(self, ordered_top, layer_id):
        """드래그로 바뀐 위→아래 알림 순서를 미완료 업무의 순서 번호(sort)에 반영합니다."""
        inc_toasts = [t for t in ordered_top if t.current_status != PersistentNotification.STATUS_DONE]
        if len(inc_toasts) < 2:
            return False
        today_rows = self._today_order_rows(layer_id)
        ordered_pending = [r for r in ordered_dashboard_items(today_rows, "order") if r.get("status") != "완료"]
        by_toast_key = {}
        for idx, row in enumerate(ordered_pending):
            tkey = ("daily", int(row["rid"])) if row["kind"] == "daily" else ("occurrence", int(row["occurrence_id"]))
            by_toast_key[tkey] = (idx, row)
        matched_rows = []
        matched_indices = []
        seen_keys = set()
        for toast in inc_toasts:
            tkey = getattr(toast, "task_key", None)
            if tkey in by_toast_key and tkey not in seen_keys:
                idx, row = by_toast_key[tkey]
                matched_indices.append(idx)
                matched_rows.append(row)
                seen_keys.add(tkey)
        if len(matched_rows) < 2:
            return False
        # 드래그한 알림들이 차지하던 슬롯만 새 순서로 재배치하고, 아직 알림이 뜨지 않은 업무(예: 09:00)는 제자리를 유지합니다.
        new_pending = list(ordered_pending)
        for slot_idx, row in zip(sorted(matched_indices), matched_rows):
            new_pending[slot_idx] = row
        changed = False
        try:
            with layer_context(layer_id), db_session() as con:
                for new_num, row in enumerate(new_pending, start=1):
                    table = "daily_tasks" if row["kind"] == "daily" else "tasks"
                    rid = int(row["rid"])
                    cur = con.execute(f"SELECT sort FROM {table} WHERE id=?", (rid,)).fetchone()
                    if cur is None or sort_number(cur["sort"]) == new_num:
                        continue
                    con.execute(f"UPDATE {table} SET sort=?, dirty=1 WHERE id=?", (new_num, rid))
                    changed = True
        except Exception as exc:
            log_error(f"알림 순서를 업무 순서에 반영 오류: {type(exc).__name__}: {exc}")
            return False
        return changed

    def _order_notifications_for_layout(self, toasts):
        """알림 배치 순서(알림 버튼에 가까운 순서)를 정합니다.

        화면에서는 항상 높은 우선순위(1번)가 맨 위, 낮은 번호가 아래, 완료 알림이 맨 아래로 오도록
        위→아래 순서를 구한 뒤, 위로 쌓는 경우(stack_up=True)에는 역순으로 변환해 돌려줍니다.
        """
        if not toasts:
            return []
        area = self._hub_area()
        stack_up = True if area is None else self.toast_hub.geometry().center().y() > area.center().y()
        top_to_bottom = self._order_notifications_top_to_bottom(toasts)
        return list(reversed(top_to_bottom)) if stack_up else top_to_bottom

    def _layout_targets(self, toasts):
        """현재 배치 방식(한 줄 / 쌓기)에 맞는 [(알림창, 자리)] 를 입력 순서대로 돌려줍니다."""
        toasts = self._order_notifications_for_layout(toasts)
        if self.toast_lined:
            return self._line_targets(toasts)
        area = self._hub_area()
        stacked = dict((id(t), pos) for t, pos in self._stack_targets([t for t in toasts if not t.user_moved]))
        out = []
        for toast in toasts:
            if toast.user_moved:   # 직접 옮겨 둔 알림은 그 자리로 (화면 밖이면 안으로 보정)
                home = toast._free_pos if toast._free_pos is not None else \
                    (toast._home_pos if toast._home_pos is not None else toast.pos())
                x, y = home.x(), home.y()
                if area is not None:
                    x = max(area.left(), min(x, area.right() + 1 - toast.width()))
                    y = max(area.top(), min(y, area.bottom() + 1 - toast.height()))
                out.append((toast, QPoint(x, y)))
            elif id(toast) in stacked:
                out.append((toast, stacked[id(toast)]))
        return out

    def keep_notifications_on_top(self):
        """보이는 알림창과 알림 버튼이 다른 창에 가려졌다면 맨 앞으로 다시 올립니다."""
        try:
            shown = []
            for toast in self.persistent_notifications:
                try:
                    if toast.isVisible():
                        shown.append(toast)
                except RuntimeError:
                    continue
            for toast in self.stage_notifications:
                try:
                    if toast.isVisible():
                        shown.append(toast)
                except RuntimeError:
                    continue
            hub = self.toast_hub
            if hub.isVisible():
                shown.append(hub)
            if not shown or not is_covered_by_foreign_window(shown):
                return
            for widget in shown:               # 오래된 알림 -> 새 알림 -> 알림 버튼 순으로 올려 겹침 순서를 유지
                force_topmost(widget)
        except Exception as exc:
            log_error(f"알림창 맨 앞으로 올리기 오류: {type(exc).__name__}: {exc}")

    def reposition_notifications(self):
        self._refresh_notification_order_numbers()
        if self.toast_collapsed or self._toast_animating:
            return
        toasts = [t for t in reversed(self.persistent_notifications) if t.isVisible()]
        toasts = self._order_notifications_for_layout(toasts)
        if self.toast_lined:
            # 종을 끌면 알림들이 줄지어 바로바로 따라옵니다 (모션 없이 즉시)
            self._follow_to(self._layout_targets(toasts))
            return
        # 최신 알림이 버튼 바로 옆, 이전 알림이 그 바깥쪽에 쌓입니다. (직접 옮긴 알림은 그 자리에 둡니다)
        for toast, pos in self._layout_targets(toasts):
            if not toast.user_moved:
                toast.move(pos)

    # ---- 종을 따라가기 (모션 없이 바로 이동) ----
    def _follow_to(self, pairs):
        for toast, pos in pairs:
            try:
                if toast._drag_offset is None and toast.pos() != pos:   # 손으로 잡고 있는 알림은 그대로 둡니다
                    toast.move(pos)
            except RuntimeError:
                continue   # 그 사이 닫혀서 사라진 알림창
        for toast, _pos in reversed(pairs):   # 종에 가까운 알림이 맨 위로 오게 쌓습니다
            try:
                toast.raise_()
            except RuntimeError:
                pass

    def _follow_stop(self):
        pass   # 예전 '스르륵 따라오기' 타이머가 있던 자리 (지금은 바로 이동하므로 할 일 없음)

    def toggle_line_mode(self):
        """종 더블클릭: 알림을 종 옆 세로 한 줄로 정리하고, 다시 더블클릭하면 원래대로 되돌립니다."""
        if self._toast_animating or not self._layer_toasts():
            return
        self.toast_lined = not self.toast_lined
        try:
            settings = load_ui_settings()
            settings["notifications_lined"] = self.toast_lined
            save_ui_settings(settings)
        except Exception as exc:
            log_error(f"알림 정리 상태 저장 오류: {type(exc).__name__}: {exc}")
        if self.toast_collapsed:
            self.expand_notifications()      # 숨겨 둔 상태였다면 바뀐 배치로 펼칩니다
            return
        toasts = [t for t in reversed(self.persistent_notifications) if t.isVisible()]
        if self.toast_lined:
            self.reposition_notifications()
        else:
            # 한 줄을 풀어도 완료 알림이 실제 화면의 아래쪽에 오도록 정렬합니다.
            toasts = self._order_notifications_for_layout(toasts)
            self._follow_to(self._layout_targets(toasts))

    def on_hub_moved(self, final):
        """알림 버튼을 끄는 동안에는 알림창이 따라오고, 놓으면 위치를 저장합니다."""
        self.reposition_notifications()
        if final:
            try:
                settings = load_ui_settings()
                settings["notification_hub"] = {"x": self.toast_hub.x(), "y": self.toast_hub.y()}
                save_ui_settings(settings)
            except Exception as exc:
                log_error(f"알림 버튼 위치 저장 오류: {type(exc).__name__}: {exc}")

    def _hub_counts(self):
        """현재 레이어 알림창의 (미완료 개수, 전체 열린 개수, 긴급 여부)를 반환합니다."""
        pending = 0
        total = 0
        urgent = False
        for toast in self._layer_toasts():
            try:
                done = (toast.current_status == PersistentNotification.STATUS_DONE)
                total += 1
                if not done:
                    pending += 1
                    if bool(toast._urgent):
                        urgent = True
            except RuntimeError:
                continue
        return pending, total, urgent

    def update_hub(self):
        """알림이 하나라도 있을 때만 버튼을 보여 주고, 미완료 개수/긴급 표시를 갱신합니다."""
        self._refresh_notification_order_numbers()
        pending, total, urgent = self._hub_counts()
        hub = self.toast_hub
        if total == 0:
            self.toast_collapsed = False
            hub.set_state(0, False, False, total_count=0)
            hub.hide()
            return
        hub.set_state(pending, None if self._toast_animating else self.toast_collapsed, urgent, total_count=total)
        if not hub.isVisible():
            hub.show()

    def toggle_notifications(self):
        if self._toast_animating or not self._layer_toasts():
            return
        if self.toast_collapsed:
            self.expand_notifications()
        else:
            self.collapse_notifications()

    @staticmethod
    def _dist2(a, b):
        return (a.x() - b.x()) ** 2 + (a.y() - b.y()) ** 2

    def _fly(self, toast, end, opacity_to, delay, duration, curve, start=None):
        """알림창 하나를 delay 만큼 기다렸다가 end 로 날려 보냅니다. (start 가 있으면 거기서 나타남)"""
        def go():
            try:
                if start is not None:
                    toast.move(start)
                    toast.setWindowOpacity(0.0)
                    toast.collapsed = False
                    toast.show()
                group = QParallelAnimationGroup(toast)
                move = QPropertyAnimation(toast, b"pos", group)
                move.setStartValue(toast.pos())
                move.setEndValue(end)
                move.setDuration(duration)
                move.setEasingCurve(curve)
                fade = QPropertyAnimation(toast, b"windowOpacity", group)
                fade.setStartValue(toast.windowOpacity())
                fade.setEndValue(opacity_to)
                fade.setDuration(int(duration * 0.75))
                fade.setEasingCurve(QEasingCurve(QEasingCurve.OutCubic))
                group.start(QAbstractAnimation.DeleteWhenStopped)
            except RuntimeError:
                pass   # 그 사이 닫혀서 사라진 알림창
        QTimer.singleShot(max(0, int(delay)), go)

    def collapse_notifications(self):
        """보이는 알림창을 버튼 쪽으로 차례로 빨아들이듯 접습니다. (먼 것부터)"""
        if self._toast_animating:
            return
        toasts = [t for t in self.persistent_notifications if t.isVisible()]
        if not toasts:
            return
        self._toast_animating = True
        self._follow_stop()
        hub_center = self.toast_hub.geometry().center()
        toasts.sort(key=lambda t: -self._dist2(t.geometry().center(), hub_center))
        step, duration = 45, 280
        curve = QEasingCurve(QEasingCurve.InCubic)
        for i, toast in enumerate(toasts):
            toast._home_pos = QPoint(toast.pos())
            end = QPoint(hub_center.x() - toast.width() // 2, hub_center.y() - toast.height() // 2)
            self._fly(toast, end, 0.0, i * step, duration, curve)
        pending, total, urgent = self._hub_counts()
        self.toast_hub.set_state(pending, True, urgent, total_count=total)
        QTimer.singleShot((len(toasts) - 1) * step + duration + 50, lambda: self._finish_collapse(toasts))

    def _finish_collapse(self, toasts):
        for toast in toasts:
            try:
                toast.hide()
                toast.setWindowOpacity(1.0)
                toast.collapsed = True
            except RuntimeError:
                continue
        self._toast_animating = False
        self.toast_collapsed = bool(self._layer_toasts())
        self.update_hub()
        self._flush_pending_expand()

    def expand_notifications(self):
        """숨겨 둔 알림창을 버튼에서 촤라락 펼칩니다. (가까운 것부터, 버튼 위치에 맞는 방향으로)"""
        if self._toast_animating:
            return
        toasts = [t for t in reversed(self.persistent_notifications) if getattr(t, "collapsed", False)]
        # 접힌 알림을 펼칠 때도 완료 업무가 실제 화면의 아래쪽에 오도록 정렬합니다.
        toasts = self._order_notifications_for_layout(toasts)
        if not toasts:
            self.toast_collapsed = False
            self.update_hub()
            return
        self._toast_animating = True
        self.toast_collapsed = False
        self._follow_stop()
        hub_center = self.toast_hub.geometry().center()
        ends = dict((id(t), pos) for t, pos in self._layout_targets(toasts))
        toasts = [t for t in toasts if id(t) in ends]
        toasts.sort(key=lambda t: self._dist2(ends[id(t)] + QPoint(t.width() // 2, t.height() // 2), hub_center))
        step, duration = 55, 460
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(1.1)
        for i, toast in enumerate(toasts):
            start = QPoint(hub_center.x() - toast.width() // 2, hub_center.y() - toast.height() // 2)
            self._fly(toast, ends[id(toast)], 1.0, i * step, duration, curve, start=start)
        pending, total, urgent = self._hub_counts()
        self.toast_hub.set_state(pending, False, urgent, total_count=total)
        QTimer.singleShot((len(toasts) - 1) * step + duration + 60, lambda: self._finish_expand(toasts))

    def _finish_expand(self, toasts):
        for toast in toasts:
            try:
                toast.setWindowOpacity(1.0)
            except RuntimeError:
                continue
        self._toast_animating = False
        self.toast_collapsed = False
        self.reposition_notifications()
        self.update_hub()
        self._flush_pending_expand()

    def _flush_pending_expand(self):
        """숨긴 동안(또는 애니메이션 중) 새 알림이 생겼다면 모두 펼쳐 보여 줍니다."""
        if self._toast_pending_expand and not self._toast_animating:
            self._toast_pending_expand = False
            if any(getattr(t, "collapsed", False) for t in self.persistent_notifications):
                self.expand_notifications()

    def show_window(self):
        self.showNormal()
        self._fit_to_screen()                           # 모니터/해상도가 바뀌었어도 화면 안에 들어오게
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self.save_column_widths()
        if self.tray.isVisible():
            event.ignore()
            self.hide()
            self.tray.showMessage("SmartWorkManager", "프로그램이 백그라운드에서 실행 중입니다.", QSystemTrayIcon.Information, 2500)
        else:
            event.accept()

    def _update_startup_button(self):
        state = "켜짐" if is_startup_enabled() else "꺼짐"
        self.startup_btn.setText(f"⏻    자동 실행: {state}")

    def set_task_holiday_alert(self, task_id, enabled):
        with db_session() as con:
            con.execute("UPDATE tasks SET holiday_alert=? WHERE id=?", (int(enabled), task_id))
            con.execute(
                "UPDATE occurrences SET last_reminded_at=NULL "
                "WHERE task_id=? AND status!='완료' AND due_date>=?",
                (task_id, date.today().isoformat()),
            )
        def _after():
            self.refresh_all()
            self.check_reminders_now(layer_id=ACTIVE_LAYER_ID, ensure=True)
        QTimer.singleShot(0, _after)

    def startup_info(self):
        currently_enabled = is_startup_enabled()
        try:
            if currently_enabled:
                set_startup_enabled(False)
                QMessageBox.information(
                    self, "윈도우 자동 실행",
                    "윈도우 시작프로그램에서 자동 실행을 해제했습니다."
                )
            else:
                set_startup_enabled(True)
                QMessageBox.information(
                    self, "윈도우 자동 실행",
                    "윈도우 시작프로그램에 등록했습니다.\n다음 로그인부터 자동 실행됩니다."
                )
            self._update_startup_button()
        except Exception as exc:
            QMessageBox.critical(
                self, "자동 실행 설정 오류",
                f"시작프로그램 설정 중 오류가 발생했습니다.\n{exc}"
            )



def main():
    app = QApplication(sys.argv)
    install_ctrl_w_close(app)   # 어느 창이든 Ctrl+W 로 닫기
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(make_app_icon())
    instance_name = single_instance_name()
    if notify_running_instance(instance_name):
        sys.exit(0)  # 이미 실행 중이면 기존 창을 띄우고 종료
    instance_server, already_running = start_instance_server(instance_name)
    if already_running:
        notify_running_instance(instance_name)
        sys.exit(0)
    if holidays_lib is None:
        QMessageBox.warning(None, "공휴일 기능 라이브러리 필요",
            "공휴일 자동 반영을 위해 설치해 주세요.\npython -m pip install holidays")
    set_active_layer_id(load_active_layer_id())   # 마지막으로 보던 레이어로 시작
    init_db()
    if sw_sync is not None:
        try:
            with db_session() as con:
                sw_sync.ensure_sync_schema(con)   # uuid / dirty 열과 변경 감지 트리거 준비
        except Exception as exc:
            log_error(f"동기화 DB 준비 오류: {type(exc).__name__}: {exc}")
    window = SmartWorkManager()
    window.show()
    if instance_server is not None:
        window.instance_server = instance_server  # 가비지 컬렉션 방지

        def on_new_instance():
            while instance_server.hasPendingConnections():
                conn = instance_server.nextPendingConnection()
                conn.disconnectFromServer()
            window.show_window()

        instance_server.newConnection.connect(on_new_instance)
        if instance_server.hasPendingConnections():
            on_new_instance()
    sys.exit(app.exec())


def _log_uncaught(exc_type, exc, tb):
    """창에서 난 오류가 조용히 사라지지 않도록 smartwork_error.log 에 남깁니다."""
    import traceback
    try:
        log_error("처리되지 않은 오류: " + "".join(traceback.format_exception(exc_type, exc, tb)).strip())
    except Exception:
        pass


if __name__ == "__main__":
    sys.excepthook = _log_uncaught
    main()
