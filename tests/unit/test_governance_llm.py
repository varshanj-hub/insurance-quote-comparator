from pathlib import Path

import pytest

from quote_comparator import governance
from quote_comparator.adapters.llm import CachedModel, OfflineModel
from quote_comparator.domain.models import (
    ExtractedQuote,
    Flag,
    InsurerSnapshot,
    Recommendation,
    Severity,
    Submission,
    SubmissionStatus,
)

REV = governance.User(name="ali", role="reviewer")
APP = governance.User(name="sara", role="approver")


def _draft(**kw):
    return Submission(client_name="c", building_name="b", status=SubmissionStatus.DRAFT_READY, **kw)


def test_maker_checker():
    sub = governance.mark_reviewed(_draft(), REV)
    with pytest.raises(governance.GovernanceError):
        governance.approve(sub, REV)  # reviewer role cannot approve
    with pytest.raises(governance.GovernanceError):
        governance.approve(sub, governance.User(name="ali", role="approver"))  # same person
    assert governance.approve(sub, APP).status == SubmissionStatus.APPROVED


def test_open_critical_flags_block_approval():
    flag = Flag(code="PREMIUM_MISMATCH", severity=Severity.CRITICAL, message="m")
    sub = governance.mark_reviewed(_draft(flags=[flag]), REV)
    with pytest.raises(governance.GovernanceError, match="critical"):
        governance.approve(sub, APP)
    resolved = governance.resolve_flag(sub, flag.flag_id, "Insurer confirmed", REV)
    assert governance.approve(resolved, APP).status == SubmissionStatus.APPROVED


def test_commission_is_never_an_input():
    for model in (ExtractedQuote, InsurerSnapshot, Recommendation):
        assert not any("commission" in f for f in model.model_fields), model.__name__


class CountingModel(OfflineModel):
    def __init__(self) -> None:
        self.calls = 0

    def answer(self, question, context):
        self.calls += 1
        return super().answer(question, context)


def test_cache_prevents_repeat_calls(tmp_path: Path):
    inner = CountingModel()
    inner.name = "fake"
    consumed: list[int] = []
    model = CachedModel(inner, tmp_path, consume_quota=lambda: consumed.append(1))
    model.answer("q", "ctx")
    model.answer("q", "ctx")
    assert inner.calls == 1 and len(consumed) == 1


def test_quota_exhaustion_blocks_calls(tmp_path: Path):
    def deny() -> None:
        raise RuntimeError("Daily LLM call limit reached")

    inner = CountingModel()
    inner.name = "fake"
    with pytest.raises(RuntimeError, match="limit"):
        CachedModel(inner, tmp_path, consume_quota=deny).answer("q", "ctx")
    assert inner.calls == 0
