from __future__ import annotations

import pandas as pd
import streamlit as st

import api_client as api

st.title("Operations")
try:
    ops = api.get("/ops/summary")
    c1, c2, c3 = st.columns(3)
    c1.metric("LLM provider", ops["provider"])
    c2.metric("LLM calls today", f"{ops['llm_calls_today']} / {ops['llm_daily_limit']}")
    c3.metric("Submissions", sum(ops["submissions_by_status"].values()))
    st.subheader("Submissions by status")
    st.json(ops["submissions_by_status"])
    st.subheader("Metrics")
    st.dataframe(pd.DataFrame([{"metric": k, **v} for k, v in ops["metrics"].items()]), hide_index=True)
    st.subheader("Audit trail (latest 50)")
    events = api.get("/audit")[-50:]
    st.dataframe(
        pd.DataFrame(
            [
                {"at": e["at"], "actor": e["actor"], "action": e["action"], "submission": e["submission_id"]}
                for e in events
            ]
        ),
        hide_index=True,
    )
except api.ApiError as exc:
    st.error(str(exc))
