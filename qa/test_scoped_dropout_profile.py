"""A revision's selected axle restricts the recovered rim to its own placed instance."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"qa")]
from frame_agent_evidence import drawing_snapshot
from frame_detail_profiles import registered_side_profile
from test_frame_detail_profiles import write_fixture


def two_revisions(path):
    blocks=[]
    for name,closed in (("CLOSED",True),("NO_RIM",False)):
        write_fixture(path,open_slot=closed)
        pairs=path.read_text("ascii").splitlines()[4:-4]
        # The two block definitions use distinct entity IDs, as an exported DWG does.
        if not closed:
            for i in range(0,len(pairs),2):
                if pairs[i]=="5":
                    pairs[i+1]=format(0x1000+int(pairs[i+1],16),"X")
        header=["0","BLOCK","2",name,"10","0","20","0"]
        blocks.extend([*header,*pairs,"0","ENDBLK"])
    entities=[]
    for handle,name,x in (("A00","CLOSED",0),("A01","CLOSED",.003),
                          ("A02","NO_RIM",.006),("A03","CLOSED",300)):
        entities.extend(["0","INSERT","5",handle,"8","plate","2",name,"10",str(x),"20","0"])
    entities.extend(["0","TEXT","5","BC","8","title","10","30","20","-30","40","2","1","REV B"])
    words=["0","SECTION","2","BLOCKS",*blocks,"0","ENDSEC",
           "0","SECTION","2","ENTITIES",*entities,"0","ENDSEC","0","EOF",""]
    path.write_text("\n".join(words),encoding="ascii")


class RevisionPlateTests(unittest.TestCase):
    def test_nearby_copies_and_unclosed_rim(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"drawing.dxf"
            two_revisions(path)
            rows=drawing_snapshot(path)[1]
            datums={r["insert_path"][-1]["handle"]:r for r in rows
                    if r["type"]=="CIRCLE" and r["cos_axis_xy"]==[5.,0.]}
            self.assertEqual(set(datums),{"A00","A01","A02","A03"})
            def side(handle,window=None):
                datum=datums[handle]
                return {"drawing_unit_to_mm":1.,"evidence":{
                    "revision":"B","revision_text":"BC","view_bounds":window,
                    "source_landmarks_xy":{"rear_axle":datum["center_xy"]},
                    "landmark_refs":{"rear_axle":{"handle":datum["handle"],"occurrence":datum["occurrence"],"point":"center"}}}}
            window=[-30,-20,50,20]
            plate,why=registered_side_profile(path,side("A01",window))
            self.assertIsNone(why)
            self.assertEqual(plate["registration"]["insert_path"][-1]["handle"],"A01")
            self.assertEqual(plate["registration"]["view_bounds"],window)
            self.assertEqual(plate["registration"]["revision_text"],"BC")
            self.assertTrue(plate["outer_edges"] and plate["hole_edges"])
            self.assertIsNone(registered_side_profile(path,side("A02"))[0])
            self.assertIsNone(registered_side_profile(path,side("A03",window))[0])
            mixed=side("A03")
            mixed["evidence"]["source_landmarks_xy"]["rear_axle"]=datums["A01"]["center_xy"]
            self.assertIsNone(registered_side_profile(path,mixed)[0])

    def test_step_rim_check_uses_the_selected_instance_without_cross_revision_widths(self):
        import FreeCAD as App
        import Import
        from frame_detail_audit import _execute
        from frame_new_kernel import profile_shape
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            dxf=root/"sample.dxf"
            two_revisions(dxf)
            datum=next(r for r in drawing_snapshot(dxf)[1] if r["type"]=="CIRCLE"
                       and r["insert_path"][-1]["handle"]=="A01" and r["cos_axis_xy"]==[5.,0.])
            axle=datum["center_xy"]
            side={"drawing_unit_to_mm":1.,"origin_drawing_xy":[0.,0.],"x_sign":1,
                  "landmarks":{"rear_axle":axle},"evidence":{"revision":"B","revision_text":"BC",
                  "source_landmarks_xy":{"rear_axle":axle},"landmark_refs":{"rear_axle":{
                      "handle":datum["handle"],"occurrence":datum["occurrence"],"point":"center"}}}}
            profile,reason=registered_side_profile(dxf,side)
            self.assertIsNone(reason)
            source_sha=hashlib.sha256(dxf.read_bytes()).hexdigest()
            plan={"side":side,"sections":{"dropout_profile":profile},"source_sha256":source_sha,
                  "model_decision":{"source_sha256":source_sha,"plan_sha256":"5"*64,
                                    "proposal":{"revision":"B","revision_text":"BC"}}}

            def measured(remove_right_hole):
                step=root/"frame.step"
                doc=App.newDocument("CheckSelectedPlate")
                try:
                    for name,y in (("Dropout L",-55),("Dropout R",55)):
                        obj=doc.addObject("Part::Feature","Plate")
                        obj.Label=name
                        if remove_right_hole and name=="Dropout R":
                            profile["hole_edges"]=[]
                        obj.Shape=profile_shape(plan,y,{"dropout_thickness":4},[])
                    doc.recompute()
                    Import.export(doc.Objects,str(step))
                finally:
                    App.closeDocument(doc.Name)
                info={"preview_step_sha256":hashlib.sha256(step.read_bytes()).hexdigest(),"drawing_plan":plan}
                (root/"validation.json").write_text(json.dumps(info),encoding="utf8")
                with patch("frame_detail_profiles._transverse_dimensions",side_effect=AssertionError("cross-revision lookup")):
                    return {r["id"]:r for r in _execute(dxf,root,source_sha,{})["checks"]}

            good=measured(False)
            self.assertEqual(good["auxiliary-registration"]["status"],"unresolved")
            rim=good["dropout-outline"]
            self.assertEqual(rim["status"],"matched")
            self.assertIsNone(rim["transverse_source_mm"])
            self.assertEqual(rim["registration"]["insert_path"][-1]["handle"],"A01")
            self.assertEqual(measured(True)["dropout-outline"]["status"],"mismatch")
