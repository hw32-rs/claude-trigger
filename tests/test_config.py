import pytest

from github_webhook_relay.config import ConfigError, load_config

BASE = {
    "GITHUB_WEBHOOK_SECRET": "s",
    "ROUTINE_TOKEN": "sk-ant-oat01-secret-token",
    "ROUTINE_FIRE_URL": "https://api.anthropic.com/v1/claude_code/routines/trig_X/fire",
}


def test_minimal():
    cfg = load_config(BASE)
    assert cfg.webhook_secret == b"s"
    assert cfg.port == 8080 and cfg.webhook_path == "/webhook"
    assert cfg.allowed_events is None
    assert cfg.max_text_chars == 65_536


def test_routine_id_builds_url():
    env = {k: v for k, v in BASE.items() if k != "ROUTINE_FIRE_URL"}
    env["ROUTINE_ID"] = "trig_ABC"
    assert load_config(env).fire_url == "https://api.anthropic.com/v1/claude_code/routines/trig_ABC/fire"


def test_missing_required():
    with pytest.raises(ConfigError) as exc:
        load_config({})
    msg = str(exc.value)
    assert "GITHUB_WEBHOOK_SECRET" in msg and "ROUTINE_TOKEN" in msg and "ROUTINE_FIRE_URL" in msg


def test_rejects_non_https_url():
    with pytest.raises(ConfigError):
        load_config(dict(BASE, ROUTINE_FIRE_URL="http://example.com/fire"))


def test_secret_from_file(tmp_path):
    f = tmp_path / "token"
    f.write_text("sk-ant-oat01-from-file\n")
    env = {k: v for k, v in BASE.items() if k != "ROUTINE_TOKEN"}
    env["ROUTINE_TOKEN_FILE"] = str(f)
    assert load_config(env).routine_token == "sk-ant-oat01-from-file"


def test_allowed_events_and_limits():
    cfg = load_config(dict(BASE, ALLOWED_EVENTS="push, pull_request", MAX_ATTEMPTS="3"))
    assert cfg.allowed_events == {"push", "pull_request"}
    assert cfg.max_attempts == 3
    with pytest.raises(ConfigError):
        load_config(dict(BASE, MAX_TEXT_CHARS="70000"))


def test_repr_hides_secrets():
    text = repr(load_config(BASE))
    assert "sk-ant-oat01" not in text
    assert "b's'" not in text
