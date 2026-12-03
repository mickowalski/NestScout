"""Synthetic tests for the first-run import and transaction behaviour."""

import csv
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import psycopg

from nestscout.catalogue import CatalogueError, FIELDS, FILES, initialize_catalogue


class RollBackFixture(Exception):
    pass


@unittest.skipUnless(os.environ.get("NESTSCOUT_TEST_DSN"), "set NESTSCOUT_TEST_DSN to an empty test database")
class CatalogueTests(unittest.TestCase):
    def test_import_retry_deduplication_and_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            row = {field: "" for field in FIELDS}
            row.update(id="listing-1", city="city-a", price="123000", squareMeters="50", hasBalcony="yes")
            for _, name in FILES:
                with (folder / name).open("w", newline="", encoding="utf-8") as file:
                    writer = csv.DictWriter(file, fieldnames=FIELDS)
                    writer.writeheader()
                    writer.writerow(row)
                    if name == FILES[0][1]:
                        writer.writerow(row)
                        writer.writerow({**row, "id": "bad", "price": "invalid"})
            missing = folder / FILES[-1][1]
            missing.rename(folder / "temporarily-missing")
            with psycopg.connect(os.environ["NESTSCOUT_TEST_DSN"]) as connection:
                try:
                    with connection.transaction():
                        with self.assertRaises(CatalogueError):
                            initialize_catalogue(connection, folder)
                        self.assertIsNone(connection.execute("SELECT to_regnamespace('nestscout')").fetchone()[0])
                        (folder / "temporarily-missing").rename(missing)
                        second_file = folder / FILES[1][1]
                        valid_content = second_file.read_text()
                        second_file.write_text("wrong,header\n1,2\n")
                        with self.assertRaises(CatalogueError):
                            initialize_catalogue(connection, folder)
                        self.assertIsNone(connection.execute("SELECT to_regnamespace('nestscout')").fetchone()[0])
                        second_file.write_text(valid_content)
                        output = StringIO()
                        with redirect_stdout(output):
                            self.assertTrue(initialize_catalogue(connection, folder))
                        self.assertIn("duplicate=1 rejected=1", output.getvalue())
                        self.assertEqual(connection.execute("SELECT count(*) FROM nestscout.listing_observation").fetchone()[0], 11)
                        self.assertEqual(connection.execute("SELECT has_balcony, college_distance_km FROM nestscout.listing_observation LIMIT 1").fetchone(), (True, None))
                        with redirect_stdout(StringIO()):
                            self.assertFalse(initialize_catalogue(connection, folder / "missing"))
                        raise RollBackFixture
                except RollBackFixture:
                    pass


if __name__ == "__main__":
    unittest.main()
