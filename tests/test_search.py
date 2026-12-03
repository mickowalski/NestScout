"""Fixture expectations for deterministic catalogue search and comparison."""

import csv
import os
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg

from nestscout.catalogue import FIELDS, FILES, initialize_catalogue
from nestscout.search import (
    CriteriaError,
    Criterion,
    Operator,
    RetainedListing,
    SearchCriteria,
    compare_scenario,
    search,
)


MONTH = date(2023, 8, 1)
BUDGET = Criterion("price_pln", Operator.MAX, 500_000)
LARGER_BUDGET = replace(BUDGET, value=550_000)
AREA = Criterion("square_meters", Operator.MIN, 40)
BALCONY = Criterion("has_balcony", Operator.EQ, True)
SCHOOL = Criterion("school_distance_km", Operator.MAX, 1)


def source_ids(listings):
    return [listing.source_listing_id for listing in listings]


class CriteriaTests(unittest.TestCase):
    def test_invalid_criteria(self):
        examples = (
            lambda: SearchCriteria(date(2023, 8, 2)),
            lambda: SearchCriteria(MONTH, ()),
            lambda: SearchCriteria(MONTH, (" ",)),
            lambda: SearchCriteria(MONTH, limit=0),
            lambda: SearchCriteria(MONTH, limit=101),
            lambda: SearchCriteria(MONTH, limit=True),
            lambda: SearchCriteria(MONTH, hard_requirements=("any",)),
            lambda: SearchCriteria(MONTH, preferences=(BALCONY, BALCONY)),
            lambda: Criterion("observation_id", Operator.EQ, 1),
            lambda: Criterion("price_pln", ">", 1),
            lambda: Criterion("price_pln", Operator.MAX, float("nan")),
            lambda: Criterion("price_pln", Operator.MAX, -1),
            lambda: Criterion("price_pln", Operator.MAX, True),
            lambda: Criterion("has_balcony", Operator.EQ, "yes"),
            lambda: Criterion("has_balcony", Operator.MAX, True),
            lambda: Criterion("condition", Operator.EQ, " "),
        )
        for index, make_invalid in enumerate(examples):
            with self.subTest(index=index), self.assertRaises(CriteriaError):
                make_invalid()

    def test_city_selection_is_normalized_and_immutable(self):
        criteria = SearchCriteria(MONTH, (" City-A ", "CITY-B", "city-a"))
        self.assertEqual(criteria.cities, ("city-a", "city-b"))


@unittest.skipUnless(os.environ.get("NESTSCOUT_TEST_DSN"), "set NESTSCOUT_TEST_DSN to an empty test database")
class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection = psycopg.connect(os.environ["NESTSCOUT_TEST_DSN"])
        cls.addClassCleanup(cls.connection.close)
        if cls.connection.execute("SELECT to_regnamespace('nestscout')").fetchone()[0] is not None:
            raise RuntimeError("Search fixtures require an empty test database.")
        with TemporaryDirectory() as directory:
            with redirect_stdout(StringIO()):
                cls._import_fixture(Path(directory))
        cls.addClassCleanup(cls.connection.rollback)

    @classmethod
    def _import_fixture(cls, directory):
        august = (
            ("at-cap", "city-a", 500_000, 50, "yes", "1.0"),
            ("tied", "city-a", 500_000, 50, "yes", "1.0"),
            ("unknown-balcony", "city-a", 480_000, 45, "", "0.5"),
            ("over-by-one", "city-a", 500_001, 50, "no", "1.01"),
            ("at-scenario-cap", "city-b", 550_000, 40, "yes", ""),
            ("above-scenario-cap", "city-a", 550_001, 45, "yes", "0.5"),
            ("missing-price", "city-a", "", 45, "yes", ""),
            ("missing-area", "city-a", 420_000, "", "no", ""),
            ("zero-area", "city-a", 430_000, 0, "no", ""),
            ("across-city", "city-b", 470_000, 40, "yes", "1.2"),
            ("new-shortlisted", "city-b", 525_000, 45, "yes", "0.4"),
        )
        september = (
            ("at-cap", "city-a", 490_000, 50, "no", "0.5"),
            ("later-only", "city-c", 400_000, 40, "no", "0.7"),
        )
        for month, filename in FILES:
            with (directory / filename).open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=FIELDS)
                writer.writeheader()
                for source_id, city, price, area, balcony, distance in (
                    august if month == MONTH else september if month.month == 9 else ()
                ):
                    writer.writerow(dict(
                        id=source_id, city=city, price=price, squareMeters=area,
                        hasBalcony=balcony, schoolDistance=distance,
                    ))
        initialize_catalogue(cls.connection, directory)

    def test_one_city_inclusive_budget_area_and_stable_ranking(self):
        criteria = SearchCriteria(MONTH, ("city-a",), (BUDGET, AREA), (BALCONY, SCHOOL), 2)
        result = search(self.connection, criteria)
        self.assertEqual(result.matching_count, 3)
        self.assertEqual(source_ids(result.shortlist), ["at-cap", "tied"])
        self.assertEqual(result, search(self.connection, criteria))
        first, second = result.shortlist
        self.assertLess(first.observation_id, second.observation_id)
        self.assertEqual((first.city, first.observation_month), ("city-a", MONTH))
        self.assertEqual((first.score, first.preference_matches), (2, (True, True)))
        self.assertEqual(first.price_per_square_meter_pln, Decimal("10000.00"))

    def test_multiple_and_all_cities(self):
        criteria = SearchCriteria(MONTH, None, (BUDGET, AREA), (BALCONY, SCHOOL))
        result = search(self.connection, criteria)
        self.assertEqual(result.matching_count, 4)
        self.assertEqual(source_ids(result.shortlist), ["at-cap", "tied", "across-city", "unknown-balcony"])
        explicit = search(self.connection, replace(criteria, cities=("city-a", "city-b")))
        self.assertEqual(explicit.shortlist, result.shortlist)
        unknown = result.shortlist[-1]
        self.assertIsNone(unknown.fields["has_balcony"])
        self.assertEqual((unknown.score, unknown.preference_matches), (1, (None, True)))
        self.assertEqual(unknown.price_per_square_meter_pln, Decimal("10666.67"))

    def test_null_hard_requirements_and_evidence(self):
        without_balcony = Criterion("has_balcony", Operator.EQ, False)
        result = search(self.connection, SearchCriteria(MONTH, ("city-a",), (without_balcony,), (SCHOOL,)))
        self.assertEqual(source_ids(result.shortlist), ["missing-area", "zero-area", "over-by-one"])
        first, second, third = result.shortlist
        self.assertEqual((first.preference_matches, third.preference_matches), ((None,), (False,)))
        self.assertEqual([item.score for item in result.shortlist], [0, 0, 0])
        self.assertIsNone(first.price_per_square_meter_pln)
        self.assertIsNone(second.price_per_square_meter_pln)
        unfiltered = search(self.connection, SearchCriteria(MONTH, ("city-a",)))
        self.assertEqual(unfiltered.shortlist[-1].source_listing_id, "missing-price")
        self.assertIsNone(unfiltered.shortlist[-1].price_per_square_meter_pln)

    def test_coverage_and_quoted_values(self):
        with self.assertRaisesRegex(CriteriaError, "Outside the catalogue: other.*No observations for 2023-08: city-c"):
            search(self.connection, SearchCriteria(MONTH, ("city-c", "other")))
        with self.assertRaisesRegex(CriteriaError, "no observations for 2023-07"):
            search(self.connection, SearchCriteria(date(2023, 7, 1)))
        quoted_label = Criterion("condition", Operator.EQ, "owner's standard")
        result = search(self.connection, SearchCriteria(MONTH, hard_requirements=(quoted_label,)))
        self.assertEqual(result.matching_count, 0)
        self.assertTrue(result.is_empty)

    def test_budget_scenario_and_unchanged_shortlist(self):
        criteria = SearchCriteria(MONTH, None, (BUDGET, AREA), (BALCONY, SCHOOL), 3)
        comparison = compare_scenario(self.connection, criteria, hard_requirements=(LARGER_BUDGET, AREA))
        self.assertEqual(comparison.baseline.criteria, criteria)
        self.assertEqual(comparison.scenario.criteria, replace(criteria, hard_requirements=(LARGER_BUDGET, AREA)))
        self.assertEqual((comparison.baseline.matching_count, comparison.scenario.matching_count), (4, 7))
        self.assertEqual(comparison.matching_count_delta, 3)
        self.assertEqual(source_ids(comparison.added), ["new-shortlisted"])
        self.assertEqual(source_ids(comparison.removed), ["across-city"])
        self.assertEqual(source_ids(comparison.scenario.shortlist), ["at-cap", "tied", "new-shortlisted"])
        self.assertFalse(comparison.unchanged)
        boundary = compare_scenario(self.connection, replace(criteria, limit=10), hard_requirements=(LARGER_BUDGET, AREA))
        self.assertEqual(
            source_ids(boundary.scenario.shortlist),
            ["at-cap", "tied", "new-shortlisted", "across-city", "unknown-balcony", "at-scenario-cap", "over-by-one"],
        )
        best_only = replace(criteria, limit=1)
        count_only = compare_scenario(self.connection, best_only, hard_requirements=(LARGER_BUDGET, AREA))
        self.assertEqual(count_only.baseline.shortlist, count_only.scenario.shortlist)
        self.assertFalse(count_only.unchanged)
        larger_shortlist = compare_scenario(self.connection, criteria, limit=4)
        self.assertFalse(larger_shortlist.unchanged)
        non_binding = Criterion("square_meters", Operator.MAX, 100)
        unchanged = compare_scenario(self.connection, criteria, hard_requirements=(BUDGET, AREA, non_binding))
        self.assertTrue(unchanged.unchanged)

    def test_rank_changes_empty_results_and_month_identity(self):
        criteria = SearchCriteria(MONTH, ("city-a",), (BUDGET, AREA), (BALCONY, SCHOOL))
        reordered = compare_scenario(self.connection, criteria, preferences=(SCHOOL,))
        first, second, third = reordered.baseline.shortlist
        self.assertEqual(reordered.retained, (
            RetainedListing(third.observation_id, 3, 1),
            RetainedListing(first.observation_id, 1, 2),
            RetainedListing(second.observation_id, 2, 3),
        ))
        self.assertFalse(reordered.unchanged)
        self.assertEqual((reordered.added, reordered.removed), ((), ()))
        empty_criteria = replace(criteria, hard_requirements=(replace(BUDGET, value=1),))
        no_matches = compare_scenario(self.connection, empty_criteria, limit=1)
        self.assertTrue(no_matches.baseline.is_empty and no_matches.scenario.is_empty)
        self.assertTrue(no_matches.unchanged)
        recovered = compare_scenario(self.connection, empty_criteria, hard_requirements=criteria.hard_requirements)
        self.assertTrue(recovered.baseline.is_empty)
        self.assertFalse(recovered.scenario.is_empty)
        self.assertEqual(recovered.matching_count_delta, 3)

        one = replace(criteria, limit=1)
        later = compare_scenario(self.connection, one, observation_month=date(2023, 9, 1))
        self.assertEqual(source_ids(later.added), ["at-cap"])
        self.assertEqual(source_ids(later.removed), ["at-cap"])
        self.assertNotEqual(later.added[0].observation_id, later.removed[0].observation_id)
