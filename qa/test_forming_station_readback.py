"""Read a source-chosen crown back from real, independently constructed STEP files."""
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_forming_readback import measure_forming_station

try:
    import FreeCAD as App
    import Part
except ImportError:
    App=Part=None


@unittest.skipIf(App is None,"FreeCAD runtime required")
class FormingReadbackTests(unittest.TestCase):
    gauge=2.4
    radius=5.1
    rise=1.36
    length=23.
    x=3.25
    angle=24.

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name)

    def source(self,side):
        rotation=App.Rotation(App.Vector(0,1,0),self.angle)
        move=App.Vector(31,-13,42)
        normal=rotation.multVec(App.Vector(0,0,1))
        def option(x):
            ends=[move+rotation.multVec(App.Vector(x,y,0)) for y in (-self.length/2,self.length/2)]
            return {"ends_xyz":[[p.x,p.y,p.z] for p in ends],"width_mm":2*math.sqrt(self.rise*(2*self.radius-self.rise)),
                    "radius_mm":self.radius,"rise_mm":self.rise,"side":side}
        plate={"name":"Transfer plate","thickness_mm":self.gauge,"normal_xz":[normal.x,normal.z]}
        return plate,{"kind":"press_rib","id":"test","options":{"developed":option(self.x-4.),"section":option(self.x)}}

    def solid(self,label,side=1,shorten=0.,shift=0.,wrong_cap=False,kind="rib"):
        v=App.Vector; g=self.gauge; y=self.length/2-shorten; r=self.radius
        base=Part.makeBox(50,60,g,v(-25,-30,-g/2))
        x=self.x+shift
        # Compound a cylindrical middle and two spherical ends independently of
        # the production sweep. The actual tangent stations and core are known.
        z=side*(g/2+self.rise-r)
        a,b=v(x,-y,z),v(x,y,z)
        cutter=Part.makeCylinder(1.8,g+6,v(x,0,-g/2-3))
        if kind=="slot":
            base=base.cut(Part.makeBox(3.6,2*y,g+2,v(x-1.8,-y,-g/2-1)))
        elif kind!="flat":
            roof=Part.makeCylinder(r,2*y,a,v(0,1,0))
            if not wrong_cap:
                roof=roof.fuse(Part.makeSphere(r,a)).fuse(Part.makeSphere(r,b))
            z0=g/2-.04 if side>0 else -g/2-self.rise-.2
            roof=roof.common(Part.makeBox(50,60,self.rise+.24,v(-25,-30,z0)))
            if kind=="missing_backing":
                base=base.cut(cutter)
            base=base.fuse(roof)
            if kind=="pierced":
                base=base.cut(cutter)
        base=base.removeSplitter()
        base.rotate(v(0,0,0),v(0,1,0),self.angle);base.translate(v(31,-13,42))
        out=self.dir/(label+".step");base.exportStep(str(out))
        return Part.read(str(out))

    def check(self,shape,side=1,choice="section"):
        plate,entry=self.source(side)
        rows=measure_forming_station(shape,plate,entry,choice,7)
        return {r["field"].removeprefix("forming_7_"):r for r in rows}

    def test_both_directions_and_both_station_hypotheses(self):
        for side in (1,-1):
            s=self.solid("good"+str(side),side)
            rows=self.check(s,side)
            self.assertTrue(all(r["passed"] for r in rows.values()),rows)
            self.assertEqual(rows["plate_material"]["measured"],15)
            rows=self.check(s,side,"developed")
            self.assertFalse(rows["station_offset"]["passed"])
            alternate=self.solid("developed"+str(side),side,shift=-4.)
            self.assertTrue(all(r["passed"] for r in self.check(alternate,side,"developed").values()))

    def test_wrong_objects_cannot_pass(self):
        trials=[
            ("no_crown",{"kind":"flat"},"convex_radius"),
            ("slot",{"kind":"slot"},"plate_material"),
            ("partial",{"shorten":3.1},"straight_start"),
            ("no_caps",{"wrong_cap":True},"raised_material"),
            ("wrong_station",{"shift":1.8},"station_offset"),
            ("wrong_side",{"side":-1},"raised_material"),
            ("through",{"kind":"pierced"},"plate_material"),
            ("skin_without_backing",{"kind":"missing_backing"},"plate_material"),
        ]
        for label,kwargs,test in trials:
            with self.subTest(label=label):
                rows=self.check(self.solid(label,**kwargs))
                self.assertFalse(rows[test]["passed"],rows)
                if label=="skin_without_backing":
                    self.assertTrue(rows["raised_material"]["passed"],rows)
                    self.assertTrue(rows["convex_radius"]["passed"],rows)


if __name__=="__main__":
    unittest.main()
