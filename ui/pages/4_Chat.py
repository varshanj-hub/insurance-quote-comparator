from __future__ import annotations

import streamlit as st

import api_client as api
from components import select_submission

st.title("Ask the quotes")
st.caption("Answers come only from the uploaded quotes, with citations checked against the PDF text.")
summary = select_submission()
if summary:
    sid = summary["submission_id"]
    history = st.session_state.setdefault(f"chat_{sid}", [])
    for role, content in history:
        st.chat_message(role).markdown(content)
    question = st.chat_input("e.g. Which insurers cover terrorism?")
    if question:
        st.chat_message("user").markdown(question)
        try:
            ans = api.post(f"/submissions/{sid}/chat", {"question": question})
            text = ans["answer"]
            if ans["citations"]:
                text += "\n\n**Sources:**\n" + "\n".join(
                    f"- {'OK' if c['valid'] else 'UNVERIFIED'} {c['insurer']} | p.{c['page']} | "
                    f'{c["section"] or "-"}: "{c["quote"]}"'
                    for c in ans["citations"]
                )
        except api.ApiError as exc:
            text = f"Error: {exc}"
        st.chat_message("assistant").markdown(text)
        history += [("user", question), ("assistant", text)]
