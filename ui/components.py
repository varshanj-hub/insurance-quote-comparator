"""Shared UI helpers."""

from __future__ import annotations

import streamlit as st

import api_client as api


def select_submission(statuses: tuple[str, ...] | None = None) -> dict | None:
    """Pick a submission (shared across pages)."""
    try:
        subs = api.get("/submissions")
    except api.ApiError as exc:  # API down (the message says how to start it) or answering with an error
        st.error(str(exc))
        return None
    if statuses:
        subs = [s for s in subs if s["status"] in statuses]
    if not subs:
        st.info("No submissions yet. Upload quotes first.")
        return None
    labels = {f"{s['building_name']}  [{s['status']}]  {s['submission_id']}": s for s in reversed(subs)}
    keys = list(labels)
    current = st.session_state.get("submission_id")
    index = next((i for i, k in enumerate(keys) if current and current in k), 0)
    choice = st.selectbox("Submission", keys, index=index)
    st.session_state["submission_id"] = labels[choice]["submission_id"]
    return labels[choice]


def flag_badge(severity: str, is_open: bool) -> str:
    if not is_open:
        return "resolved"
    return {"critical": ":red[CRITICAL]", "warning": ":orange[WARNING]"}.get(severity, "INFO")
