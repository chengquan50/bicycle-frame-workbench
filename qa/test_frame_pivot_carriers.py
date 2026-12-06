"""Rotated two-view registration and a mismatched bore datum on a self-authored compact carrier."""
import math
import unittest
from unittest.mock import patch

from frame_pivot_carriers import pivot_carrier_candidates,resolve_pivot_carriers


def fixture(drop_shoulder=False):
    rows=[]
    def transform(p,origin,theta):
        x,y=p
        c,s=math.cos(theta),math.sin(theta)
        return [origin[0]+x*c-y*s, origin[1]+x*s+y*c]
    def xy(point,side):
        return transform(point,(110,23) if side else (-53,78),.79 if side else -.37)
    def add(kind,branch,**kw):
        handle=f"{len(rows)+2000:X}"
        row=dict(handle=handle,type=kind,insert_path=[dict(handle=k,row=0,column=0) for k in branch],**kw)
        rows.append(row);return row
    def line(p,q,branch,style="CONTINUOUS"):
        side=branch[0]=="C10"
        return add("LINE",branch,effective_linetype=style,start_xy=xy(p,side),end_xy=xy(q,side))
    def circle(p,r):
        return add("CIRCLE",["C10"],center_xy=xy(p,True),cos_axis_xy=[r,0],sin_axis_xy=[0,r],effective_linetype="CONTINUOUS")
    def width(s,w):
        return add("DIMENSION",[],dimension_type="aligned",extension_points_xy=[xy((s,-w/2),False),xy((s,w/2),False)])
    # Solid plate is deliberately rectangular here; either native arcs or lines may form its loop.
    ring=[(-12,-10),(34,-10),(34,10),(-12,10),(-12,-10)]
    for a,b in zip(ring,ring[1:]):line(a,b,["C10"])
    length=25
    line((0,0),(length,0),["C10"],"CENTER")
    for x,radii in ((0,(5,7)),(length,(2,3.2))):
        for r in radii:circle((x,0),r)
    b=["D10","D11"]; tube=["D10","D12"]
    line((0,0),(length,0),b,"CENTER")
    for x in (0,length):line((x,-12),(x,12),b,"CENTER")
    def pair(x,r,y0,y1,branch,style="CONTINUOUS"):
        for sign in (-1,1):line((x+sign*r,y0),(x+sign*r,y1),branch,style)
    pair(0,7,-15,15,b);pair(0,5,-15,15,b,"DASHED")
    pair(length,5,-8,8,tube);pair(length,4,-8,8,tube,"DASHED")
    for sign,key in ((-1,"D13"),(1,"D14")):
        ys=lambda a,c:(a*sign,c*sign)
        child=["D10",key]
        pair(length,4,*ys(3,8),child)
        pair(length,5,*ys(8,9.5),child)
        pair(length,2,*ys(3,9.5),child,"DASHED")
        pair(length,2,*ys(9.5,11.3),b,"DASHED")
        if not drop_shoulder or sign==-1:
            pair(length,3.2,*ys(11.3,12.4),b,"DASHED")
    width(7,30);width(length+5,16);width(length+5,19)
    return rows


class PivotTests(unittest.TestCase):
    def test_cross_view_recover_piece_layers_and_bores(self):
        with patch("frame_pivot_carriers.drawing_snapshot",return_value=(None,fixture())):
            cards=pivot_carrier_candidates(None,unit_info={"mm_per_unit":1})
            self.assertEqual(len(cards),1)
            self.assertEqual(cards[0]["sleeve_dimensions_mm"],[10,8,16])
            self.assertEqual(cards[0]["center_distance_mm"],25)
            item=resolve_pivot_carriers(None,dict(drawing_unit_to_mm=1,origin_drawing_xy=(110,23)),[cards[0]["proposal"]])[0]
            self.assertAlmostEqual(item["plates"][0]["end"]-item["plates"][0]["shoulder"],1.1)
            self.assertAlmostEqual(item["bushes"][0]["flange_start"]-item["bushes"][0]["shaft_start"],5)
            with self.assertRaises(ValueError):resolve_pivot_carriers(None,dict(drawing_unit_to_mm=1,origin_drawing_xy=(110,20)),[cards[0]["proposal"]])

    def test_missing_opposite_hand_recess_and_missing_unit_are_unresolved(self):
        with patch("frame_pivot_carriers.drawing_snapshot",return_value=(None,fixture(True))):
            self.assertFalse(pivot_carrier_candidates(None,unit_info={"mm_per_unit":1}))
            self.assertFalse(pivot_carrier_candidates(None))

    def test_tube_at_pivot_cannot_fill_the_reopened_bore(self):
        try:
            import FreeCAD as App
            import Part
        except ImportError:
            self.skipTest("FreeCAD is required for solid intersection measurements")
        from frame_pivot_carriers_cad import make_carrier,carrier_receivers,measure_carrier_interfaces
        with patch("frame_pivot_carriers.drawing_snapshot",return_value=(None,fixture())):
            side=dict(drawing_unit_to_mm=1,origin_drawing_xy=(110,23),members=[dict(name="test",role="main")])
            proposal=pivot_carrier_candidates(None,side)[0]["proposal"]
            item=resolve_pivot_carriers(None,side,[proposal])[0]
        x,z=item["target_xz"]
        tube=Part.makeCylinder(2,30,App.Vector(x,0,z),App.Vector(1,0,0))
        parts=make_carrier(item)
        plan=dict(side=side,sections={"values":{"bb_id":10}})
        def checks(shape):
            return measure_carrier_interfaces({"01 test":shape},parts,plan,item,1)
        self.assertTrue(any(not row["passed"] and row["field"].endswith("pivot_bore") for row in checks(tube)))
        for cut in carrier_receivers(item):
            tube=tube.cut(cut)
        self.assertTrue(all(row["passed"] for row in checks(tube)))
