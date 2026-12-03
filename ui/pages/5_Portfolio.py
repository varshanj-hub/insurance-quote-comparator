from __future__ import annotations

import pandas as pd
import streamlit as st

import api_client as api

st.title("Client portfolio")
client = st.text_input("Client name", "Al Noor Trading & Logistics LLC")
if client:
    try:
        p = api.get(f"/clients/{client}/portfolio")
        st.write(f"Buildings: {len(p['buildings'])}")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Insurer": e["insurer"],
                        "Buildings quoted": len(e["buildings_quoted"]),
                        "Declined": len(e["buildings_declined"]),
                        "Total gross premium": e["total_gross_premium"],
                        "Currencies": ", ".join(e["currencies"]),
                        "Quoted everything": e["quoted_everything"],
                    }
                    for e in p["insurers"]
                ]
            ),
            hide_index=True,
            width="stretch",
        )
    except api.ApiError as exc:
        st.error(str(exc))
