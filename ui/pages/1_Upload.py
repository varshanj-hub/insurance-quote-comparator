from __future__ import annotations

import json

import streamlit as st

import api_client as api

st.title("Upload quotations")
with st.form("upload"):
    client = st.text_input("Client name", "Al Noor Trading & Logistics LLC")
    building = st.text_input("Building / risk", "Building 1 - Al Quoz Warehouse & Showroom")
    st.subheader("Client requirements")
    c1, c2, c3 = st.columns(3)
    budget = c1.number_input("Budget ceiling (gross premium, 0 = none)", min_value=0.0, step=1000.0)
    max_aop = c2.number_input("Max AOP deductible (0 = none)", min_value=0.0, step=1000.0)
    financed = c3.checkbox("Property is financed (loss payee needed)")
    must_have = st.multiselect("Must-have covers", ["Terrorism", "Expediting Expenses", "Stock Seasonal Increase"])
    notes = st.text_area("Notes for the recommendation", "")
    files = st.file_uploader("Quotation PDFs (2-6)", type=["pdf"], accept_multiple_files=True)
    submitted = st.form_submit_button("Upload and process", type="primary")

if submitted:
    reqs = {
        "budget_max": budget or None,
        "max_aop_deductible": max_aop or None,
        "financed": financed,
        "must_have": must_have,
        "notes": notes,
    }
    try:
        res = api.upload(client, building, json.dumps(reqs), [(f.name, f.getvalue()) for f in files or []])
        st.session_state["submission_id"] = res["submission_id"]
        st.success(
            f"Submission {res['submission_id']} created - processing in the background. "
            "Open the Review page in a few seconds."
        )
    except api.ApiError as exc:
        st.error(str(exc))

st.caption("Demo PDFs are bundled in src/quote_comparator/resources/demo/pdfs (B1_*.pdf = Building 1, etc.).")
