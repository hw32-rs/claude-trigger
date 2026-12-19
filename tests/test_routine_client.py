"""RoutineClient のテスト。

本物の requests.Session に偽のトランスポートアダプターを差し込み、
実際に組み立てられたリクエスト（URL・ヘッダー・本文）を検証する。ネットワークには出ない。
"""

import json

import requests
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict

from github_webhook_relay.routine_client import FATAL, OK, RETRY, RoutineClient, parse_retry_after

URL = "https://api.anthropic.com/v1/claude_code/routines/trig_TEST/fire"
TOKEN = "sk-ant-oat01-test-token"


class FakeAdapter(BaseAdapter):
    def __init__(self, status=200, body=None, headers=None, exc=None):
        super().__init__()
        self.status = status
        self.body = body if body is not None else {}
        self.headers = headers or {}
        self.exc = exc
        self.requests = []  # (PreparedRequest, kwargs)

    def send(self, request, **kwargs):
        self.requests.append((request, kwargs))
        if self.exc is not None:
            raise self.exc
        resp = requests.Response()
        resp.status_code = self.status
        resp.headers = CaseInsensitiveDict({"Content-Type": "application/json", **self.headers})
        resp._content = json.dumps(self.body).encode("utf-8")
        resp.url = request.url
        resp.request = request
        return resp

    def close(self):
        pass


def make_client(**adapter_kw):
    adapter = FakeAdapter(**adapter_kw)
    session = requests.Session()
    session.mount("https://", adapter)
    return RoutineClient(URL, TOKEN, timeout=12.0, session=session), adapter


def error_body(kind="api_error", message="m"):
    return {"type": "error", "error": {"type": kind, "message": message}}


def test_request_shape_matches_spec():
    client, adapter = make_client(body={
        "type": "routine_fire",
        "claude_code_session_id": "session_01ABC",
        "claude_code_session_url": "https://claude.ai/code/session_01ABC",
    })

    result = client.fire("こんにちは")

    assert result.outcome == OK
    assert result.session_id == "session_01ABC"
    assert result.session_url == "https://claude.ai/code/session_01ABC"
    req, kwargs = adapter.requests[0]
    assert kwargs["timeout"] == 12.0
    assert req.url == URL
    assert req.method == "POST"
    assert req.headers["Authorization"] == f"Bearer {TOKEN}"
    assert req.headers["anthropic-version"] == "2023-06-01"
    assert req.headers["anthropic-beta"] == "experimental-cc-routine-2026-04-01"
    assert req.headers["Content-Type"] == "application/json"
    assert json.loads(req.body) == {"text": "こんにちは"}


def test_beta_header_can_be_omitted():
    adapter = FakeAdapter()
    session = requests.Session()
    session.mount("https://", adapter)
    RoutineClient(URL, TOKEN, anthropic_beta=None, session=session).fire("x")
    assert "anthropic-beta" not in adapter.requests[0][0].headers


def test_429_is_retried_with_retry_after():
    client, _ = make_client(status=429, body=error_body("rate_limit_error"), headers={"Retry-After": "120"})
    result = client.fire("x")
    assert result.outcome == RETRY
    assert result.retry_after == 120.0
    assert result.status == 429


def test_5xx_is_retried():
    for status in (500, 503):
        client, _ = make_client(status=status, body=error_body())
        assert client.fire("x").outcome == RETRY


def test_client_errors_are_fatal():
    for status in (400, 401, 403, 404):
        client, _ = make_client(status=status, body=error_body("authentication_error", "bad"))
        result = client.fire("x")
        assert result.outcome == FATAL
        assert "authentication_error" in result.error


def test_connection_errors_are_retried():
    client, _ = make_client(exc=requests.ConnectionError("boom"))
    assert client.fire("x").outcome == RETRY
    client, _ = make_client(exc=requests.Timeout("slow"))
    assert client.fire("x").outcome == RETRY


def test_other_request_errors_are_fatal():
    client, _ = make_client(exc=requests.exceptions.InvalidHeader("bad header"))
    assert client.fire("x").outcome == FATAL


def test_non_json_success_body_is_tolerated():
    client, adapter = make_client()
    adapter.body = None
    adapter.send = lambda request, **kw: _plain_response(request)
    result = client.fire("x")
    assert result.outcome == OK and result.session_id is None


def _plain_response(request):
    resp = requests.Response()
    resp.status_code = 200
    resp._content = b"ok"
    resp.request = request
    return resp


def test_token_not_in_errors():
    client, _ = make_client(status=401, body=error_body("authentication_error"))
    assert TOKEN not in (client.fire("x").error or "")


def test_parse_retry_after():
    assert parse_retry_after(None) is None
    assert parse_retry_after("30") == 30.0
    assert parse_retry_after("garbage") is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
