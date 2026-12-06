"""Source-first bore detection on inclined trimmed tubes. Every geometric verdict reopens STEP."""
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

import FreeCAD as App
import Import
import Part
from frame_drawing_drills import drill_candidates,resolve_drills
from frame_drawing_drills_cad import apply_drill
from frame_projection_holes import audit_projection_holes


class ProjectedBores(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)

    def fixture(self,angle=1.13,scale=1.,extra=None):
        origin=(70.,-95.)
        dx,dz=math.cos(angle),math.sin(angle)
        def paper(u,v):
            return [origin[0]+(u*dx-v*dz)/scale,origin[1]+(u*dz+v*dx)/scale]
        def xy(code,p):
            return [(code,p[0]),(code+10,p[1])]
        tags=[]
        def add(kind,uid,rows,style="Continuous"):
            tags.extend([(0,kind),(5,uid),(8,"GEOMETRY"),(6,style),*rows])
        add("LINE","30",xy(10,paper(0,0))+xy(11,paper(112,0)),"CENTER")
        add("LINE","31",xy(10,paper(112,15))+xy(11,paper(112,-15)))
        add("CIRCLE","32",xy(10,paper(44,0))+[(40,2.35/scale)])
        if extra!="no_thread_symbol":
            add("ARC","33",xy(10,paper(44,0))+[(40,3/scale),(50,40),(51,310)])
        add("DIMENSION","34",[(70,3),(42,6/scale),(1,"M6")]+xy(10,paper(44,3+(.5 if extra=="separate_note" else 0))))
        add("DIMENSION","35",[(70,1),(42,44/scale),(1,"<>")]+xy(10,paper(0,9))+
            xy(13,paper(44,0))+xy(14,paper(0,1 if extra=="unbound_station" else 0)))
        if extra=="competing_radius":
            add("CIRCLE","36",xy(10,paper(44,0))+[(40,1.8/scale)])
        path=self.folder/(f"sheet-{angle}-{scale}-{extra}.dxf")
        body="\n".join(str(v) for row in tags for v in row)
        path.write_text("0\nSECTION\n2\nENTITIES\n"+body+"\n0\nENDSEC\n0\nEOF\n","ascii")
        side={"x_sign":1,"z_sign":1,"origin_drawing_xy":origin,"drawing_unit_to_mm":scale,
              "lateral_axis":"positive_y_rider_left","landmarks":{"seat_bottom":[0,0],"seat_top":[112*dx,112*dz]},
              "evidence":{"landmark_refs":{"seat_bottom":{"handle":"30","point":"start"},
                                           "seat_top":{"handle":"31","point":"mid"}}}}
        sections={"values":{"seat_od":30.,"seat_wall":1.8}}
        return path,side,sections

    def reopened(self,data,case):
        dxf,side,sections=data
        tip=App.Vector(side["landmarks"]["seat_top"][0],0,side["landmarks"]["seat_top"][1])
        axis=tip/tip.Length; center=axis*44.; y=App.Vector(0,1,0); origin=App.Vector()
        tube=Part.makeCylinder(15,112,origin,axis).cut(Part.makeCylinder(13.2,112,origin,axis))
        if case=="selected_wall":
            candidate,=drill_candidates(*data)
            spec,=resolve_drills(*data,[dict(candidate["proposal"],entry_face="rider_right",
                                         wall_scope="entry_wall_to_lumen",reason="Fixture assumes entry on the right.")])
            tube=apply_drill(tube,spec)
        elif case=="blind":
            tube=tube.cut(Part.makeCylinder(2.35,1.4,center+15.2*y,-y))
        target=self.folder/(case+".step")
        doc=App.newDocument()
        try:
            o=doc.addObject("Part::Feature","UnrelatedLabel")
            o.Shape=tube
            if case=="overlap":
                p=doc.addObject("Part::Feature","DifferentComponent")
                p.Shape=Part.makeCylinder(5,3,center+18*y,y)
            Import.export(doc.Objects,str(target))
        finally:
            App.closeDocument(doc.Name)
        doc=App.newDocument()
        try:
            Import.insert(str(target),doc.Name)
            checks=audit_projection_holes(dxf,side,sections,[o for o in doc.Objects if o.TypeId=="Part::Feature"])
            return checks
        finally:
            App.closeDocument(doc.Name)

    def test_source_drives_missing_and_repaired_host_without_relying_on_the_model_name(self):
        for angle,scale in ((1.13,1.),(-.84,25.4)):
            with self.subTest(angle=angle,scale=scale):
                data=self.fixture(angle,scale)
                missing,=self.reopened(data,"blank")
                fixed,=self.reopened(data,"selected_wall")
                self.assertEqual(missing["status"],"missing")
                self.assertEqual(fixed["status"],"matched")
                self.assertAlmostEqual(fixed["expected"]["nominal_thread_mm"],6.,places=4)
                self.assertAlmostEqual(fixed["expected"]["bore_mm"],4.7,places=4)
                self.assertEqual(fixed["measured"]["entry_sides_open_to_lumen"],["negative_y"])
                self.assertAlmostEqual(missing["measured"]["crossed_material_mm"]["positive_y"][0],1.8)

    def test_unregistered_or_ambiguous_symbols_are_not_accepted_as_holes(self):
        for damage in ("separate_note","unbound_station","competing_radius","no_thread_symbol"):
            with self.subTest(damage=damage):
                self.assertEqual(drill_candidates(*self.fixture(extra=damage)),[])
        tentative,=self.reopened(self.fixture(extra="competing_radius"),"blank")
        self.assertEqual(tentative["status"],"unresolved")
        self.assertEqual(len(tentative["expected"]["possible_pilot_diameters_mm"]),2)
        data=self.fixture()
        data[1]["evidence"].update(revision="R9",revision_text="A5",view_bounds=[0,-300,300,250])
        self.assertEqual(drill_candidates(*data),[])

    def test_blind_cut_and_occluding_object_cannot_pass_as_an_open_pilot(self):
        data=self.fixture()
        blind,=self.reopened(data,"blind")
        overlap,=self.reopened(data,"overlap")
        self.assertNotEqual(blind["status"],"matched")
        self.assertEqual(overlap["status"],"unresolved")
        self.assertIn("DifferentComponent",overlap["measured"]["other_components_on_view_ray"])
