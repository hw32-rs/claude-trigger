"""GitHub webhook を受け取る HTTP サーバー（標準ライブラリの http.server）。

POST {WEBHOOK_PATH}
  - X-Hub-Signature-256 を検証し、合わなければ 401
  - ping イベントには 200 で応答するだけ（中継しない）
  - ALLOWED_EVENTS に無いイベントは 202 で受け取って捨てる
  - それ以外はキューに積んで 202。同じ delivery ID の再配信は 200 で重複扱い
GET /healthz
  - 200 と送信待ちの件数
"""

from __future__ import annotations

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .config import Config
from .formatter import build_text
from .signature import verify_signature
from .store import DeliveryStore
from .worker import RelayWorker

log = logging.getLogger(__name__)


class RelayHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, config: Config, store: DeliveryStore, worker: RelayWorker):
        self.config = config
        self.store = store
        self.worker = worker
        super().__init__((config.host, config.port), RelayHandler)


class RelayHandler(BaseHTTPRequestHandler):
    server: RelayHTTPServer
    server_version = "github-webhook-relay"
    sys_version = ""

    # --- ヘルパー ---
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        log.debug("%s - %s", self.address_string(), format % args)

    def _send_json(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # --- ルーティング ---
    def do_GET(self) -> None:  # noqa: N802
        if urlsplit(self.path).path == "/healthz":
            self._send_json(200, {"status": "ok", "pending": self.server.store.pending_count()})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        cfg = self.server.config
        if urlsplit(self.path).path != cfg.webhook_path:
            self._send_json(404, {"error": "not found"})
            return

        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._send_json(411, {"error": "Content-Length が必要です"})
            return
        try:
            length = int(length_header)
        except ValueError:
            self._send_json(400, {"error": "Content-Length が不正です"})
            return
        if length < 0 or length > cfg.max_body_bytes:
            self._send_json(413, {"error": "本文が大きすぎます"})
            return
        body = self.rfile.read(length)

        if not verify_signature(cfg.webhook_secret, body, self.headers.get("X-Hub-Signature-256")):
            log.warning("署名が一致しないリクエストを拒否しました from=%s", self.client_address[0])
            self._send_json(401, {"error": "署名が一致しません"})
            return

        event = (self.headers.get("X-GitHub-Event") or "").strip()
        delivery_id = (self.headers.get("X-GitHub-Delivery") or "").strip()
        if not event or not delivery_id:
            self._send_json(400, {"error": "X-GitHub-Event と X-GitHub-Delivery が必要です"})
            return

        if event == "ping":
            log.info("ping を受け取りました delivery=%s", delivery_id)
            self._send_json(200, {"ok": True, "pong": True})
            return

        if cfg.allowed_events is not None and event not in cfg.allowed_events:
            log.info("対象外のイベントを無視しました event=%s delivery=%s", event, delivery_id)
            self._send_json(202, {"ok": True, "ignored": True, "event": event})
            return

        try:
            payload = parse_payload(body, self.headers.get("Content-Type", ""))
        except ValueError as exc:
            self._send_json(400, {"error": f"payload を読めません: {exc}"})
            return

        text = build_text(event, delivery_id, payload,
                          include_payload=cfg.include_payload, limit=cfg.max_text_chars)
        if self.server.store.add(delivery_id, event, text):
            self.server.worker.notify()
            log.info("受け付けました event=%s delivery=%s chars=%d", event, delivery_id, len(text))
            self._send_json(202, {"ok": True, "queued": True, "delivery": delivery_id})
        else:
            log.info("重複した配信を無視しました event=%s delivery=%s", event, delivery_id)
            self._send_json(200, {"ok": True, "duplicate": True, "delivery": delivery_id})


def parse_payload(body: bytes, content_type: str) -> Any:
    """application/json と application/x-www-form-urlencoded（payload=...）の両方に対応する。"""
    ctype = content_type.split(";")[0].strip().lower()
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("UTF-8 ではありません") from exc
    if ctype == "application/x-www-form-urlencoded":
        values = parse_qs(text).get("payload")
        if not values:
            raise ValueError("payload フィールドがありません")
        text = values[0]
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("JSON ではありません") from exc
