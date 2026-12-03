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


def test_ui_port_never_reuses_the_api_port() -> None:
    assert devserver.choose_port(8501, "ui", avoid=[8501], is_free=lambda p: True, say=lambda m: None) == 8502


def test_no_free_port_is_an_error_naming_the_setting() -> None:
    with pytest.raises(devserver.DevServerError, match="UI_PORT"):
        devserver.choose_port(8501, "ui", is_free=lambda p: False, say=lambda m: None)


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


def test_port_settings_default_and_come_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("API_PORT", "UI_PORT", "API_URL"):
        monkeypatch.delenv(name, raising=False)
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.api_port, s.ui_port, s.api_url) == (8010, 8501, "http://127.0.0.1:8010")
    monkeypatch.setenv("API_PORT", "9010")
    monkeypatch.setenv("UI_PORT", "9501")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.api_port, s.ui_port) == (9010, 9501)
    monkeypatch.setenv("API_PORT", "0")
    with pytest.raises(ValueError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_children_get_our_ports_and_low_memory_quiet_defaults_that_yield_to_the_user() -> None:
    ports = devserver.DevPorts(api=8011, ui=8502)
    env = devserver.child_env(ports, {"API_URL": "http://localhost:8000", "PATH": "x"})
    assert env["API_URL"] == "http://127.0.0.1:8011"  # a stale .env/localhost value never wins
    assert (env["API_PORT"], env["UI_PORT"], env["PATH"]) == ("8011", "8502", "x")
    assert (env["OPENBLAS_NUM_THREADS"], env["LOG_LEVEL"]) == ("1", "WARNING")
    env = devserver.child_env(ports, {"OPENBLAS_NUM_THREADS": "4", "LOG_LEVEL": "DEBUG"})
    assert (env["OPENBLAS_NUM_THREADS"], env["LOG_LEVEL"]) == ("4", "DEBUG")


def test_log_level_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    assert Settings(_env_file=None).log_level == "INFO"  # type: ignore[call-arg]
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    assert Settings(_env_file=None).log_level == "WARNING"  # type: ignore[call-arg]
    monkeypatch.setenv("LOG_LEVEL", "LOUD")
    with pytest.raises(ValueError):
        Settings(_env_file=None)  # type: ignore[call-arg]
