"""Drawing-led eye unit on a rotated, independently dimensioned assembly."""
import math
import unittest
from unittest.mock import patch

from frame_eye_links import eye_link_candidates,resolve_eye_links


def fixture():
    results=[]
    def placed(p):
        a=.43
        return (38+p[0]*math.cos(a)-p[1]*math.sin(a),-66+p[0]*math.sin(a)+p[1]*math.cos(a))
    def add(kind,**extra):
        row=dict(type=kind,handle=f"{1000+len(results):X}",effective_linetype="CONTINUOUS",
                 insert_path=[dict(handle="AB1",row=0,column=0)],**extra)
        results.append(row)
        return row
    def line(p,q,style="CONTINUOUS"):
        r=add("LINE",start_xy=placed(p),end_xy=placed(q))
        r["effective_linetype"]=style
    def circle(x,z,r):
        add("CIRCLE",center_xy=placed((x,z)),cos_axis_xy=[r,0],sin_axis_xy=[0,r])
    length=110
    for x in (0,length):
        for r in (3.3,6.8):circle(x,0,r)
    line((0,0),(length,0),"CENTER")
    for i,x in enumerate(range(22,79,7)):
        circle(x,(-1)**i*11,2)
    for x in (17,19,81,83):line((x,-13),(x,13))
    for s,e,r in [(19,47,3),(47,99,7)]:
        for sign in (-1,1):line((s,sign*r),(e,sign*r))
    dim=add("DIMENSION",dimension_type="aligned",label_override="12W*<>L*15W",
            extension_points_xy=[placed((0,0)),placed((length,0))])
    dim["insert_path"]=[]
    return results


class EyeLinkTests(unittest.TestCase):
    def test_rotated_new_component_remeasures_source(self):
        rows=fixture()
        with patch("frame_eye_links.drawing_snapshot",return_value=(None,rows)):
            cards=eye_link_candidates(None,unit_info=dict(mm_per_unit=1))
            self.assertEqual([(x["eye_widths_mm"],x["eye_distance_mm"]) for x in cards],[([12,15],110)])
            item=resolve_eye_links(None,dict(origin_drawing_xy=(38,-66),drawing_unit_to_mm=1,x_sign=-1),[cards[0]["proposal"]])[0]
            self.assertAlmostEqual(item["eyes"][1]["xz"][0],-110*math.cos(.43))
            self.assertEqual(len(item["spring_stations"]),9)
            self.assertEqual(len(item["body_bands"]),2)
            with self.assertRaises(ValueError):resolve_eye_links(None,{"drawing_unit_to_mm":1},[dict(cards[0]["proposal"],insert="BAD")])

    def test_missing_end_reference_and_conflicting_dimension_do_not_register(self):
        for change in ("spurious_length","off_axis","hidden_center"):
            rows=fixture()
            if change=="spurious_length":rows[-1]["label_override"]="12W*130L*15W"
            elif change=="off_axis":rows[-1]["extension_points_xy"][1]=(0,0)
            else:rows[4]["effective_linetype"]="HIDDEN"
            with self.subTest(change=change),patch("frame_eye_links.drawing_snapshot",return_value=(None,rows)):
                self.assertFalse(eye_link_candidates(None,unit_info={"mm_per_unit":1}))

    def test_opposite_dimension_direction_retains_distinct_eyewidths(self):
        rows=fixture()
        rows[-1]["extension_points_xy"].reverse()
        rows[-1]["label_override"]="15W*<>L*12W"
        with patch("frame_eye_links.drawing_snapshot",return_value=(None,rows)):
            item=eye_link_candidates(None,unit_info={"mm_per_unit":1})[0]
            self.assertEqual(item["eye_widths_mm"],[12,15])
