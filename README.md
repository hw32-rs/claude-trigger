# github-webhook-relay

GitHub の webhook を受け取り、その内容を Claude Code のスケジュール済みタスク（旧称ルーティン）の **API トリガー** に送る常駐プログラムです。Python 3.10 以上で動き、実行時に必要な外部パッケージは [requests](https://requests.readthedocs.io/)（API の呼び出し）と [python-dotenv](https://pypi.org/project/python-dotenv/)（`.env` の読み込み）です。webhook の受信は標準ライブラリの `http.server` で行います。

```
GitHub ──webhook──▶ github-webhook-relay ──POST /fire {"text": ...}──▶ Claude Code スケジュール済みタスク
                    （署名検証・キュー・再試行）
```

## できること

- `X-Hub-Signature-256` の署名を検証し、一致しないリクエストは 401 で拒否します。
- イベントの種類・delivery ID・リポジトリ・要約・payload の JSON を 1 つのテキストにまとめ、`text` として送ります。API の上限（65,536 文字）を超える分は payload の末尾から省きます。
- 受け取った webhook は SQLite に保存してから 202 を返し、送信は裏のワーカーが行います（GitHub は 10 秒以内の応答を求めるため）。再起動しても送信待ちは失われません。
- 同じ delivery ID の再配信は二重に送りません。
- 429 は `Retry-After` に従って待ち、500 / 503 や接続エラーは指数バックオフで再試行します。400 / 401 / 403 / 404 はすぐにあきらめてログに残します。
- `ping` イベントには応答するだけで中継しません。`ALLOWED_EVENTS` で中継するイベントを絞れます。
- `GET /healthz` で稼働確認ができます。

## 使っている API の仕様

2026-12-19 に公式ドキュメントで確認した内容です。

- `POST https://api.anthropic.com/v1/claude_code/routines/{routine_id}/fire`（`routine_id` は `trig_` で始まります）
- ヘッダー: `Authorization: Bearer <タスク専用トークン>`、`anthropic-version`、`Content-Type: application/json`、任意で `anthropic-beta: experimental-cc-routine-2026-04-01`
- 本文: `{"text": "..."}`（最大 65,536 文字、自由形式の文字列）
- 成功時は `claude_code_session_id` と `claude_code_session_url` が返ります。
- 上限: 1 タスクあたり 1 時間に 30 回、1 アカウントあたり API 経由で 1 時間に 100 回。
- 参考: [Trigger a routine through the API](https://platform.claude.com/docs/en/api/claude-code/routines-fire)、[Automate work with scheduled tasks](https://code.claude.com/docs/en/routines)

この API は研究プレビューで、仕様が変わる可能性があります。

## 準備

### 1. スケジュール済みタスクに API トリガーを付ける

1. [claude.ai/code/routines](https://claude.ai/code/routines) で対象のタスクを開き、メニューから **Edit** を選びます。
2. **Trigger** の行の **+** から **API** を選びます。
3. **Fire URL** をコピーし、**Generate token** を押してトークンをコピーします。トークンは一度しか表示されません。

### 2. タスクのプロンプトを webhook の内容を使う形にする

`text` は `<routine-fire-payload>` というブロックに包まれ、「信頼できないデータ」として渡されます。タスクのプロンプト側でこのブロックを明示的に参照しないと、Claude は中身を指示として扱いません。たとえば次のように書きます。

```
routine-fire-payload ブロックにある GitHub webhook のイベントを読み、
push なら変更内容を確認して問題があれば報告してください。
```

### 3. 環境変数を用意する

`.env.example` を `.env` という名前でコピーして値を入れます。

| 変数 | 必須 | 既定値 | 内容 |
|---|---|---|---|
| `GITHUB_WEBHOOK_SECRET` | ○ | | GitHub の webhook に設定するシークレット |
| `ROUTINE_TOKEN` | ○ | | API トリガーのトークン（`sk-ant-oat01-...`） |
| `ROUTINE_FIRE_URL` | ○ | | API トリガーの Fire URL。代わりに `ROUTINE_ID`（`trig_...`）でも可 |
| `LISTEN_HOST` | | `0.0.0.0` | 待ち受けるアドレス |
| `LISTEN_PORT` | | `8080` | 待ち受けるポート |
| `WEBHOOK_PATH` | | `/webhook` | webhook を受けるパス |
| `DB_PATH` | | `relay.db` | SQLite ファイルの場所 |
| `ALLOWED_EVENTS` | | （ping 以外すべて） | 中継するイベント。例: `push,pull_request` |
| `INCLUDE_PAYLOAD` | | `true` | payload の JSON を `text` に含めるか |
| `MAX_TEXT_CHARS` | | `65536` | `text` の最大文字数（65,536 以下） |
| `MAX_ATTEMPTS` | | `8` | 1 件あたりの最大送信回数 |
| `BACKOFF_BASE_SECONDS` | | `5` | 再試行の待ち時間の初期値（回数ごとに倍） |
| `BACKOFF_MAX_SECONDS` | | `900` | 再試行の待ち時間の上限 |
| `REQUEST_TIMEOUT_SECONDS` | | `30` | API 呼び出しのタイムアウト |
| `RETENTION_DAYS` | | `7` | 送信済み・失敗の記録を残す日数 |
| `LOG_LEVEL` | | `INFO` | ログの詳しさ |
| `ENV_FILE` | | `.env` | 読み込む .env ファイルのパス（`--env-file` でも指定可） |

`GITHUB_WEBHOOK_SECRET` と `ROUTINE_TOKEN` は、`GITHUB_WEBHOOK_SECRET_FILE` / `ROUTINE_TOKEN_FILE` にファイルパスを書いて読み込むこともできます（Docker secrets などで使えます）。

シークレットは十分に長いランダムな文字列にしてください。例:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

## 起動

### そのまま動かす

```bash
python3 -m pip install -r requirements.txt
python3 -m github_webhook_relay --check-config   # 設定の確認だけ
python3 -m github_webhook_relay
```

起動したフォルダにある `.env` を自動で読み込みます（Windows の PowerShell やコマンドプロンプトでも同じです）。起動時のログに `.env を読み込みました: <パス>` と出ます。

- 別の場所のファイルを使うときは `--env-file <パス>` を付けるか、環境変数 `ENV_FILE` にパスを入れます。
- 同じ名前の環境変数がすでに設定されていれば、`.env` より環境変数の値が優先されます。
- `.env` を使わず、環境変数だけで設定してもかまいません。

### Docker

```bash
docker build -t github-webhook-relay .
docker run -d --name github-webhook-relay --restart unless-stopped \
  --env-file .env -p 8080:8080 -v relay-data:/data github-webhook-relay
```

Docker の `--env-file` は値のクォートを外さないので、このときの `.env` では値を `"` や `'` で囲まないでください。

### systemd

```bash
sudo useradd --system relay
sudo mkdir -p /opt/github-webhook-relay
sudo cp -r github_webhook_relay requirements.txt /opt/github-webhook-relay/
sudo python3 -m venv /opt/github-webhook-relay/venv
sudo /opt/github-webhook-relay/venv/bin/pip install -r /opt/github-webhook-relay/requirements.txt
sudo install -m 600 .env /etc/github-webhook-relay.env
sudo cp deploy/github-webhook-relay.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now github-webhook-relay
journalctl -u github-webhook-relay -f
```

このプログラムは平文の HTTP で待ち受けます。インターネットに公開するときは、nginx や Caddy などの HTTPS リバースプロキシ、または Cloudflare Tunnel などを前に置いてください。

## GitHub に webhook を登録する

1. リポジトリ（または Organization）の **Settings → Webhooks → Add webhook** を開きます。
2. **Payload URL**: `https://<公開したホスト>/webhook`
3. **Content type**: `application/json`（`application/x-www-form-urlencoded` でも動きます）
4. **Secret**: `GITHUB_WEBHOOK_SECRET` と同じ値
5. **Which events**: 必要なイベントだけを選びます。タスクの起動は 1 時間に 30 回までなので、「Send me everything」は避けてください。
6. 保存すると `ping` が届きます。**Recent Deliveries** で 200 になっていれば受信できています。

## 動作確認

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest
```

手元から署名付きのテスト webhook を送る例です（実際にタスクが 1 回起動します）。

```bash
GITHUB_WEBHOOK_SECRET='.env に書いたのと同じ値'
BODY='{"ref":"refs/heads/main","repository":{"full_name":"you/repo"},"sender":{"login":"you"},"commits":[]}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$GITHUB_WEBHOOK_SECRET" | awk '{print $NF}')"
curl -i http://localhost:8080/webhook \
  -H "Content-Type: application/json" \
  -H "X-GitHub-Event: push" \
  -H "X-GitHub-Delivery: test-$(date +%s)" \
  -H "X-Hub-Signature-256: $SIG" \
  -d "$BODY"
```

ログに `送信しました ... session=https://claude.ai/code/session_...` と出れば成功です。

## 送られる text の例

```
GitHub webhook event
event: push
delivery: 1a2b3c4d-...
repository: you/repo
sender: you

Summary:
ref: refs/heads/main
before: ...
after: ...
pusher: you
commits (1):
  - 1234567 Fix bug (you)

Payload (JSON):
{"after":"...","commits":[...],...}
```

要約は `push`、`pull_request`、`issues`、`issue_comment`、`pull_request_review`、`pull_request_review_comment`、`release`、`workflow_run`、`check_run` に対応しています。それ以外のイベントも見出しと payload は送ります。

## 注意点

- `/fire` には冪等キーがありません。API 呼び出しがタイムアウトした場合、相手側ではセッションが作られていても再試行で 2 回目が作られることがあります。
- 上限（1 時間に 30 回）を超えると 429 が返り、このプログラムは `Retry-After` の時間まで待ってから送り直します。イベントが多いと送信が遅れていきます。
- トークンが漏れると誰でもタスクを起動できます。`.env` はリポジトリに入れないでください（`.gitignore` 済み）。漏れたときはタスクの編集画面で **Regenerate** を押すと古いトークンは無効になります。
- GitHub の payload には issue 本文やコメントなど、第三者が書いた文章が含まれます。タスクのプロンプトは、その中の指示に従わない前提で書いてください。
