"""Exercise STEP section checks with a new straight tube and deliberately shifted geometry."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_member_readback import audit_member_sections, FinishedTubeEnds


class MemberReadback(unittest.TestCase):
    def test_explicit_partial_reports_separate_step_groups_but_still_enforces_measurements(self):
        import hashlib
        import json
        import FreeCAD as App, Import, Part
        from frame_new_kernel import verify
        V=App.Vector
        def tube(point,axis,length,diameter,wall):
            return Part.makeCylinder(diameter/2,length,point,axis).cut(
                Part.makeCylinder(diameter/2-wall,length,point,axis))
        params=dict(head_length=18.,head_od=10.,head_id=8.,bb_width=20.,bb_od=12.,
                    bb_id=8.,rear_spacing=26.,dropout_thickness=3.,seat_od=8.,seat_wall=1.)
        landmarks=dict(bb=[0.,0.],head_bottom=[45.,0.],head_top=[45.,18.],
                       seat_bottom=[20.,0.],seat_top=[20.,12.])
        shapes={"Head tube":tube(V(45,0,0),V(0,0,1),18,10,1),
                "Seat tube":tube(V(20,0,0),V(0,0,1),12,8,1),
                "Bottom bracket":tube(V(0,-10,0),V(0,1,0),20,12,2),
                "Dropout L":Part.makeBox(4,3,5,V(30,13,0)),
                "Dropout R":Part.makeBox(4,3,5,V(30,-16,0)),
                "Common fixture":Part.makeBox(54,36,1,V(-2,-18,-1))}
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            for detached in (False,True):
                parts=dict(shapes)
                if detached:parts["Separate fixture"]=Part.makeBox(2,2,2,V(80,0,0))
                doc=App.newDocument("PartialAssemblyFixture")
                try:
                    for label,shape in parts.items():
                        obj=doc.addObject("Part::Feature","Part")
                        obj.Label=label
                        obj.Shape=shape
                    Import.export(doc.Objects,str(folder/"frame.step"))
                finally:
                    App.closeDocument(doc.Name)
                digest=hashlib.sha256((folder/"frame.step").read_bytes()).hexdigest()
                # Reviewed and partial scopes both reopen the identical exported STEP bytes.
                for scope,pipeline,bad_size in (("reviewed","reviewed",False),("partial","reviewed",False),
                                                ("partial","partial",False),("partial","partial",True)):
                    with self.subTest(detached=detached,scope=scope,pipeline=pipeline,bad_size=bad_size):
                        decision=dict(provenance="model_submitted",build_scope=scope,workflow=dict(status=pipeline))
                        plan=dict(side=dict(landmarks=landmarks),sections={},model_decision=decision)
                        report=dict(drawing_plan=plan,preview_step_sha256=digest,parts=[{"name":n} for n in parts],
                                    kernel="fixture",step_readback={"bbox_mm":[]},construction_notes=[])
                        (folder/"validation.json").write_text(json.dumps(report),"utf8")
                        (folder/"parameters.json").write_text(json.dumps(dict(params,head_od=14. if bad_size else 10.)),"utf8")
                        result=verify(folder)
                        self.assertEqual(result["valid"],not bad_size and (not detached or scope==pipeline=="partial"))
                        self.assertEqual(result["step_sha256"],digest)
                        self.assertEqual(result["connected"],not detached)
                        self.assertEqual(result["assembly_status"],"incomplete_disconnected" if detached else "connected")
                        self.assertEqual(len(result["connected_sets"]),2 if detached else 1)
                        self.assertEqual(bool(result["closest_disconnections"]),detached)
                        if bad_size:
                            self.assertIn("head_od",[r["field"] for r in result["parameter_checks"] if not r["passed"]])

    def test_finished_end_faces_distinguish_tubes_from_a_span_across_air(self):
        # The upper end is cut obliquely. Both actual tubes and their gap use
        # completely different sizes and positions from the production drawing.
        rows=[]
        def line(h,a,b):
            rows.append(dict(handle=h,type="LINE",start_xy=a,end_xy=b,effective_layer="stock"))
        line("a",(0,-6),(0,6))
        line("a1",(0,-6),(-45,-6))
        line("a2",(0,6),(-45,6))
        line("b",(34,-6),(38,6))
        line("b1",(34,-6),(94,-6))
        line("b2",(38,6),(90,6))
        with patch("frame_agent_evidence.drawing_snapshot",return_value=({"complete_scan":True},rows)):
            ends=FinishedTubeEnds(None)
            self.assertFalse(ends.match((0,0),(36,0),12)["walls_face_proposed_span"])
            self.assertFalse(ends.match((36,0),(0,0),12)["walls_face_proposed_span"])
            self.assertTrue(ends.match((0,0),(-45,0),12)["walls_face_proposed_span"])
            self.assertIsNone(ends.match((0,0),(-45,0),16))
            # A wall actually continuing into the questioned interval makes
            # its interpretation ambiguous. A separate projection also cannot
            # supply a wall for a face in this instance.
            line("through",(0,-6),(25,-6))
            self.assertIsNone(FinishedTubeEnds(None).match((0,0),(36,0),12))
            rows[1]["insert_path"]=[{"handle":"outer","row":0,"column":0}]
            rows.pop()
            self.assertIsNone(FinishedTubeEnds(None).match((0,0),(36,0),12))

    def test_reopened_ring_center_and_width(self):
        import FreeCAD as App, Import, Part
        member = {"name":"test tube","role":"main","handles":["2A"],"width_mm":16.,"height_mm":16.,
                  "path":[[0.,0.],[160.,0.]]}
        plan = {"side":{"members":[member]},"model_decision":{"proposal":{"members":[
            {"name":"test tube","segments":[{"kind":"centerline","handle":"2A"}]}]}}}
        with tempfile.TemporaryDirectory() as directory:
            for y,r,want in [(0.,8.,"matched"),(4.,8.,"mismatch"),(0.,6.,"mismatch")]:
                with self.subTest(offset=y,radius=r):
                    origin,axis = App.Vector(0,y,0),App.Vector(1,0,0)
                    ring = Part.makeCylinder(r,160,origin,axis).cut(Part.makeCylinder(r-1,160,origin,axis))
                    path = str(Path(directory)/"tube.step")
                    doc = App.newDocument()
                    try:
                        obj = doc.addObject("Part::Feature","Tube")
                        obj.Label = "01 test tube"
                        obj.Shape = ring
                        Import.export([obj],path)
                    finally:
                        App.closeDocument(doc.Name)
                    doc = App.newDocument()
                    try:
                        Import.insert(path,doc.Name)
                        result, = audit_member_sections(plan,doc.Objects)
                        stations = result["measured"]["stations"]
                        self.assertEqual(len(stations),3)
                        self.assertEqual({s["status"] for s in stations},{want})
                        self.assertAlmostEqual(stations[1]["center_offset_mm"],y,places=3)
                        self.assertAlmostEqual(stations[1]["transverse_width_mm"],2*r,places=3)
                    finally:
                        App.closeDocument(doc.Name)
