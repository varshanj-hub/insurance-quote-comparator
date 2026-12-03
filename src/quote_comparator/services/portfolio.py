"""Client-level view across buildings: which insurers quoted where, and the total cost per insurer."""

from __future__ import annotations

from pydantic import BaseModel, Field

from quote_comparator.domain.models import Submission


class InsurerPortfolio(BaseModel):
    insurer: str
    buildings_quoted: list[str] = Field(default_factory=list)
    buildings_declined: list[str] = Field(default_factory=list)
    total_gross_premium: float = 0.0
    currencies: list[str] = Field(default_factory=list)
    quoted_everything: bool = False


class Portfolio(BaseModel):
    client_name: str
    buildings: list[str]
    insurers: list[InsurerPortfolio]


def _base_name(label: str) -> str:
    return label.split(" (rev")[0]


def build(client_name: str, submissions: list[Submission]) -> Portfolio:
    subs = [s for s in submissions if s.client_name == client_name and s.snapshots]
    buildings = [s.building_name for s in subs]
    table: dict[str, InsurerPortfolio] = {}
    for s in subs:
        for snap in s.snapshots:
            entry = table.setdefault(_base_name(snap.label), InsurerPortfolio(insurer=_base_name(snap.label)))
            if snap.declined:
                entry.buildings_declined.append(s.building_name)
                continue
            entry.buildings_quoted.append(s.building_name)
            entry.total_gross_premium += snap.gross_calculated or 0.0
            if snap.currency and snap.currency not in entry.currencies:
                entry.currencies.append(snap.currency)
    for entry in table.values():
        entry.quoted_everything = len(entry.buildings_quoted) == len(buildings)
    insurers = sorted(table.values(), key=lambda e: (-len(e.buildings_quoted), e.total_gross_premium))
    return Portfolio(client_name=client_name, buildings=buildings, insurers=insurers)
