"""GitHub webhook の X-Hub-Signature-256 ヘッダーを検証する。"""

from __future__ import annotations

import hashlib
import hmac

PREFIX = "sha256="


def compute_signature(secret: bytes, body: bytes) -> str:
    """GitHub と同じ形式（``sha256=<hex>``）の署名を返す。"""
    return PREFIX + hmac.new(secret, body, hashlib.sha256).hexdigest()


def verify_signature(secret: bytes, body: bytes, header: str | None) -> bool:
    """署名ヘッダーが本文とシークレットに一致すれば True を返す。

    比較は定数時間で行う。ヘッダーが無い、形式が違う、ASCII 以外を含む場合は False。
    """
    if not secret or not header or not header.startswith(PREFIX):
        return False
    try:
        received = header.encode("ascii")
    except UnicodeEncodeError:
        return False
    expected = compute_signature(secret, body).encode("ascii")
    return hmac.compare_digest(expected, received)
