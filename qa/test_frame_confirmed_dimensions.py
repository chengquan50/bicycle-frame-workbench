"""A saved user dimension must be unambiguous and belong to this drawing."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_confirmed_dimensions import bound_dimensions, explicit_dimensions


class ConfirmedDimensions(unittest.TestCase):
    def test_explicit_dimension_is_scoped_to_this_source(self):
        result=explicit_dimensions("此前在同一图确认的五通内径为 31.75 mm。")
        self.assertEqual(result,{"bb_id":31.75})
        record={"source_sha256":"old","values_mm":result}
        self.assertEqual(bound_dimensions(record,"old"),result)
        self.assertEqual(bound_dimensions(record,"new"),{})

    def test_ambiguous_or_quoted_options_do_not_supply_a_value(self):
        for message in ("按1。","五通内径为 31.75 mm？","如果五通内径为 31.75 mm。",
                        "不要按五通内径为 31.75 mm。","五通内径为 30 mm。五通内径为 31.75 mm。",
                        "五通内径为 -3 mm。","五通内径为 1.25 in。"):
            with self.subTest(message=message):
                self.assertEqual(explicit_dimensions(message),{})
