import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent_plan_roundtrip import authored_proposal,create_drawing
from frame_agent_tools import FrameAgentTools


class _RecordBuild(FrameAgentTools):
    # This test isolates the selected recipe. The separate roundtrip test exercises the CAD kernel.
    def _build(self,overrides,work):
        (self.output/"validation.json").write_text(json.dumps({"drawing_plan":self.selected}),encoding="utf8")
        return {"plan_sha256":self.selected["model_decision"]["plan_sha256"]}


class ResumeTests(unittest.TestCase):
    def test_new_server_resumes_latest_success_for_this_drawing_and_chat(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);src=base/"in.dxf";out=base/"chat"
            create_drawing(src)
            def server():
                instance=_RecordBuild(src,out)
                self.addCleanup(instance.close)
                return instance
            def build(api,receipt):
                return api.call("build_frame",{"plan_sha256":"current","include_features":[],
                                "acknowledge_assumptions":list(receipt["assumptions_to_review"])})["plan_sha256"]
            first=server()
            first.call("survey_drawing",{"mode":"overview"})
            first.call("inspect_drawing",{"mode":"geometry","limit":32})
            a=first.call("submit_frame_plan",{"proposal":authored_proposal(False)})
            self.assertEqual(build(server(),a),a["plan_sha256"])
            b=server().call("submit_frame_plan",{"proposal":authored_proposal(True)})
            current=out/"agent_plans"/"current"/(b["source_sha256"]+".json")
            saved=current.read_bytes()
            current.unlink()  # A pre-pointer ledger still has the old build and the newer submission.
            legacy=server();legacy._check_source()
            self.assertEqual(legacy._current_plan_key(),b["plan_sha256"])
            current.write_bytes(saved)
            with self.assertRaises(ValueError):
                server().call("submit_frame_plan",{"proposal":{}})
            self.assertEqual(build(server(),b),b["plan_sha256"])
            self.assertNotEqual(a["plan_sha256"],b["plan_sha256"])
            # Retain both valid hashes but alter the selected ledger's proposal.
            ledger=out/"agent_plans"/(b["plan_sha256"]+".json")
            corrupt=json.loads(ledger.read_text(encoding="utf8"))
            corrupt["proposal"]["topology_reasoning"]+=" changed"
            ledger.write_text(json.dumps(corrupt),encoding="utf8")
            with self.assertRaisesRegex(ValueError,"不一致"):
                build(server(),b)
            other=_RecordBuild(src,base/"another-chat")
            self.addCleanup(other.close)
            with self.assertRaises(ValueError):
                build(other,b)
            src.write_bytes(src.read_bytes()+b"\n")
            with self.assertRaises(ValueError):
                build(server(),b)


if __name__=="__main__":
    unittest.main()
