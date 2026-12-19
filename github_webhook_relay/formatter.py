"""GitHub webhook のイベントを、/fire に送る ``text`` に変換する。

構成は「見出し → イベントごとの要約 → payload の JSON（入りきる分だけ）」。
全体は API の上限（65,536 文字）を超えないように切り詰める。
文字数は UTF-16 のコード単位で数える（絵文字などで上限を超えないよう、安全側に倒す）。
"""

from __future__ import annotations

import json
from typing import Any, Callable

TRUNCATION_NOTE = "\n…（上限を超えたため以降を省略しました）"
MAX_COMMITS = 20
MAX_BODY_CHARS = 2000


def text_length(s: str) -> int:
    """UTF-16 のコード単位での長さ。len(s) 以上になる。"""
    return len(s.encode("utf-16-le")) // 2


def truncate_to(s: str, limit: int) -> str:
    """UTF-16 のコード単位で limit 以下になるよう末尾を切る。"""
    if text_length(s) <= limit:
        return s
    cut = s[:limit]
    while text_length(cut) > limit:
        overflow = text_length(cut) - limit
        cut = cut[: len(cut) - max(1, overflow // 2)]
    return cut


def _g(d: Any, *keys: str, default: Any = None) -> Any:
    for key in keys:
        if not isinstance(d, dict):
            return default
        d = d.get(key)
    return default if d is None else d


def _short(text: Any, limit: int = MAX_BODY_CHARS) -> str:
    s = "" if text is None else str(text)
    return s if len(s) <= limit else s[:limit] + "…"


def _first_line(text: Any) -> str:
    return ("" if text is None else str(text)).splitlines()[0] if text else ""


def _summ_push(p: dict) -> list[str]:
    lines = [
        f"ref: {_g(p, 'ref', default='')}",
        f"before: {_g(p, 'before', default='')}",
        f"after: {_g(p, 'after', default='')}",
        f"pusher: {_g(p, 'pusher', 'name', default='')}",
    ]
    if p.get("created"):
        lines.append("created: true")
    if p.get("deleted"):
        lines.append("deleted: true")
    if p.get("forced"):
        lines.append("forced: true")
    if p.get("compare"):
        lines.append(f"compare: {p['compare']}")
    commits = p.get("commits") or []
    if isinstance(commits, list) and commits:
        lines.append(f"commits ({len(commits)}):")
        for c in commits[:MAX_COMMITS]:
            sha = str(_g(c, "id", default=""))[:7]
            author = _g(c, "author", "username") or _g(c, "author", "name", default="")
            lines.append(f"  - {sha} {_first_line(_g(c, 'message'))} ({author})")
        if len(commits) > MAX_COMMITS:
            lines.append(f"  - …ほか {len(commits) - MAX_COMMITS} 件")
    return lines


def _summ_pull_request(p: dict) -> list[str]:
    pr = p.get("pull_request") or {}
    return [
        f"pull request: #{_g(pr, 'number', default=p.get('number', ''))} {_g(pr, 'title', default='')}",
        f"url: {_g(pr, 'html_url', default='')}",
        f"author: {_g(pr, 'user', 'login', default='')}",
        f"state: {_g(pr, 'state', default='')} (draft: {bool(pr.get('draft'))}, merged: {bool(pr.get('merged'))})",
        f"branches: {_g(pr, 'base', 'ref', default='')} <- {_g(pr, 'head', 'ref', default='')}",
        f"body: {_short(pr.get('body'))}",
    ]


def _summ_issues(p: dict) -> list[str]:
    issue = p.get("issue") or {}
    labels = ", ".join(str(_g(l, "name", default="")) for l in issue.get("labels") or [])
    return [
        f"issue: #{_g(issue, 'number', default='')} {_g(issue, 'title', default='')}",
        f"url: {_g(issue, 'html_url', default='')}",
        f"author: {_g(issue, 'user', 'login', default='')}",
        f"state: {_g(issue, 'state', default='')}",
        f"labels: {labels}",
        f"body: {_short(issue.get('body'))}",
    ]


def _summ_issue_comment(p: dict) -> list[str]:
    issue = p.get("issue") or {}
    kind = "pull request" if issue.get("pull_request") else "issue"
    comment = p.get("comment") or {}
    return [
        f"{kind}: #{_g(issue, 'number', default='')} {_g(issue, 'title', default='')}",
        f"comment url: {_g(comment, 'html_url', default='')}",
        f"comment author: {_g(comment, 'user', 'login', default='')}",
        f"comment: {_short(comment.get('body'))}",
    ]


def _summ_pr_review(p: dict) -> list[str]:
    pr = p.get("pull_request") or {}
    review = p.get("review") or {}
    return [
        f"pull request: #{_g(pr, 'number', default='')} {_g(pr, 'title', default='')}",
        f"review state: {_g(review, 'state', default='')}",
        f"reviewer: {_g(review, 'user', 'login', default='')}",
        f"url: {_g(review, 'html_url', default='')}",
        f"review: {_short(review.get('body'))}",
    ]


def _summ_pr_review_comment(p: dict) -> list[str]:
    pr = p.get("pull_request") or {}
    comment = p.get("comment") or {}
    return [
        f"pull request: #{_g(pr, 'number', default='')} {_g(pr, 'title', default='')}",
        f"file: {_g(comment, 'path', default='')}",
        f"comment author: {_g(comment, 'user', 'login', default='')}",
        f"url: {_g(comment, 'html_url', default='')}",
        f"comment: {_short(comment.get('body'))}",
    ]


def _summ_release(p: dict) -> list[str]:
    r = p.get("release") or {}
    return [
        f"release: {_g(r, 'tag_name', default='')} {_g(r, 'name', default='')}",
        f"url: {_g(r, 'html_url', default='')}",
        f"prerelease: {bool(r.get('prerelease'))}, draft: {bool(r.get('draft'))}",
        f"body: {_short(r.get('body'))}",
    ]


def _summ_workflow_run(p: dict) -> list[str]:
    w = p.get("workflow_run") or {}
    return [
        f"workflow: {_g(w, 'name', default='')}",
        f"status: {_g(w, 'status', default='')}, conclusion: {_g(w, 'conclusion', default='')}",
        f"branch: {_g(w, 'head_branch', default='')}, commit: {str(_g(w, 'head_sha', default=''))[:7]}",
        f"url: {_g(w, 'html_url', default='')}",
    ]


def _summ_check_run(p: dict) -> list[str]:
    c = p.get("check_run") or {}
    return [
        f"check: {_g(c, 'name', default='')}",
        f"status: {_g(c, 'status', default='')}, conclusion: {_g(c, 'conclusion', default='')}",
        f"commit: {str(_g(c, 'head_sha', default=''))[:7]}",
        f"url: {_g(c, 'html_url', default='')}",
    ]


SUMMARIZERS: dict[str, Callable[[dict], list[str]]] = {
    "push": _summ_push,
    "pull_request": _summ_pull_request,
    "issues": _summ_issues,
    "issue_comment": _summ_issue_comment,
    "pull_request_review": _summ_pr_review,
    "pull_request_review_comment": _summ_pr_review_comment,
    "release": _summ_release,
    "workflow_run": _summ_workflow_run,
    "check_run": _summ_check_run,
}


def build_text(
    event: str,
    delivery_id: str,
    payload: Any,
    *,
    include_payload: bool = True,
    limit: int = 65_536,
) -> str:
    """webhook 1 件分の text を作る。戻り値は必ず limit 以下（UTF-16 単位）。"""
    p = payload if isinstance(payload, dict) else {}
    header = [
        "GitHub webhook event",
        f"event: {event}",
    ]
    if p.get("action"):
        header.append(f"action: {p['action']}")
    header += [
        f"delivery: {delivery_id}",
        f"repository: {_g(p, 'repository', 'full_name', default='')}",
        f"sender: {_g(p, 'sender', 'login', default='')}",
    ]

    summary: list[str] = []
    summarizer = SUMMARIZERS.get(event)
    if summarizer is not None:
        try:
            summary = summarizer(p)
        except Exception as exc:  # 想定外の payload でも中継は止めない
            summary = [f"(要約に失敗しました: {type(exc).__name__})"]

    text = "\n".join(header)
    if summary:
        text += "\n\nSummary:\n" + "\n".join(summary)

    if include_payload:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        section = "\n\nPayload (JSON):\n"
        room = limit - text_length(text) - text_length(section)
        if text_length(body) <= room:
            text += section + body
        elif room > text_length(TRUNCATION_NOTE) + 100:
            text += section + truncate_to(body, room - text_length(TRUNCATION_NOTE)) + TRUNCATION_NOTE

    if text_length(text) > limit:
        text = truncate_to(text, limit - text_length(TRUNCATION_NOTE)) + TRUNCATION_NOTE
    return text
