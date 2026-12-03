"""Interactive review and confirmation of historical catalogue searches."""

from dataclasses import dataclass, field, fields

import psycopg

from .agents import ModelError
from .search import (
    CriteriaError, Criterion, Operator, ScenarioComparison, SearchCriteria, SearchResult,
    compare_scenario, search,
)


_CONFIRM = {"confirm", "potwierdzam", "potwierdź"}
_CANCEL = {"cancel", "anuluj"}
_QUIT = {"quit", "exit", "zakończ"}
_LABELS = {
    "observation_month": "Observation month",
    "cities": "Cities",
    "hard_requirements": "Hard requirements",
    "preferences": "Preferences",
    "limit": "Shortlist limit",
}


def _safe(text: str) -> str:
    return "".join(char for char in text if char.isprintable())


def _criterion_text(criterion: Criterion) -> str:
    name = criterion.field
    label = name.removesuffix("_pln").removesuffix("_km").replace("_", " ")
    unit = ""
    if name.endswith("_pln"):
        unit = " PLN"
    elif name.endswith("_km"):
        unit = " km"
    elif name == "square_meters":
        label, unit = "area", " m²"
    operator = {Operator.EQ: "=", Operator.MIN: "≥", Operator.MAX: "≤"}[criterion.operator]
    value = str(criterion.value)
    if isinstance(criterion.value, bool):
        value = "yes" if criterion.value else "no"
    return f"{label} {operator} {_safe(value)}{unit}"


def _criteria_text(criteria: SearchCriteria) -> dict[str, str]:
    return {
        "observation_month": f"{criteria.observation_month:%Y-%m}",
        "cities": ", ".join(map(_safe, criteria.cities)) if criteria.cities else "All covered cities",
        "hard_requirements": ", ".join(map(_criterion_text, criteria.hard_requirements)) or "None",
        "preferences": ", ".join(map(_criterion_text, criteria.preferences)) or "None",
        "limit": str(criteria.limit),
    }


def _changes(baseline: SearchCriteria, scenario: SearchCriteria) -> dict:
    return {
        item.name: getattr(scenario, item.name)
        for item in fields(SearchCriteria)
        if getattr(baseline, item.name) != getattr(scenario, item.name)
    }


@dataclass
class Session:
    baseline: SearchCriteria | None = None
    draft: SearchCriteria | None = None
    unresolved: list[dict[str, str]] = field(default_factory=list)

    def clear_draft(self) -> None:
        self.draft = None
        self.unresolved.clear()


def _show_draft(session: Session, write) -> None:
    values = _criteria_text(session.draft)
    write("Proposed scenario" if session.baseline else "Proposed baseline")
    for name, value in values.items():
        write(f"  {_LABELS[name]}: {value}")
    if session.baseline is not None:
        changes = _changes(session.baseline, session.draft)
        old_values = _criteria_text(session.baseline)
        write("Changes from baseline")
        if not changes:
            write("  None")
        for name in changes:
            write(f"  {_LABELS[name]}: {old_values[name]} → {values[name]}")
    write("Type confirm to run, describe a correction, or type cancel.")


def _show_search(result: SearchResult, write, label: str = "Baseline") -> None:
    write(f"{label} historical results for {result.criteria.observation_month:%Y-%m}")
    write(f"Matching observations: {result.matching_count}")
    if result.is_empty:
        write("No matching historical listings.")
    for rank, listing in enumerate(result.shortlist, 1):
        price = listing.fields["price_pln"]
        price_text = f"{price} PLN" if price is not None else "price unknown"
        write(
            f"  {rank}. {_safe(listing.city)} | offer {_safe(listing.source_listing_id)} "
            f"| observation {listing.observation_id} | {price_text}"
        )


def _show_comparison(result: ScenarioComparison, write) -> None:
    write(
        f"Matching observations: {result.baseline.matching_count} → "
        f"{result.scenario.matching_count} ({result.matching_count_delta:+d})"
    )
    if result.baseline.is_empty:
        write("The baseline shortlist is empty.")
    if result.unchanged:
        write("The matching count and shortlist are unchanged.")
    else:
        for label, listings in (("Added", result.added), ("Removed", result.removed)):
            ids = ", ".join(str(item.observation_id) for item in listings) or "none"
            write(f"{label} observation IDs: {ids}")
        for item in result.retained:
            if item.baseline_rank != item.scenario_rank:
                write(f"Observation {item.observation_id} moved from rank {item.baseline_rank} to {item.scenario_rank}.")
    _show_search(result.scenario, write, "Scenario")


def _run_confirmed(session: Session, connection, agents, write) -> None:
    draft = session.draft
    if session.unresolved:
        write("Resolve the pending correction or clarification before confirming.")
        return
    if draft is None:
        write("Describe a search or scenario before confirming.")
        return
    expected = "search" if session.baseline is None else "compare_scenario"
    try:
        if agents.choose_tool(expected) != expected:
            raise ModelError("The model requested a tool outside the confirmed scope. Confirm to retry.")
        if session.baseline is None:
            result = search(connection, draft)
            session.baseline = draft
            _show_search(result, write)
        else:
            comparison = compare_scenario(connection, session.baseline, **_changes(session.baseline, draft))
            _show_comparison(comparison, write)
    except (CriteriaError, ModelError) as exc:
        write(_safe(str(exc)))
        return
    except psycopg.Error:
        write("Could not run the catalogue tool. Check the database connection and confirm to retry.")
        return
    session.clear_draft()
    write("Describe a scenario to compare with the baseline, or type quit.")


def run_conversation(connection, agents, *, read=input, write=print) -> int:
    session = Session()
    write("NestScout historical apartment search. Describe the observation month, cities, and what you need.")
    write("Commands: confirm, cancel, quit.")
    while True:
        try:
            text = read("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            write("")
            return 0
        command = text.casefold()
        if command in _QUIT:
            return 0
        if command in _CANCEL:
            session.clear_draft()
            write("Draft cleared.")
            continue
        if command in _CONFIRM:
            _run_confirmed(session, connection, agents, write)
            continue
        if not text:
            continue

        session.unresolved.append({"role": "user", "content": text})
        try:
            proposal = agents.propose(session.unresolved, draft=session.draft, baseline=session.baseline)
        except (CriteriaError, ModelError) as exc:
            write(_safe(str(exc)))
            continue
        if isinstance(proposal, str):
            session.unresolved.append({"role": "assistant", "content": proposal})
            write(_safe(proposal))
            continue
        session.draft = proposal
        session.unresolved.clear()
        _show_draft(session, write)
