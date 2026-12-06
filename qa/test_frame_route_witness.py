"""Source curves distinguish an exact two-terminal tube from an interpolated shortcut."""
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from frame_agent_plan import _arc3, resolve_model_plan
from frame_route_witness import RouteWitness
from qa.test_frame_agent_plan import _draw, _proposal


def line(handle, a, b, layer="CENTER"):
    return dict(type="LINE", handle=handle, effective_linetype="CONTINUOUS", effective_layer=layer,
                start_xy=a, end_xy=b, bounds_xy=[min(a[0],b[0]), min(a[1],b[1]), max(a[0],b[0]), max(a[1],b[1])])


def rounded_corner():
    # A horizontal tangent, a native quarter-circle and a vertical tangent.
    arc = dict(line("B2",(312,0),(355,43)), type="ARC", start_parameter_rad=1.5*math.pi,
               sweep_rad=math.pi/2, center_xy=[312,43], cos_axis_xy=[43,0], sin_axis_xy=[0,43])
    return [line("B1",(0,0),(312,0)), arc, line("B3",(355,43),(355,160))]


class Reference:
    scale=1.
    bounds=None

    def row(self, ref):
        return {}


def submitted(points,kind="arc3"):
    refs=[{"handle":str(i),"point":"start"} for i in range(len(points))]
    spec={"name":"Beam","segments":[dict(kind=kind,points=refs)]}
    path=list(map(np.asarray,points))
    path=_arc3(path)[0] if kind=="arc3" else path
    return spec,[path]


class NativeRouteTests(unittest.TestCase):
    def check(self,rows,proposal):
        with patch("frame_route_witness.drawing_snapshot",return_value=({"complete_scan":True},rows)):
            witness=RouteWitness(None,Reference(),np.zeros(2),1)
            witness.check(*proposal)

    def test_fitted_arc_hits_three_native_points_and_misses_the_rest(self):
        corners=rounded_corner()
        middle=[312+43/math.sqrt(2),43-43/math.sqrt(2)]
        for points in ([(0,0),middle,(355,160)],[(355,160),middle,(0,0)]):
            with self.assertRaisesRegex(ValueError,"B1;B2;B3"):
                self.check(corners,submitted(points))
        with self.assertRaisesRegex(ValueError,"沿程"):
            self.check(corners,submitted([(0,0),(355,160)],"points"))
        left, one = submitted([(0,0),middle],"points")
        right, two = submitted([middle,(355,160)],"points")
        with self.assertRaisesRegex(ValueError,"沿程"):
            self.check(corners,({"name":"two fits","segments":left["segments"]+right["segments"]},one+two))

    def test_true_arc_or_line_is_allowed(self):
        arc=rounded_corner()[1]
        self.check([arc],submitted([(355,43),(312+43/math.sqrt(2),43-43/math.sqrt(2)),(312,0)]))
        a,b,c=(5,25),(105,25),(205,25)
        self.check([line("E1",a,b),line("E2",b,c)],submitted([a,c],"points"))

    def test_other_instances_hidden_or_ambiguous_axes_do_not_block(self):
        corners=rounded_corner()
        chord=submitted([(0,0),(355,160)],"points")
        other_instance=[dict(r,insert_path=[{"handle":"73","row":0,"column":0}]) for r in corners]
        self.check(other_instance,chord)
        self.check([dict(r,effective_layer="OUTLINES") for r in corners],chord)
        self.check(corners+[line("EE",(0,0),(355,160),"CENTER_2")],chord)
        # The seam of the remaining source route branches, so it cannot dictate the fit.
        self.check(corners+[line("ED",(312,0),(301,8))],chord)

    def test_real_plan_submission_reports_drawn_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"corner.dxf"
            _draw(path)
            entities=("0\nLINE\n5\nB1\n8\nCENTER\n10\n0\n20\n0\n11\n312\n21\n0\n"
                      "0\nARC\n5\nB2\n8\nCENTER\n10\n312\n20\n43\n40\n43\n50\n270\n51\n360\n"
                      "0\nLINE\n5\nB3\n8\nCENTER\n10\n355\n20\n43\n11\n355\n21\n160\n")
            path.write_text(path.read_text("ascii").replace("0\nENDSEC\n0\nEOF",entities+"0\nENDSEC\n0\nEOF"),"ascii")
            plan=_proposal()
            plan["members"][1]["segments"][0]["points"][1]={"handle":"B2","point":"mid"}
            with self.assertRaisesRegex(ValueError,"B1;B2;B3"):
                resolve_model_plan(path,plan)


if __name__=="__main__":
    unittest.main()
