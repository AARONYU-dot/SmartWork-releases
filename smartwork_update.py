# -*- coding: utf-8 -*-
"""SmartWork 자동 업데이트.

서버(Supabase 저장소)의 version.json 을 읽어 새 버전이 있으면 설치 파일을 내려받아
조용히 설치하고 프로그램을 다시 켭니다. smartwork_pyside6.py 와 같은 폴더에 두세요.

version.json 모양:
    {"version": "1.1.0", "url": "https://.../SmartWork_Setup_1.1.0.exe",
     "sha256": "<설치 파일의 SHA256 지문값>", "notes": "바뀐 내용"}

안전 장치
 - 다운로드 주소는 https 이면서 version.json 과 같은 서버여야 합니다.
 - 내려받은 파일의 SHA256 이 version.json 과 같을 때만 실행합니다.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

_REQUIRE_HTTPS = True          # (시험용으로만 끕니다)
_USER_AGENT = "SmartWork-Updater"


class UpdateError(Exception):
    """업데이트 확인/내려받기 실패."""


# ───────────────────────── 순수 기능(화면과 무관) ─────────────────────────
def parse_version(text):
    nums = re.findall(r"\d+", str(text))
    if not nums:
        raise UpdateError(f"버전 형식을 읽을 수 없습니다: {text!r}")
    return tuple(int(n) for n in nums)


def is_newer(remote, current):
    a, b = parse_version(remote), parse_version(current)
    size = max(len(a), len(b))
    a += (0,) * (size - len(a))
    b += (0,) * (size - len(b))
    return a > b


def _check_download_url(url, info_url):
    parsed, base = urllib.parse.urlparse(url), urllib.parse.urlparse(info_url)
    if _REQUIRE_HTTPS and parsed.scheme != "https":
        raise UpdateError("다운로드 주소가 https 가 아닙니다.")
    if parsed.netloc != base.netloc:
        raise UpdateError("다운로드 주소가 업데이트 서버와 다릅니다.")


def fetch_info(info_url, timeout=10):
    """version.json 을 읽어 {'version','url','sha256','notes'} 를 돌려줍니다."""
    sep = "&" if "?" in info_url else "?"
    req = urllib.request.Request(f"{info_url}{sep}t={int(time.time())}",
                                 headers={"User-Agent": _USER_AGENT, "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except (OSError, TimeoutError) as exc:      # URLError / HTTPError 포함
        raise UpdateError(f"업데이트 서버에 연결하지 못했습니다: {exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        info = {
            "version": str(data["version"]).strip(),
            "url": str(data["url"]).strip(),
            "sha256": str(data["sha256"]).strip().lower(),
            "notes": str(data.get("notes", "")).strip(),
        }
    except (ValueError, KeyError, TypeError) as exc:
        raise UpdateError(f"업데이트 정보 파일(version.json) 형식이 올바르지 않습니다: {exc}") from exc
    parse_version(info["version"])
    if not re.fullmatch(r"[0-9a-f]{64}", info["sha256"]):
        raise UpdateError("업데이트 정보의 SHA256 값이 올바르지 않습니다.")
    _check_download_url(info["url"], info_url)
    return info


def download_installer(info, info_url, progress=None, cancel=None, timeout=30):
    """설치 파일을 임시 폴더에 내려받고 지문값을 확인한 뒤 경로를 돌려줍니다."""
    _check_download_url(info["url"], info_url)
    folder = os.path.join(tempfile.gettempdir(), "SmartWork_update")
    os.makedirs(folder, exist_ok=True)
    for name in os.listdir(folder):             # 지난 업데이트 찌꺼기 정리
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
    dest = os.path.join(folder, "SmartWork_Setup.exe")
    part = dest + ".part"
    digest = hashlib.sha256()
    req = urllib.request.Request(info["url"], headers={"User-Agent": _USER_AGENT})
    try:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(part, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    if cancel is not None and cancel.is_set():
                        raise UpdateError("취소되었습니다.")
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if progress and total:
                        progress(min(100, int(done * 100 / total)))
        except (OSError, TimeoutError) as exc:
            raise UpdateError(f"내려받지 못했습니다: {exc}") from exc
        if digest.hexdigest() != info["sha256"]:
            raise UpdateError("내려받은 파일이 올바르지 않아(검증 실패) 설치하지 않았습니다.")
        os.replace(part, dest)
        return dest
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass


def launch_installer(path):
    """설치 파일을 따로 실행합니다. (프로그램은 이 직후 종료해야 합니다.)"""
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                     cwd=os.path.dirname(path), creationflags=flags, close_fds=True)


# ───────────────────────── 화면 연결(PySide6) ─────────────────────────
from PySide6.QtCore import QObject, Qt, QTimer, Signal           # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog   # noqa: E402


class _Updater(QObject):
    info_ready = Signal(object, str)      # (info 또는 None, 오류 문장)
    progress = Signal(int)
    download_done = Signal(str, str)      # (설치 파일 경로, 오류 문장)

    def __init__(self, window, current_version, info_url, log):
        super().__init__(window)
        self.window = window
        self.current = current_version
        self.info_url = info_url
        self.log = log or (lambda message: None)
        self.busy = False
        self.manual = False
        self.info = None
        self.cancel = threading.Event()
        self.dialog = None
        self.info_ready.connect(self._on_info)
        self.progress.connect(self._on_progress)
        self.download_done.connect(self._on_downloaded)

    # --- 확인 ---
    def start(self, manual):
        if self.busy:
            if manual:
                QMessageBox.information(self.window, "업데이트", "이미 업데이트를 확인하고 있습니다.")
            return
        self.busy = True
        self.manual = manual
        threading.Thread(target=self._fetch_worker, daemon=True).start()

    def _fetch_worker(self):
        try:
            self.info_ready.emit(fetch_info(self.info_url), "")
        except UpdateError as exc:
            self.info_ready.emit(None, str(exc))
        except Exception as exc:                       # 예상 밖 오류도 화면이 멈추지 않게
            self.info_ready.emit(None, f"{type(exc).__name__}: {exc}")

    def _on_info(self, info, error):
        if info is None:
            self.busy = False
            self.log(f"업데이트 확인 실패: {error}")
            if self.manual:
                QMessageBox.warning(self.window, "업데이트 확인 실패", error)
            return
        try:
            newer = is_newer(info["version"], self.current)
        except UpdateError as exc:
            newer, info = False, None
            self.log(f"업데이트 확인 실패: {exc}")
        if not newer:
            self.busy = False
            if self.manual and info is not None:
                QMessageBox.information(self.window, "업데이트", f"최신 버전입니다. (현재 버전 {self.current})")
            return
        self.info = info
        self.log(f"새 버전 발견: {info['version']} (현재 {self.current})")
        if not getattr(sys, "frozen", False):
            self.busy = False
            if self.manual:
                QMessageBox.information(
                    self.window, "업데이트",
                    f"새 버전 {info['version']} 이(가) 있습니다.\n"
                    "지금은 파이썬 파일로 실행 중이라 자동 설치는 설치형(exe) 프로그램에서만 됩니다.")
            return
        notes = f"\n\n[바뀐 내용]\n{info['notes']}" if info["notes"] else ""
        answer = QMessageBox.question(
            self.window, "업데이트",
            f"새 버전 {info['version']} 이(가) 있습니다. (현재 버전 {self.current}){notes}\n\n"
            "지금 업데이트할까요?\n(설치하는 동안 프로그램이 잠시 꺼졌다가 다시 켜집니다. 업무 데이터는 그대로 유지됩니다.)",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if answer != QMessageBox.Yes:
            self.busy = False
            return
        self._start_download()

    # --- 내려받기 ---
    def _start_download(self):
        self.cancel.clear()
        self.dialog = QProgressDialog("새 버전을 내려받는 중입니다...", "취소", 0, 100, self.window)
        self.dialog.setWindowTitle("SmartWork 업데이트")
        self.dialog.setWindowModality(Qt.WindowModal)
        self.dialog.setMinimumDuration(0)
        self.dialog.setAutoClose(False)
        self.dialog.setAutoReset(False)
        self.dialog.setValue(0)
        self.dialog.canceled.connect(self.cancel.set)
        threading.Thread(target=self._download_worker, daemon=True).start()

    def _download_worker(self):
        try:
            path = download_installer(self.info, self.info_url, self.progress.emit, self.cancel)
            self.download_done.emit(path, "")
        except UpdateError as exc:
            self.download_done.emit("", str(exc))
        except Exception as exc:
            self.download_done.emit("", f"{type(exc).__name__}: {exc}")

    def _on_progress(self, percent):
        if self.dialog is not None:
            self.dialog.setValue(percent)

    def _on_downloaded(self, path, error):
        if self.dialog is not None:
            self.dialog.canceled.disconnect()
            self.dialog.close()
            self.dialog = None
        self.busy = False
        if error:
            self.log(f"업데이트 내려받기 실패: {error}")
            if not self.cancel.is_set():
                QMessageBox.critical(self.window, "업데이트 실패", error)
            return
        try:
            save = getattr(self.window, "save_column_widths", None)
            if save:
                save()
            launch_installer(path)
        except Exception as exc:
            self.log(f"설치 파일 실행 실패: {type(exc).__name__}: {exc}")
            QMessageBox.critical(self.window, "업데이트 실패", f"설치 파일을 실행하지 못했습니다.\n\n{exc}")
            return
        self.log(f"업데이트 설치 시작: {self.info['version']}")
        QTimer.singleShot(300, QApplication.quit)     # 설치 파일이 프로그램 파일을 바꿀 수 있게 종료


def check(window, current_version, info_url, log=None, manual=False):
    """새 버전을 확인합니다. manual=True 이면 결과(최신 버전/오류)도 알려 줍니다."""
    updater = getattr(window, "_sw_updater", None)
    if updater is None:
        updater = _Updater(window, current_version, info_url, log)
        window._sw_updater = updater              # 가비지 컬렉션 방지
    updater.start(manual)
