"""Port selection for `qc dev` / `qc serve`."""

from __future__ import annotations

import socket

import pytest

from quote_comparator import devserver
from quote_comparator.settings import Settings


def test_preferred_port_is_used_when_free() -> None:
    said: list[str] = []
    assert devserver.choose_port(8010, "api", is_free=lambda p: True, say=said.append) == 8010
    assert said == []


def test_busy_port_moves_to_the_next_free_one_and_says_which() -> None:
    busy = {8010, 8011}
    said: list[str] = []
    port = devserver.choose_port(8010, "api", is_free=lambda p: p not in busy, say=said.append)
    assert port == 8012
    assert said == ["Port 8010 (api) is already in use; using port 8012 instead."]


def test_no_free_port_is_an_error_naming_the_setting() -> None:
    with pytest.raises(devserver.DevServerError, match="API_PORT"):
        devserver.choose_port(8010, "api", is_free=lambda p: False, say=lambda m: None)


def test_a_real_listening_socket_is_detected_as_busy() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((devserver.HOST, 0))
        s.listen()
        port = s.getsockname()[1]
        assert not devserver.port_is_free(port)
        said: list[str] = []
        chosen = devserver.choose_port(port, "api", say=said.append)
        assert chosen != port
        assert said and f"Port {port} (api) is already in use" in said[0]
    assert devserver.port_is_free(port)  # released again


def test_a_listener_on_all_interfaces_also_counts_as_busy() -> None:
    # Windows lets 127.0.0.1:p be bound while another program listens on 0.0.0.0:p; requests would still reach it
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("0.0.0.0", 0))
        s.listen()
        assert not devserver.port_is_free(s.getsockname()[1])


def test_port_setting_defaults_and_comes_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API_PORT", raising=False)
    assert Settings(_env_file=None).api_port == 8010  # type: ignore[call-arg]
    monkeypatch.setenv("API_PORT", "9010")
    assert Settings(_env_file=None).api_port == 9010  # type: ignore[call-arg]
    # settings of the removed Streamlit UI left in an old .env are ignored, not an error
    monkeypatch.setenv("UI_PORT", "8501")
    monkeypatch.setenv("API_URL", "http://localhost:8000")
    assert Settings(_env_file=None).api_port == 9010  # type: ignore[call-arg]
    monkeypatch.setenv("API_PORT", "0")
    with pytest.raises(ValueError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_server_gets_our_port_and_a_quiet_log_level_that_yields_to_the_user() -> None:
    env = devserver.child_env(8011, {"API_PORT": "8010", "PATH": "x"})
    assert (env["API_PORT"], env["PATH"], env["LOG_LEVEL"]) == ("8011", "x", "WARNING")  # the chosen port wins
    assert devserver.child_env(8011, {"LOG_LEVEL": "DEBUG"})["LOG_LEVEL"] == "DEBUG"
    assert devserver.app_url(8011) == "http://127.0.0.1:8011"  # never localhost


def test_log_level_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    assert Settings(_env_file=None).log_level == "INFO"  # type: ignore[call-arg]
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    assert Settings(_env_file=None).log_level == "WARNING"  # type: ignore[call-arg]
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    with pytest.raises(ValueError):
        Settings(_env_file=None)  # type: ignore[call-arg]
