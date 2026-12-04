import json

import pytest
from fastapi.testclient import TestClient

from quote_comparator.api.main import create_app
from quote_comparator.bootstrap import get_container
from tests.conftest import B1

REVIEWER = {"X-User": "ali", "X-Role": "reviewer"}
APPROVER = {"X-User": "sara", "X-Role": "approver"}


@pytest.fixture
def client(container):
    api = create_app()
    api.dependency_overrides[get_container] = lambda: container
    with TestClient(api) as c:
        yield c


def _upload(client, demo_files, building=B1):
    files = [("files", (n, d, "application/pdf")) for n, d in demo_files[building]]
    r = client.post(
        "/submissions",
        headers=REVIEWER,
        files=files,
        data={
            "client_name": "Al Noor Trading & Logistics LLC",
            "building_name": building,
            "requirements": json.dumps({"must_have": ["Terrorism"], "budget_max": 21000}),
        },
    )
    assert r.status_code == 202, r.text
    return r.json()["submission_id"]


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_root_serves_the_web_page(client):
    # Opening the bare address in a browser gives the app itself (it used to redirect to /docs, before that 404)
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "Quote Comparator" in r.text
    assert client.get("/docs").status_code == 200
    assert "/" not in client.get("/openapi.json").json()["paths"]  # not part of the API contract


def test_full_api_flow(client, demo_files):
    sid = _upload(client, demo_files)
    sub = client.get(f"/submissions/{sid}").json()
    assert sub["status"] == "needs_review"
    groups = {g["group_id"]: True for g in sub["clause_groups"] if not g["confirmed"]}
    flags = {
        f["flag_id"]: "Confirmed with insurer"
        for f in sub["flags"]
        if f["severity"] == "critical" and f["resolution"] is None
    }
    r = client.post(f"/submissions/{sid}/review", headers=REVIEWER, json={"groups": groups, "flags": flags})
    assert r.status_code == 200 and r.json()["status"] == "draft_ready", r.text

    xlsx = client.get(f"/submissions/{sid}/files/excel")
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    assert "Draft" in xlsx.headers["content-disposition"]

    ans = client.post(f"/submissions/{sid}/chat", headers=REVIEWER, json={"question": "Which quote is cheapest?"})
    assert ans.status_code == 200 and "Dune Line" in ans.json()["answer"]

    quotes = client.get(f"/submissions/{sid}/quotes").json()
    oasis = next(q for q in quotes if q["insurer"].startswith("Oasis"))
    v = client.post(f"/submissions/{sid}/verify", json={"quote_id": oasis["quote_id"], "item": "Expediting Expenses"})
    assert v.json()["status"] == "match"

    assert client.post(f"/submissions/{sid}/approve", headers=APPROVER).status_code == 403  # not reviewed yet
    assert client.post(f"/submissions/{sid}/mark-reviewed", headers=REVIEWER).status_code == 200
    assert (
        client.post(f"/submissions/{sid}/approve", headers={"X-User": "ali", "X-Role": "approver"}).status_code == 403
    )
    r = client.post(f"/submissions/{sid}/approve", headers=APPROVER)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    word = client.get(f"/submissions/{sid}/files/word")
    assert "Approved" in word.headers["content-disposition"]

    audit = client.get("/audit", params={"submission_id": sid}).json()
    assert {"submission_created", "review_submitted", "marked_reviewed", "approved"} <= {e["action"] for e in audit}
    assert client.get("/ops/summary").json()["provider"] == "offline"
    assert client.get("/clients/Al Noor Trading & Logistics LLC/portfolio").status_code == 200


def test_bad_requests(client):
    assert client.get("/submissions/nope").status_code == 404
    r = client.post(
        "/submissions",
        headers=REVIEWER,
        files=[("files", ("a.pdf", b"nope", "application/pdf"))],
        data={"client_name": "c", "building_name": "b"},
    )
    assert r.status_code == 400
    assert client.get("/health", headers={"X-Role": "hacker"}).status_code == 200
    assert client.post("/submissions/x/approve", headers={"X-Role": "hacker"}).status_code == 403
