"""Held-out analytic guide drawings, generated without an existing frame or block library."""
import copy
import math
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_stepped_guides import infer_stepped_guides


def drawing(scale, angle, reverse=False, *, dimensions=None, origin_xy=(-95,26), section_tag="T/T"):
    rows=[]; labels=[]
    def vec(x,y):
        return np.array([x,y],dtype=float)
    def line(a,b):
        rows.append(dict(kind=b"LINE",a=a,b=b,handle=str(len(rows)),parents=[]))
    def arc(center,u,v,start,sweep,kind=b"ARC"):
        def at(t):return center+u*math.cos(t)+v*math.sin(t)
        rows.append(dict(kind=kind,center=center,u=u,v=v,start=start,sweep=sweep,
                         a=at(start),b=at(start+sweep),handle=str(len(rows)),parents=[]))
    outer,small,slot=scale*5,scale*1.8,scale*1.4
    depth,rc,bend=scale*7,scale*4,.85
    length=depth+rc*math.sin(bend); tip=outer-rc*(1-math.cos(bend))
    axis=vec(math.cos(angle), math.sin(angle)); normal=vec(-axis[1],axis[0]); origin=vec(*origin_xy)
    h,w=dimensions or (scale*24,scale*33)
    member=dict(name="arbitrary",role="main",section="top",height_mm=h,width_mm=w,
                path=[(origin-axis*90*scale).tolist(),(origin+axis*90*scale).tolist()])
    side=dict(members=[member],x_sign=1,lateral_axis="positive_y_rider_left")
    for k,station in enumerate((-43*scale,61*scale)):
        axial=axis*(-1 if (k==0)==reverse else 1)
        rear=origin+axis*station-normal*h/2-axial*length/2
        def pt(t,r):return rear+axial*t+normal*r
        line(pt(0,-outer),pt(0,outer)); line(pt(length,-tip),pt(length,tip));line(pt(depth,-tip),pt(depth,tip))
        for sign in (-1,1):
            line(pt(0,sign*outer),pt(depth,sign*outer))
            line(pt(0,sign*tip),pt(depth,sign*tip))
            line(pt(depth,sign*small),pt(length,sign*small))
            arc(pt(depth,sign*(outer-rc)),sign*normal*rc,axial*rc,0,bend)
    tube=vec(210,85)*scale
    arc(tube,vec(w/2,0),vec(0,h/2),0,math.tau,b"ELLIPSE")
    labels.append((section_tag,tube+vec(0,h),"label"))
    ec=tube-vec(0,h/2+outer); outward=vec(0,-1); transverse=vec(1,0)
    def end(r):
        half=math.asin(slot/(2*r))
        arc(ec,outward*r,transverse*r,half,math.tau-2*half)
        return rows[-1]
    inner=end(small); end(tip); rim=end(outer)
    line(inner["a"],rim["a"]);line(inner["b"],rim["b"])
    return rows,labels,side,length,slot


class CrossViewGuideTest(unittest.TestCase):
    def test_unseen_sizes_reversed_axis_and_exploded_duplicate_stations(self):
        for scale,angle,inverted in ((.8,.28,False),(1.7,-.43,True)):
            rows,labels,side,length,slot=drawing(scale,angle,inverted)
            fits,missing=infer_stepped_guides(rows,labels,side)
            self.assertEqual((len(fits),len(missing)),(2,0))
            self.assertEqual(sorted(f["stepped_profile"]["axial_sign"] for f in fits),[-1,1])
            self.assertNotEqual(fits[0]["side_center_xz"],fits[1]["side_center_xz"])
            for f in fits:
                self.assertAlmostEqual(f["length_mm"],length,places=4)
                self.assertAlmostEqual(f["stepped_profile"]["slot_width_mm"],slot,places=4)
                self.assertFalse(f["lateral_sign_confirmed"])

    def test_missing_flank_and_ambiguous_cross_view_preserve_unresolved_stations(self):
        rows,labels,side,*_=drawing(1.,.17)
        fits,pending=infer_stepped_guides(rows[:-1],labels,side)
        self.assertFalse(fits);self.assertEqual(len(pending),2)
        other=copy.deepcopy(rows[-6:])
        delta=np.array([280.,-40.])
        for row in other:
            row["handle"]="aux"+row["handle"]
            for field in ("a","b","center"):
                if field in row:row[field]=row[field]+delta
        (tag,pos,handle),=labels
        fits,pending=infer_stepped_guides(rows+other,labels+[(tag,pos+delta,"extra")],side)
        self.assertFalse(fits);self.assertEqual(len(pending),2)

    def test_reversed_shoulder_does_not_share_the_slot_opening(self):
        rows,labels,side,*_=drawing(1.,.17)
        middle=rows[-4]
        middle["u"]=-middle["u"];middle["v"]=-middle["v"]
        for key in ("a","b"):
            middle[key]=2*middle["center"]-middle[key]
        fits,pending=infer_stepped_guides(rows,labels,side)
        self.assertFalse(fits);self.assertEqual(len(pending),2)

    def test_foreign_insert_array_and_other_sheet_side_are_not_registered(self):
        rows,labels,side,*_=drawing(1.,.17)
        for row in rows[:-6]:
            row["placement"]=(("outer",0,0),("side",0,0))
        for row in rows[-6:]:
            row["placement"]=(("outer",1,0),("detail",0,0))
        fits,pending=infer_stepped_guides(rows,labels,side)
        self.assertFalse(fits);self.assertEqual(len(pending),2)
        for row in rows:
            row.pop("placement")
        side.update(origin_drawing_xy=[0,0],evidence={"view_bounds":[100,50,350,250]})
        fits,pending=infer_stepped_guides(rows,labels,side)
        self.assertFalse(fits);self.assertEqual(len(pending),2)

    def test_reopened_slotted_solid_and_plain_sleeve_control(self):
        try:
            import FreeCAD as App
            import Part
            from frame_stepped_guides_cad import stepped_shape,stepped_measurements
        except ImportError:
            self.skipTest("FreeCAD Python is required for STEP inspection")
        import tempfile
        rows,labels,side,*_=drawing(1.3,.35)
        fits,_=infer_stepped_guides(rows,labels,side)
        item=fits[0]; axis=App.Vector(1,0,0);lat=App.Vector(0,1,0);n=App.Vector(0,0,1)
        shape=stepped_shape(App.Vector(),axis,lat,n,item)
        with tempfile.TemporaryDirectory() as tmp:
            target=str(Path(tmp)/"unknown.step")
            shape.exportStep(target); measured=stepped_measurements(Part.read(target),axis,lat,n,item)
        self.assertTrue(all(x["passed"] for x in measured),measured)
        solid=Part.makeCylinder(item["od_mm"]/2,item["length_mm"],App.Vector(),axis)
        plain=solid.cut(Part.makeCylinder(item["id_mm"]/2,item["length_mm"],App.Vector(),axis))
        failed={x["field"] for x in stepped_measurements(plain,axis,lat,n,item) if not x["passed"]}
        self.assertTrue({"counterbore diameter","outward opening","slot width"}<=failed)
        backwards=copy.deepcopy(item)
        backwards["stepped_profile"]["slot_outward"]=[-v for v in item["stepped_profile"]["slot_outward"]]
        wrong_side={x["field"] for x in stepped_measurements(shape,axis,lat,n,backwards) if not x["passed"]}
        self.assertIn("outward opening",wrong_side)


if __name__=="__main__":
    unittest.main()

