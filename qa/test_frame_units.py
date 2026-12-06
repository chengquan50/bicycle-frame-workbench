import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from agent_plan_roundtrip import authored_proposal, create_drawing
from frame_agent_tools import FrameAgentTools
from frame_new_tools import NewDrawingTools
from frame_units import bound_unit, confirmation_from_messages, drawing_unit_info
from test_frame_agent_plan import _draw


class UnitTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"incoming.dxf"
        self.out=Path(temp.name)/"model"

    def add_note(self, label):
        note=f"0\nTEXT\n5\nAA71\n8\n0\n10\n900\n20\n600\n40\n3\n1\n{label}\n"
        marker="0\nENDSEC\n0\nEOF"
        data=self.path.read_text(encoding="ascii")
        self.path.write_text(data.replace(marker,note+marker),encoding="ascii")

    def block_witnesses(self, scale=1., other_unit=4, thread=True, rim=True):
        def record(kind,*tags):
            return "0\n"+kind+"\n"+"".join(f"{g}\n{v}\n" for g,v in tags)
        rows=[record("SECTION",(2,"HEADER"),(9,"$INSUNITS"),(70,0)),record("ENDSEC"),record("SECTION",(2,"TABLES"))]
        for name,code in (("LUG",4),("EYE",other_unit),("UNUSED",6)):
            rows.append(record("BLOCK_RECORD",(2,name),(70,code)))
        rows.extend([record("ENDSEC"),record("SECTION",(2,"BLOCKS"))])
        for n,name in enumerate(("LUG","EYE")):
            rows.extend([record("BLOCK",(2,name),(10,0),(20,0)),record("LINE",(5,f"A{n}"),(10,0),(20,0),(11,12),(21,6)),record("ENDBLK")])
        rows.extend([record("ENDSEC"),record("SECTION",(2,"ENTITIES"))])
        for n,name in enumerate(("LUG","EYE")):
            rows.append(record("INSERT",(5,f"B{n}"),(2,name),(10,30*n),(20,16),(41,(-1)**n*scale),(42,scale),(50,31)))
        if thread:
            rows.append(record("DIMENSION",(5,"F1"),(70,3),(1,"2xM6"),(10,60+3.2*scale),(20,35),(42,6.4*scale)))
        if rim:
            rows.append(record("CIRCLE",(5,"F2"),(10,60),(20,35),(40,3.2*scale)))
        rows.extend([record("ENDSEC"),record("EOF")])
        self.path.write_text("".join(rows),"ascii")

    def test_physical_blocks_need_independent_placed_metric_witness(self):
        for scale,unit in ((1.,"mm"),(1/25.4,"in")):
            self.block_witnesses(scale)
            before=self.path.read_bytes()
            tool=NewDrawingTools(self.path,self.out)
            try:
                r=tool.call("inspect_drawing")["unit_resolution"]
                self.assertEqual((r["source"],r["unit"],r["distinct_definitions"]),("placed_block_units",unit,2))
                self.assertEqual(r["thread_witnesses"][0]["rim_handle"],"F2")
                self.assertAlmostEqual(r["thread_witnesses"][0]["measured_diameter_mm"],6.4,places=4)
                self.assertEqual(drawing_unit_info(self.path,unit)["scale_evidence"]["unit"],unit)
                self.assertEqual(drawing_unit_info(self.path,"ft")["status"],"conflict")
            finally: tool.close()
            self.assertEqual(before,self.path.read_bytes())
        for kwargs in (dict(thread=False),dict(rim=False),dict(other_unit=1),dict(other_unit=0)):
            self.block_witnesses(**kwargs)
            self.assertEqual(drawing_unit_info(self.path)["status"],"unconfirmed")

    def test_binary_dxf_in_original_units_decodes_without_changing_source(self):
        if str(ROOT/"desktop"/"ezdxf-1.4.4.zip") not in sys.path:
            sys.path.insert(0,str(ROOT/"desktop"/"ezdxf-1.4.4.zip"))
        import ezdxf
        from frame_drawing_guide import dimension_from_entity
        doc=ezdxf.new("R2010")
        doc.units=1
        h=doc.modelspace().add_circle((3,5),.25).dxf.handle
        doc.saveas(self.path,fmt="bin")
        before=self.path.read_bytes()
        tool=NewDrawingTools(self.path,self.out)
        try:
            receipt=tool.call("inspect_drawing")
            self.assertEqual(receipt["decoder"],"ezdxf (binary to ASCII)")
            self.assertEqual(receipt["unit_resolution"]["unit"],"in")
            self.assertAlmostEqual(dimension_from_entity(tool.dxf,{"handle":h,"measure":"diameter"}),12.7)
        finally: tool.close()
        self.assertEqual(before,self.path.read_bytes())

    def test_user_decision_is_explicit_and_bound_to_one_drawing(self):
        sha="a"*64
        for phrase in ("按 mm","确认为mm","？？我已经告诉你单位是mm了，你为啥不能自己处理？","单位为毫米",
                       "请按 mm，不用再问，接着生成"):
            with self.subTest(phrase=phrase):
                choice=confirmation_from_messages([{"role":"user","content":phrase}],sha)
                self.assertEqual(bound_unit(choice,sha),"mm")
                with self.assertRaisesRegex(ValueError,"不匹配"):
                    bound_unit(choice,"b"*64)
        for phrase in ("是否按 mm？","五通宽 68 mm","按 mm 或者 in","不确定单位是mm"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(confirmation_from_messages([{"role":"assistant","content":"单位是mm"},
                                                             {"role":"user","content":phrase}],sha))
        messages=[{"role":"user","content":"确认为mm"},{"role":"user","content":"重新按 cm"}]
        self.assertEqual(confirmation_from_messages(messages,sha)["unit"],"cm")

    def test_header_general_note_local_dimension_and_conflict(self):
        _draw(self.path,units=0)
        self.add_note("REAM DIA 25.5 X 170 mm; TOLERANCE UNITS: mm")
        self.assertEqual(drawing_unit_info(self.path)["status"],"unconfirmed")
        self.assertEqual(drawing_unit_info(self.path,"mm")["source"],"user_confirmed")
        _draw(self.path,units=0)
        self.add_note("UNLESS OTHERWISE SPECIFIED, ALL DIMENSIONS ARE IN INCHES")
        chosen=drawing_unit_info(self.path)
        self.assertEqual((chosen["source"],chosen["unit"],chosen["mm_per_unit"]),("drawing_note","in",25.4))
        self.assertEqual(chosen["note_handles"]["in"],"AA71")
        conflict=drawing_unit_info(self.path,"mm")
        self.assertEqual(conflict["status"],"conflict")
        self.assertIn("AA71",conflict["detail"])
        _draw(self.path,units=4)
        self.assertEqual(drawing_unit_info(self.path)["source"],"$INSUNITS")
        self.assertEqual(drawing_unit_info(self.path,"cm")["status"],"conflict")
        _draw(self.path,units=3)
        self.assertEqual(drawing_unit_info(self.path,"mm")["status"],"unsupported")

    def test_unitless_submission_auxiliary_geometry_and_fresh_mcp_process(self):
        create_drawing(self.path)
        self.path.write_bytes(self.path.read_bytes().replace(b"$INSUNITS\n70\n4",b"$INSUNITS\n70\n0")
                              .replace(b"DIMENSIONS IN MM",b"REAM DEPTH 170 MM"))
        sha=hashlib.sha256(self.path.read_bytes()).hexdigest()
        def server(decision=None):
            tool=FrameAgentTools(self.path,self.out,confirmed_drawing_units=decision)
            self.addCleanup(tool.close)
            return tool
        proposal=authored_proposal(False)
        # A hole callout does not declare the CAD file's units.
        proposal["units_text"]={"handle":"243","occurrence":0}
        with self.assertRaisesRegex(ValueError,"原图没有声明单位"):
            server().call("submit_frame_plan",{"proposal":proposal})
        confirmed={"unit":"mm","source_sha256":sha}
        tool=server(confirmed)
        cards=tool.call("frame_evidence_cards",{"family":"notes","limit":1})["evidence"]
        self.assertEqual(cards["units"],"mm")
        self.assertEqual(cards["unit_resolution"]["header_code"],0)
        self.assertEqual(cards["unit_resolution"]["source"],"user_confirmed")
        tool.call("survey_drawing",{"mode":"overview"})
        tool.call("inspect_drawing",{"mode":"geometry","limit":32})
        del proposal["drawing_units"],proposal["dimensions"]["bb_id"],proposal["dimensions"]["bb_od"]
        receipt=tool.call("submit_frame_plan",{"proposal":proposal})
        self.assertEqual(receipt["dimensions_mm"]["bb_od"],45.8)
        self.assertEqual(receipt["dimensions_mm"]["bb_id"],39.6)
        self.assertEqual(tool.plan["sections"]["evidence"]["bb_od"]["method"],"geometry")
        decision=tool.plan["model_decision"]
        self.assertNotIn("units_text",decision["proposal"])
        self.assertEqual(decision["proposal"]["drawing_units"],"mm")
        resumed=server()
        resumed._check_source()
        resumed._load_plan(receipt["plan_sha256"])
        self.assertEqual(resumed.plan["model_decision"]["resolved_evidence"]["unit_source"],"user_confirmed")
        # DeepSeek also uses compact choices, sometimes giving a local note alone.
        choices={"reason":proposal["topology_reasoning"],"unknowns":proposal["uncertainties"],
                 "marks":["22F.c","22A.c","211.s","211.e","20C.s","20C.e"],
                 "dims":{key:ref["handle"]+"."+ref["measure"] for key,ref in proposal["dimensions"].items()},
                 "tubes":[[m["section"],m["segments"][0]["handles"][0],m["profile"]["stock_text"]]
                          for m in proposal["members"]],"units_text":"243"}
        self.assertEqual(tool.call("submit_frame_choices",choices)["dimensions_mm"],receipt["dimensions_mm"])
        self.assertEqual(tool.plan["model_decision"]["submitted_choices"]["units_text"],"243")
        self.assertNotIn("units_text",tool.plan["model_decision"]["proposal"])
        # A paper-scale note cannot change an explicitly confirmed file unit.
        proposal["drawing_units"]="in"
        with self.assertRaisesRegex(ValueError,"冲突"):
            tool.call("submit_frame_plan",{"proposal":proposal})


if __name__=="__main__":
    unittest.main()
