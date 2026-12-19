""".env ファイルを読み込み、環境変数と合わせた設定用の辞書を作る。

.env の解釈には python-dotenv を使う（コメント・空行・クォート・export 付きの行に対応）。
UTF-8（BOM 付きも可）と CRLF 改行に対応しているので、Windows で作ったファイルでも読めます。
os.environ は書き換えず、環境変数にすでにある値を優先する（python-dotenv の override=False と同じ）。
"""

from __future__ import annotations

import os
from typing import Mapping

from dotenv import dotenv_values

DEFAULT_ENV_FILE = ".env"


class EnvFileError(ValueError):
    pass


def read_env_file(path: str) -> dict[str, str]:
    """.env を辞書にする。値の無い行（KEY だけの行）は無視する。"""
    try:
        values = dotenv_values(path, encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EnvFileError(f"{path} を UTF-8 として読めません") from exc
    except OSError as exc:
        raise EnvFileError(f"{path} を読めません: {exc}") from exc
    return {k: v for k, v in values.items() if v is not None}


def build_environment(
    environ: Mapping[str, str] | None = None,
    env_file: str | None = None,
) -> tuple[dict[str, str], str | None]:
    """環境変数と .env を合わせた辞書と、読み込んだファイルのパスを返す。

    - env_file（--env-file）> 環境変数 ENV_FILE > カレントディレクトリの .env の順に探す。
    - 明示したファイルが無ければエラー。既定の .env が無いだけならそのまま進む。
    - 同じ名前がすでに環境変数にあれば、環境変数の値を優先する。
    """
    environ = os.environ if environ is None else environ
    explicit = env_file or environ.get("ENV_FILE") or None
    path = explicit or DEFAULT_ENV_FILE

    if not os.path.isfile(path):
        if explicit:
            raise EnvFileError(f".env ファイルが見つかりません: {path}")
        return dict(environ), None

    merged = read_env_file(path)
    merged.update(environ)  # 環境変数が優先
    return merged, os.path.abspath(path)
