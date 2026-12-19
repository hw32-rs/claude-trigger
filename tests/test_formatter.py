import json

from github_webhook_relay.formatter import TRUNCATION_NOTE, build_text, text_length, truncate_to

PUSH = {
    "ref": "refs/heads/main",
    "before": "a" * 40,
    "after": "b" * 40,
    "compare": "https://github.com/octo/repo/compare/aaa...bbb",
    "pusher": {"name": "octocat"},
    "repository": {"full_name": "octo/repo"},
    "sender": {"login": "octocat"},
    "commits": [
        {"id": "1234567890abcdef", "message": "Fix bug\n\nlong body", "author": {"username": "octocat"}},
    ],
}


def test_push_summary_and_payload():
    text = build_text("push", "d-1", PUSH)
    assert text.startswith("GitHub webhook event\nevent: push\n")
    assert "delivery: d-1" in text
    assert "repository: octo/repo" in text
    assert "ref: refs/heads/main" in text
    assert "1234567 Fix bug (octocat)" in text
    payload_json = text.split("Payload (JSON):\n", 1)[1]
    assert json.loads(payload_json) == PUSH


def test_pull_request_summary_includes_action():
    payload = {
        "action": "opened",
        "number": 5,
        "pull_request": {
            "number": 5, "title": "Add feature", "html_url": "https://github.com/octo/repo/pull/5",
            "user": {"login": "alice"}, "state": "open", "draft": False, "merged": False,
            "base": {"ref": "main"}, "head": {"ref": "feature"}, "body": "説明",
        },
        "repository": {"full_name": "octo/repo"},
        "sender": {"login": "alice"},
    }
    text = build_text("pull_request", "d-2", payload)
    assert "action: opened" in text
    assert "pull request: #5 Add feature" in text
    assert "branches: main <- feature" in text


def test_without_payload():
    text = build_text("push", "d-3", PUSH, include_payload=False)
    assert "Payload (JSON)" not in text
    assert "ref: refs/heads/main" in text


def test_unknown_event_and_odd_payload_do_not_crash():
    text = build_text("star", "d-4", {"action": "created", "repository": "not a dict"})
    assert "event: star" in text
    assert build_text("push", "d-5", ["not", "a", "dict"])


def test_large_payload_is_truncated_within_limit():
    payload = dict(PUSH, big="x" * 200_000)
    text = build_text("push", "d-6", payload, limit=65_536)
    assert text_length(text) <= 65_536
    assert text.endswith(TRUNCATION_NOTE)
    assert "ref: refs/heads/main" in text  # 要約は残る


def test_limit_counts_utf16_units():
    payload = dict(PUSH, big="😀" * 50_000)  # 1 文字 = UTF-16 で 2 単位
    text = build_text("push", "d-7", payload, limit=65_536)
    assert text_length(text) <= 65_536


def test_truncate_to():
    assert truncate_to("abc", 10) == "abc"
    assert truncate_to("abcdef", 3) == "abc"
    assert text_length(truncate_to("😀😀😀", 3)) <= 3
