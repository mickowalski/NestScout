"""Model adapters for criteria proposals and read-only tool selection."""

import json
import re
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal

import openai

from .catalogue import FILES
from .search import SEARCH_FIELDS, CriteriaError, Criterion, Operator, ScenarioChanges, SearchCriteria


class ModelError(Exception):
    """The model did not return a usable response."""


def _object_schema(**properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_CRITERION = _object_schema(
    field={"type": "string", "enum": SEARCH_FIELDS},
    operator={"type": "string", "enum": tuple(Operator)},
    value={"type": ["boolean", "number", "string"]},
)
_CHANGES = _object_schema(
    observation_month={"type": ["string", "null"]},
    cities={"type": ["array", "null"], "items": {"type": "string"}},
    hard_requirements={"type": ["array", "null"], "items": _CRITERION},
    preferences={"type": ["array", "null"], "items": _CRITERION},
    limit={"type": ["integer", "null"]},
)
_PROPOSAL = _object_schema(
    question={"type": ["string", "null"]},
    changes={"anyOf": [_CHANGES, {"type": "null"}]},
)
_PREFERENCES_PROMPT = f"""
Translate the buyer's messages into historical apartment sale criteria.
Return either a concise clarification question in the buyer's language or a changes object.
Only one of question and changes can be non-null.
For a new search, require a single explicitly selected observation month (YYYY-MM) and one or
more named cities or an explicit request for all cities (use an empty cities array for all).
Available months span {FILES[0][0]:%Y-%m} to {FILES[-1][0]:%Y-%m}.
Normalize Polish city names to lowercase catalogue-style labels, without diacritics (for example
Warsaw or Warszawa becomes warszawa, Kraków becomes krakow, Łódź becomes lodz).
In the current session state, a criteria object's null cities value means all covered cities.
For corrections and scenarios, apply only the requested changes to the draft if present,
otherwise to the confirmed baseline. A null field means keep its current value on a revision
or use the default on a new search. Default hard requirements and preferences are empty, and
the default shortlist limit is 10. Arrays of hard requirements and preferences replace their
respective lists, so include all unchanged entries when revising a list. An empty array clears
that list. An amount increased or decreased relative to the draft or baseline must become an
absolute criterion value. Use numbers for numeric criteria, even if a draft value is shown as
a string. Prices are in PLN, areas in m² and distances in km. Operators min and max are inclusive.
Boolean amenity and text criteria use eq. Distinguish requirements from optional preferences.
Ask when a missing or ambiguous detail would change eligibility or the comparison (for example
which month, what 'near a school' requires, an absent budget to increase, or whether a stated
feature is required or preferred). Do not guess missing specifics or drop a requested condition.
You propose criteria only. The buyer confirms through a separate CLI command.
"""
_TOOLS = {
    "search": "Search the historical catalogue for the confirmed baseline criteria.",
    "compare_scenario": "Compare the confirmed scenario with the confirmed baseline.",
}


def _decode(content):
    try:
        return json.loads(content, parse_float=Decimal)
    except (TypeError, ValueError):
        raise ModelError("The model returned invalid JSON. Please try again.") from None


def _parse_criteria(items):
    if not isinstance(items, list):
        raise ModelError("The model returned an invalid list of criteria.")
    if any(not isinstance(item, dict) or item.keys() != _CRITERION["properties"].keys() for item in items):
        raise ModelError("The model returned an invalid criterion.")
    return tuple(Criterion(**item) for item in items)


def _parse_proposal(content, existing: SearchCriteria | None) -> SearchCriteria | str:
    proposal = _decode(content)
    if not isinstance(proposal, dict) or proposal.keys() != _PROPOSAL["properties"].keys():
        raise ModelError("The model returned an invalid proposal. Please rephrase your request.")
    question, raw_changes = proposal["question"], proposal["changes"]
    if raw_changes is None and isinstance(question, str) and question.strip():
        return question.strip()
    if question is not None or not isinstance(raw_changes, dict) or raw_changes.keys() != _CHANGES["properties"].keys():
        raise ModelError("The model returned an invalid proposal. Please rephrase your request.")

    changes: ScenarioChanges = {}
    month = raw_changes["observation_month"]
    cities = raw_changes["cities"]
    if existing is None and month is None and cities is None:
        return "Which observation month and cities should I use? You can also select all covered cities."
    if existing is None and month is None:
        return "Which observation month should I use (YYYY-MM)?"
    if existing is None and cities is None:
        return "Which cities should I use? You can also select all covered cities."
    if month is not None:
        if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            raise ModelError("The proposed observation month must use YYYY-MM.")
        try:
            changes["observation_month"] = date.fromisoformat(f"{month}-01")
        except ValueError:
            raise ModelError("The proposed observation month is invalid.") from None
    if cities is not None:
        if not isinstance(cities, list):
            raise ModelError("The proposed cities must be a list.")
        changes["cities"] = tuple(cities) if cities else None
    for name in ("hard_requirements", "preferences"):
        if raw_changes[name] is not None:
            changes[name] = _parse_criteria(raw_changes[name])
    if raw_changes["limit"] is not None:
        changes["limit"] = raw_changes["limit"]
    if existing is None:
        return SearchCriteria(**changes)
    return replace(existing, **changes)


def _criteria_context(criteria: SearchCriteria | None):
    if criteria is None:
        return None
    return asdict(criteria) | {"observation_month": f"{criteria.observation_month:%Y-%m}"}


class OpenAIAgents:
    def __init__(self, client: openai.OpenAI, model: str):
        self.client = client
        self.model = model

    def _complete(self, **arguments):
        try:
            response = self.client.chat.completions.create(model=self.model, **arguments)
        except openai.APITimeoutError:
            raise ModelError("The model timed out. Please try again.") from None
        except openai.AuthenticationError:
            raise ModelError("Model authentication failed. Check OPENAI_API_KEY.") from None
        except (openai.NotFoundError, openai.PermissionDeniedError):
            raise ModelError("Model unavailable. Check NESTSCOUT_MODEL and access permissions.") from None
        except openai.BadRequestError:
            raise ModelError("The provider rejected the request. Check that the model supports structured responses and tool calls.") from None
        except openai.APIError:
            raise ModelError("Could not reach the model or complete its request. Please try again.") from None
        if not response.choices:
            raise ModelError("The model returned no response. Please try again.")
        choice = response.choices[0]
        if choice.finish_reason not in {"stop", "tool_calls"} or choice.message.refusal:
            raise ModelError("The model did not complete the request. Please try rephrasing.")
        return choice.message

    def propose(self, history, *, draft: SearchCriteria | None, baseline: SearchCriteria | None):
        state = {
            "draft": _criteria_context(draft),
            "confirmed_baseline": _criteria_context(baseline),
        }
        message = self._complete(
            messages=[
                {"role": "system", "content": _PREFERENCES_PROMPT},
                {"role": "system", "content": "Current CLI session state:\n" + json.dumps(state, default=str)},
                *history,
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "buyer_criteria_proposal", "strict": True, "schema": _PROPOSAL},
            },
        )
        return _parse_proposal(message.content, draft if draft is not None else baseline)

    def choose_tool(self, expected: str) -> str:
        message = self._complete(
            messages=[
                {"role": "system", "content": "Request the available read-only catalogue tool. The CLI supplies the confirmed criteria."},
                {"role": "user", "content": _TOOLS[expected]},
            ],
            tools=[{
                "type": "function",
                "function": {
                    "name": expected,
                    "description": _TOOLS[expected],
                    "parameters": _object_schema(),
                    "strict": True,
                },
            }],
            tool_choice="required",
            parallel_tool_calls=False,
        )
        calls = message.tool_calls or []
        if len(calls) != 1 or calls[0].type != "function":
            raise ModelError("The model did not request exactly one catalogue tool. Confirm to retry.")
        function = calls[0].function
        if _decode(function.arguments) != {}:
            raise ModelError("The model requested unsupported tool arguments. Confirm to retry.")
        return function.name
