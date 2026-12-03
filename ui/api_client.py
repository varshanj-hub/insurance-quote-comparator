"""Typed HTTP client for the API. The UI never touches the database directly."""

from __future__ import annotations

import os
from typing import Any

import httpx
import streamlit as st

DEFAULT_API = os.environ.get("API_URL", "http://localhost:8000")


class ApiError(RuntimeError):
    pass


def _headers() -> dict[str, str]:
    return {
        "X-User": st.session_state.get("user_name", "demo.reviewer"),
        "X-Role": st.session_state.get("user_role", "reviewer"),
    }


def _client() -> httpx.Client:
    return httpx.Client(base_url=st.session_state.get("api_url", DEFAULT_API), timeout=120, headers=_headers())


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
