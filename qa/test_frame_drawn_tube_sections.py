"""Synthetic section controls, including same-width, same-height false positives after STEP export."""
import copy
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import FreeCAD as App
import Part

from frame_drawn_tube_sections import resolve_drawn_sections, tube_section_candidates
from frame_drawn_tube_sections_cad import audit_drawn_sections, make_drawn_tube
from frame_new_kernel import tube_body


def drawing(path,angle=0,missing_edge=False,reverse_entities=False,caption_text="Section K",with_side=False):
    """Original asymmetric key-shaped tube, translated and optionally drawn at an oblique angle."""
    c,s=math.cos(angle),math.sin(angle)
    def place(p):
        x,y=p
        return (139+c*x-s*y,-33+s*x+c*y)
    pts=[(-13.8,-7.7),(5.2,-7.7),(13.8,-2.3),(9.6,7.7),(-8.4,7.7),(-13.8,4.5)]
    pairs=list(zip(pts,pts[1:]+pts[:1]))
    if missing_edge:pairs=pairs[:-1]
    if reverse_entities:pairs=[(b,a) for a,b in reversed(pairs)]
    tags=[(0,"SECTION"),(2,"HEADER"),(9,"$INSUNITS"),(70,4),(0,"ENDSEC"),(0,"SECTION"),(2,"ENTITIES")]
    count=0
    def entity(kind,geometry):
        nonlocal count
        count+=1
        handle=format(32+count,"X")
        tags.extend([(0,kind),(5,handle),(8,"0"),*geometry])
        return handle
    def line(a,b):
        x,y=place(a);xx,yy=place(b)
        return entity("LINE",[(10,x),(20,y),(11,xx),(21,yy)])
    def caption(name,at):
        x,y=place(at)
        return entity("TEXT",[(10,x),(20,y),(40,2),(1,name)])
    outline=[line(a,b) for a,b in pairs]
    width_axis=line((-3,0),(3,0))
    cap=caption(caption_text,(0,12))
    wrong=caption("D/T",(0,13))
    if with_side:
        a,b=(-70.,3.),(90.,67.)
        length=math.dist(a,b)
        for sign in (-1,1):
            dx,dz=sign*(a[1]-b[1])*7.7/length,sign*(b[0]-a[0])*7.7/length
            entity("LINE",[(10,a[0]+dx),(20,a[1]+dz),(11,b[0]+dx),(21,b[1]+dz)])
    tags.extend([(0,"ENDSEC"),(0,"EOF")])
    path.write_text("".join(f"{code}\n{value}\n" for code,value in tags),encoding="ascii")
    member=dict(role="main",name="Test rail",section="top",path=[[-70.,3.],[90.,67.]],
                width_mm=27.6,height_mm=15.4,wall_mm=1.1)
    side=dict(members=[member],drawing_unit_to_mm=1.,origin_drawing_xy=[0.,0.],
              x_sign=1,z_sign=1,lateral_axis="positive_y_rider_left")
    selection=dict(member="member-1",outline=outline[2:]+outline[:2],label=cap,section_up="as_drawn",
                   reason="Section K and the rail dimensions identify this installed profile.",
                   paper_right="rider_left")
    if angle:selection["width_axis"]=width_axis
    return side,selection,wrong


class DrawnSectionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)

    def test_source_to_step_and_false_controls(self):
        path=self.folder/"section.dxf"
        side,selection,wrong=drawing(path,reverse_entities=True)
        cards=tube_section_candidates(path,side)["items"]
        self.assertEqual(len(cards),1)
        self.assertEqual(cards[0]["proposal"]["label"],selection["label"])
        self.assertTrue(all("occurrence" in r for r in cards[0]["source_refs"]))
        spec,=resolve_drawn_sections(path,side,[selection])
        axis=[App.Vector(x,0,z) for x,z in spec["path_xz"]]
        body,outer=make_drawn_tube(axis,spec,spec["wall_mm"])
        def status(shape,proposal=selection):
            step=self.folder/"roundtrip.step"
            shape.exportStep(str(step))
            imported=SimpleNamespace(Label="arbitrary imported component",Shape=Part.read(str(step)))
            row,=audit_drawn_sections(path,side,[proposal],[imported])
            return row
        nominal=status(body)
        self.assertEqual(nominal["status"],"matched",nominal)
        self.assertTrue(all(x["passed"] for x in nominal["measured"]["checks"]))
        self.assertEqual(status(outer)["status"],"mismatch")
        ellipse,_=tube_body(axis,27.6,15.4,1.1,False)
        error=status(ellipse)
        self.assertEqual(error["status"],"mismatch")
        self.assertGreater(max(x["measured"] for x in error["measured"]["checks"] if x["unit"]=="mm"),1.)
        self.assertEqual(status(body,dict(selection,paper_right="rider_right"))["status"],"mismatch")
        self.assertEqual(status(body,dict(selection,section_up="flipped"))["status"],"mismatch")
        with self.assertRaises(ValueError):
            resolve_drawn_sections(path,side,[dict(selection,label=wrong)])
        self.assertEqual(resolve_drawn_sections(path,side,[]),[])

    def test_rotated_and_missing_edges(self):
        path=self.folder/"rotated.dxf"
        side,selected,_=drawing(path,angle=.59)
        spec,=resolve_drawn_sections(path,side,[selected])
        self.assertAlmostEqual(spec["width_mm"],27.6,places=5)
        self.assertAlmostEqual(spec["height_mm"],15.4,places=5)
        unregistered=dict(selected)
        del unregistered["width_axis"]
        with self.assertRaises(ValueError):resolve_drawn_sections(path,side,[unregistered])
        for invalid in (selected["outline"][:-1],selected["outline"]*2):
            with self.subTest(outline=invalid):
                with self.assertRaises(ValueError):resolve_drawn_sections(path,side,[dict(selected,outline=invalid)])
        curved=copy.deepcopy(side)
        curved["members"][0]["path"].insert(1,[5.,48.])
        with self.assertRaises(ValueError):resolve_drawn_sections(path,curved,[selected])
        curved["members"][0]["path"]=side["members"][0]["path"]
        curved["members"][0]["wall_mm"]=8.
        with self.assertRaises(ValueError):resolve_drawn_sections(path,curved,[selected])
        del curved["members"][0]["wall_mm"]
        with self.assertRaises(ValueError):resolve_drawn_sections(path,curved,[selected])
        estimated,=resolve_drawn_sections(path,curved,[selected],{"sections":{"top":{"wall":{"value":1.3}}}})
        self.assertEqual(estimated["wall_mm"],1.3)
        self.assertIn("1.3",estimated["assumptions"][-1])
        unclosed=self.folder/"open.dxf"
        open_side,open_selection,_=drawing(unclosed,missing_edge=True)
        self.assertFalse(tube_section_candidates(unclosed,open_side)["items"])
        with self.assertRaises(ValueError):resolve_drawn_sections(unclosed,open_side,[open_selection])

    def test_reselect_finished_section_requires_independent_evidence(self):
        dxf=self.folder/"new_keyed_section.dxf"
        side,_,_=drawing(dxf,caption_text="Test rail",with_side=True)
        member=side["members"][0]
        member.update(width_mm=21.3,height_mm=21.3,profile_evidence={"stock_text":{"handle":"FF"}})
        card,=tube_section_candidates(dxf,side)["items"]
        self.assertEqual(card["status"],"draft_conflict")
        self.assertEqual(len(card["corroborating_side_walls"]),2)
        self.assertEqual(card["draft_section_mm"],[21.3,21.3])
        proposed=card["proposal"]
        spec,=resolve_drawn_sections(dxf,side,[proposed])
        self.assertAlmostEqual(spec["width_mm"],27.6,places=5)
        self.assertAlmostEqual(spec["height_mm"],15.4,places=5)
        with self.assertRaises(ValueError):
            resolve_drawn_sections(dxf,side,[dict(proposed,use_finished_outline=False)])
        member["profile_evidence"]["height_ref"]={"handle":"EE"}
        with self.assertRaises(ValueError):resolve_drawn_sections(dxf,side,[proposed])
        self.assertFalse(tube_section_candidates(dxf,side)["items"][0]["proposal"].get("use_finished_outline"))
        member["profile_evidence"].pop("height_ref")
        other=self.folder/"unconfirmed.dxf"
        _,same,_=drawing(other,caption_text="Test rail",with_side=False)
        self.assertFalse(tube_section_candidates(other,side)["items"])
        with self.assertRaises(ValueError):
            resolve_drawn_sections(other,side,[dict(same,use_finished_outline=True)])

    def test_handedness_of_legacy_and_current_frames(self):
        dxf=self.folder/"handed_section.dxf"
        side,proposal,_=drawing(dxf)
        a,b=[App.Vector(x,0,z) for x,z in side["members"][0]["path"]]
        direction=(b-a)/(b-a).Length
        up=direction.cross(App.Vector(0,1,0))
        center=(a+b)*.5+up*4.
        left_probe=center+App.Vector(0,12.5,0)
        right_probe=center-App.Vector(0,12.5,0)
        for framed,current in ((side,True),({k:v for k,v in side.items() if k!="lateral_axis"},False)):
            for paper_right in ("rider_left","rider_right"):
                spec,=resolve_drawn_sections(dxf,framed,[dict(proposal,paper_right=paper_right)])
                _,outer=make_drawn_tube([a,b],spec,spec["wall_mm"])
                expect_plus=current!=(paper_right=="rider_left")
                self.assertEqual(outer.isInside(left_probe,1e-6,False),expect_plus)
                self.assertEqual(outer.isInside(right_probe,1e-6,False),not expect_plus)


if __name__=="__main__":
    unittest.main()
