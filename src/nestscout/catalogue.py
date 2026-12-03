"""Atomic first-run import of the fixed historical sales catalogue."""

import csv
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

FILES = [(date(year, month, 1), f"apartments_pl_{year}_{month:02}.csv")
         for year, months in ((2023, range(8, 13)), (2024, range(1, 7)))
         for month in months]
TEXT_FIELDS = ("type", "ownership", "buildingMaterial", "condition")
NUMBER_FIELDS = ("squareMeters", "rooms", "floor", "floorCount", "buildYear", "latitude", "longitude",
                 "centreDistance", "poiCount", "schoolDistance", "clinicDistance", "postOfficeDistance",
                 "kindergartenDistance", "restaurantDistance", "collegeDistance", "pharmacyDistance", "price")
BOOL_FIELDS = ("hasParkingSpace", "hasBalcony", "hasElevator", "hasSecurity", "hasStorageRoom")
FIELDS = ("id", "city", *TEXT_FIELDS, *NUMBER_FIELDS, *BOOL_FIELDS)


class CatalogueError(Exception):
    """The source catalogue could not be imported."""


def parse_row(row):
    if None in row or any(value is None for value in row.values()):
        raise ValueError("malformed row")
    source_id = row["id"].strip()
    city = row["city"].strip()
    if not source_id or not city:
        raise ValueError("missing id or city")
    values = [source_id, city]
    values.extend(row[field].strip() or None for field in TEXT_FIELDS)
    for field in NUMBER_FIELDS:
        raw = row[field].strip()
        if not raw:
            values.append(None)
            continue
        try:
            number = Decimal(raw)
        except InvalidOperation:
            raise ValueError(f"invalid number in {field}") from None
        if not number.is_finite():
            raise ValueError(f"invalid number in {field}")
        values.append(number)
    for field in BOOL_FIELDS:
        raw = row[field].strip()
        if raw not in ("", "yes", "no"):
            raise ValueError(f"invalid value in {field}")
        values.append({"": None, "yes": True, "no": False}[raw])
    return values


def initialize_catalogue(connection, csv_dir):
    """Create and import the catalogue once, under a transaction-scoped lock."""
    csv_dir = Path(csv_dir)
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (768342905481,))
        connection.execute("CREATE SCHEMA IF NOT EXISTS nestscout")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS nestscout.catalogue_state (
                singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
                completed_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        if connection.execute("SELECT 1 FROM nestscout.catalogue_state WHERE singleton").fetchone():
            print("Using the existing historical catalogue.")
            return False
        for _, name in FILES:
            if not (csv_dir / name).is_file():
                raise CatalogueError(f"Missing required CSV file {name} in {csv_dir}")
        connection.execute("""
            CREATE TABLE nestscout.listing_observation (
                observation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                observation_month date NOT NULL,
                source_listing_id text NOT NULL,
                city text NOT NULL,
                property_type text, ownership text, building_material text, condition text,
                square_meters numeric, rooms numeric, floor numeric, floor_count numeric,
                build_year numeric, latitude numeric, longitude numeric, centre_distance_km numeric,
                poi_count numeric, school_distance_km numeric, clinic_distance_km numeric,
                post_office_distance_km numeric, kindergarten_distance_km numeric,
                restaurant_distance_km numeric, college_distance_km numeric,
                pharmacy_distance_km numeric, price_pln numeric,
                has_parking_space boolean, has_balcony boolean, has_elevator boolean,
                has_security boolean, has_storage_room boolean,
                UNIQUE (observation_month, city, source_listing_id)
            )
        """)
        report = defaultdict(Counter)
        for month, filename in FILES:
            path = csv_dir / filename
            seen = set()
            try:
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    reader = csv.DictReader(stream)
                    if reader.fieldnames is None or len(reader.fieldnames) != len(FIELDS) or set(reader.fieldnames) != set(FIELDS):
                        raise CatalogueError(f"Unexpected CSV header in {path}")
                    with connection.cursor().copy("""
                        COPY nestscout.listing_observation (
                            observation_month, source_listing_id, city, property_type, ownership,
                            building_material, condition, square_meters, rooms, floor, floor_count,
                            build_year, latitude, longitude, centre_distance_km, poi_count,
                            school_distance_km, clinic_distance_km, post_office_distance_km,
                            kindergarten_distance_km, restaurant_distance_km, college_distance_km,
                            pharmacy_distance_km, price_pln, has_parking_space, has_balcony,
                            has_elevator, has_security, has_storage_room
                        ) FROM STDIN
                    """) as copy:
                        for row in reader:
                            city = (row.get("city") or "").strip() or "<unknown>"
                            counts = report[(month, city)]
                            try:
                                values = parse_row(row)
                            except ValueError as exc:
                                counts["rejected"] += 1
                                counts[f"reason: {exc}"] += 1
                                continue
                            key = (values[0], values[1])
                            if key in seen:
                                counts["duplicate"] += 1
                                continue
                            seen.add(key)
                            copy.write_row((month, *values))
                            counts["imported"] += 1
            except (OSError, UnicodeError, csv.Error) as exc:
                raise CatalogueError(f"Cannot read CSV file {path}: {exc}") from exc
        connection.execute("INSERT INTO nestscout.catalogue_state (singleton) VALUES (true)")
    for (month, city), counts in sorted(report.items()):
        reasons = ", ".join(f"{key[8:]}={value}" for key, value in sorted(counts.items()) if key.startswith("reason: "))
        print(f"{month:%Y-%m} {city}: imported={counts['imported']} skipped=0 duplicate={counts['duplicate']} rejected={counts['rejected']}" + (f" ({reasons})" if reasons else ""))
    print("Historical catalogue initialization complete.")
    return True
