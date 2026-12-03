from __future__ import annotations

import streamlit as st

import api_client as api
from components import flag_badge, select_submission

st.title("Broker review")
st.caption(
    "Confirm or reject suggested equivalent clause names and resolve critical flags. "
    "Confirmed matches are saved to the clause library and reused automatically next time."
)
summary = select_submission()
if summary:
    sub = api.get(f"/submissions/{summary['submission_id']}")
    st.write(f"Status: **{sub['status']}**")
    if sub["status"] == "processing":
        st.info("Still processing - refresh in a moment.")
        st.button("Refresh")
    if sub["status"] == "failed":
        st.error(f"Processing failed: {sub.get('error') or 'unknown error'}")
        if st.button("Retry processing", type="primary", key="retry"):
            try:
                res = api.post(f"/submissions/{sub['submission_id']}/retry")
                st.success(f"{res['message']}. Refresh in a moment to see the result.")
            except api.ApiError as exc:
                st.error(str(exc))
    pending = [g for g in sub["clause_groups"] if not g["confirmed"]]
    critical = [f for f in sub["flags"] if f["severity"] == "critical" and f["resolution"] is None]
    if sub["status"] == "failed":
        pass  # the error and the Retry button are shown above
    elif sub["status"] != "needs_review":
        st.success("Nothing waiting for review on this submission.")
    else:
        with st.form("review"):
            st.subheader(f"Suggested matches ({len(pending)})")
            decisions = {}
            for g in pending:
                decisions[g["group_id"]] = st.checkbox(
                    f"{g['canonical_name']}:  " + "  /  ".join(g["members"]) + f"  (confidence {g['confidence']:.0%})",
                    value=g["confidence"] >= 0.8,
                    key=g["group_id"],
                    help=g.get("reason") or "",
                )
            st.subheader(f"Critical flags ({len(critical)})")
            resolutions = {}
            for f in critical:
                st.markdown(f"{flag_badge(f['severity'], True)} **{f['insurer'] or 'All'}** - {f['message']}")
                resolutions[f["flag_id"]] = st.text_input("Resolution (leave blank to keep open)", key=f["flag_id"])
            if st.form_submit_button("Submit review and continue", type="primary"):
                try:
                    res = api.post(
                        f"/submissions/{sub['submission_id']}/review",
                        {"groups": decisions, "flags": {k: v for k, v in resolutions.items() if v}},
                    )
                    st.success(f"Review saved. Status: {res['status']}")
                except api.ApiError as exc:
                    st.error(str(exc))
