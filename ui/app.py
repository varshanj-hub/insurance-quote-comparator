"""Streamlit front end.  Run: streamlit run ui/app.py"""

from __future__ import annotations

import streamlit as st

import api_client as api

st.set_page_config(page_title="Quote Comparator", page_icon=":bar_chart:", layout="wide")


def _normalize_api_url() -> None:
    """on_change: replace an unusable entry by the address that will really be used, so the field never lies."""
    typed = st.session_state.get("api_url", "")
    used = api.normalize_api_url(typed, api.DEFAULT_API)
    st.session_state["api_url"] = used
    st.session_state["api_url_note"] = (
        f'"{typed}" is not a full http:// address; using {used}.' if typed.strip().rstrip("/") != used else ""
    )


def sidebar() -> None:
    st.sidebar.header("Session")
    st.session_state.setdefault("api_url", api.DEFAULT_API)
    st.session_state.setdefault("user_name", "demo.reviewer")
    st.session_state.setdefault("user_role", "reviewer")
    st.sidebar.text_input("API URL", key="api_url", on_change=_normalize_api_url)
    if st.session_state.get("api_url_note"):
        st.sidebar.warning(st.session_state["api_url_note"])
    st.sidebar.text_input("Your name", key="user_name")
    st.sidebar.selectbox("Role", ["reviewer", "approver", "admin"], key="user_role")
    st.sidebar.caption("Demo identity only. Production would use SSO.")


def home() -> None:
    st.title("Insurance Quote Comparator")
    st.markdown(
        "Upload 2-6 Property All Risks quotation PDFs for one building. The system extracts every value with its "
        "source page, checks the arithmetic and comparability, matches equivalent clause names, and drafts an "
        "**Excel comparison** and a **Word summary** for broker review.\n\n"
        "**Workflow:** Upload -> Review (confirm matches, resolve flags) -> Results (download, verify, correct) -> "
        "mark reviewed -> approve (a different person) -> client-ready files."
    )
    try:
        h = api.get("/health")
        st.success(f"API online - LLM provider: {h['llm_provider']}")
    except api.ApiError as exc:
        st.error(str(exc))


sidebar()
pages = [
    st.Page(home, title="Home", default=True),
    st.Page("pages/1_Upload.py", title="Upload"),
    st.Page("pages/2_Review.py", title="Review"),
    st.Page("pages/3_Results.py", title="Results & approval"),
    st.Page("pages/4_Chat.py", title="Ask the quotes"),
    st.Page("pages/5_Portfolio.py", title="Client portfolio"),
    st.Page("pages/6_Ops.py", title="Operations"),
]
st.navigation(pages).run()
