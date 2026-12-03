"""Typed HTTP client for the API. The UI never touches the database directly."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import streamlit as st
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"  # the project's .env, whatever the working directory
DEFAULT_PORT = 8010


def _config(name: str, env_file: Path = ENV_FILE) -> str | None:
    """A setting from the environment, else from the project's .env (the environment wins, as in the API)."""
    if name in os.environ:
        return os.environ[name]
    return dotenv_values(env_file).get(name) if env_file.is_file() else None


def default_api_url(env_file: Path = ENV_FILE) -> str:
    port = (_config("API_PORT", env_file) or "").strip()
    return f"http://127.0.0.1:{port if port.isdigit() and 0 < int(port) < 65536 else DEFAULT_PORT}"


def normalize_api_url(raw: str | None, default: str) -> str:
    """raw if it is a usable http(s) URL, else default (an empty or scheme-less value would break every request)."""
    value = (raw or "").strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme in ("http", "https") and parts.netloc:
        return value
    return default


def configured_api_url(env_file: Path = ENV_FILE) -> str:
    default = default_api_url(env_file)
    return normalize_api_url(_config("API_URL", env_file), default)


DEFAULT_API = configured_api_url()


class ApiError(RuntimeError):
    pass


class ApiUnreachableError(ApiError):
    pass


def unreachable_message(url: str) -> str:
    port = urlsplit(url).port or DEFAULT_PORT
    return (
        f"Cannot reach the API at {url}. Start the API and the UI together with `uv run qc dev`, "
        f"or only the API with `uv run qc serve --port {port}`, then reload this page. "
        f'Check: {url}/health should answer {{"status":"ok"}}.'
    )


def current_api_url() -> str:
    return normalize_api_url(st.session_state.get("api_url"), DEFAULT_API)


def _headers() -> dict[str, str]:
    return {
        "X-User": st.session_state.get("user_name", "demo.reviewer"),
        "X-Role": st.session_state.get("user_role", "reviewer"),
    }


@contextmanager
def _client() -> Iterator[httpx.Client]:
    url = current_api_url()
    try:
        with httpx.Client(base_url=url, timeout=120, headers=_headers()) as c:
            yield c
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:  # nothing listening there (or a firewall)
        raise ApiUnreachableError(unreachable_message(url)) from exc
    except httpx.TransportError as exc:
        raise ApiError(f"Request to the API at {url} failed: {type(exc).__name__}: {exc}") from exc


def _check(r: httpx.Response) -> Any:
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise ApiError(f"{r.status_code}: {detail}")
    if r.headers.get("content-type", "").startswith("application/json"):
        return r.json()
    return r.content


def get(path: str, **params: Any) -> Any:
    with _client() as c:
        return _check(c.get(path, params={k: v for k, v in params.items() if v is not None}))


def post(path: str, json: dict[str, Any] | None = None) -> Any:
    with _client() as c:
        return _check(c.post(path, json=json or {}))


def upload(client_name: str, building_name: str, requirements_json: str, files: list[tuple[str, bytes]]) -> Any:
    with _client() as c:
        r = c.post(
            "/submissions",
            data={
                "client_name": client_name,
                "building_name": building_name,
                "requirements": requirements_json,
            },
            files=[("files", (name, data, "application/pdf")) for name, data in files],
        )
        return _check(r)


def download(submission_id: str, kind: str) -> bytes:
    with _client() as c:
        r = c.get(f"/submissions/{submission_id}/files/{kind}")
        if r.status_code >= 400:
            raise ApiError(f"{r.status_code}: {r.text}")
        return r.content
