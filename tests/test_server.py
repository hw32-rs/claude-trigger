import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from github_webhook_relay.config import load_config
from github_webhook_relay.routine_client import OK, FireResult
from github_webhook_relay.server import RelayHTTPServer
from github_webhook_relay.signature import compute_signature
from github_webhook_relay.store import SENT, DeliveryStore
from github_webhook_relay.worker import RelayWorker

SECRET = "test-secret"


class RecordingClient:
    def __init__(self):
        self.texts = []
        self.called = threading.Event()

    def fire(self, text):
        self.texts.append(text)
        self.called.set()
        return FireResult(OK, 200, "session_1", "https://claude.ai/code/session_1")


@pytest.fixture
def relay(tmp_path):
    cfg = load_config({
        "GITHUB_WEBHOOK_SECRET": SECRET,
        "ROUTINE_TOKEN": "sk-ant-oat01-test",
        "ROUTINE_ID": "trig_TEST",
        "LISTEN_HOST": "127.0.0.1",
        "LISTEN_PORT": "0",
        "DB_PATH": str(tmp_path / "relay.db"),
        "ALLOWED_EVENTS": "push,pull_request",
    })
    store = DeliveryStore(cfg.db_path)
    client = RecordingClient()
    worker = RelayWorker(store, client)
    server = RelayHTTPServer(cfg, store, worker)
    worker.start()
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base, store, client
    server.shutdown()
    server.server_close()
    worker.stop()
    store.close()


def post(base, body: bytes, event="push", delivery="d-1", secret=SECRET, sign=True,
         content_type="application/json"):
    headers = {"Content-Type": content_type, "X-GitHub-Event": event, "X-GitHub-Delivery": delivery}
    if sign:
        headers["X-Hub-Signature-256"] = compute_signature(secret.encode(), body)
    req = urllib.request.Request(base + "/webhook", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


PAYLOAD = json.dumps({
    "ref": "refs/heads/main",
    "repository": {"full_name": "octo/repo"},
    "sender": {"login": "octocat"},
    "commits": [],
}).encode()


def test_valid_webhook_is_relayed(relay):
    base, store, client = relay
    status, body = post(base, PAYLOAD)
    assert status == 202 and body["queued"]
    assert client.called.wait(5)
    assert "event: push" in client.texts[0]
    assert "repository: octo/repo" in client.texts[0]
    for _ in range(50):
        if store.get("d-1").status == SENT:
            break
        time.sleep(0.05)
    assert store.get("d-1").session_url == "https://claude.ai/code/session_1"


def test_redelivery_is_not_sent_twice(relay):
    base, _, client = relay
    assert post(base, PAYLOAD, delivery="same")[0] == 202
    status, body = post(base, PAYLOAD, delivery="same")
    assert status == 200 and body["duplicate"]
    assert client.called.wait(5)
    time.sleep(0.2)
    assert len(client.texts) == 1


def test_bad_signature_is_rejected(relay):
    base, store, client = relay
    assert post(base, PAYLOAD, secret="wrong")[0] == 401
    assert post(base, PAYLOAD, sign=False)[0] == 401
    assert store.pending_count() == 0 and not client.texts


def test_ping_is_answered_but_not_relayed(relay):
    base, store, client = relay
    status, body = post(base, b'{"zen":"hi"}', event="ping")
    assert status == 200 and body["pong"]
    assert store.get("d-1") is None and not client.texts


def test_filtered_event_is_ignored(relay):
    base, store, _ = relay
    status, body = post(base, PAYLOAD, event="star")
    assert status == 202 and body["ignored"]
    assert store.get("d-1") is None


def test_form_encoded_payload(relay):
    base, _, client = relay
    body = urllib.parse.urlencode({"payload": PAYLOAD.decode()}).encode()
    status, _ = post(base, body, content_type="application/x-www-form-urlencoded")
    assert status == 202
    assert client.called.wait(5)


def test_missing_headers_and_bad_json(relay):
    base, _, _ = relay
    assert post(base, PAYLOAD, delivery="")[0] == 400
    assert post(base, b"not json")[0] == 400


def test_healthz_and_404(relay):
    base, _, _ = relay
    with urllib.request.urlopen(base + "/healthz", timeout=5) as resp:
        assert resp.status == 200 and json.loads(resp.read())["status"] == "ok"
    req = urllib.request.Request(base + "/other", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 404
