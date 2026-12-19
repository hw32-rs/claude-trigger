"""Claude Code のスケジュール済みタスク（ルーティン）の /fire エンドポイントを呼ぶ。

仕様（2026-12-19 時点の公式リファレンス）:
  POST https://api.anthropic.com/v1/claude_code/routines/{routine_id}/fire
  Authorization: Bearer <タスク専用トークン>
  anthropic-version: <API バージョン>（2023-06-01 以降ならどれでも可）
  anthropic-beta: experimental-cc-routine-2026-04-01（任意）
  本文: {"text": "<最大 65,536 文字>"}
  成功時 200: {"type": "routine_fire", "claude_code_session_id": ..., "claude_code_session_url": ...}
  429 は Retry-After を見て待つ。500 / 503 は時間をおいて再試行。
この API に公式 SDK は無いため、requests で直接呼ぶ。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from . import __version__

OK = "ok"
RETRY = "retry"
FATAL = "fatal"

RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504, 529}


@dataclass(frozen=True)
class FireResult:
    outcome: str  # OK / RETRY / FATAL
    status: int | None = None
    session_id: str | None = None
    session_url: str | None = None
    retry_after: float | None = None
    error: str | None = None


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """Retry-After（秒数または HTTP 日付）を秒に直す。"""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return max(0.0, (when - now).total_seconds())


def _error_message(resp: requests.Response) -> str:
    try:
        err = resp.json().get("error") or {}
        return f"{err.get('type', 'error')}: {err.get('message', '')}".strip()
    except (ValueError, AttributeError):
        return (resp.text or "")[:300]


class RoutineClient:
    def __init__(
        self,
        fire_url: str,
        token: str,
        *,
        anthropic_version: str = "2023-06-01",
        anthropic_beta: str | None = "experimental-cc-routine-2026-04-01",
        timeout: float = 30.0,
        session: requests.Session | None = None,
    ):
        self._fire_url = fire_url
        self._timeout = timeout
        self._session = session or requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {token}",
            "anthropic-version": anthropic_version,
            "Accept": "application/json",
            "User-Agent": f"github-webhook-relay/{__version__}",
        })
        if anthropic_beta:
            self._session.headers["anthropic-beta"] = anthropic_beta

    def close(self) -> None:
        self._session.close()

    def fire(self, text: str) -> FireResult:
        try:
            # json= を使うと Content-Type: application/json が付く
            resp = self._session.post(self._fire_url, json={"text": text}, timeout=self._timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            # 注意: 送信後にタイムアウトした場合、相手側ではセッションが作られている可能性がある
            return FireResult(RETRY, error=f"接続エラー: {type(exc).__name__}: {exc}")
        except requests.RequestException as exc:
            return FireResult(FATAL, error=f"リクエストエラー: {type(exc).__name__}: {exc}")

        status = resp.status_code
        if 200 <= status < 300:
            try:
                data = resp.json()
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            return FireResult(
                OK,
                status=status,
                session_id=data.get("claude_code_session_id"),
                session_url=data.get("claude_code_session_url"),
            )

        message = f"HTTP {status} {_error_message(resp)}"
        if status in RETRYABLE_STATUSES:
            return FireResult(RETRY, status=status, error=message,
                              retry_after=parse_retry_after(resp.headers.get("Retry-After")))
        return FireResult(FATAL, status=status, error=message)
