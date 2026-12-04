"""End to end through the API, exactly as the web page drives it, on the three B1 demo quotes (offline model)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from tools import page_flow

from quote_comparator.api.main import create_app
from quote_comparator.bootstrap import Container, get_container

pytestmark = pytest.mark.slow


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    api = create_app()
    api.dependency_overrides[get_container] = lambda: container
    with TestClient(api) as c:
        yield c


def test_page_flow_upload_poll_auto_review_downloads_chat(client: TestClient) -> None:
    res = page_flow.run(client, page_flow.demo_pdfs(), requirements={"must_have": ["Terrorism"]}, sleep=lambda s: None)
    sid = res.submission_id
    base = f"/submissions/{sid}"

    # the calls, in the page's order: upload, polls, one review, a final poll, two downloads, three questions
    assert res.calls[0] == "POST /submissions"
    assert res.calls.count(f"POST {base}/review") == 1
    review_at = res.calls.index(f"POST {base}/review")
    assert res.calls[review_at - 1] == f"GET {base}"  # reviewed right after seeing needs_review
    assert res.calls[review_at + 1] == f"GET {base}"  # then polled again
    assert res.calls[-5:] == [
        f"GET {base}/files/excel",
        f"GET {base}/files/word",
        f"POST {base}/chat",
        f"POST {base}/chat",
        f"POST {base}/chat",
    ]
    assert not [c for c in res.calls if not c.split(" ", 1)[1].startswith("/submissions")]  # nothing else

    # auto review: every suggested match confirmed, no flag resolved
    assert res.statuses[-2:] == ["needs_review", "draft_ready"]
    assert res.review_request is not None
    assert res.review_request["flags"] == {}
    assert res.review_request["groups"] and all(res.review_request["groups"].values())

    sub = res.submission
    assert sub["status"] == "draft_ready"
    assert not [g for g in sub["clause_groups"] if not g["confirmed"]]
    labels = {s["label"] for s in sub["snapshots"]}
    assert len(labels) == 3 and any(label.startswith("Dune Line") for label in labels)
    assert sub["recommendation"]["recommended_insurer"]
    # flags stay open and visible: the Oasis Shield premium mismatch is still a critical flag
    critical = [f for f in sub["flags"] if f["severity"] == "critical" and f["resolution"] is None]
    assert any("Oasis" in (f["insurer"] or "") for f in critical)

    for r in (res.excel, res.word):
        assert r is not None and r.status_code == 200 and r.content[:2] == b"PK"
        assert "Draft" in r.headers["content-disposition"]

    cheapest, flood, terrorism = res.answers
    assert "Dune Line" in cheapest["answer"] and "13,280" in cheapest["answer"]
    assert "5% of loss" in flood["answer"] and "25,000" in flood["answer"]
    assert flood["citations"] and all(c["valid"] for c in flood["citations"])
    assert all(c["page"] for a in res.answers for c in a["citations"])
    assert "Sabotage" in terrorism["answer"]

    audit = client.get("/audit", params={"submission_id": sid}).json()
    review = next(e for e in audit if e["action"] == "review_submitted")
    assert review["actor"] == page_flow.IDENTITY["X-User"] and review["detail"]["flags"] == {}
    assert sum(e["action"] == "chat_question" for e in audit) == 3


def test_governance_is_unchanged_after_the_page_flow(client: TestClient) -> None:
    res = page_flow.run(client, page_flow.demo_pdfs(), questions=(), sleep=lambda s: None)
    so = page_flow.sign_off(client, res.submission_id)
    assert so["mark_reviewed"].status_code == 200
    refused = so["approve_with_open_critical"]
    assert refused.status_code == 403 and "critical flags" in refused.json()["detail"]
    assert so["resolved"] and all(r.status_code == 200 for r in so["resolved"])
    assert so["approve_by_reviewer"].status_code == 403  # maker-checker: not the reviewer
    assert so["approve"].status_code == 200 and so["approve"].json()["status"] == "approved"
    assert "Approved" in so["word"].headers["content-disposition"]
