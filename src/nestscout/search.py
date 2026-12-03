"""Read-only search and scenario comparison for the historical catalogue."""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import TypedDict, Unpack

from psycopg import Connection, sql
from psycopg.rows import dict_row


_TEXT_FIELDS = ("property_type", "ownership", "building_material", "condition")
_BOOLEAN_FIELDS = (
    "has_parking_space", "has_balcony", "has_elevator", "has_security", "has_storage_room",
)
_DISTANCE_FIELDS = (
    "centre_distance_km", "school_distance_km", "clinic_distance_km",
    "post_office_distance_km", "kindergarten_distance_km", "restaurant_distance_km",
    "college_distance_km", "pharmacy_distance_km",
)
_NONNEGATIVE_FIELDS = ("price_pln", "square_meters", "rooms", "floor_count", "poi_count", *_DISTANCE_FIELDS)
_NUMERIC_FIELDS = (*_NONNEGATIVE_FIELDS, "floor", "build_year", "latitude", "longitude")
SEARCH_FIELDS = (*_TEXT_FIELDS, *_BOOLEAN_FIELDS, *_NUMERIC_FIELDS)
_MAX_LIMIT = 100

FilterValue = str | bool | int | float | Decimal
ListingValue = str | bool | Decimal | None


class CriteriaError(ValueError):
    """The search criteria are invalid or outside catalogue coverage."""


class Operator(StrEnum):
    EQ = "eq"
    MIN = "min"
    MAX = "max"


_SQL_OPERATORS = {Operator.EQ: sql.SQL("="), Operator.MIN: sql.SQL(">="), Operator.MAX: sql.SQL("<=")}


@dataclass(frozen=True)
class Criterion:
    field: str
    operator: Operator
    value: FilterValue

    def __post_init__(self):
        if self.field not in SEARCH_FIELDS:
            raise CriteriaError(f"Unsupported search field: {self.field!r}")
        try:
            operator = Operator(self.operator)
        except ValueError:
            raise CriteriaError(f"Unsupported operator: {self.operator!r}. Use eq, min, or max.") from None
        object.__setattr__(self, "operator", operator)
        value = self.value
        if self.field in _NUMERIC_FIELDS:
            if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
                raise CriteriaError(f"{self.field} requires a number.")
            number = Decimal(str(value))
            if not number.is_finite() or (self.field in _NONNEGATIVE_FIELDS and number < 0):
                raise CriteriaError(f"Invalid value for {self.field}: {value!r}")
            object.__setattr__(self, "value", number)
            return
        if operator != Operator.EQ:
            raise CriteriaError(f"{self.field} supports only eq.")
        if self.field in _BOOLEAN_FIELDS:
            if not isinstance(value, bool):
                raise CriteriaError(f"{self.field} requires true or false.")
        else:
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                raise CriteriaError(f"{self.field} requires a non-empty catalogue label.")
            object.__setattr__(self, "value", value.strip())


@dataclass(frozen=True)
class SearchCriteria:
    observation_month: date
    cities: tuple[str, ...] | None = None
    hard_requirements: tuple[Criterion, ...] = ()
    preferences: tuple[Criterion, ...] = ()
    limit: int = 10

    def __post_init__(self):
        if type(self.observation_month) is not date or self.observation_month.day != 1:
            raise CriteriaError("Use the first day of the observation month as a date.")
        if self.cities is not None:
            if (
                not isinstance(self.cities, tuple) or not self.cities
                or any(not isinstance(city, str) or not city.strip() or "\0" in city for city in self.cities)
            ):
                raise CriteriaError("Supply a non-empty tuple of city names, or None for all cities.")
            cities = tuple(dict.fromkeys(city.strip().lower() for city in self.cities))
            object.__setattr__(self, "cities", cities)
        for name in ("hard_requirements", "preferences"):
            criteria = getattr(self, name)
            if not isinstance(criteria, tuple) or not all(isinstance(item, Criterion) for item in criteria):
                raise CriteriaError(f"{name} must be a tuple of Criterion values.")
        if len(set(self.preferences)) != len(self.preferences):
            raise CriteriaError("Each preference must be distinct.")
        if type(self.limit) is not int or not 1 <= self.limit <= _MAX_LIMIT:
            raise CriteriaError(f"limit must be an integer from 1 to {_MAX_LIMIT}.")


@dataclass(frozen=True)
class Listing:
    observation_id: int
    source_listing_id: str
    city: str
    observation_month: date
    fields: dict[str, ListingValue]
    price_per_square_meter_pln: Decimal | None
    score: int
    preference_matches: tuple[bool | None, ...]


@dataclass(frozen=True)
class SearchResult:
    criteria: SearchCriteria
    matching_count: int
    shortlist: tuple[Listing, ...]

    @property
    def is_empty(self) -> bool:
        return not self.shortlist


@dataclass(frozen=True)
class RetainedListing:
    observation_id: int
    baseline_rank: int
    scenario_rank: int


@dataclass(frozen=True)
class ScenarioComparison:
    baseline: SearchResult
    scenario: SearchResult
    added: tuple[Listing, ...]
    removed: tuple[Listing, ...]
    retained: tuple[RetainedListing, ...]

    @property
    def matching_count_delta(self) -> int:
        return self.scenario.matching_count - self.baseline.matching_count

    @property
    def unchanged(self) -> bool:
        return self.matching_count_delta == 0 and self.scenario.shortlist == self.baseline.shortlist


class ScenarioChanges(TypedDict, total=False):
    observation_month: date
    cities: tuple[str, ...] | None
    hard_requirements: tuple[Criterion, ...]
    preferences: tuple[Criterion, ...]
    limit: int


def _validate_coverage(connection: Connection, criteria: SearchCriteria) -> None:
    month = criteria.observation_month
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute("""
            SELECT city, bool_or(observation_month = %s) AS in_month
            FROM nestscout.listing_observation
            GROUP BY city
        """, (month,))
        coverage = {row["city"]: row["in_month"] for row in cursor}
    if criteria.cities is None:
        if not any(coverage.values()):
            raise CriteriaError(f"The catalogue has no observations for {month:%Y-%m}.")
        return
    errors = []
    outside = [city for city in criteria.cities if city not in coverage]
    absent = [city for city in criteria.cities if city in coverage and not coverage[city]]
    if outside:
        errors.append(f"Outside the catalogue: {', '.join(outside)}.")
    if absent:
        errors.append(f"No observations for {month:%Y-%m}: {', '.join(absent)}.")
    if errors:
        raise CriteriaError(" ".join(errors))


def _predicate(criterion: Criterion) -> sql.Composed:
    return sql.SQL("{} {} %s").format(sql.Identifier(criterion.field), _SQL_OPERATORS[criterion.operator])


def search(connection: Connection, criteria: SearchCriteria) -> SearchResult:
    """Search one month using confirmed criteria and return the total plus ranked evidence."""
    _validate_coverage(connection, criteria)
    filters: list[sql.Composable] = [sql.SQL("observation_month = %s")]
    filter_values: list[FilterValue | date | list[str]] = [criteria.observation_month]
    if criteria.cities is not None:
        filters.append(sql.SQL("city = ANY(%s)"))
        filter_values.append(list(criteria.cities))
    filters.extend(_predicate(item) for item in criteria.hard_requirements)
    filter_values.extend(item.value for item in criteria.hard_requirements)
    query = sql.SQL("""
        WITH evaluated AS (
            SELECT observation_id, source_listing_id, city, observation_month, {fields},
                   CASE WHEN square_meters > 0
                        THEN round(price_pln / square_meters, 2)
                   END AS price_per_square_meter_pln,
                   ARRAY[{preferences}]::boolean[] AS preference_matches
            FROM nestscout.listing_observation
            WHERE {filters}
        )
        SELECT *, cardinality(array_positions(preference_matches, true)) AS score,
                  count(*) OVER () AS matching_count
        FROM evaluated
        ORDER BY score DESC, price_pln ASC NULLS LAST, observation_id ASC
        LIMIT %s
    """).format(
        fields=sql.SQL(", ").join(map(sql.Identifier, SEARCH_FIELDS)),
        preferences=sql.SQL(", ").join(map(_predicate, criteria.preferences)),
        filters=sql.SQL(" AND ").join(filters),
    )
    parameters = [*(item.value for item in criteria.preferences), *filter_values, criteria.limit]
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        rows = cursor.fetchall()
    shortlist = tuple(
        Listing(
            observation_id=row["observation_id"],
            source_listing_id=row["source_listing_id"],
            city=row["city"],
            observation_month=row["observation_month"],
            fields={field: row[field] for field in SEARCH_FIELDS},
            price_per_square_meter_pln=row["price_per_square_meter_pln"],
            score=row["score"],
            preference_matches=tuple(row["preference_matches"]),
        )
        for row in rows
    )
    return SearchResult(criteria, rows[0]["matching_count"] if rows else 0, shortlist)


def compare_scenario(
    connection: Connection, baseline_criteria: SearchCriteria, **changes: Unpack[ScenarioChanges],
) -> ScenarioComparison:
    """Rerun the confirmed baseline and a copy with the proposed criteria changes."""
    scenario_criteria = replace(baseline_criteria, **changes)
    baseline = search(connection, baseline_criteria)
    scenario = search(connection, scenario_criteria)
    baseline_ranks = {item.observation_id: rank for rank, item in enumerate(baseline.shortlist, 1)}
    scenario_ids = {item.observation_id for item in scenario.shortlist}
    return ScenarioComparison(
        baseline=baseline,
        scenario=scenario,
        added=tuple(item for item in scenario.shortlist if item.observation_id not in baseline_ranks),
        removed=tuple(item for item in baseline.shortlist if item.observation_id not in scenario_ids),
        retained=tuple(
            RetainedListing(item.observation_id, baseline_ranks[item.observation_id], rank)
            for rank, item in enumerate(scenario.shortlist, 1)
            if item.observation_id in baseline_ranks
        ),
    )
