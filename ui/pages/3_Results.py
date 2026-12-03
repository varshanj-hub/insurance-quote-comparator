from __future__ import annotations

import pandas as pd
import streamlit as st

import api_client as api
from components import flag_badge, select_submission

st.title("Results & approval")
summary = select_submission()
if summary:
    sid = summary["submission_id"]
    sub = api.get(f"/submissions/{sid}")
    st.write(
        f"Status: **{sub['status']}**  |  reviewed by: {sub['reviewed_by'] or '-'}  |  "
        f"approved by: {sub['approved_by'] or '-'}"
    )
    if sub["snapshots"]:
        rows = []
        for s in sub["snapshots"]:
            rows.append(
                {
                    "Insurer": s["label"],
                    "Declined": s["declined"],
                    "Gross (calculated)": s["gross_calculated"],
                    "Currency": s["currency"] or "-",
                    "Extensions": f"{s['coverage_provided']}/{s['coverage_total']}",
                    "Terrorism": s["terrorism_covered"],
                    "Storm deductible": s["storm_deductible"],
                    "Open flags": len(s["open_flags"]),
                }
            )
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if sub["recommendation"]:
        rec = sub["recommendation"]
        st.subheader(f"AI draft recommendation: {rec['recommended_insurer']}")
        st.write(rec["executive_summary"])
        if rec["unverified_figures"]:
            st.warning("Unverified figures in narrative: " + ", ".join(rec["unverified_figures"]))
    st.subheader("Flags")
    for f in sub["flags"]:
        cols = st.columns([5, 3])
        cols[0].markdown(
            f"{flag_badge(f['severity'], f['resolution'] is None)} **{f['insurer'] or 'All'}** "
            f"`{f['code']}` - {f['message']}" + (f"  \n_Resolution: {f['resolution']}_" if f["resolution"] else "")
        )
        if f["resolution"] is None and f["severity"] != "info":
            text = cols[1].text_input(
                "Resolve",
                key=f"r_{f['flag_id']}",
                label_visibility="collapsed",
                placeholder="Resolution reason",
            )
            if text and cols[1].button("Resolve", key=f"b_{f['flag_id']}"):
                try:
                    api.post(f"/submissions/{sid}/flags/{f['flag_id']}/resolve", {"resolution": text})
                    st.rerun()
                except api.ApiError as exc:
                    st.error(str(exc))
    st.subheader("Downloads")
    c1, c2 = st.columns(2)
    for col, kind, label in ((c1, "excel", "Excel comparison"), (c2, "word", "Word summary")):
        try:
            data = api.download(sid, kind)
            ext = "xlsx" if kind == "excel" else "docx"
            col.download_button(label, data, file_name=f"{kind}_{sid}.{ext}")
        except api.ApiError:
            col.caption(f"{label} not ready")
    st.subheader("Verify or correct a value")
    quotes = api.get(f"/submissions/{sid}/quotes")
    if quotes:
        q = st.selectbox("Quote", quotes, format_func=lambda x: x["insurer"])
        items = [c["name"] for c in q["clauses"]] + [d["peril"] for d in q["deductibles"]]
        item = st.selectbox("Item", items) if items else None
        v1, v2 = st.columns(2)
        if item and v1.button("Verify against PDF"):
            st.json(api.post(f"/submissions/{sid}/verify", {"quote_id": q["quote_id"], "item": item}))
        with v2.form("correct"):
            kind = st.selectbox("Kind", ["clause", "deductible", "premium"])
            target = st.text_input("Item (exact name, or premium field e.g. gross_premium)", item or "")
            new_value = st.text_input("Correct value")
            reason = st.text_input("Reason")
            if st.form_submit_button("Save correction"):
                try:
                    api.post(
                        f"/submissions/{sid}/corrections",
                        {
                            "quote_id": q["quote_id"],
                            "kind": kind,
                            "item": target,
                            "new_value": new_value,
                            "reason": reason,
                        },
                    )
                    st.success("Correction saved; outputs rebuilt and the submission needs re-review.")
                except api.ApiError as exc:
                    st.error(str(exc))
    st.subheader("Sign-off")
    b1, b2 = st.columns(2)
    if b1.button("Mark reviewed"):
        try:
            api.post(f"/submissions/{sid}/mark-reviewed")
            st.rerun()
        except api.ApiError as exc:
            st.error(str(exc))
    if b2.button("Approve (approver role, different person)"):
        try:
            api.post(f"/submissions/{sid}/approve")
            st.rerun()
        except api.ApiError as exc:
            st.error(str(exc))
