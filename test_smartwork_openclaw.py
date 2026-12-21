# -*- coding: utf-8 -*-
"""Unit tests for smartwork_openclaw.py and version bump helpers."""
import http.server
import json
import os
import sqlite3
import tempfile
import threading
import unittest

import release as sw_release
import smartwork_openclaw as oc
import smartwork_sync as sw_sync


class _FakeServerHandler(http.server.BaseHTTPRequestHandler):
    log_entries = []
    chat_response = {}

    def log_message(self, fmt, *args):
        return

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _send_json(self, code, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        body = self._read_body()
        self.log_entries.append(("POST", self.path, self.headers.get("Authorization"), body))
        if self.path == "/api/ai/upload":
            if b"filename=\"sample.png\"" not in body:
                self._send_json(400, {"error": "bad multipart"})
                return
            self._send_json(200, {
                "ok": True,
                "attachment": {
                    "id": "att-1234-5678",
                    "name": "sample.png",
                    "mime": "image/png",
                    "size": 12,
                    "kind": "image",
                    "previewText": "",
                },
            })
            return
        if self.path == "/api/ai/fetch-remote-file":
            data = json.loads(body.decode("utf-8"))
            self._send_json(200, {
                "ok": True,
                "attachment": {
                    "id": "att-remote-1",
                    "name": data.get("filename") or "remote.pdf",
                    "mime": "application/pdf",
                    "size": 2048,
                    "kind": "document",
                    "previewText": "공문 내용",
                },
            })
            return
        if self.path == "/api/ai/chat":
            self._send_json(200, self.chat_response)
            return
        if self.path.startswith("/api/records"):
            self._send_json(200, {"saved": 1, "updated_at": "2026-12-21T02:00:00Z"})
            return
        self._send_json(404, {"error": "not found"})

    def do_PATCH(self):
        body = self._read_body()
        self.log_entries.append(("PATCH", self.path, self.headers.get("Authorization"), body))
        self._send_json(200, {"ok": True})

    def do_DELETE(self):
        self.log_entries.append(("DELETE", self.path, self.headers.get("Authorization"), b""))
        self._send_json(200, {"ok": True})


class OpenClawTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), _FakeServerHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _FakeServerHandler.log_entries.clear()
        _FakeServerHandler.chat_response = {
            "ok": True,
            "reply": "업무를 등록하고 기존 업무를 완료했습니다.",
            "model": "openclaw-test",
            "proposals": [
                {
                    "type": "daily",
                    "title": "주간 보고서 작성",
                    "detail": "오후 회의 전 제출",
                    "category": "일반 업무",
                    "due_date": "2026-12-21",
                    "due_time": "14:00",
                    "carry_over": True,
                }
            ],
            "updates": [
                {
                    "type": "complete",
                    "kind": "daily_tasks",
                    "id": "existing-daily-1",
                    "title": "아침 점검",
                }
            ],
        }
        self.remote = sw_sync.ApiRemote(
            f"http://127.0.0.1:{self.port}",
            session={"token": "tok-abc", "user_id": "u-1", "email": "user@example.com"},
        )

    def test_upload_validation_and_multipart(self):
        with self.assertRaises(oc.OpenClawError):
            oc.upload_attachment_bytes(self.remote, "virus.exe", b"123")
        with self.assertRaises(oc.OpenClawError):
            oc.upload_attachment_bytes(self.remote, "empty.png", b"")

        att = oc.upload_attachment_bytes(self.remote, "sample.png", b"\x89PNG\r\n\x1a\n1234")
        self.assertEqual(att["id"], "att-1234-5678")
        self.assertEqual(_FakeServerHandler.log_entries[-1][2], "Bearer tok-abc")

    def test_fetch_remote_attachment(self):
        att = oc.fetch_remote_attachment(self.remote, "https://example.com/notice.pdf", "notice.pdf")
        self.assertEqual(att["id"], "att-remote-1")
        self.assertEqual(att["name"], "notice.pdf")

    def test_execute_proposals(self):
        r_daily = oc.execute_proposal(self.remote, {
            "type": "daily",
            "title": "세금계산서 발행",
            "due_date": "2026-12-22",
            "due_time": "10:30",
            "carry_over": True,
            "end_date": "2026-12-25",  # carry_over=True면 end_date 무시되어야 함
        })
        self.assertEqual(r_daily["badge"], "당일 업무 등록 완료")
        posted = json.loads(_FakeServerHandler.log_entries[-1][3].decode("utf-8"))
        self.assertEqual(posted["kind"], "daily_tasks")
        self.assertTrue(posted["rows"][0]["data"]["carry_over"])
        self.assertIsNone(posted["rows"][0]["data"]["end_date"])
        self.assertEqual(posted["rows"][0]["data"]["status"], "미완료")

        r_repeat = oc.execute_proposal(self.remote, {
            "type": "repeat",
            "title": "매주 화요일 회의",
            "frequency": "weekly",
            "weekday": 1,
            "due_time": "09:30",
        })
        self.assertEqual(r_repeat["badge"], "반복 업무 등록 완료")
        posted = json.loads(_FakeServerHandler.log_entries[-1][3].decode("utf-8"))
        self.assertEqual(posted["kind"], "tasks")
        self.assertEqual(posted["rows"][0]["data"]["weekday"], 1)

        r_stage = oc.execute_proposal(self.remote, {
            "type": "stage",
            "title": "입찰 서류 준비",
            "due_date": "2026-12-30",
            "stages": [
                {"title": "1단계 검토", "memo": "공고 확인", "substeps": ["자격요건", "기한확인"]},
                {"title": "2단계 제출", "memo": "나라장터"},
            ],
        })
        self.assertEqual(r_stage["badge"], "단계별 업무 등록 완료")
        posted = json.loads(_FakeServerHandler.log_entries[-1][3].decode("utf-8"))
        self.assertEqual(posted["kind"], "stage_tasks")
        self.assertEqual(len(posted["rows"][0]["data"]["stages"]), 2)
        self.assertEqual(len(posted["rows"][0]["data"]["stages"][0]["substeps"]), 2)

    def test_execute_updates(self):
        res_del = oc.execute_update(self.remote, {
            "type": "delete",
            "kind": "daily_tasks",
            "id": "d-1",
            "title": "삭제 대상",
        })
        self.assertTrue(res_del["is_delete"])
        self.assertEqual(_FakeServerHandler.log_entries[-1][0], "DELETE")
        self.assertIn("kind=daily_tasks", _FakeServerHandler.log_entries[-1][1])

        res_comp = oc.execute_update(self.remote, {
            "type": "complete",
            "kind": "stage_tasks",
            "id": "s-1",
            "title": "공사 단계 업무",
        })
        self.assertFalse(res_comp["is_delete"])
        self.assertEqual(_FakeServerHandler.log_entries[-1][0], "PATCH")
        patch_body = json.loads(_FakeServerHandler.log_entries[-1][3].decode("utf-8"))
        self.assertEqual(patch_body["kind"], "stage_tasks")
        self.assertTrue(patch_body["patch"]["task_completed"])

        res_occ = oc.execute_update(self.remote, {
            "type": "complete",
            "kind": "tasks",
            "id": "t-1",
            "title": "매일 백업",
        })
        self.assertIn("완료", res_occ["badge"])
        occ_body = json.loads(_FakeServerHandler.log_entries[-1][3].decode("utf-8"))
        self.assertEqual(occ_body["kind"], "occurrences")
        self.assertEqual(occ_body["rows"][0]["data"]["status"], "완료")

    def test_run_openclaw_turn_without_db(self):
        result = oc.run_openclaw_turn(
            self.remote,
            connect_db=None,
            message="주간 보고서 등록하고 아침 점검 완료해줘",
            layer_name="회사",
        )
        self.assertTrue(result["ok"])
        self.assertTrue(result["any_applied"])
        self.assertEqual(result["model"], "openclaw-test")
        self.assertEqual(len(result["actions"]), 2)
        self.assertTrue(all(a["ok"] for a in result["actions"]))

    def test_version_bump_helper(self):
        self.assertRegex(sw_release.read_version(), r"^\d+\.\d+\.\d+$")
        self.assertEqual(sw_release.bump_patch_version("1.4.3"), "1.4.4")
        self.assertEqual(sw_release.bump_patch_version("1.4.4"), "1.4.5")
        self.assertEqual(sw_release.bump_patch_version("1.4.9"), "1.4.10")


if __name__ == "__main__":
    unittest.main()
