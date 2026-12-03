"""Scripted model responses through the CLI confirmation flow."""

import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import openai
import psycopg

from nestscout.agents import OpenAIAgents
from nestscout.conversation import run_conversation
from nestscout.search import ScenarioComparison, SearchResult


def response(*, content=None, calls=()):
    return SimpleNamespace(choices=[SimpleNamespace(
        finish_reason="tool_calls" if calls else "stop",
        message=SimpleNamespace(content=content, refusal=None, tool_calls=calls),
    )])


def proposal(question=None, **changes):
    keys = ("observation_month", "cities", "hard_requirements", "preferences", "limit")
    return response(content=json.dumps({
        "question": question,
        "changes": None if question else dict.fromkeys(keys) | changes,
    }))


def tool(name, arguments="{}"):
    return response(calls=[SimpleNamespace(type="function", function=SimpleNamespace(name=name, arguments=arguments))])


def budget(value):
    return [{"field": "price_pln", "operator": "max", "value": value}]


def compare_empty(connection, baseline, **changes):
    return ScenarioComparison(
        SearchResult(baseline, 0, ()),
        SearchResult(replace(baseline, **changes), 0, ()),
        (),
        (),
        (),
    )


class ConversationTests(unittest.TestCase):
    def run_script(self, turns, responses, check_turn=lambda *_: None):
        create = Mock(side_effect=responses)
        agents = OpenAIAgents(SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), "test-model")
        connection = object()
        outputs = []
        inputs = enumerate(turns)

        def read(_):
            index, turn = next(inputs)
            check_turn(index, turn)
            return turn

        self.assertEqual(run_conversation(connection, agents, read=read, write=outputs.append), 0)
        return outputs, create

    @patch("nestscout.conversation.compare_scenario", side_effect=compare_empty)
    @patch("nestscout.conversation.search", side_effect=lambda connection, criteria: SearchResult(criteria, 0, ()))
    def test_correct_confirm_and_compare_against_the_original_baseline(self, search, compare):
        def check_turn(index, _):
            self.assertEqual(search.call_count, int(index > 5))
            self.assertEqual(compare.call_count, int(index > 10) + int(index > 12))

        outputs, create = self.run_script(
            [
                "Find apartments", "confirm", "June 2024 in Warsaw", "Make the cap 500000 PLN", "It looks good",
                "potwierdzam", "Add PLN 50000", "Maybe change the city", "potwierdź", "Keep Warsaw",
                "confirm", "Make it 520000 PLN", "confirm", "quit",
            ],
            [
                proposal(question="Which month and city?"),
                proposal(observation_month="2024-06", cities=["warszawa"], hard_requirements=budget(480000)),
                proposal(hard_requirements=budget(500000)),
                proposal(),
                tool("search"),
                proposal(hard_requirements=budget(550000)),
                proposal(question="Which city would you like to compare?"),
                proposal(),
                tool("compare_scenario"),
                proposal(hard_requirements=budget(520000)),
                tool("compare_scenario"),
            ],
            check_turn,
        )
        search.assert_called_once()
        baseline = search.call_args.args[1]
        self.assertEqual((baseline.cities, baseline.hard_requirements[0].value), (("warszawa",), 500000))
        self.assertEqual(len(compare.call_args_list), 2)
        for call, amount in zip(compare.call_args_list, (550000, 520000), strict=True):
            self.assertIs(call.args[1], baseline)
            self.assertEqual(set(call.kwargs), {"hard_requirements"})
            self.assertEqual(call.kwargs["hard_requirements"][0].value, amount)
        self.assertIn("Resolve the pending correction or clarification before confirming.", outputs)
        self.assertIn("  Hard requirements: price ≤ 500000 PLN → price ≤ 550000 PLN", outputs)
        self.assertIn("The baseline shortlist is empty.", outputs)
        self.assertIn("The matching count and shortlist are unchanged.", outputs)
        answer = create.call_args_list[1].kwargs["messages"]
        self.assertEqual([msg["content"] for msg in answer[-3:]], [
            "Find apartments", "Which month and city?", "June 2024 in Warsaw",
        ])
        self.assertEqual(
            create.call_args_list[8].kwargs["tools"][0]["function"]["parameters"]["properties"], {},
        )

    @patch("nestscout.conversation.search", side_effect=lambda connection, criteria: SearchResult(criteria, 0, ()))
    @patch("nestscout.conversation.compare_scenario")
    def test_unconfirmed_and_out_of_scope_tool_requests_cannot_run(self, compare, search):
        def check_turn(_, turn):
            if turn != "quit":
                search.assert_not_called()
                compare.assert_not_called()

        outputs, _ = self.run_script(
            ["Baseline", "confirm", "confirm", "confirm", "quit"],
            [
                proposal(observation_month="2024-06", cities=[]),
                tool("compare_scenario"),
                tool("search", '{"cities": ["gdansk"]}'),
                tool("search"),
            ],
            check_turn,
        )
        search.assert_called_once()
        compare.assert_not_called()
        self.assertIsNone(search.call_args.args[1].cities)
        self.assertIn("The model requested a tool outside the confirmed scope. Confirm to retry.", outputs)
        self.assertIn("The model requested unsupported tool arguments. Confirm to retry.", outputs)

    @patch("nestscout.conversation.search")
    def test_invalid_correction_timeout_and_database_error_are_recoverable(self, search):
        def fail_then_search(connection, criteria):
            if search.call_count == 1:
                raise psycopg.OperationalError("private connection details")
            return SearchResult(criteria, 0, ())

        search.side_effect = fail_then_search
        outputs, _ = self.run_script(
            ["Baseline", "Change it", "confirm", "Try my correction", "confirm", "Try again", "confirm", "confirm", "quit"],
            [
                proposal(observation_month="2024-06", cities=["krakow"]),
                response(content="not JSON"),
                openai.APITimeoutError(request=SimpleNamespace(headers={})),
                proposal(hard_requirements=budget(500000)),
                tool("search"),
                tool("search"),
            ],
        )
        self.assertEqual(search.call_count, 2)
        self.assertEqual(search.call_args_list[0], search.call_args_list[1])
        self.assertIn("The model returned invalid JSON. Please try again.", outputs)
        self.assertIn("The model timed out. Please try again.", outputs)
        self.assertIn("Could not run the catalogue tool. Check the database connection and confirm to retry.", outputs)
        self.assertNotIn("private connection details", "\n".join(outputs))

    @patch("nestscout.conversation.search")
    def test_cancelled_and_incomplete_initial_proposals_do_not_run(self, search):
        outputs, _ = self.run_script(
            ["Look in Gdańsk", "confirm", "June 2024", "cancel", "confirm", "quit"],
            [
                proposal(cities=["gdansk"]),
                proposal(cities=["gdansk"], observation_month="2024-06"),
            ],
        )
        search.assert_not_called()
        self.assertIn("Which observation month should I use (YYYY-MM)?", outputs)
        self.assertIn("Draft cleared.", outputs)
