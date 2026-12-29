# -*- coding: utf-8 -*-
"""SmartWork OpenClaw AI 비서 (API 클라이언트 + PySide6 우측 드로어 UI).

PWA 의 OpenClaw AI 비서와 동일한 NAS SmartWork API(/api/ai/upload,
/api/ai/fetch-remote-file, /api/ai/chat)를 사용해 일정 조회·요약,
이미지/문서 첨부 추출, 업무 자동 등록·수정·완료·삭제를 수행합니다.
"""
from __future__ import annotations

import json
import mimetypes
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

import smartwork_sync as sw_sync


IMAGE_EXTS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
DOC_EXTS = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
SUPPORTED_EXTS = {**IMAGE_EXTS, **DOC_EXTS}
MAX_ATTACHMENTS = 5
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_DOC_BYTES = 20 * 1024 * 1024
DEFAULT_CHAT_TIMEOUT = 140


class OpenClawError(Exception):
    """OpenClaw AI 요청/처리 오류."""


# ───────────────────────── 순수 API / 실행 로직 (Qt 비의존) ─────────────────────────
def _today_ymd():
    return datetime.now().strftime("%Y-%m-%d")


def _now_utc_iso():
    return datetime.now(timezone.utc).isoformat()


def _parse_error(raw):
    try:
        data = json.loads(raw.decode("utf-8"))
        return str(data.get("error") or data.get("message") or data)
    except Exception:
        return raw.decode("utf-8", "replace")[:240]


def _ensure_remote_session(remote):
    if remote is None or not remote.has_session():
        raise sw_sync.SyncAuthError("온라인 동기화 계정에 먼저 로그인해 주세요.")


def _json_request(remote, method, path, body=None, timeout=30):
    _ensure_remote_session(remote)
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + remote.session.get("token", ""),
        "User-Agent": "SmartWork-PC",
    }
    req = urllib.request.Request(remote.url.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        if exc.code == 401:
            remote._clear_session()
            raise sw_sync.SyncAuthError("로그인이 만료되었습니다. 온라인 동기화에서 다시 로그인해 주세요.") from exc
        raise OpenClawError(_parse_error(raw) or f"서버 오류 ({exc.code})") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise OpenClawError(f"서버에 연결하지 못했습니다: {exc}") from exc


def patch_record(remote, kind, row_id, patch):
    """SmartWork API PATCH /api/records 호출."""
    return _json_request(remote, "PATCH", "/api/records", {"kind": kind, "id": str(row_id), "patch": dict(patch)}, timeout=25)


def _build_multipart(field_name, filename, content_type, raw_bytes):
    boundary = "----SmartWorkOpenClaw" + uuid.uuid4().hex
    safe_name = os.path.basename(filename or "file").replace('"', "_")
    ct = content_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name}"\r\n'
        f"Content-Type: {ct}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return boundary, head + raw_bytes + tail


def upload_attachment_bytes(remote, filename, raw_bytes, content_type="", timeout=45):
    """바이트 데이터를 /api/ai/upload 로 전송하고 첨부 메타정보(dict)를 돌려줍니다."""
    _ensure_remote_session(remote)
    safe_name = os.path.basename(str(filename or "file")).strip() or "file"
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in SUPPORTED_EXTS:
        raise OpenClawError(
            f"지원하지 않는 파일 형식입니다: {ext or '(확장자 없음)'}\n"
            "(이미지: PNG/JPG/WEBP/GIF, 문서: PDF/TXT/MD/CSV/XLSX/DOCX)"
        )
    if not raw_bytes:
        raise OpenClawError("빈 파일은 업로드할 수 없습니다.")
    is_image = ext in IMAGE_EXTS
    limit = MAX_IMAGE_BYTES if is_image else MAX_DOC_BYTES
    if len(raw_bytes) > limit:
        raise OpenClawError(f"파일 크기가 너무 큽니다. ({'이미지 최대 15MB' if is_image else '문서 최대 20MB'})")

    ct = content_type or SUPPORTED_EXTS.get(ext) or "application/octet-stream"
    boundary, payload = _build_multipart("file", safe_name, ct, raw_bytes)
    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Authorization": "Bearer " + remote.session.get("token", ""),
        "User-Agent": "SmartWork-PC",
    }
    req = urllib.request.Request(remote.url.rstrip("/") + "/api/ai/upload", data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        if exc.code == 401:
            remote._clear_session()
            raise sw_sync.SyncAuthError("로그인이 만료되었습니다. 온라인 동기화에서 다시 로그인해 주세요.") from exc
        raise OpenClawError(_parse_error(raw) or f"파일 업로드 실패 ({exc.code})") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise OpenClawError(f"파일 업로드 연결 오류: {exc}") from exc

    att = data.get("attachment")
    if not isinstance(att, dict) or not att.get("id"):
        raise OpenClawError(data.get("error") or "첨부파일 응답 형식이 올바르지 않습니다.")
    return att


def upload_attachment_file(remote, file_path, timeout=45):
    """로컬 파일 경로를 읽어 /api/ai/upload 로 전송합니다."""
    if not os.path.isfile(file_path):
        raise OpenClawError(f"파일을 찾을 수 없습니다: {file_path}")
    with open(file_path, "rb") as f:
        raw = f.read()
    return upload_attachment_bytes(remote, os.path.basename(file_path), raw, timeout=timeout)


def fetch_remote_attachment(remote, url, filename="", timeout=30):
    """원격 http(s) 파일 URL을 서버에서 내려받아 첨부합니다."""
    clean_url = str(url or "").strip()
    if not clean_url:
        raise OpenClawError("가져올 파일 URL이 비어 있습니다.")
    data = _json_request(
        remote,
        "POST",
        "/api/ai/fetch-remote-file",
        {"url": clean_url, "filename": str(filename or "").strip()},
        timeout=timeout,
    )
    att = data.get("attachment")
    if not isinstance(att, dict) or not att.get("id"):
        raise OpenClawError(data.get("error") or "원격 파일을 가져오지 못했습니다.")
    return att


def send_chat(
    remote,
    message,
    attachment_ids=None,
    layer_name="",
    default_due_time="",
    default_reminder_until="",
    timeout=DEFAULT_CHAT_TIMEOUT,
):
    """OpenClaw AI 채팅 API(/api/ai/chat)를 호출합니다."""
    body = {
        "message": str(message or "").strip(),
        "attachmentIds": [str(x) for x in (attachment_ids or []) if x],
        "layerName": str(layer_name or "").strip()[:60],
    }
    clean_due = _hm_or_empty(default_due_time)
    if clean_due:
        body["defaultDueTime"] = clean_due
    clean_until = _hm_or_empty(default_reminder_until)
    if clean_until:
        body["defaultReminderUntil"] = clean_until
    if not body["message"] and not body["attachmentIds"]:
        raise OpenClawError("메시지나 첨부파일을 입력해 주세요.")
    data = _json_request(remote, "POST", "/api/ai/chat", body, timeout=timeout)
    if not data.get("ok"):
        raise OpenClawError(data.get("error") or "AI 응답 생성에 실패했습니다.")
    return {
        "ok": True,
        "reply": str(data.get("reply") or "요청하신 내용을 확인했습니다."),
        "proposals": [p for p in (data.get("proposals") or []) if isinstance(p, dict)],
        "updates": [u for u in (data.get("updates") or []) if isinstance(u, dict)],
        "model": str(data.get("model") or ""),
    }


def _safe_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _hm_or_empty(value):
    text = str(value or "").strip()
    if len(text) >= 5 and text[:2].isdigit() and text[2:3] == ":" and text[3:5].isdigit():
        hh, mm = int(text[:2]), int(text[3:5])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}"
    return ""


def _hm(value, default="09:00"):
    return _hm_or_empty(value) or default


def resolve_proposal_due_time(proposal, due_date, ptype="daily", default_due_time="09:00", now=None):
    """AI 제안 업무의 알림 시각을 결정합니다.
    - 사용자가 명시한 시각(time_explicit=True 또는 유효한 HH:MM)은 그대로 존중합니다.
    - 시간을 지정하지 않았으면 레이어 기본 알림 시각을 적용하고,
      오늘 날짜의 당일/단계별 업무가 아직 미래 시각이면 로컬 현재 시각으로 맞춰 즉시 알림이 뜨도록 합니다."""
    p = proposal or {}
    now_dt = now or datetime.now()
    today_ymd = now_dt.strftime("%Y-%m-%d")
    now_hm = now_dt.strftime("%H:%M")
    fallback = _hm(default_due_time, "09:00")
    raw_hm = _hm_or_empty(p.get("due_time"))
    time_explicit = p.get("time_explicit")

    if time_explicit is False or not raw_hm:
        resolved = fallback
        if raw_hm and raw_hm < resolved:
            resolved = raw_hm
        if ptype in ("daily", "stage") and (due_date or today_ymd) == today_ymd and resolved > now_hm:
            resolved = now_hm
        return resolved
    return raw_hm


def execute_proposal(remote, proposal, default_due_time="09:00", default_reminder_until="18:00", now=None):
    """AI가 제안한 새 업무(daily / repeat / stage)를 서버에 등록합니다."""
    _ensure_remote_session(remote)
    p = proposal or {}
    ptype = str(p.get("type") or "daily").strip().lower()
    if ptype not in ("daily", "repeat", "stage"):
        ptype = "daily"
    title = str(p.get("title") or "").strip()
    if not title:
        raise OpenClawError("제목이 비어 있습니다.")
    category = str(p.get("category") or "").strip() or "기타 업무"
    now_dt = now or datetime.now()
    due_date = str(p.get("due_date") or "").strip() or now_dt.strftime("%Y-%m-%d")
    due_time = resolve_proposal_due_time(
        p, due_date=due_date, ptype=ptype, default_due_time=default_due_time, now=now_dt
    )
    reminder_until = _hm(default_reminder_until, "18:00")
    detail = str(p.get("detail") or "").strip()
    carry_over = bool(p.get("carry_over"))
    end_date = None if carry_over else (str(p.get("end_date") or "").strip() or None)
    now_iso = _now_utc_iso()

    if ptype == "repeat":
        freq = str(p.get("frequency") or "daily").strip().lower()
        if freq not in ("daily", "weekly", "monthly", "interval"):
            freq = "daily"
        weekday = max(0, min(6, _safe_int(p.get("weekday"), 0)))
        monthday = max(1, min(31, _safe_int(p.get("monthday"), 1)))
        interval_days = max(1, min(365, _safe_int(p.get("interval_days"), 1)))
        row = {
            "id": str(uuid.uuid4()),
            "title": title,
            "detail": detail,
            "category": category,
            "frequency": freq,
            "weekday": weekday,
            "monthday": monthday,
            "interval_days": interval_days,
            "due_time": due_time,
            "reminder_interval": 0,
            "reminder_until": reminder_until,
            "enabled": True,
            "end_date": None,
            "holiday_alert": False,
            "start_date": None,
            "repeat_until_done": False,
            "deleted": False,
            "created_at": now_iso,
        }
        remote.upsert("tasks", [row], "id")
        return {
            "badge": "반복 업무 등록 완료",
            "title": title,
            "meta": f"{freq} · {due_time}",
            "is_delete": False,
        }

    if ptype == "stage":
        raw_stages = p.get("stages") if isinstance(p.get("stages"), list) else []
        if not raw_stages:
            raw_stages = [{"title": "1단계 진행", "memo": detail, "substeps": []}]
        stages = []
        for s in raw_stages:
            if not isinstance(s, dict):
                continue
            substeps = []
            for st in (s.get("substeps") or []):
                st_title = st.strip() if isinstance(st, str) else str((st or {}).get("title") or "").strip()
                if st_title:
                    substeps.append({"id": str(uuid.uuid4()), "title": st_title, "completed": False})
            stages.append({
                "id": str(uuid.uuid4()),
                "title": str(s.get("title") or "단계").strip() or "단계",
                "memo": str(s.get("memo") or "").strip(),
                "completed": False,
                "completed_at": None,
                "substeps": substeps,
                "files": [],
            })
        if not stages:
            stages = [{"id": str(uuid.uuid4()), "title": "1단계 진행", "memo": detail,
                       "completed": False, "completed_at": None, "substeps": [], "files": []}]
        row = {
            "id": str(uuid.uuid4()),
            "title": title,
            "detail": detail,
            "category": category,
            "due_date": due_date,
            "end_date": "",
            "due_time": due_time,
            "reminder_interval": 0,
            "reminder_until": reminder_until,
            "notify_enabled": True,
            "task_completed": False,
            "task_completed_at": None,
            "created_at": now_iso,
            "stages": stages,
        }
        remote.upsert("stage_tasks", [row], "id")
        return {
            "badge": "단계별 업무 등록 완료",
            "title": title,
            "meta": f"{due_date} {due_time} · {len(stages)}단계",
            "is_delete": False,
        }

    # daily
    row = {
        "id": str(uuid.uuid4()),
        "due_date": due_date,
        "end_date": end_date,
        "carry_over": carry_over,
        "title": title,
        "detail": detail,
        "category": category,
        "due_time": due_time,
        "reminder_interval": 0,
        "reminder_until": reminder_until,
        "status": "미완료",
        "completed_at": None,
        "deleted": False,
        "created_at": now_iso,
    }
    remote.upsert("daily_tasks", [row], "id")
    extra = " · 🔁 계속 업무" if carry_over else (f" ~ {end_date}" if end_date else "")
    return {
        "badge": "당일 업무 등록 완료",
        "title": title,
        "meta": f"{due_date} {due_time}{extra}",
        "is_delete": False,
    }


def execute_update(remote, update):
    """AI가 지시한 기존 업무 수정/완료/미완료/삭제를 서버에 반영합니다."""
    _ensure_remote_session(remote)
    u = update or {}
    kind = str(u.get("kind") or "daily_tasks").strip()
    if kind not in ("daily_tasks", "tasks", "stage_tasks"):
        kind = "daily_tasks"
    row_id = str(u.get("id") or "").strip()
    if not row_id:
        raise OpenClawError("대상 업무 ID가 없습니다.")
    action = str(u.get("type") or "complete").strip().lower()
    due_date = str(u.get("due_date") or "").strip() or _today_ymd()
    explicit_time = _hm_or_empty(u.get("due_time"))
    now_iso = _now_utc_iso()
    title = str(u.get("title") or row_id).strip()
    kind_label = {"tasks": "반복 업무", "stage_tasks": "단계별 업무"}.get(kind, "당일 업무")

    if action == "delete":
        remote.mark_deleted(kind, row_id)
        return {
            "badge": f"{kind_label} 삭제 완료",
            "title": title,
            "meta": due_date,
            "is_delete": True,
        }

    if kind == "daily_tasks":
        if action == "complete":
            patch = {"status": "완료", "completed_at": now_iso}
        elif action == "uncomplete":
            patch = {"status": "미완료", "completed_at": None}
        else:
            patch = {"due_date": due_date}
            if explicit_time:
                patch["due_time"] = explicit_time
            if u.get("carry_over"):
                patch["carry_over"] = True
                patch["end_date"] = None
        patch_record(remote, "daily_tasks", row_id, patch)
    elif kind == "stage_tasks":
        if action == "complete":
            patch = {"task_completed": True, "task_completed_at": now_iso}
        elif action == "uncomplete":
            patch = {"task_completed": False, "task_completed_at": None}
        else:
            patch = {"due_date": due_date}
            if explicit_time:
                patch["due_time"] = explicit_time
        patch_record(remote, "stage_tasks", row_id, patch)
    elif kind == "tasks":
        if action in ("complete", "uncomplete"):
            remote.upsert(
                "occurrences",
                [{
                    "task_id": row_id,
                    "due_date": _today_ymd(),
                    "status": "미완료" if action == "uncomplete" else "완료",
                    "completed_at": None if action == "uncomplete" else now_iso,
                }],
                "task_id,due_date",
            )
        elif explicit_time:
            patch_record(remote, "tasks", row_id, {"due_time": explicit_time})

    act_label = {"complete": "완료 처리", "uncomplete": "미완료 전환"}.get(action, "수정 완료")
    meta = f"{due_date} {explicit_time}".strip()
    return {
        "badge": f"{kind_label} {act_label}",
        "title": title,
        "meta": meta,
        "is_delete": False,
    }


def run_openclaw_turn(
    remote,
    connect_db,
    message,
    attachment_ids=None,
    layer_name="",
    log=None,
    stage_files_dir=None,
    default_due_time="",
    default_reminder_until="",
    now=None,
):
    """동기화 → OpenClaw 질의 → 제안/수정 자동 반영 → 재동기화까지 한 번에 수행합니다."""
    _ensure_remote_session(remote)
    sync_pulled = 0

    # 1) PC 로컬 변경을 서버에 먼저 반영해 OpenClaw가 최신 업무 현황을 보게 함
    if connect_db is not None:
        try:
            st = sw_sync.SyncEngine(connect_db, remote, log=log, stage_files_dir=stage_files_dir).sync()
            sync_pulled += int(st.get("pulled", 0))
        except sw_sync.SyncAuthError:
            raise
        except Exception as exc:
            if log:
                log(f"OpenClaw 사전 동기화 경고: {type(exc).__name__}: {exc}")

    # 2) OpenClaw 채팅 호출
    resp = send_chat(
        remote,
        message,
        attachment_ids=attachment_ids,
        layer_name=layer_name,
        default_due_time=default_due_time,
        default_reminder_until=default_reminder_until,
    )
    proposals = resp.get("proposals") or []
    updates = resp.get("updates") or []

    # 3) proposals / updates 즉시 자동 반영
    action_results = []
    any_applied = False
    for p in proposals:
        try:
            info = execute_proposal(
                remote,
                p,
                default_due_time=default_due_time or "09:00",
                default_reminder_until=default_reminder_until or "18:00",
                now=now,
            )
            any_applied = True
            action_results.append({"ok": True, "item_kind": "proposal", "raw_item": p, **info})
        except Exception as exc:
            action_results.append({
                "ok": False,
                "item_kind": "proposal",
                "raw_item": p,
                "badge": "실행 실패",
                "title": str(p.get("title") or "업무 등록"),
                "meta": "",
                "is_delete": False,
                "error": str(exc),
            })

    for u in updates:
        is_del = str(u.get("type") or "").lower() == "delete"
        try:
            info = execute_update(remote, u)
            any_applied = True
            action_results.append({"ok": True, "item_kind": "update", "raw_item": u, **info})
        except Exception as exc:
            action_results.append({
                "ok": False,
                "item_kind": "update",
                "raw_item": u,
                "badge": "실행 실패",
                "title": str(u.get("title") or u.get("id") or "업무 수정"),
                "meta": "",
                "is_delete": is_del,
                "error": str(exc),
            })

    # 4) 반영된 변경 사항을 로컬 SQLite로 즉시 내려받음 (일시적 DB 잠금 시 1회 재시도)
    post_sync_failed = False
    if any_applied and connect_db is not None:
        for attempt in range(2):
            try:
                st2 = sw_sync.SyncEngine(connect_db, remote, log=log, stage_files_dir=stage_files_dir).sync()
                sync_pulled += int(st2.get("pulled", 0))
                post_sync_failed = False
                break
            except Exception as exc:
                post_sync_failed = True
                if attempt == 0:
                    time.sleep(0.15)
                elif log:
                    log(f"OpenClaw 사후 동기화 경고: {type(exc).__name__}: {exc}")

    return {
        "ok": True,
        "reply": resp.get("reply", ""),
        "model": resp.get("model", ""),
        "actions": action_results,
        "any_applied": any_applied,
        "sync_pulled": sync_pulled,
        "post_sync_failed": post_sync_failed,
    }


# ───────────────────────── 반응형 레이아웃 계산 헬퍼 (Qt 비의존) ─────────────────────────
def choose_calendar_vertical(avail_width, current_vertical=False):
    """달력 영역 가용 너비에 따라 선택 날짜 상세 패널을 아래(세로)로 내릴지 결정합니다."""
    if avail_width is None or avail_width <= 0:
        return bool(current_vertical)
    return avail_width < (900 if current_vertical else 860)


def compute_calendar_cell_metrics(week_count, is_vertical):
    """달력 주 수와 세로 배치 여부에 따라 칸 높이·칩 높이를 계산합니다."""
    if is_vertical:
        if week_count >= 6:
            return {"max_chips": 2, "min_height": 48, "chip_h": 15, "compact": True}
        return {"max_chips": 2, "min_height": 54, "chip_h": 16, "compact": True}
    return {
        "max_chips": 2 if week_count >= 6 else 3,
        "min_height": 70,
        "chip_h": 18,
        "compact": False,
    }


def choose_drawer_width(total_available_width, preferred_width=360, min_width=320, max_width=520):
    """창 너비에 맞춰 OpenClaw AI 드로어의 적절한 너비를 계산합니다."""
    pref = max(min_width, min(max_width, int(preferred_width or 360)))
    if not total_available_width or total_available_width <= 0:
        return pref
    cap = max(min_width, int(total_available_width * 0.42))
    return max(min_width, min(pref, cap, max_width))


def choose_header_mode(content_width, current_mode="wide"):
    """상단 헤더 가용 너비에 따라 wide / compact / tight 단계를 결정합니다(히스테리시스 적용)."""
    cur = current_mode if current_mode in ("wide", "compact", "tight") else "wide"
    if content_width is None or content_width <= 0:
        return cur
    if cur == "wide":
        if content_width < 630:
            return "tight"
        if content_width < 880:
            return "compact"
        return "wide"
    if cur == "compact":
        if content_width >= 910:
            return "wide"
        if content_width < 630:
            return "tight"
        return "compact"
    # cur == "tight"
    if content_width >= 910:
        return "wide"
    if content_width >= 660:
        return "compact"
    return "tight"


def choose_dashboard_stacked(avail_width, current_stacked=False):
    """오늘의 업무 탭에서 진행률 패널을 아래(세로)로 내려 목록 너비를 확보할지 결정합니다."""
    if avail_width is None or avail_width <= 0:
        return bool(current_stacked)
    return avail_width < (900 if current_stacked else 860)


def choose_card_compact(avail_width, threshold=860, hysteresis=30, current_compact=False):
    """카드형 목록(단계별 업무·반복 업무 등)이 2단 컴팩트 배치를 써야 하는지 결정합니다."""
    if avail_width is None or avail_width <= 0:
        return bool(current_compact)
    limit = threshold + hysteresis if current_compact else threshold
    return avail_width < limit


# ───────────────────────── PySide6 우측 드로어 UI ─────────────────────────
try:
    from PySide6.QtCore import QBuffer, QIODevice, QObject, QRectF, QSize, Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
    from PySide6.QtWidgets import (
        QApplication,
        QFileDialog,
        QFrame,
        QHBoxLayout,
        QLabel,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )
    _HAS_QT = True
except ImportError:
    _HAS_QT = False


if _HAS_QT:
    WELCOME_TEXT = (
        "안녕하세요! OpenClaw AI 비서입니다.\n"
        "일정 조회·요약, 업무 완료·수정·삭제, 또는 이미지(근무표·공문 캡처)·"
        "문서(PDF·XLSX·DOCX·CSV·TXT) 첨부를 통한 업무 자동 추출을 도와드립니다."
    )

    def _make_paperclip_pixmap(color="#f0f0f0", size=15, scale=4):
        """고해상도 클립 아이콘을 직접 그려 폰트/이모지 차이와 무관하게 선명하게 표시합니다."""
        full = size * scale
        pix = QPixmap(full, full)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(full * 0.5, full * 0.5)
        painter.rotate(35)
        painter.translate(-full * 0.5, -full * 0.5)
        pen = QPen(QColor(color), full * 0.088, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        path = QPainterPath()
        path.moveTo(full * 0.36, full * 0.28)
        path.lineTo(full * 0.36, full * 0.72)
        path.arcTo(QRectF(full * 0.36, full * 0.56, full * 0.32, full * 0.32), 180.0, 180.0)
        path.lineTo(full * 0.68, full * 0.24)
        path.arcTo(QRectF(full * 0.42, full * 0.11, full * 0.26, full * 0.26), 0.0, 180.0)
        path.lineTo(full * 0.42, full * 0.64)
        path.arcTo(QRectF(full * 0.42, full * 0.55, full * 0.18, full * 0.18), 180.0, 180.0)
        path.lineTo(full * 0.60, full * 0.34)
        painter.drawPath(path)
        painter.end()
        pix.setDevicePixelRatio(scale)
        return pix

    def _make_paperclip_icon(color="#f0f0f0", disabled_color="#777777", size=15):
        icon = QIcon(_make_paperclip_pixmap(color, size=size))
        icon.addPixmap(_make_paperclip_pixmap(disabled_color, size=size), QIcon.Disabled)
        return icon

    class _OpenClawSignals(QObject):
        upload_done = Signal(object)
        chat_done = Signal(object)
        retry_done = Signal(object)

    class _OpenClawInput(QTextEdit):
        """Enter 전송, Shift+Enter 줄바꿈, Ctrl+V 이미지/파일 붙여넣기, 내용 기반 자동 높이를 지원하는 입력창."""
        submit_requested = Signal()
        paste_image = Signal(object, str)    # (bytes, filename)
        paste_files = Signal(list)           # [file_path, ...]
        focus_changed = Signal(bool)

        def __init__(self, parent=None):
            super().__init__(parent)
            self._min_h = 44
            self._max_h = 120
            self.setAcceptRichText(False)
            self.setPlaceholderText("업무 질문을 입력하세요… (Enter 전송, Shift+Enter 줄바꿈)")
            self.setFrameShape(QFrame.NoFrame)
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.document().setDocumentMargin(4)
            self.document().contentsChanged.connect(self._sync_height)
            self.setFixedHeight(self._min_h)
            QTimer.singleShot(0, self._sync_height)

        def _sync_height(self):
            vp_w = self.viewport().width()
            if vp_w > 20:
                self.document().setTextWidth(vp_w)
            doc_h = int(self.document().size().height()) + 10
            target = max(self._min_h, min(self._max_h, doc_h))
            if self.height() != target:
                self.setFixedHeight(target)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self._sync_height()

        def focusInEvent(self, event):
            super().focusInEvent(event)
            self.focus_changed.emit(True)

        def focusOutEvent(self, event):
            super().focusOutEvent(event)
            self.focus_changed.emit(False)

        def keyPressEvent(self, event):
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if not (event.modifiers() & Qt.ShiftModifier):
                    event.accept()
                    self.submit_requested.emit()
                    return
            super().keyPressEvent(event)

        def insertFromMimeData(self, source):
            if source is not None:
                if source.hasUrls():
                    files = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
                    if files:
                        self.paste_files.emit(files)
                        return
                if source.hasImage():
                    img = source.imageData()
                    if isinstance(img, QImage) and not img.isNull():
                        buf = QBuffer()
                        buf.open(QIODevice.WriteOnly)
                        img.save(buf, "PNG")
                        raw = bytes(buf.data())
                        buf.close()
                        if raw:
                            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                            self.paste_image.emit(raw, f"clipboard_{stamp}.png")
                            return
            super().insertFromMimeData(source)

    class OpenClawDrawer(QFrame):
        """PWA 우측 OpenClaw AI 비서 드로어의 Windows PySide6 구현."""
        closed = Signal()

        def __init__(
            self,
            get_remote,
            get_layer_info,
            get_db_connector,
            on_tasks_changed,
            on_open_sync,
            get_default_times=None,
            log=None,
            stage_files_dir=None,
            parent=None,
        ):
            super().__init__(parent)
            self._get_remote = get_remote
            self._get_layer_info = get_layer_info
            self._get_db_connector = get_db_connector
            self._on_tasks_changed = on_tasks_changed
            self._on_open_sync = on_open_sync
            self._get_default_times = get_default_times
            self._log = log or (lambda _msg: None)
            self._stage_files_dir = stage_files_dir

            self._busy = False
            self._uploading = 0
            self._pending_atts = []   # [{"id", "name", "size", "kind", "pixmap"}]
            self._loading_bubble = None
            self._retry_cards = {}    # token -> (card_widget, item_kind, raw_item)

            self._signals = _OpenClawSignals(self)
            self._signals.upload_done.connect(self._on_upload_done)
            self._signals.chat_done.connect(self._on_chat_done)
            self._signals.retry_done.connect(self._on_retry_done)

            self.setObjectName("openclawDrawer")
            self.setMinimumWidth(320)
            self.setMaximumWidth(540)
            self.setAcceptDrops(True)
            self._build_ui()
            self._apply_styles()
            self.refresh_account_state()

        @property
        def is_busy(self):
            return self._busy or self._uploading > 0

        def _build_ui(self):
            root = QVBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            # ── 상단 헤더 ──
            head = QFrame()
            head.setObjectName("ocHead")
            hlay = QHBoxLayout(head)
            hlay.setContentsMargins(14, 12, 12, 12)
            hlay.setSpacing(8)
            title = QLabel("🤖 OpenClaw AI")
            title.setObjectName("ocTitle")
            hlay.addWidget(title)
            self.layer_badge = QLabel("")
            self.layer_badge.setObjectName("ocLayerBadge")
            hlay.addWidget(self.layer_badge)
            hlay.addStretch(1)
            self.clear_btn = QPushButton("비우기")
            self.clear_btn.setObjectName("ocHeadBtn")
            self.clear_btn.setCursor(Qt.PointingHandCursor)
            self.clear_btn.clicked.connect(self.clear_chat)
            hlay.addWidget(self.clear_btn)
            self.close_btn = QPushButton("✕")
            self.close_btn.setObjectName("ocCloseBtn")
            self.close_btn.setFixedSize(28, 28)
            self.close_btn.setToolTip("AI 비서 닫기")
            self.close_btn.setCursor(Qt.PointingHandCursor)
            self.close_btn.clicked.connect(self._handle_close)
            hlay.addWidget(self.close_btn)
            root.addWidget(head)

            # ── 로그인 안내 배너 ──
            self.login_banner = QFrame()
            self.login_banner.setObjectName("ocBanner")
            blay = QVBoxLayout(self.login_banner)
            blay.setContentsMargins(12, 10, 12, 10)
            blay.setSpacing(8)
            bmsg = QLabel("온라인 동기화 계정에 로그인하면 OpenClaw AI 비서를 사용할 수 있습니다.")
            bmsg.setWordWrap(True)
            bmsg.setObjectName("ocBannerText")
            blay.addWidget(bmsg)
            login_go_btn = QPushButton("온라인 동기화 탭에서 로그인")
            login_go_btn.setObjectName("primary")
            login_go_btn.setCursor(Qt.PointingHandCursor)
            login_go_btn.clicked.connect(lambda: self._on_open_sync())
            blay.addWidget(login_go_btn)
            root.addWidget(self.login_banner)

            # ── 대화 목록 ──
            self.scroll = QScrollArea()
            self.scroll.setObjectName("ocScroll")
            self.scroll.setWidgetResizable(True)
            self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.msg_container = QWidget()
            self.msg_container.setObjectName("ocMsgContainer")
            self.msg_layout = QVBoxLayout(self.msg_container)
            self.msg_layout.setContentsMargins(12, 12, 12, 12)
            self.msg_layout.setSpacing(10)
            self.msg_layout.addStretch(1)
            self.scroll.setWidget(self.msg_container)
            root.addWidget(self.scroll, 1)

            # ── 하단 입력 영역 ──
            composer = QFrame()
            composer.setObjectName("ocComposer")
            clay = QVBoxLayout(composer)
            clay.setContentsMargins(10, 8, 10, 10)
            clay.setSpacing(6)

            self.att_strip = QWidget()
            self.att_strip.setVisible(False)
            self.att_layout = QVBoxLayout(self.att_strip)
            self.att_layout.setContentsMargins(0, 0, 0, 0)
            self.att_layout.setSpacing(4)
            clay.addWidget(self.att_strip)

            self.status_hint = QLabel("")
            self.status_hint.setObjectName("ocHint")
            self.status_hint.setVisible(False)
            clay.addWidget(self.status_hint)

            self.input_box = QFrame()
            self.input_box.setObjectName("ocInputBox")
            box_lay = QVBoxLayout(self.input_box)
            box_lay.setContentsMargins(8, 6, 8, 7)
            box_lay.setSpacing(6)

            self.input_edit = _OpenClawInput()
            self.input_edit.setObjectName("ocInput")
            self.input_edit.submit_requested.connect(self._submit_chat)
            self.input_edit.paste_image.connect(self._upload_pasted_image)
            self.input_edit.paste_files.connect(self._upload_local_files)
            self.input_edit.focus_changed.connect(self._set_input_focused)
            box_lay.addWidget(self.input_edit)

            sep = QFrame()
            sep.setObjectName("ocComposerSep")
            sep.setFixedHeight(1)
            box_lay.addWidget(sep)

            bar = QHBoxLayout()
            bar.setContentsMargins(0, 0, 0, 0)
            bar.setSpacing(8)
            self.attach_btn = QPushButton(" 파일 첨부")
            self.attach_btn.setObjectName("ocAttachBtn")
            self.attach_btn.setIcon(_make_paperclip_icon())
            self.attach_btn.setIconSize(QSize(15, 15))
            self.attach_btn.setToolTip("이미지·문서 파일 선택 (드래그 앤 드롭 / Ctrl+V 붙여넣기 가능)")
            self.attach_btn.setFixedHeight(32)
            self.attach_btn.setCursor(Qt.PointingHandCursor)
            self.attach_btn.clicked.connect(self._pick_files)
            bar.addWidget(self.attach_btn)

            self.drop_hint = QLabel("드래그 · Ctrl+V")
            self.drop_hint.setObjectName("ocComposerHint")
            bar.addWidget(self.drop_hint)
            bar.addStretch(1)

            self.send_btn = QPushButton("전송")
            self.send_btn.setObjectName("ocSendBtn")
            self.send_btn.setFixedHeight(32)
            self.send_btn.setMinimumWidth(64)
            self.send_btn.setCursor(Qt.PointingHandCursor)
            self.send_btn.clicked.connect(self._submit_chat)
            bar.addWidget(self.send_btn)
            box_lay.addLayout(bar)

            clay.addWidget(self.input_box)
            root.addWidget(composer)

            self._append_bubble("assistant", WELCOME_TEXT)

        def _set_input_focused(self, focused):
            self.input_box.setProperty("focused", "true" if focused else "false")
            self.input_box.style().unpolish(self.input_box)
            self.input_box.style().polish(self.input_box)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            if hasattr(self, "drop_hint"):
                self.drop_hint.setVisible(self.width() >= 340)

        def _apply_styles(self):
            self.setStyleSheet("""
                QFrame#openclawDrawer {
                    background: #1b1b1b;
                    border-left: 1px solid #323232;
                }
                QFrame#openclawDrawer[dragging="true"] {
                    border-left: 2px solid #F5C542;
                    background: #232018;
                }
                QFrame#ocHead {
                    background: #171717;
                    border-bottom: 1px solid #2e2e2e;
                }
                QLabel#ocTitle {
                    font-size: 12pt;
                    font-weight: 800;
                    color: #ffffff;
                }
                QLabel#ocLayerBadge {
                    background: #2a2a2a;
                    color: #F5C542;
                    border: 1px solid #3d3d3d;
                    border-radius: 8px;
                    padding: 2px 8px;
                    font-size: 8.5pt;
                    font-weight: 700;
                }
                QPushButton#ocHeadBtn {
                    background: #262626;
                    color: #cccccc;
                    border: 1px solid #383838;
                    border-radius: 7px;
                    padding: 4px 10px;
                    font-size: 8.5pt;
                    font-weight: 600;
                }
                QPushButton#ocHeadBtn:hover {
                    background: #333333;
                    color: #ffffff;
                }
                QPushButton#ocCloseBtn {
                    background: #262626;
                    color: #cccccc;
                    border: 1px solid #383838;
                    border-radius: 7px;
                    padding: 0px;
                    font-size: 9.5pt;
                    font-weight: 700;
                }
                QPushButton#ocCloseBtn:hover {
                    background: #3a2a2a;
                    border-color: #6b3d3d;
                    color: #ffffff;
                }
                QFrame#ocBanner {
                    background: #2a2417;
                    border-bottom: 1px solid #4a3d1f;
                }
                QLabel#ocBannerText {
                    color: #f3dc9a;
                    font-size: 9pt;
                }
                QScrollArea#ocScroll, QWidget#ocMsgContainer {
                    background: #1b1b1b;
                    border: none;
                }
                QFrame#ocBubbleAssistant {
                    background: #262626;
                    border: 1px solid #363636;
                    border-radius: 12px;
                }
                QFrame#ocBubbleUser {
                    background: #352e1a;
                    border: 1px solid #6b5820;
                    border-radius: 12px;
                }
                QLabel#ocBubbleText {
                    color: #efefef;
                    font-size: 9.5pt;
                }
                QLabel#ocMeta {
                    color: #8f8f8f;
                    font-size: 8pt;
                }
                QFrame#ocCard {
                    background: #212a24;
                    border: 1px solid #34543e;
                    border-radius: 10px;
                }
                QFrame#ocCardDanger {
                    background: #2d1f21;
                    border: 1px solid #6b353b;
                    border-radius: 10px;
                }
                QLabel#ocBadge {
                    background: #2c4a36;
                    color: #82e3a4;
                    border-radius: 6px;
                    padding: 2px 7px;
                    font-size: 8pt;
                    font-weight: 700;
                }
                QLabel#ocBadgeDanger {
                    background: #54262b;
                    color: #ff9aa2;
                    border-radius: 6px;
                    padding: 2px 7px;
                    font-size: 8pt;
                    font-weight: 700;
                }
                QFrame#ocComposer {
                    background: #171717;
                    border-top: 1px solid #2e2e2e;
                }
                QFrame#ocInputBox {
                    background: #232323;
                    border: 1px solid #3d3d3d;
                    border-radius: 12px;
                }
                QFrame#ocInputBox[focused="true"] {
                    border: 1px solid #F5C542;
                }
                QFrame#ocComposerSep {
                    background: #2f2f2f;
                    border: none;
                }
                QFrame#ocAttChip {
                    background: #262626;
                    border: 1px solid #3c3c3c;
                    border-radius: 8px;
                }
                QPushButton#ocChipCloseBtn {
                    background: #303030;
                    color: #cccccc;
                    border: 1px solid #444444;
                    border-radius: 6px;
                    padding: 0px;
                    font-size: 9.5pt;
                    font-weight: 700;
                }
                QPushButton#ocChipCloseBtn:hover {
                    background: #4a2a2a;
                    border-color: #7c3f3f;
                    color: #ffffff;
                }
                QPushButton#ocAttachBtn {
                    background: #2e2e2e;
                    color: #f0f0f0;
                    border: 1px solid #454545;
                    border-radius: 8px;
                    padding: 0px 11px;
                    font-size: 9pt;
                    font-weight: 700;
                }
                QPushButton#ocAttachBtn:hover {
                    background: #383324;
                    border-color: #F5C542;
                    color: #F5C542;
                }
                QPushButton#ocAttachBtn:pressed {
                    background: #2a261c;
                }
                QPushButton#ocAttachBtn:disabled {
                    background: #252525;
                    color: #777777;
                    border-color: #323232;
                }
                QPushButton#ocSendBtn {
                    background: #F5C542;
                    color: #1a1a1a;
                    border: none;
                    border-radius: 8px;
                    padding: 0px 16px;
                    font-size: 9.5pt;
                    font-weight: 800;
                }
                QPushButton#ocSendBtn:hover {
                    background: #ffd35c;
                }
                QPushButton#ocSendBtn:pressed {
                    background: #d9ab32;
                }
                QPushButton#ocSendBtn:disabled {
                    background: #3a3a3a;
                    color: #8a8a8a;
                }
                QLabel#ocComposerHint {
                    color: #787878;
                    font-size: 8pt;
                }
                QTextEdit#ocInput {
                    background: transparent;
                    color: #f0f0f0;
                    border: none;
                    border-radius: 0px;
                    padding: 2px 2px;
                    font-size: 9.5pt;
                }
                QTextEdit#ocInput:focus {
                    border: none;
                }
                QLabel#ocHint {
                    color: #F5C542;
                    font-size: 8.5pt;
                }
            """)

        def _handle_close(self):
            self.hide()
            self.closed.emit()

        def refresh_account_state(self):
            layer_id, layer_name = self._get_layer_info()
            self.layer_badge.setText(layer_name or "기본")
            remote = self._get_remote()
            logged = remote is not None and remote.has_session()
            self.login_banner.setVisible(not logged)
            enabled = logged and not self._busy
            self.attach_btn.setEnabled(logged and not self._busy)
            self.input_edit.setEnabled(logged)
            self.send_btn.setEnabled(enabled)
            return layer_id

        def on_layer_switched(self):
            self._pending_atts.clear()
            self._render_att_strip()
            self.refresh_account_state()
            _, layer_name = self._get_layer_info()
            self._append_bubble("assistant", f"레이어가 [{layer_name or '기본'}](으)로 전환되었습니다. 이 레이어의 업무를 기준으로 도와드립니다.")

        def clear_chat(self):
            self._retry_cards.clear()
            while self.msg_layout.count() > 1:
                item = self.msg_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
            self._loading_bubble = None
            self._append_bubble("assistant", "대화를 비웠습니다. 새로운 일정 질문이나 파일 첨부를 입력해 주세요.")

        def _scroll_bottom(self):
            def _do():
                bar = self.scroll.verticalScrollBar()
                bar.setValue(bar.maximum())
            QTimer.singleShot(25, _do)

        def _append_bubble(self, role, text, meta=""):
            wrapper = QWidget()
            wlay = QHBoxLayout(wrapper)
            wlay.setContentsMargins(0, 0, 0, 0)
            wlay.setSpacing(0)

            bubble = QFrame()
            bubble.setObjectName("ocBubbleUser" if role == "user" else "ocBubbleAssistant")
            bubble.setMinimumWidth(0)
            bubble.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            blay = QVBoxLayout(bubble)
            blay.setContentsMargins(11, 9, 11, 9)
            blay.setSpacing(4)

            lbl = QLabel(text)
            lbl.setObjectName("ocBubbleText")
            lbl.setMinimumWidth(0)
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            blay.addWidget(lbl)

            meta_lbl = QLabel(meta)
            meta_lbl.setObjectName("ocMeta")
            meta_lbl.setVisible(bool(meta))
            blay.addWidget(meta_lbl)

            if role == "user":
                wlay.addSpacing(34)
                wlay.addWidget(bubble, 1)
            else:
                wlay.addWidget(bubble, 1)
                wlay.addSpacing(18)

            self.msg_layout.insertWidget(self.msg_layout.count() - 1, wrapper)
            self._scroll_bottom()
            return bubble, lbl, meta_lbl

        def _append_action_card(self, item):
            card = QFrame()
            self._populate_action_card(card, item)
            self.msg_layout.insertWidget(self.msg_layout.count() - 1, card)
            self._scroll_bottom()
            return card

        def _populate_action_card(self, card, item):
            is_danger = (not item.get("ok")) or bool(item.get("is_delete"))
            card.setObjectName("ocCardDanger" if is_danger else "ocCard")
            old = card.layout()
            if old is not None:
                while old.count():
                    child = old.takeAt(0)
                    if child.widget():
                        child.widget().deleteLater()
                QWidget().setLayout(old)

            lay = QVBoxLayout(card)
            lay.setContentsMargins(10, 8, 10, 8)
            lay.setSpacing(4)

            top = QHBoxLayout()
            top.setSpacing(6)
            badge = QLabel(str(item.get("badge") or ("실행 실패" if not item.get("ok") else "반영 완료")))
            badge.setObjectName("ocBadgeDanger" if is_danger else "ocBadge")
            top.addWidget(badge)
            top.addStretch(1)
            sub = QLabel("자동 반영됨" if item.get("ok") else "오류")
            sub.setObjectName("ocMeta")
            top.addWidget(sub)
            lay.addLayout(top)

            title = str(item.get("title") or "업무 처리")
            meta = str(item.get("meta") or "")
            if item.get("ok"):
                desc = f"{title}" + (f"  ({meta})" if meta else "")
            else:
                desc = f"{title}: {item.get('error') or '오류가 발생했습니다.'}"
            body = QLabel(desc)
            body.setObjectName("ocBubbleText")
            body.setMinimumWidth(0)
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(body)

            if not item.get("ok"):
                token = uuid.uuid4().hex
                self._retry_cards[token] = (card, item.get("item_kind"), item.get("raw_item"))
                retry_btn = QPushButton("재시도")
                retry_btn.setObjectName("ocHeadBtn")
                retry_btn.setCursor(Qt.PointingHandCursor)
                retry_btn.clicked.connect(lambda _=False, t=token: self._retry_action(t))
                lay.addWidget(retry_btn, 0, Qt.AlignRight)

            card.style().unpolish(card)
            card.style().polish(card)

        def _resolve_layer_default_times(self, layer_id):
            if callable(self._get_default_times):
                try:
                    info = self._get_default_times(layer_id) or {}
                    return (
                        _hm(info.get("due_time"), "09:00"),
                        _hm(info.get("reminder_until"), "18:00"),
                    )
                except Exception:
                    pass
            return ("09:00", "18:00")

        def _retry_action(self, token):
            entry = self._retry_cards.get(token)
            if not entry:
                return
            card, item_kind, raw_item = entry
            remote = self._get_remote()
            if remote is None or not remote.has_session():
                self.refresh_account_state()
                return
            layer_id, _ = self._get_layer_info()
            connect_db = self._get_db_connector(layer_id)
            default_due, default_until = self._resolve_layer_default_times(layer_id)

            def work():
                try:
                    if item_kind == "proposal":
                        info = execute_proposal(
                            remote,
                            raw_item,
                            default_due_time=default_due,
                            default_reminder_until=default_until,
                        )
                    else:
                        info = execute_update(remote, raw_item)
                    if connect_db is not None:
                        try:
                            sw_sync.SyncEngine(connect_db, remote, log=self._log,
                                               stage_files_dir=self._stage_files_dir).sync()
                        except Exception as exc:
                            self._log(f"OpenClaw 재시도 동기화 경고: {exc}")
                    res = {"token": token, "layer_id": layer_id, "ok": True,
                           "item_kind": item_kind, "raw_item": raw_item, **info}
                except Exception as exc:
                    res = {
                        "token": token,
                        "layer_id": layer_id,
                        "ok": False,
                        "item_kind": item_kind,
                        "raw_item": raw_item,
                        "badge": "실행 실패",
                        "title": str((raw_item or {}).get("title") or "업무 처리"),
                        "meta": "",
                        "is_delete": str((raw_item or {}).get("type") or "").lower() == "delete",
                        "error": str(exc),
                    }
                self._signals.retry_done.emit(res)

            threading.Thread(target=work, daemon=True).start()

        def _on_retry_done(self, res):
            token = res.get("token")
            entry = self._retry_cards.pop(token, None)
            if entry:
                card = entry[0]
                self._populate_action_card(card, res)
            if res.get("ok"):
                self._on_tasks_changed(res.get("layer_id"))

        # ── 첨부파일 ──
        def _render_att_strip(self):
            while self.att_layout.count():
                item = self.att_layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            has_any = bool(self._pending_atts) or self._uploading > 0
            self.att_strip.setVisible(has_any)
            for idx, att in enumerate(self._pending_atts):
                chip = QFrame()
                chip.setObjectName("ocAttChip")
                clay = QHBoxLayout(chip)
                clay.setContentsMargins(8, 4, 6, 4)
                clay.setSpacing(6)
                thumb = QLabel()
                if att.get("pixmap") is not None:
                    thumb.setPixmap(att["pixmap"])
                else:
                    thumb.setText("🖼️" if att.get("kind") == "image" else "📄")
                clay.addWidget(thumb)
                kb = max(1, round(int(att.get("size") or 0) / 1024))
                name_lbl = QLabel(f"{att.get('name', '파일')} ({kb}KB)")
                name_lbl.setObjectName("ocBubbleText")
                name_lbl.setMinimumWidth(0)
                clay.addWidget(name_lbl, 1)
                rm = QPushButton("×")
                rm.setObjectName("ocChipCloseBtn")
                rm.setFixedSize(22, 22)
                rm.setToolTip("첨부 제거")
                rm.setCursor(Qt.PointingHandCursor)
                rm.clicked.connect(lambda _=False, i=idx: self._remove_att(i))
                clay.addWidget(rm)
                self.att_layout.addWidget(chip)
            if self._uploading > 0:
                hint = QLabel(f"⏳ 파일 첨부 중... ({self._uploading}건)")
                hint.setObjectName("ocHint")
                self.att_layout.addWidget(hint)

        def _remove_att(self, index):
            if 0 <= index < len(self._pending_atts):
                self._pending_atts.pop(index)
                self._render_att_strip()

        def _pick_files(self):
            paths, _ = QFileDialog.getOpenFileNames(
                self,
                "OpenClaw 첨부파일 선택",
                "",
                "지원 파일 (*.png *.jpg *.jpeg *.webp *.gif *.pdf *.txt *.md *.csv *.xlsx *.docx);;모든 파일 (*.*)",
            )
            if paths:
                self._upload_local_files(paths)

        def _show_hint(self, text):
            self.status_hint.setText(text)
            self.status_hint.setVisible(bool(text))
            if text:
                QTimer.singleShot(5000, lambda: self.status_hint.setVisible(False))

        def _upload_local_files(self, paths):
            remote = self._get_remote()
            if remote is None or not remote.has_session():
                self._show_hint("온라인 동기화 계정에 먼저 로그인해 주세요.")
                return
            for path in paths:
                if len(self._pending_atts) + self._uploading >= MAX_ATTACHMENTS:
                    self._show_hint(f"첨부파일은 최대 {MAX_ATTACHMENTS}개까지 가능합니다.")
                    break
                self._uploading += 1
                self._render_att_strip()

                def work(p=path, r=remote):
                    try:
                        att = upload_attachment_file(r, p)
                        self._signals.upload_done.emit({"ok": True, "attachment": att, "local_path": p})
                    except Exception as exc:
                        self._signals.upload_done.emit({"ok": False, "error": str(exc)})

                threading.Thread(target=work, daemon=True).start()

        def _upload_pasted_image(self, raw_bytes, filename):
            remote = self._get_remote()
            if remote is None or not remote.has_session():
                self._show_hint("온라인 동기화 계정에 먼저 로그인해 주세요.")
                return
            if len(self._pending_atts) + self._uploading >= MAX_ATTACHMENTS:
                self._show_hint(f"첨부파일은 최대 {MAX_ATTACHMENTS}개까지 가능합니다.")
                return
            self._uploading += 1
            self._render_att_strip()

            def work(raw=raw_bytes, name=filename, r=remote):
                try:
                    att = upload_attachment_bytes(r, name, raw, content_type="image/png")
                    self._signals.upload_done.emit({"ok": True, "attachment": att, "raw_bytes": raw})
                except Exception as exc:
                    self._signals.upload_done.emit({"ok": False, "error": str(exc)})

            threading.Thread(target=work, daemon=True).start()

        def _upload_remote_url(self, url):
            remote = self._get_remote()
            if remote is None or not remote.has_session():
                self._show_hint("온라인 동기화 계정에 먼저 로그인해 주세요.")
                return
            if len(self._pending_atts) + self._uploading >= MAX_ATTACHMENTS:
                self._show_hint(f"첨부파일은 최대 {MAX_ATTACHMENTS}개까지 가능합니다.")
                return
            self._uploading += 1
            self._render_att_strip()

            def work(u=url, r=remote):
                try:
                    att = fetch_remote_attachment(r, u)
                    self._signals.upload_done.emit({"ok": True, "attachment": att})
                except Exception as exc:
                    self._signals.upload_done.emit({"ok": False, "error": str(exc)})

            threading.Thread(target=work, daemon=True).start()

        def _on_upload_done(self, res):
            self._uploading = max(0, self._uploading - 1)
            if res.get("ok"):
                att = dict(res["attachment"])
                pix = None
                if att.get("kind") == "image":
                    try:
                        img = QImage()
                        if res.get("local_path"):
                            img.load(res["local_path"])
                        elif res.get("raw_bytes"):
                            img.loadFromData(res["raw_bytes"])
                        if not img.isNull():
                            pix = QPixmap.fromImage(img).scaled(24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    except Exception:
                        pix = None
                att["pixmap"] = pix
                self._pending_atts.append(att)
            else:
                self._show_hint(f"첨부 실패: {res.get('error') or '오류'}")
            self._render_att_strip()

        # ── 드래그 앤 드롭 ──
        def _set_dragging(self, active):
            self.setProperty("dragging", "true" if active else "false")
            self.style().unpolish(self)
            self.style().polish(self)

        def dragEnterEvent(self, event):
            md = event.mimeData()
            if md and (md.hasUrls() or md.hasText()):
                event.acceptProposedAction()
                self._set_dragging(True)
                return
            event.ignore()

        def dragLeaveEvent(self, event):
            self._set_dragging(False)
            super().dragLeaveEvent(event)

        def dropEvent(self, event):
            self._set_dragging(False)
            md = event.mimeData()
            if not md:
                return
            if md.hasUrls():
                local_files = []
                remote_urls = []
                for u in md.urls():
                    if u.isLocalFile():
                        local_files.append(u.toLocalFile())
                    elif u.scheme().lower() in ("http", "https"):
                        remote_urls.append(u.toString())
                if local_files:
                    self._upload_local_files(local_files)
                    event.acceptProposedAction()
                    return
                if remote_urls:
                    self._upload_remote_url(remote_urls[0])
                    event.acceptProposedAction()
                    return
            if md.hasText():
                txt = md.text().strip()
                if txt.startswith(("http://", "https://")) and " " not in txt:
                    self._upload_remote_url(txt)
                    event.acceptProposedAction()

        # ── 채팅 전송 ──
        def _submit_chat(self):
            if self._busy:
                return
            if self._uploading > 0:
                self._show_hint("첨부파일 업로드가 끝난 뒤 전송해 주세요.")
                return
            msg = self.input_edit.toPlainText().strip()
            if not msg and not self._pending_atts:
                return
            remote = self._get_remote()
            if remote is None or not remote.has_session():
                self.refresh_account_state()
                self._show_hint("온라인 동기화 계정에 먼저 로그인해 주세요.")
                return

            used_atts = list(self._pending_atts)
            self._pending_atts.clear()
            self._render_att_strip()
            self.input_edit.clear()

            att_lines = "\n".join(f"📎 {a.get('name', '파일')}" for a in used_atts)
            user_display = "\n".join(x for x in (att_lines, msg) if x)
            self._append_bubble("user", user_display)
            self._loading_bubble = self._append_bubble("assistant", "분석 및 응답 생성 중…")

            layer_id, layer_name = self._get_layer_info()
            connect_db = self._get_db_connector(layer_id)
            default_due, default_until = self._resolve_layer_default_times(layer_id)
            att_ids = [a["id"] for a in used_atts if a.get("id")]

            self._busy = True
            self.send_btn.setEnabled(False)
            self.attach_btn.setEnabled(False)

            def work():
                try:
                    res = run_openclaw_turn(
                        remote,
                        connect_db,
                        msg,
                        attachment_ids=att_ids,
                        layer_name=layer_name,
                        log=self._log,
                        stage_files_dir=self._stage_files_dir,
                        default_due_time=default_due,
                        default_reminder_until=default_until,
                    )
                    res["layer_id"] = layer_id
                except sw_sync.SyncAuthError as exc:
                    res = {"ok": False, "auth": True, "error": str(exc), "layer_id": layer_id}
                except Exception as exc:
                    self._log(f"OpenClaw 오류: {type(exc).__name__}: {exc}")
                    res = {"ok": False, "auth": False, "error": str(exc), "layer_id": layer_id}
                self._signals.chat_done.emit(res)

            threading.Thread(target=work, daemon=True).start()

        def _on_chat_done(self, res):
            self._busy = False
            self.refresh_account_state()
            bubble_tuple = self._loading_bubble
            self._loading_bubble = None

            if res.get("ok"):
                reply = str(res.get("reply") or "요청하신 내용을 확인했습니다.")
                model = str(res.get("model") or "")
                if bubble_tuple is not None:
                    _, lbl, meta_lbl = bubble_tuple
                    lbl.setText(reply)
                    meta_lbl.setText(model)
                    meta_lbl.setVisible(bool(model))
                else:
                    self._append_bubble("assistant", reply, meta=model)

                for act in (res.get("actions") or []):
                    self._append_action_card(act)

                if res.get("any_applied") or int(res.get("sync_pulled") or 0) > 0:
                    self._on_tasks_changed(res.get("layer_id"))
            else:
                err = str(res.get("error") or "AI 응답 실패")
                if bubble_tuple is not None:
                    _, lbl, _ = bubble_tuple
                    lbl.setText(f"오류: {err}")
                else:
                    self._append_bubble("assistant", f"오류: {err}")
            self._scroll_bottom()
