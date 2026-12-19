"""環境変数から設定を読み込む。秘密情報はコードに書かず、必ずここから受け取る。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping
from urllib.parse import urlparse

DEFAULT_API_BASE = "https://api.anthropic.com"
DEFAULT_ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_ANTHROPIC_BETA = "experimental-cc-routine-2026-04-01"
# /fire の text は最大 65,536 文字（公式リファレンス）
API_TEXT_LIMIT = 65_536


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    webhook_secret: bytes
    fire_url: str
    routine_token: str = field(repr=False)
    host: str = "0.0.0.0"
    port: int = 8080
    webhook_path: str = "/webhook"
    db_path: str = "relay.db"
    allowed_events: frozenset[str] | None = None  # None ならすべて（ping を除く）
    include_payload: bool = True
    max_text_chars: int = API_TEXT_LIMIT
    max_attempts: int = 8
    backoff_base: float = 5.0
    backoff_max: float = 900.0
    request_timeout: float = 30.0
    anthropic_version: str = DEFAULT_ANTHROPIC_VERSION
    anthropic_beta: str = DEFAULT_ANTHROPIC_BETA
    retention_days: int = 7
    max_body_bytes: int = 25 * 1024 * 1024  # GitHub の payload 上限は 25 MB
    log_level: str = "INFO"

    def __repr__(self) -> str:  # 秘密情報をログに出さない
        return (
            f"Config(fire_url={self.fire_url!r}, host={self.host!r}, port={self.port}, "
            f"webhook_path={self.webhook_path!r}, db_path={self.db_path!r}, "
            f"allowed_events={sorted(self.allowed_events) if self.allowed_events else None}, "
            f"include_payload={self.include_payload}, max_attempts={self.max_attempts})"
        )


def _get_int(env: Mapping[str, str], name: str, default: int, minimum: int = 0) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} は整数で指定してください: {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} は {minimum} 以上にしてください: {value}")
    return value


def _get_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} は数値で指定してください: {raw!r}") from exc
    if value <= 0:
        raise ConfigError(f"{name} は 0 より大きくしてください: {value}")
    return value


def _get_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} は true / false で指定してください: {raw!r}")


def _read_secret(env: Mapping[str, str], name: str) -> str | None:
    """NAME か NAME_FILE（ファイルパス）のどちらかから秘密情報を読む。"""
    file_path = env.get(f"{name}_FILE")
    if file_path:
        try:
            with open(file_path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError as exc:
            raise ConfigError(f"{name}_FILE を読めません: {file_path}: {exc}") from exc
    value = env.get(name)
    return value.strip() if value else None


def load_config(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    missing: list[str] = []

    secret = _read_secret(env, "GITHUB_WEBHOOK_SECRET")
    if not secret:
        missing.append("GITHUB_WEBHOOK_SECRET")

    token = _read_secret(env, "ROUTINE_TOKEN")
    if not token:
        missing.append("ROUTINE_TOKEN")

    fire_url = (env.get("ROUTINE_FIRE_URL") or "").strip()
    routine_id = (env.get("ROUTINE_ID") or "").strip()
    if not fire_url and routine_id:
        base = (env.get("ANTHROPIC_API_BASE") or DEFAULT_API_BASE).rstrip("/")
        fire_url = f"{base}/v1/claude_code/routines/{routine_id}/fire"
    if not fire_url:
        missing.append("ROUTINE_FIRE_URL（または ROUTINE_ID）")

    if missing:
        raise ConfigError("必須の環境変数がありません: " + ", ".join(missing))

    parsed = urlparse(fire_url)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.path.endswith("/fire"):
        raise ConfigError(f"ROUTINE_FIRE_URL は https://…/fire の形にしてください: {fire_url!r}")

    path = (env.get("WEBHOOK_PATH") or "/webhook").strip()
    if not path.startswith("/"):
        raise ConfigError(f"WEBHOOK_PATH は / で始めてください: {path!r}")

    events_raw = (env.get("ALLOWED_EVENTS") or "").strip()
    allowed = None
    if events_raw and events_raw != "*":
        allowed = frozenset(e.strip() for e in events_raw.split(",") if e.strip())

    max_text = _get_int(env, "MAX_TEXT_CHARS", API_TEXT_LIMIT, minimum=1000)
    if max_text > API_TEXT_LIMIT:
        raise ConfigError(f"MAX_TEXT_CHARS は {API_TEXT_LIMIT} 以下にしてください: {max_text}")

    return Config(
        webhook_secret=secret.encode("utf-8"),
        fire_url=fire_url,
        routine_token=token,
        host=(env.get("LISTEN_HOST") or "0.0.0.0").strip(),
        port=_get_int(env, "LISTEN_PORT", 8080),
        webhook_path=path,
        db_path=(env.get("DB_PATH") or "relay.db").strip(),
        allowed_events=allowed,
        include_payload=_get_bool(env, "INCLUDE_PAYLOAD", True),
        max_text_chars=max_text,
        max_attempts=_get_int(env, "MAX_ATTEMPTS", 8, minimum=1),
        backoff_base=_get_float(env, "BACKOFF_BASE_SECONDS", 5.0),
        backoff_max=_get_float(env, "BACKOFF_MAX_SECONDS", 900.0),
        request_timeout=_get_float(env, "REQUEST_TIMEOUT_SECONDS", 30.0),
        anthropic_version=(env.get("ANTHROPIC_VERSION") or DEFAULT_ANTHROPIC_VERSION).strip(),
        anthropic_beta=(env.get("ANTHROPIC_BETA") or DEFAULT_ANTHROPIC_BETA).strip(),
        retention_days=_get_int(env, "RETENTION_DAYS", 7, minimum=1),
        log_level=(env.get("LOG_LEVEL") or "INFO").strip().upper(),
    )
