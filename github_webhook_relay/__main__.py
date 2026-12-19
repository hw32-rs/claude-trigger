"""起動: python -m github_webhook_relay"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading

from . import __version__
from .config import ConfigError, load_config
from .envfile import EnvFileError, build_environment
from .routine_client import RoutineClient
from .server import RelayHTTPServer
from .store import DeliveryStore
from .worker import RelayWorker

log = logging.getLogger("github_webhook_relay")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="github_webhook_relay",
        description="GitHub webhook を Claude Code のスケジュール済みタスク（API トリガー）へ中継します。",
    )
    parser.add_argument("--check-config", action="store_true",
                        help="設定を読み込んで内容を表示し、起動せずに終了します")
    parser.add_argument("--env-file", metavar="PATH",
                        help="読み込む .env ファイル（既定: 環境変数 ENV_FILE、なければカレントディレクトリの .env）")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    try:
        env, env_path = build_environment(env_file=args.env_file)
        config = load_config(env)
    except (ConfigError, EnvFileError) as exc:
        print(f"設定エラー: {exc}", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if env_path:
        log.info(".env を読み込みました: %s", env_path)
    else:
        log.info(".env は見つからなかったため、環境変数だけを使います")

    if args.check_config:
        print(repr(config))
        return 0

    store = DeliveryStore(config.db_path)
    client = RoutineClient(
        config.fire_url,
        config.routine_token,
        anthropic_version=config.anthropic_version,
        anthropic_beta=config.anthropic_beta or None,
        timeout=config.request_timeout,
    )
    worker = RelayWorker(
        store,
        client,
        max_attempts=config.max_attempts,
        backoff_base=config.backoff_base,
        backoff_max=config.backoff_max,
        retention_seconds=config.retention_days * 86400,
    )
    server = RelayHTTPServer(config, store, worker)

    def shutdown(signum: int, _frame: object) -> None:
        log.info("シグナル %s を受け取りました。停止します", signal.Signals(signum).name)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    worker.start()
    log.info("待ち受けを開始しました http://%s:%d%s -> %s",
             config.host, server.server_address[1], config.webhook_path, config.fire_url)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        worker.stop()
        client.close()
        store.close()
        log.info("停止しました")
    return 0


if __name__ == "__main__":
    sys.exit(main())
