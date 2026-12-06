"""Independently constructed rear-stay solids, missing projections and corrupted STEP anatomy."""
import importlib.util
import math
from pathlib import Path
import tempfile
import unittest

from frame_stay_end_sections import infer_stay_ends


def drawing_fixture():
    side = {"origin_drawing_xy": [0, 0], "members": [{"role": "seatstay", "path": [[80, 0], [0, 0]],
            "height_mm": 20, "width_mm": 14, "wall_mm": 1.2}]}
    def line(h, a, b, scope=()):
        return {"handle": h, "start_xy": a, "end_xy": b, "scope": scope}
    raw = [line("A", [0, -5], [0, 5]), line("B", [0, -5], [24, -10]),
           line("C", [0, 5], [24, 10]), line("D", [24, -10], [24, 10])]
    scope = (("F", 0, 0),)
    view = {"l": [1, 0], "n": [0, 1], "origin": [0, 120], "scope": scope, "gap": 72, "handles": ["FA"]}
    for k, offset in enumerate((36, -36)):
        cy = offset + 120
        raw.extend([line(f"{k}1", [0, cy-3], [0, cy+3], scope),
                    line(f"{k}2", [0, cy-3], [24, cy-7], scope),
                    line(f"{k}3", [0, cy+3], [24, cy+7], scope)])
    return side, raw, [view]


class StayDrawingTests(unittest.TestCase):
    def test_shoulders_walls_and_second_projection_are_all_required(self):
        side, raw, views = drawing_fixture()
        good = infer_stay_ends(side, raw, views)
        self.assertEqual(good["seatstay"]["shoulder_distance_mm"], 24)
        for missing in ("D", "B", "02"):
            self.assertFalse(infer_stay_ends(side, [r for r in raw if r["handle"] != missing], views))
        self.assertFalse(infer_stay_ends(side, raw, []))
        self.assertFalse(infer_stay_ends(side, raw, [{**views[0], "l": [0, 1]}]))

    def test_rotated_translated_reversed_geometry_still_recovers_local_stations(self):
        side, raw, views = drawing_fixture()
        a = math.radians(29)
        def rotate(point):
            x, y = point
            return [x*math.cos(a)-y*math.sin(a), x*math.sin(a)+y*math.cos(a)]
        def move(point):
            x, y = rotate(point)
            return [x+83, y-192]
        side["origin_drawing_xy"] = move([0, 0])
        side["members"][0]["path"] = [rotate(p) for p in side["members"][0]["path"]]
        rows = [{**r, "start_xy": move(r["end_xy"]), "end_xy": move(r["start_xy"])} for r in reversed(raw)]
        view = views[0]
        rotated = {**view, "l": rotate(view["l"]), "n": rotate(view["n"]), "origin": move(view["origin"])}
        result = infer_stay_ends(side, rows, [rotated])["seatstay"]
        self.assertAlmostEqual(result["shoulder_distance_mm"], 24)
        tip = result["sides"]["positive"]["stations"][0]
        self.assertEqual((tip["width_mm"], tip["height_mm"], tip["lateral_mm"]), (6, 10, 36))


@unittest.skipUnless(importlib.util.find_spec("FreeCAD"), "Requires a FreeCAD Python runtime")
class StayGeometryTests(unittest.TestCase):
    def test_sections_of_reopened_positive_and_mutant_step_solids(self):
        import FreeCAD as App
        import Import, Part
        from frame_stay_end_audit import audit_stay_ends
        side, raw, views = drawing_fixture()
        plan = {"sections": {"stay_ends": infer_stay_ends(side, raw, views)}}

        def loft(y, inset=0, uniform=False, extended=False):
            sections = []
            stations = [(0, 6, 10), (24, 14, 20), (50, 14, 20)]
            if extended:
                stations.insert(0, (-8, 6, 10))
            for x, w, h in stations:
                if uniform:
                    w, h = 14, 20
                c = App.Vector(x, y, 0)
                arc = Part.Ellipse(c+App.Vector(0, 0, h/2-inset), c+App.Vector(0, w/2-inset, 0), c)
                sections.append(Part.Wire([arc.toShape()]))
            return Part.makeLoft(sections, True, True)

        with tempfile.TemporaryDirectory() as folder:
            for mutation in ("correct", "uniform", "lateral", "filled", "extended"):
                doc = App.newDocument("StayFixture")
                path = Path(folder)/f"{mutation}.step"
                try:
                    for sign in (-1, 1):
                        y = 36*sign + (4 if mutation == "lateral" and sign == 1 else 0)
                        uniform = mutation == "uniform" and sign == 1
                        extended = mutation == "extended" and sign == 1
                        piece = doc.addObject("Part::Feature", "Part")
                        piece.Label = "Z" if sign < 0 else "A"
                        outer = loft(y, uniform=uniform, extended=extended)
                        piece.Shape = outer if mutation == "filled" and sign == 1 else outer.cut(loft(y, 1, uniform, extended))
                    doc.recompute()
                    Import.export(doc.Objects, str(path))
                finally:
                    App.closeDocument(doc.Name)
                doc = App.newDocument("Readback")
                try:
                    Import.insert(str(path), doc.Name)
                    objects = [o for o in doc.Objects if o.TypeId == "Part::Feature" and o.Shape.Solids]
                    result = {r["id"].split("-")[-1]: r for r in audit_stay_ends(plan, objects)}
                    self.assertEqual(result["negative"]["status"], "matched", (mutation, result))
                    expected = "matched" if mutation == "correct" else "mismatch"
                    self.assertEqual(result["positive"]["status"], expected, (mutation, result))
                    self.assertEqual(result["negative"]["measured"]["stations"][0]["measured"]["ring_count"], 2)
                    if mutation == "extended":
                        self.assertTrue(result["positive"]["measured"]["stations"][0]["tube_continues_past_endpoint"])
                finally:
                    App.closeDocument(doc.Name)


if __name__ == "__main__":
    unittest.main()
