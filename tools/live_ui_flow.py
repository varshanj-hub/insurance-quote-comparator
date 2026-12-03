"""Live UI check: drive the real Streamlit pages (AppTest) against a running API, as a broker would.

    uv run qc dev                                   # in another terminal (LLM_PROVIDER=offline is enough)
    uv run python tools/live_ui_flow.py . http://127.0.0.1:8010 data/live-check

Upload 3 x B1 (must-have Terrorism) -> Review (confirm all matches, resolve the critical flag) -> Results
(download draft Excel/Word) -> Ask the quotes -> Mark reviewed (ali) -> approve refused for ali -> approve (sara)
-> download again (approved). Prints PASS/FAIL per step; exit code 1 if any step fails. Use an empty DATA_DIR to
see the suggested matches: confirmed matches are remembered and not asked again.

Limits of AppTest: it cannot drive the file-upload widget (replaced by the 3 PDFs below) or click a download
button (the bytes the page fetched for each button are checked instead). The API, pages and buttons are real.
"""

from __future__ import annotations

import io
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(sys.argv[1])
API = sys.argv[2]
UI = ROOT / "ui"
PDFS = ROOT / "src/quote_comparator/resources/demo/pdfs"
sys.path.insert(0, str(UI))

import httpx  # noqa: E402
import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import api_client  # noqa: E402

assert api_client.DEFAULT_API == API, f"set API_URL={API} (the UI would use {api_client.DEFAULT_API})"

results: list[tuple[str, bool, str]] = []


def step(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def page(path: str, state: dict, run: bool = True) -> AppTest:
    at = AppTest.from_file(str(UI / path), default_timeout=120)
    for k, v in state.items():
        at.session_state[k] = v
    return at.run() if run else at


def errors(at: AppTest) -> list[str]:
    return [e.value for e in at.error] + ([str(at.exception)] if at.exception else [])


reviewer = {"api_url": API, "user_name": "ali", "user_role": "reviewer"}

# Home: API status
at = page("app.py", {})
step(
    "Home shows API online",
    any("API online" in s.value for s in at.success),
    f"sidebar URL={at.sidebar.text_input[0].value}",
)

# Upload: 3 B1 PDFs, must-have Terrorism
files = [PDFS / f"B1_{n}.pdf" for n in ("falcon", "dune", "oasis")]


class _Upload(io.BytesIO):
    def __init__(self, p: Path) -> None:
        super().__init__(p.read_bytes())
        self.name = p.name


real_uploader = st.file_uploader
st.file_uploader = lambda *a, **k: [_Upload(p) for p in files]  # AppTest cannot drive the upload widget
try:
    at = page("pages/1_Upload.py", reviewer)
    at.multiselect[0].set_value(["Terrorism"])
    at.button[0].click().run()
finally:
    st.file_uploader = real_uploader
ok = any("created" in s.value for s in at.success)
sid = at.session_state["submission_id"] if ok else ""
step("Upload 3 x B1 with must-have Terrorism", ok and not errors(at), f"submission {sid} {errors(at)}")

t0 = time.monotonic()
status = ""
while time.monotonic() - t0 < 120:
    status = httpx.get(f"{API}/submissions/{sid}").json()["status"]
    if status != "processing":
        break
    time.sleep(1)
step("Background processing finished", status == "needs_review", f"status={status} in {time.monotonic() - t0:.1f}s")

state = {**reviewer, "submission_id": sid}

# Review: confirm all matches, resolve the critical flag
at = page("pages/2_Review.py", state)
boxes = list(at.checkbox)
for cb in boxes:
    cb.check()
flag_inputs = [ti for ti in at.text_input if ti.label.startswith("Resolution")]
for ti in flag_inputs:
    ti.input("Checked with the insurer: stated total differs by AED 60; calculated total used")
crit_text = [m.value for m in at.markdown if "CRITICAL" in m.value]
at.button[0].click().run()
saved = [s.value for s in at.success if "Review saved" in s.value]
step(
    "Review: confirm all matches + resolve critical flag",
    bool(saved) and not errors(at),
    f"{len(boxes)} matches confirmed, {len(flag_inputs)} critical flag(s) resolved; {saved} {crit_text[:1]}",
)

# Results: table, recommendation, downloads (draft)
downloads: dict[str, bytes] = {}
real_download = api_client.download


def capture(sid_: str, kind: str) -> bytes:
    downloads[kind] = real_download(sid_, kind)
    return downloads[kind]


def excel_title(data: bytes) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data))
    status = next(r[1] for r in wb["Overview"].iter_rows(values_only=True) if r[0] == "Status")
    return f"{wb['Comparison']['A1'].value} / Overview status: {status}"


def word_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("word/document.xml").decode("utf-8")


api_client.download = capture
try:
    at = page("pages/3_Results.py", state)
finally:
    api_client.download = real_download
rec = [h.value for h in at.subheader if "recommendation" in h.value]
step(
    "Results page: comparison table + AI draft recommendation",
    len(at.dataframe) == 1 and bool(rec) and not errors(at),
    f"{rec} status line: {at.markdown[0].value if at.markdown else ''}",
)
draft_ok = "DRAFT" in excel_title(downloads.get("excel", b"")) and "DRAFT FOR BROKER REVIEW" in word_text(
    downloads.get("word", b"")
)
step(
    "Download Excel + Word (draft)",
    draft_ok,
    f"excel {len(downloads.get('excel', b''))} B, word {len(downloads.get('word', b''))} B; "
    f"Excel A1='{excel_title(downloads['excel'])}'",
)

# Ask the quotes
at = page("pages/4_Chat.py", state)
at.chat_input[0].set_value("What is the flood deductible for Dune Line?").run()
answer = at.chat_message[-1].markdown[0].value if at.chat_message else ""
step(
    "Ask the quotes: flood deductible for Dune Line",
    "Dune" in answer and "OK" in answer and "UNVERIFIED" not in answer and not errors(at),
    answer.replace("\n", " ")[:400],
)

# Mark reviewed (ali / reviewer)
at = page("pages/3_Results.py", state)
[b for b in at.button if b.label == "Mark reviewed"][0].click().run()
sub = httpx.get(f"{API}/submissions/{sid}").json()
step(
    "Mark reviewed as ali/reviewer",
    sub["reviewed_by"] == "ali" and not errors(at),
    f"status={sub['status']} reviewed_by={sub['reviewed_by']}",
)

# Approve as the reviewer must be refused (maker-checker), then as sara/approver
at = page("pages/3_Results.py", state)
[b for b in at.button if b.label.startswith("Approve")][0].click().run()
refused = errors(at)
step("Approve as ali/reviewer is refused", bool(refused), refused[0][:160] if refused else "not refused!")

approver = {**state, "user_name": "sara", "user_role": "approver"}
at = page("pages/3_Results.py", approver)
[b for b in at.button if b.label.startswith("Approve")][0].click().run()
sub = httpx.get(f"{API}/submissions/{sid}").json()
step(
    "Approve as sara/approver",
    sub["status"] == "approved" and sub["approved_by"] == "sara" and not errors(at),
    f"status={sub['status']} approved_by={sub['approved_by']}",
)

# Download again: approved files
downloads.clear()
api_client.download = capture
try:
    at = page("pages/3_Results.py", approver)
finally:
    api_client.download = real_download
xa, wa = excel_title(downloads["excel"]), word_text(downloads["word"])
step(
    "Download again: files marked Approved",
    "DRAFT" not in xa and "APPROVED FOR CLIENT" in wa and "DRAFT FOR BROKER REVIEW" not in wa,
    f"Excel A1='{xa}'; Word banner {'APPROVED FOR CLIENT' if 'APPROVED FOR CLIENT' in wa else '?'}",
)
out = Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
(out / f"approved_{sid}.xlsx").write_bytes(downloads["excel"])
(out / f"approved_{sid}.docx").write_bytes(downloads["word"])

audit = [e for e in httpx.get(f"{API}/audit").json() if e.get("submission_id") == sid]
step("Audit trail for the submission", len(audit) >= 5, ", ".join(f"{e['action']}({e['actor']})" for e in audit))

print(f"\n{sum(ok for _, ok, _ in results)}/{len(results)} steps passed")
sys.exit(0 if all(ok for _, ok, _ in results) else 1)
