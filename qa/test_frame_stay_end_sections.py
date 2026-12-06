"""Manufactured-style analytic stays drawn from independent, rotated 2D projections."""
import math
from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_stay_end_sections import infer_stay_ends


def fixture(angle=.27,span=72.,endwidth=7.5):
    u=np.array([math.cos(angle),math.sin(angle)]); n=np.array([-u[1],u[0]])
    end=np.array([25.,113.]);front=end+200*u; offset=np.array([333.,421.]); raw=[]
    def line(h,a,b,scope=(),axis=False):
        raw.append(dict(handle=h,type="LINE",start_xy=(a+offset).tolist(),end_xy=(b+offset).tolist(),
                        centerline=axis,scope=scope))
    line("axis",end,front,axis=True)
    line("side end",end-6*n,end+6*n)
    for sign in [-1,1]:line("side taper"+str(sign),end+sign*n*6,end+span*u+sign*n*10)
    line("side shoulder",end+span*u-n*10,end+span*u+n*10)
    o=end+120*n
    for sign in [-1,1]:
        def section(s,w):return [o+s*u+(sign*(69-s*.06)+k*w/2)*n for k in (-1,1)]
        a,b=section(0,endwidth);c,d=section(span,17)
        scope=(("assembly",0,0),("hand",0,sign))
        line(str(sign)+"cap",a,b,scope)
        line(str(sign)+"flankA",a,c,scope)
        line(str(sign)+"flankB",b,d,scope)
    view=dict(origin=(o+offset).tolist(),n=n.tolist(),l=u.tolist(),gap=135.,handles=["spacing"],scope=())
    member=dict(name="stay",role="seatstay",section="seatstay",path=[front.tolist(),end.tolist()],
                height_mm=20.,width_mm=17.,wall_mm=1.,handles=["axis"])
    side=dict(members=[member],origin_drawing_xy=offset.tolist(),x_sign=1)
    return side,raw,[view]


class PairedStayProfiles(unittest.TestCase):
    def test_dimensioned_round_taper_without_a_registered_transverse_station(self):
        side,raw,_=fixture(angle=.59,span=75.)
        start=np.asarray(side["members"][0]["path"][-1])+side["origin_drawing_xy"]
        label=start+35*np.array([math.cos(.59),math.sin(.59)])
        note=(12.,75.,label,"Taper",())
        result=infer_stay_ends(side,raw,[],[note])["seatstay"]
        self.assertEqual(result["basis"],"dimensioned_taper")
        self.assertIsNone(result["sides"]["positive"]["stations"][0]["lateral_mm"])
        self.assertEqual(result["sides"]["positive"]["stations"][0]["width_mm"],12.)
        self.assertIn("Taper",result["handles"])
        for invalid in ([(12.,72.,label,"T",())],[(10.,75.,label,"T",())],
                        [(12.,75.,label+250,"T",())],[(12.,75.,label,"T",(("aux",0,0),))],
                        [note,note]):
            self.assertFalse(infer_stay_ends(side,raw,[],invalid))
        self.assertFalse(infer_stay_ends(side,[r for r in raw if r["handle"]!="side shoulder"],[],[note]))

    def test_different_shoulders_tips_and_orientations(self):
        for angle,span,width in ((.31,81.,7.8),(-.63,66.,10.35)):
            side,raw,views=fixture(angle,span,width)
            f=infer_stay_ends(side,raw,views)["seatstay"]
            self.assertAlmostEqual(f["shoulder_distance_mm"],span)
            for hand in ["positive","negative"]:
                stations=f["sides"][hand]["stations"]
                self.assertEqual(stations[0],dict(distance_mm=0.,height_mm=12.,width_mm=width,lateral_mm=69.))
                self.assertEqual(stations[-1]["height_mm"],20.)
            self.assertNotIn("placement_conflict",f)

    def test_reversed_member_order_preserves_the_drawn_cap(self):
        side,raw,views=fixture()
        side["landmarks"]={"rear_axle":[17.,111.]}
        side["members"][0]["path"].reverse()
        self.assertEqual(infer_stay_ends(side,raw,views)["seatstay"]["side_end_xz"],[25.,113.])

    def test_terminal_extension_must_be_revised(self):
        side,raw,views=fixture()
        side["members"][0]["path"].append([16.,100.])
        f=infer_stay_ends(side,raw,views)["seatstay"]
        self.assertEqual(f["side_end_xz"],[25.,113.])
        self.assertGreater(f["placement_conflict"]["error_mm"],10.)
        self.assertEqual(f["placement_conflict"]["side_cap_handle"],"side end")
        side["members"][0]["handles"]=[]  # A point-authored route can bypass a centreline reference.
        self.assertIn("placement_conflict",infer_stay_ends(side,raw,views)["seatstay"])

    def test_missing_edge_wrong_assembly_and_ambiguous_view(self):
        side,raw,views=fixture()
        for absent in ["side shoulder","1cap","-1flankB"]:
            self.assertFalse(infer_stay_ends(side,[r for r in raw if r["handle"]!=absent],views))
        self.assertFalse(infer_stay_ends(side,raw,views*2))
        for r in raw:
            if r["scope"] and r["handle"].startswith("-1"):
                r["scope"]=(("other",0,0),r["scope"][-1])
        self.assertFalse(infer_stay_ends(side,raw,views))


if __name__=="__main__":
    unittest.main()

