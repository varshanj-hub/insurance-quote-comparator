"""Equivalent clause names: saved library first, then exact matches, then LLM suggestions for the rest.

Suggestions are unconfirmed until a broker accepts them; accepted groups are added to the library.
"""

from __future__ import annotations

from quote_comparator.domain.models import ClauseCategory, ClauseGroup, Quote
from quote_comparator.domain.ports import ClauseLibrary, LanguageModel

CATEGORIES: tuple[ClauseCategory, ...] = ("extension", "warranty", "exclusion", "subjectivity")


def _key(name: str) -> str:
    return " ".join(name.lower().split())


def build_groups(quotes: list[Quote], library: ClauseLibrary, llm: LanguageModel) -> list[ClauseGroup]:
    active = [q for q in quotes if not q.superseded and q.status == "quoted"]
    library_groups = library.groups()
    groups: list[ClauseGroup] = []

    for category in CATEGORIES:
        names_by_insurer: dict[str, list[str]] = {}
        for q in active:
            names_by_insurer[q.label] = [c.name for c in q.clauses_in(category)]
        all_names = {_key(n): n for names in names_by_insurer.values() for n in names}
        used: set[str] = set()

        # 1. saved library groups (broker-confirmed in the past)
        for lg in (g for g in library_groups if g.category == category):
            members = [all_names[_key(m)] for m in lg.members if _key(m) in all_names]
            distinct = {_key(m) for m in members}
            if len(distinct) >= 2 or (len(distinct) == 1 and _key(lg.canonical_name) in distinct):
                groups.append(
                    ClauseGroup(
                        category=category,
                        canonical_name=lg.canonical_name,
                        members=sorted(set(members)),
                        origin="library",
                    )
                )
                used |= distinct

        # 2. names not covered by the library
        remaining = {k: v for k, v in all_names.items() if k not in used}
        holders = {
            k: [ins for ins, names in names_by_insurer.items() if k in {_key(n) for n in names}] for k in remaining
        }
        universal = {k for k, ins in holders.items() if len(ins) == len(active)}
        partial = {k: v for k, v in remaining.items() if k not in universal}

        # 3. LLM suggestions only where at least two insurers have names nobody else uses
        unmatched: dict[str, list[str]] = {}
        for ins, names in names_by_insurer.items():
            mine = [n for n in names if _key(n) in partial]
            if mine:
                unmatched[ins] = mine
        if len(unmatched) >= 2:
            for s in llm.suggest_matches(unmatched, category).suggestions:
                members = [all_names[_key(m)] for m in s.members if _key(m) in partial]
                distinct = {_key(m) for m in members}
                insurers = {ins for k in distinct for ins in holders.get(k, [])}
                if len(distinct) < 2 or len(insurers) < 2 or distinct & used:
                    continue
                groups.append(
                    ClauseGroup(
                        category=category,
                        canonical_name=s.canonical_name,
                        members=sorted(set(members)),
                        origin="suggested",
                        confidence=s.confidence,
                        confirmed=False,
                        reason=s.reason,
                    )
                )
                used |= distinct

        # 4. everything else is its own row, named exactly as quoted
        for k, name in remaining.items():
            if k not in used:
                groups.append(ClauseGroup(category=category, canonical_name=name, members=[name], origin="single"))
                used.add(k)
    return groups


def apply_decisions(groups: list[ClauseGroup], decisions: dict[str, bool], library: ClauseLibrary) -> list[ClauseGroup]:
    """Confirm (save to library) or reject (split into single rows) suggested groups."""
    out: list[ClauseGroup] = []
    for g in groups:
        if g.confirmed or g.group_id not in decisions:
            out.append(g)
            continue
        if decisions[g.group_id]:
            confirmed = g.model_copy(update={"confirmed": True})
            library.add(confirmed.model_copy(update={"origin": "library"}))
            out.append(confirmed)
        else:
            out.extend(
                ClauseGroup(category=g.category, canonical_name=m, members=[m], origin="single") for m in g.members
            )
    return out
