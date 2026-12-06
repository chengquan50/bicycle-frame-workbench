"""Exercise a new, unnamed outline through normal MCP, plan reload and both CAD files."""
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"qa"))
from agent_plan_roundtrip import MCP, authored_proposal, create_drawing, write
from frame_plan_extensions import formed_station_cards, resolve_extensions, select_formed_bridges


def add_feature(path):
    entities=[]
    def entity(kind,handle,layer,pairs):
        for group,value in [(0,kind),(5,handle),(8,layer),*pairs]:
            entities.extend((str(group),str(value)))
    def line(h,start,end,layer):
        entity("LINE",h,layer,[(10,start[0]),(20,start[1]),(11,end[0]),(21,end[1])])
    points=[(559,227),(572,227),(572,235),(559,235)]
    edges=["A10","B11","C12","D13"]
    for i,h in enumerate(edges):
        line(h,points[i],points[(i+1)%4],"PROFILE")
    entity("CIRCLE","A14","PROFILE",[(10,569),(20,231),(40,1.)])
    line("A15",(460,720),(540,720),"CENTER")
    line("A16",(482,718),(482,722),"PROFILE")
    old=path.read_text(encoding="ascii")
    path.write_text(old.replace("0\nENDSEC\n0\nEOF","\n".join(entities)+"\n0\nENDSEC\n0\nEOF"),encoding="ascii")
    return {"name":"Saffron","outline":[edges[j] for j in (2,1,3,0)],"holes":[["A14"]],"axis":"A15","span":"A16",
            "datum":"bb","datum_end":"start","station_direction":"+x","left_in_view":"left",
            "reason":"原点对应五通，辅助横边穿过中心轴，与侧视凸耳的纵向位置相交。"}


class ToolProfileRoundTrip(unittest.TestCase):
    def test_source_geometry_review_accompanies_normal_submissions(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            folder = Path(tmp)
            source, context, model = folder/"input.dxf", folder/"session.json", folder/"model"
            create_drawing(source)
            feature = add_feature(source)
            write(context, {"source":str(source), "output_dir":str(model)})
            source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
            base = authored_proposal(False)
            choices = {
                "reason":base["topology_reasoning"],
                "marks":["cross(20C,220)", "22A.c", "211.s", "211.e", "mid(22F.c,234.c)", "20C.e"],
                "dims":{name:r["handle"]+"."+r["measure"] for name,r in base["dimensions"].items()},
                "tubes":[["top","216","248"],["down","21B","24D"],
                         ["chainstay","220","252"],["seatstay","225","257"]],
                "unknowns":base["uncertainties"],
            }

            def review(submission):
                value = submission["source_geometry_review"]
                self.assertEqual(value["performed_by"], "automatic_on_submit")
                self.assertEqual((value["source_sha256"], value["plan_sha256"]),
                                 (source_sha, submission["plan_sha256"]))
                stored = model/"agent_plans"/(submission["plan_sha256"]+".json")
                self.assertEqual(json.loads(stored.read_bytes())["source_geometry_review"], value)
                return value

            def close(server):
                server.close()
                server.proc.stdout.close()
                server.proc.stderr.close()

            mcp = MCP(context)
            try:
                # Initial reads are the same ordinary evidence queries the model already used.
                mcp.tool("survey_drawing", {"mode":"overview"})
                for offset in (0,32):
                    mcp.tool("inspect_drawing", {"mode":"geometry","limit":32,"offset":offset})
                compact = review(mcp.tool("submit_frame_choices", choices))
                group = compact["point_relations"]
                self.assertEqual(group["skipped"], {"bb":"compound_expression","seat_bottom":"compound_expression"})
                self.assertEqual(group["measured_pairs"], 6)
                self.assertEqual(compact["trace_outline"]["selected_loops"], 0)

                old = mcp.tool("submit_frame_plan", {"proposal":base})
                plain = review(old)["point_relations"]
                self.assertEqual(plain["measured_pairs"], 15)
                pair = next(r for r in plain["pairs"] if {r["first"],r["second"]}=={"bb","seat_bottom"})
                self.assertTrue(pair["coincident"])
                self.assertEqual(pair["distance"], 0)
                self.assertEqual(review(mcp.tool("submit_frame_plan", {"proposal":base})), old["source_geometry_review"])
            finally:
                close(mcp)
            # Restore a pre-review accepted plan. The independent source review is derived
            # again on a normal extension submission and is not part of the plan identity.
            saved = model/"agent_plans"/(old["plan_sha256"]+".json")
            legacy = json.loads(saved.read_bytes())
            del legacy["source_geometry_review"]
            write(saved, legacy)
            mcp = MCP(context)
            try:
                revised = mcp.tool("submit_frame_plan", {"base_plan_sha256":old["plan_sha256"],
                                                         "profile_extrusions":[feature]})
                traced = review(revised)["trace_outline"]
                self.assertEqual(traced["selected_loops"], 2)
                self.assertEqual({(r["field"],r["role"],r["status"]) for r in traced["items"]},
                                 {("profile_extrusions","outline","endpoint_cycle"),
                                  ("profile_extrusions","hole","endpoint_cycle")})
                loops = {r["role"]:r for r in traced["items"]}
                self.assertAlmostEqual(loops["outline"]["perimeter_if_closed"], 42)
                self.assertAlmostEqual(loops["outline"]["sampled_area"], 104)
                self.assertAlmostEqual(loops["hole"]["perimeter_if_closed"], 2*math.pi)
                reads = [json.loads(p.read_bytes()) for p in (model/"agent_reads"/source_sha).glob("*.json")]
                self.assertTrue(reads)
                self.assertFalse(any(r["query"].get("mode") in ("point_relations","trace_outline") for r in reads))
            finally:
                close(mcp)

    def test_read_selected_outline_before_submitting_a_plan(self):
        from frame_agent_evidence import sketch_evidence

        with tempfile.TemporaryDirectory() as tmp:
            drawing = Path(tmp) / "input.dxf"
            create_drawing(drawing)
            profile = add_feature(drawing)

            def trace(refs):
                return sketch_evidence(drawing, {"mode":"trace_outline", "outline":refs})

            closed = trace(profile["outline"])
            self.assertEqual(closed["status"], "endpoint_cycle")
            self.assertEqual(closed["source_edges"], 4)
            self.assertAlmostEqual(closed["perimeter_if_closed"], 42)
            self.assertAlmostEqual(closed["sampled_area"], 104)
            broken = trace(profile["outline"][:-1])
            self.assertEqual(broken["status"], "not_one_cycle")
            self.assertEqual({p["handle"] for p in broken["suspect_endpoints"]}, {"B11", "D13"})
            self.assertAlmostEqual(broken["open_end_separation"], 13.0)
            circle = trace(["A14"])
            self.assertEqual(circle["status"], "endpoint_cycle")
            self.assertAlmostEqual(circle["perimeter_if_closed"], 2*math.pi)
            with self.assertRaisesRegex(ValueError, "重复"):
                trace(["A14", "A14"])

    def test_same_bridge_keeps_its_default_form_until_model_selects_a_station(self):
        rib={"width_mm":4.,"rise_mm":.8,"ends_xyz":[[0.,-4.,0.],[0.,4.,0.]]}
        other={**rib,"ends_xyz":[[.7,-4.,0.],[.7,4.,0.]]}
        item={"id":"rib-7B","kind":"press_rib","drawing_station_mm":12.,"side_station_mm":12.7,
              "station_delta_mm":.7,"handles":["7B"],"options":{"developed":rib,"section":other}}
        features={"bridge-1":("bridge",{"forming_candidates":[item],"press_ribs":[{"name":"aligned"}]})}
        proposal=formed_station_cards(features)[0]["proposal"]
        choice={**proposal,"station_basis":"section","reason":"Rib crown is placed by its section."}
        changed,=select_formed_bridges(features,["bridge-1"],[choice])
        self.assertEqual(changed["press_ribs"][-1]["ends_xyz"],other["ends_xyz"])
        self.assertEqual(changed["source_feature_id"],"bridge-1")
        for choices in ([],[{**choice,"station_basis":"defer"}]):
            original,=select_formed_bridges(features,["bridge-1"],choices)
            self.assertEqual(original["press_ribs"],[{"name":"aligned"}])
        with self.assertRaises(ValueError):
            select_formed_bridges(features,[],[choice])
        with self.assertRaises(ValueError):
            select_formed_bridges(features,["bridge-1"],[choice,choice])

    def test_model_selected_section_updates_dependent_host_dimensions(self):
        member={"name":"Straight host","width_mm":26.,"height_mm":26.,"wall_mm":1.25}
        side={"members":[member]}
        finished={"member_index":1,"draft_section_mm":[26.,26.],"width_mm":23.,"height_mm":31.,"wall_mm":1.2}
        def resolve_mount(_path,current_side,_parts):
            host=current_side["members"][0]
            self.assertEqual([host["width_mm"],host["height_mm"],host["wall_mm"]],[23.,31.,1.2])
            return [{"name":"Selected mount"}]
        with patch("frame_plan_extensions.resolve_drawn_sections",return_value=[finished]), \
                patch("frame_plan_extensions.resolve_turned_parts",side_effect=resolve_mount):
            # Order of operation fields in the tool call must not change the host interpretation.
            opts={"turned_parts":[{}],"drawn_tube_sections":[{}]}
            self.assertEqual(len(resolve_extensions(None,side,{},opts)["turned_parts"]),1)
        self.assertEqual(member["draft_section_mm"],[26.,26.])

    def test_supplement_persist_readback(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            directory=Path(tmp)
            drawing=directory/"new.dxf"
            create_drawing(drawing)
            profile=add_feature(drawing)
            sha=hashlib.sha256(drawing.read_bytes()).hexdigest()
            model=directory/"model"
            context=directory/"context.json"
            config={"mode":"agent_drawing","source":str(drawing),"output_dir":str(model)}
            write(context,{**config,"confirmed_dimensions":{"source_sha256":sha,"values_mm":{"rear_spacing":121.35}}})
            mcp=MCP(context)
            try:
                mcp.tool("survey_drawing",{"mode":"overview"})
                for offset in (0,32):
                    mcp.tool("inspect_drawing",{"mode":"geometry","limit":32,"offset":offset})
                base=authored_proposal(False)
                base["dimensions"]["rear_spacing"]={"handle":"C0FFEE","measure":"diameter"}
                old=mcp.tool("submit_frame_plan",{"proposal":base})["plan_sha256"]
                mcp.tool("submit_frame_plan",{"proposal":{**base,"_confirmed_dimensions_mm":{"rear_spacing":1}}},expect_error=True)
                mcp.tool("submit_frame_plan",{"base_plan_sha256":old,"profile_extrusions":[{**profile,"span":"ACE0"}]},expect_error=True)
                added=mcp.tool("submit_frame_plan",{"base_plan_sha256":old,"profile_extrusions":[profile]})
                self.assertNotEqual(old,added["plan_sha256"])
                self.assertEqual(added["profile_extrusions"][0]["id"],"profile-1")
                self.assertEqual(added["dimensions_mm"]["rear_spacing"],121.35)
                another=mcp.tool("submit_frame_plan",{"base_plan_sha256":"current","radial_drills":[]})
                self.assertEqual(another["profile_extrusions"],added["profile_extrusions"])
                revised=mcp.tool("submit_frame_plan",{"proposal":base})
                self.assertEqual(another["plan_sha256"],revised["plan_sha256"])
                cleared=mcp.tool("submit_frame_plan",{"base_plan_sha256":"current","profile_extrusions":[]})
                self.assertEqual(cleared["profile_extrusions"],[])
                stored=json.loads((model/"agent_plans"/(cleared["plan_sha256"]+".json")).read_bytes())
                self.assertEqual(stored["proposal"]["radial_drills"],[])
                restored=mcp.tool("submit_frame_plan",{"base_plan_sha256":added["plan_sha256"],"profile_extrusions":[profile]})
                self.assertEqual(restored["plan_sha256"],added["plan_sha256"])
            finally:
                mcp.close()
                mcp.proc.stdout.close()
                mcp.proc.stderr.close()
            # Reload using only the signed stored plan after closing the first worker.
            write(context,config)
            mcp=MCP(context)
            try:
                key=added["plan_sha256"]
                build=mcp.tool("build_frame",{"plan_sha256":"current","include_features":[],
                    "acknowledge_assumptions":list(added["assumptions_to_review"])})
                self.assertEqual(key,build["plan_sha256"])
                checks=build["verified"]["parameter_checks"]
                for field in ("fcstd_drawing_extrusion_1_holes_1","drawing_extrusion_1_holes_2","rear_spacing"):
                    self.assertTrue(next(c for c in checks if c["field"]==field)["passed"])
                audit=mcp.tool("audit_frame_details",{"plan_sha256":key})["detail_audit"]
                self.assertEqual(next(c for c in audit["checks"] if c["id"]=="profile-1")["status"],"matched")
                full=json.loads((model/"validation.json").read_bytes())["drawing_plan"]
                self.assertEqual(full["sections"]["evidence"]["rear_spacing"]["method"],"user_confirmed")
                self.assertNotIn("rear_spacing",full["model_decision"]["proposal"]["dimensions"])
                self.assertEqual(full["model_decision"]["proposal"]["profile_extrusions"],[profile])
            finally:
                mcp.close()
                mcp.proc.stdout.close()
                mcp.proc.stderr.close()


if __name__=="__main__":
    unittest.main()
