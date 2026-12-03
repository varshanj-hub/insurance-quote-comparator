"""The UI's API address: where it comes from, what happens when it is unusable, and what the user sees."""

from __future__ import annotations

import socket
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

UI_DIR = Path(__file__).resolve().parents[2] / "ui"


@pytest.fixture
def api_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    monkeypatch.syspath_prepend(str(UI_DIR))
    import api_client as module

    monkeypatch.setitem(sys.modules, "api_client", module)
    yield module


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://127.0.0.1:8011", "http://127.0.0.1:8011"),
        ("  https://quotes.example.com/  ", "https://quotes.example.com"),
        ("http://api:8000", "http://api:8000"),  # Docker Compose service name
        ("", "DEFAULT"),  # the reported "missing an 'http://' or 'https://' protocol" error
        ("   ", "DEFAULT"),
        (None, "DEFAULT"),
        ("localhost:8010", "DEFAULT"),  # no scheme
        ("127.0.0.1:8010", "DEFAULT"),
        ("ftp://127.0.0.1:8010", "DEFAULT"),
        ("http://", "DEFAULT"),
    ],
)
def test_unusable_api_urls_fall_back_to_the_default(api_client: ModuleType, raw: str | None, expected: str) -> None:
    assert api_client.normalize_api_url(raw, "DEFAULT") == expected


def test_api_url_comes_from_env_file_then_environment(api_client: ModuleType, monkeypatch, tmp_path: Path) -> None:
    for name in ("API_URL", "API_PORT"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    assert api_client.configured_api_url(env) == "http://127.0.0.1:8010"  # no .env at all
    env.write_text("API_PORT=8020\nAPI_URL=\n", encoding="utf-8")
    assert api_client.configured_api_url(env) == "http://127.0.0.1:8020"  # empty URL: default on API_PORT
    env.write_text("API_PORT=8020\nAPI_URL=http://127.0.0.1:9999\n", encoding="utf-8")
    assert api_client.configured_api_url(env) == "http://127.0.0.1:9999"
    monkeypatch.setenv("API_URL", "http://127.0.0.1:7777")  # what `qc dev` sets for the UI it starts
    assert api_client.configured_api_url(env) == "http://127.0.0.1:7777"
    monkeypatch.setenv("API_URL", "localhost:7777")
    assert api_client.configured_api_url(env) == "http://127.0.0.1:8020"
    monkeypatch.setenv("API_PORT", "not-a-port")
    assert api_client.configured_api_url(env) == "http://127.0.0.1:8010"


def test_unreachable_api_gives_the_command_to_start_it(api_client: ModuleType, monkeypatch) -> None:
    url = f"http://127.0.0.1:{_free_port()}"
    monkeypatch.setattr(api_client.st, "session_state", {"api_url": url})
    with pytest.raises(api_client.ApiUnreachableError) as err:
        api_client.get("/health")
    message = str(err.value)
    assert f"Cannot reach the API at {url}" in message
    assert "uv run qc dev" in message
    assert f"uv run qc serve --port {url.rsplit(':', 1)[1]}" in message
    assert isinstance(err.value, api_client.ApiError)  # every page already shows ApiError messages


def test_home_page_shows_the_start_command_when_api_is_down(api_client: ModuleType, monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest

    url = f"http://127.0.0.1:{_free_port()}"
    monkeypatch.setattr(api_client, "DEFAULT_API", url)
    at = AppTest.from_file(str(UI_DIR / "app.py"), default_timeout=30).run()
    assert not at.exception
    assert at.sidebar.text_input[0].value == url
    assert any("uv run qc dev" in e.value and url in e.value for e in at.error)


def test_sidebar_shows_the_address_actually_used(api_client: ModuleType, monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest

    url = f"http://127.0.0.1:{_free_port()}"
    monkeypatch.setattr(api_client, "DEFAULT_API", url)
    at = AppTest.from_file(str(UI_DIR / "app.py"), default_timeout=30).run()
    at.sidebar.text_input[0].set_value("").run()  # the reported empty field
    assert not at.exception
    assert at.sidebar.text_input[0].value == url
    at.sidebar.text_input[0].set_value("localhost:8010").run()
    assert at.sidebar.text_input[0].value == url
    assert any("localhost:8010" in w.value and url in w.value for w in at.sidebar.warning)
    at.sidebar.text_input[0].set_value("http://127.0.0.1:1").run()  # a valid address is kept as typed
    assert at.sidebar.text_input[0].value == "http://127.0.0.1:1"
    assert not at.sidebar.warning
