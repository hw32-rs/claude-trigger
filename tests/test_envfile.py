import os
from pathlib import Path

import pytest

from github_webhook_relay.__main__ import main
from github_webhook_relay.config import load_config
from github_webhook_relay.envfile import EnvFileError, build_environment, read_env_file

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ("GITHUB_WEBHOOK_SECRET", "ROUTINE_TOKEN", "ROUTINE_FIRE_URL", "ROUTINE_ID", "ENV_FILE")


def write(tmp_path, text, name=".env"):
    f = tmp_path / name
    f.write_text(text, encoding="utf-8")
    return str(f)


def test_comments_blank_lines_and_quotes(tmp_path):
    path = write(tmp_path, (
        "# comment\n"
        "\n"
        "A=1\n"
        "export B=two\n"
        "C=value # comment\n"
        'D="hello world"\n'
        "E='single # not comment'\n"
        'F="日本語"\n'
        "G=a=b=c\n"
        "ONLY_KEY\n"
    ))
    assert read_env_file(path) == {
        "A": "1", "B": "two", "C": "value", "D": "hello world",
        "E": "single # not comment", "F": "日本語", "G": "a=b=c",
    }


def test_windows_crlf_and_bom(tmp_path):
    f = tmp_path / ".env"
    f.write_bytes("\ufeffA=1\r\nB=\"two\"\r\n".encode("utf-8"))
    assert read_env_file(str(f)) == {"A": "1", "B": "two"}


def test_env_example_is_valid():
    values = read_env_file(str(ROOT / ".env.example"))
    load_config(values)  # 必須項目がそろっていて、そのまま設定として通る


def test_default_dotenv_in_cwd_and_environment_wins(tmp_path, monkeypatch):
    write(tmp_path, "A=from-file\nB=from-file\n")
    monkeypatch.chdir(tmp_path)
    env, path = build_environment({"B": "from-env"})
    assert env == {"A": "from-file", "B": "from-env"}
    assert path == str(tmp_path / ".env")


def test_missing_default_is_ok(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    env, path = build_environment({"X": "1"})
    assert env == {"X": "1"} and path is None


def test_explicit_path_and_env_file_var(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    custom = write(tmp_path, "A=prod\n", name="prod.env")
    assert build_environment({}, env_file=custom)[0]["A"] == "prod"
    assert build_environment({"ENV_FILE": custom})[0]["A"] == "prod"
    with pytest.raises(EnvFileError, match="見つかりません"):
        build_environment({}, env_file=str(tmp_path / "missing.env"))


def test_os_environ_is_not_modified(tmp_path, monkeypatch):
    monkeypatch.delenv("RELAY_TEST_ONLY_IN_FILE", raising=False)
    write(tmp_path, "RELAY_TEST_ONLY_IN_FILE=1\n")
    monkeypatch.chdir(tmp_path)
    build_environment()
    assert "RELAY_TEST_ONLY_IN_FILE" not in os.environ


def test_main_reads_dotenv(tmp_path, monkeypatch, capsys):
    for name in REQUIRED:
        monkeypatch.delenv(name, raising=False)
    write(tmp_path, (
        "GITHUB_WEBHOOK_SECRET=s\n"
        "ROUTINE_TOKEN=sk-ant-oat01-dummy\n"
        "ROUTINE_ID=trig_FROMFILE\n"
    ))
    monkeypatch.chdir(tmp_path)
    assert main(["--check-config"]) == 0
    out = capsys.readouterr().out
    assert "trig_FROMFILE" in out
    assert "sk-ant-oat01" not in out


def test_main_env_file_option(tmp_path, monkeypatch, capsys):
    for name in REQUIRED:
        monkeypatch.delenv(name, raising=False)
    custom = write(tmp_path, (
        "GITHUB_WEBHOOK_SECRET=s\nROUTINE_TOKEN=t\nROUTINE_ID=trig_CUSTOM\n"
    ), name="custom.env")
    monkeypatch.chdir(tmp_path)
    assert main(["--check-config", "--env-file", custom]) == 0
    assert "trig_CUSTOM" in capsys.readouterr().out
    assert main(["--check-config", "--env-file", str(tmp_path / "none.env")]) == 2


def test_main_reports_missing_values(tmp_path, monkeypatch, capsys):
    for name in REQUIRED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["--check-config"]) == 2
    assert "GITHUB_WEBHOOK_SECRET" in capsys.readouterr().err
