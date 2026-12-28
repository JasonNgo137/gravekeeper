# test_codes.py - checks the random IDs, and that rows from before they existed get one too
#
# python3 -m unittest

import sqlite3
import unittest
from unittest.mock import patch

from gravekeeper import codes


class CodesTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE things (id INTEGER PRIMARY KEY)")
        self.db.executemany("INSERT INTO things (id) VALUES (?)", [(1,), (2,)])

    def saved(self):
        return [code for (code,) in self.db.execute("SELECT code FROM things ORDER BY id")]

    def test_looks_right(self):
        code = codes.random_code()
        self.assertEqual(len(code), codes.LENGTH)
        self.assertLessEqual(set(code), set(codes.CHARACTERS))
        self.assertEqual(codes.clean_code(f" {code.lower()} "), code)

    def test_old_rows_get_one_and_keep_it(self):
        codes.add_codes(self.db, "things")
        first = self.saved()
        self.assertEqual(len(set(first) - {None}), 2)
        codes.add_codes(self.db, "things")
        self.assertEqual(self.saved(), first)

    def test_draws_again_if_its_taken(self):
        with patch("gravekeeper.codes.random_code", side_effect=["AAAAAA", "AAAAAA", "BBBBBB"]):
            codes.add_codes(self.db, "things")
        self.assertEqual(self.saved(), ["AAAAAA", "BBBBBB"])


if __name__ == "__main__":
    unittest.main()
