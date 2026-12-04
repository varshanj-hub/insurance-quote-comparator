"""The web page's API calls, in Python: the same requests, in the same order, with the same identity.

src/quote_comparator/web/static/app.js is the source of truth; keep this in step with it. Used by
tests/e2e/test_page_flow.py (FastAPI TestClient) and, live, against a running server:

    uv run qc dev                                           # LLM_PROVIDER=offline is enough
    uv run python tools/page_flow.py http://127.0.0.1:8010

The live run checks the page and its assets, runs the page flow on the three B1 demo quotes (falcon, dune, oasis;
must-have Terrorism), then signs off through the API as two other users (the page itself never approves). It prints
PASS/FAIL per step and exits 1 if any step fails.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

import httpx

IDENTITY = {"X-User": "demo.broker", "X-Role": "reviewer"}  # app.js: IDENTITY
DONE = {"draft_ready", "reviewed", "approved"}  # app.js: DONE
DEMO_CLIENT = "Al Noor Trading & Logistics LLC"  # index.html: default values
DEMO_BUILDING = "Building 1 - Al Quoz Warehouse & Showroom"
DEMO_FILES = ("B1_falcon.pdf", "B1_dune.pdf", "B1_oasis.pdf")
EXAMPLE_QUESTIONS = (  # index.html: the three example buttons
    "Which quote is cheapest?",
    "What is the flood deductible for Dune Line?",
    "Which insurers cover terrorism?",
)


class PageFlowError(RuntimeError):
    pass


@dataclass
class PageFlowResult:
    submission_id: str
    calls: list[str] = field(default_factory=list)  # "METHOD path", in order
    statuses: list[str] = field(default_factory=list)  # status at each poll
    quote_counts: list[int] = field(default_factory=list)  # quotes read so far, at each poll while processing
    review_request: dict[str, Any] | None = None
    submission: dict[str, Any] = field(default_factory=dict)  # the final GET /submissions/{id}
    excel: httpx.Response | None = None
    word: httpx.Response | None = None
    answers: list[dict[str, Any]] = field(default_factory=list)


def demo_pdfs(names: tuple[str, ...] = DEMO_FILES) -> list[tuple[str, bytes]]:
    folder = resources.files("quote_comparator.resources.demo").joinpath("pdfs")
    return [(n, folder.joinpath(n).read_bytes()) for n in names]


def run(
    client: httpx.Client,
    pdfs: list[tuple[str, bytes]],
    *,
    client_name: str = DEMO_CLIENT,
    building_name: str = DEMO_BUILDING,
    requirements: dict[str, Any] | None = None,
    questions: tuple[str, ...] = EXAMPLE_QUESTIONS,
    poll_s: float = 1.0,
    timeout_s: float = 600,
    sleep: Callable[[float], None] = time.sleep,
) -> PageFlowResult:
    """Upload -> poll -> (needs_review: confirm all suggested matches, resolve no flags) -> poll -> files -> chat."""
    calls: list[str] = []

    def call(method: str, path: str, *, identity: bool = True, **kw: Any) -> httpx.Response:
        calls.append(f"{method} {path}")
        return client.request(method, path, headers=IDENTITY if identity else None, **kw)

    # app.js requirements(): empty or 0 amounts are "no limit"
    reqs = {"budget_max": None, "max_aop_deductible": None, "must_have": [], "financed": False}
    reqs.update(requirements or {})
    r = call(
        "POST",
        "/submissions",
        files=[("files", (name, data, "application/pdf")) for name, data in pdfs],
        data={"client_name": client_name, "building_name": building_name, "requirements": json.dumps(reqs)},
    )
    if r.status_code != 202:
        raise PageFlowError(f"upload answered {r.status_code}: {r.text}")
    sid = r.json()["submission_id"]
    result = PageFlowResult(submission_id=sid, calls=calls)

    review_sent = False
    deadline = time.monotonic() + timeout_s
    while True:
        sub = call("GET", f"/submissions/{sid}").json()
        result.statuses.append(sub["status"])
        if sub["status"] == "processing" and not review_sent:
            result.quote_counts.append(len(call("GET", f"/submissions/{sid}/quotes").json()))
        if sub["status"] in DONE:
            result.submission = sub
            break
        if sub["status"] == "failed":
            raise PageFlowError(f"processing failed: {sub.get('error')}")
        if sub["status"] == "needs_review" and not review_sent:
            review_sent = True
            body = {"groups": {g["group_id"]: True for g in sub["clause_groups"] if not g["confirmed"]}, "flags": {}}
            result.review_request = body
            rr = call("POST", f"/submissions/{sid}/review", json=body)
            if rr.status_code not in (200, 403):  # 403: already reviewed elsewhere; the page keeps polling
                raise PageFlowError(f"review answered {rr.status_code}: {rr.text}")
            sleep(0.2)
            continue
        if time.monotonic() > deadline:
            raise PageFlowError(f"still '{sub['status']}' after {timeout_s:.0f} s")
        sleep(poll_s)

    # Download buttons are plain links: no identity headers
    result.excel = call("GET", f"/submissions/{sid}/files/excel", identity=False)
    result.word = call("GET", f"/submissions/{sid}/files/word", identity=False)
    for q in questions:
        a = call("POST", f"/submissions/{sid}/chat", json={"question": q})
        if a.status_code != 200:
            raise PageFlowError(f"chat answered {a.status_code}: {a.text}")
        result.answers.append(a.json())
    return result


def sign_off(client: httpx.Client, sid: str) -> dict[str, Any]:
    """Not done by the page: the unchanged governance workflow, through the API, as two other people.

    The page leaves flags open, so approval is refused until a reviewer resolves the critical ones.
    """
    reviewer = {"X-User": "ali", "X-Role": "reviewer"}
    approver = {"X-User": "sara", "X-Role": "approver"}
    out: dict[str, Any] = {"mark_reviewed": client.post(f"/submissions/{sid}/mark-reviewed", headers=reviewer)}
    out["approve_with_open_critical"] = client.post(f"/submissions/{sid}/approve", headers=approver)
    critical = [
        f
        for f in client.get(f"/submissions/{sid}").json()["flags"]
        if f["severity"] == "critical" and f["resolution"] is None
    ]
    out["resolved"] = [
        client.post(
            f"/submissions/{sid}/flags/{f['flag_id']}/resolve",
            headers=reviewer,
            json={"resolution": "Confirmed with the insurer"},
        )
        for f in critical
    ]
    out["approve_by_reviewer"] = client.post(f"/submissions/{sid}/approve", headers={**reviewer, "X-Role": "approver"})
    out["approve"] = client.post(f"/submissions/{sid}/approve", headers=approver)
    out["word"] = client.get(f"/submissions/{sid}/files/word")
    return out


# --------------------------------------------------------------------------- live check
def _main(base: str) -> int:  # pragma: no cover - run by hand against a live server
    failures = 0

    def step(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        failures += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)

    with httpx.Client(base_url=base, timeout=120) as client:
        page = client.get("/")
        step("GET / serves the page", page.status_code == 200 and "<title>Quote Comparator</title>" in page.text)
        for path, kind in (("/static/app.css", "text/css"), ("/static/app.js", "text/javascript")):
            r = client.get(path)
            step(f"GET {path}", r.status_code == 200 and r.headers["content-type"].startswith(kind))
        step("GET /docs", client.get("/docs").status_code == 200)
        health = client.get("/health").json()
        step("GET /health", health.get("status") == "ok", json.dumps(health))

        started = time.monotonic()
        res = run(client, demo_pdfs(), requirements={"must_have": ["Terrorism"]}, poll_s=1.0)
        sub = res.submission
        step(
            "Upload -> poll -> auto review -> poll",
            sub["status"] == "draft_ready",
            f"submission {res.submission_id}, statuses {_runs(res.statuses)}, {time.monotonic() - started:.1f} s",
        )
        step(
            "Auto review confirmed the suggested matches, resolved no flags",
            res.review_request is None or res.review_request["flags"] == {},
            f"{len((res.review_request or {}).get('groups', {}))} matches confirmed",
        )
        for s in sub["snapshots"]:
            print(
                f"      {s['label']:34} {s['currency'] or '-':4} {s['gross_calculated'] or 0:>10,.0f}  "
                f"ext {s['coverage_provided']}/{s['coverage_total']}  terrorism {s['terrorism_covered']}  "
                f"storm {s['storm_deductible']}"
            )
        open_flags = [f for f in sub["flags"] if f["resolution"] is None and f["severity"] in ("critical", "warning")]
        for f in open_flags:
            print(f"      flag {f['severity']:8} {f['insurer'] or '-'}: {f['message']}")
        print(f"      AI recommendation: {(sub['recommendation'] or {}).get('recommended_insurer')}")
        for kind, r in (("excel", res.excel), ("word", res.word)):
            assert r is not None
            step(
                f"Download {kind} (draft)",
                r.status_code == 200 and r.content[:2] == b"PK" and "Draft" in r.headers["content-disposition"],
                f"{len(r.content) // 1024} KB",
            )
        for q, a in zip(EXAMPLE_QUESTIONS, res.answers, strict=True):
            cites = ", ".join(
                f"{c['insurer']} p.{c['page']} {'OK' if c['valid'] else 'UNVERIFIED'}" for c in a["citations"]
            )
            step(f"Chat: {q}", bool(a["answer"]) and not a["not_found"], f"{a['answer'][:110]!r} [{cites}]")

        so = sign_off(client, res.submission_id)
        step("API sign-off: mark reviewed (ali)", so["mark_reviewed"].status_code == 200)
        refused = so["approve_with_open_critical"]
        step("API sign-off: approval refused while a critical flag is open", refused.status_code == 403, refused.text)
        step(
            "API sign-off: critical flags resolved (ali)",
            all(r.status_code == 200 for r in so["resolved"]),
            f"{len(so['resolved'])} resolved",
        )
        step("API sign-off: ali may not also approve", so["approve_by_reviewer"].status_code == 403)
        step(
            "API sign-off: approve (sara)",
            so["approve"].status_code == 200 and so["approve"].json()["status"] == "approved",
        )
        step("Word after approval", "Approved" in so["word"].headers.get("content-disposition", ""))
        actions = [e["action"] for e in client.get("/audit", params={"submission_id": res.submission_id}).json()]
        step("Audit trail", "review_submitted" in actions and "approved" in actions, ", ".join(actions))
        print(f"\nOpen {base}/#s={res.submission_id} to see this comparison in the page.")
    return 1 if failures else 0


def _runs(statuses: list[str]) -> str:
    """'processing x3 -> needs_review -> draft_ready'"""
    out: list[str] = []
    for s in statuses:
        if out and out[-1].split(" x")[0] == s:
            n = int(out[-1].split(" x")[1]) + 1 if " x" in out[-1] else 2
            out[-1] = f"{s} x{n}"
        else:
            out.append(s)
    return " -> ".join(out)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8010"))
