"""A fresh drawing through the normal MCP, including partial delivery and a resumed review."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "qa"))
from agent_plan_roundtrip import MCP, authored_proposal, create_drawing, write
import frame_mcp
from frame_workflow_gate import merge_sources, review_pipeline


@contextmanager
def server(context):
    process = MCP(context)
    try:
        yield process
    finally:
        process.close()
        process.proc.stdout.close()
        process.proc.stderr.close()


def signed_frame(process):
    process.tool("survey_drawing", {"mode":"overview"})
    for offset in (0, 32):
        process.tool("inspect_drawing", {"mode":"geometry", "limit":32, "offset":offset})
    return process.tool("submit_frame_plan", {"proposal":authored_proposal(False)})


def workshop(directory, gated=True):
    source = directory / "unseen.dxf"
    create_drawing(source)
    notes = []
    for index, (handle, label) in enumerate((
        ("AC1", "CHANGE PAWL QTY FROM 3 TO 2"),
        ("AC2", "DRILL THRU AT PAWL"),
    )):
        pairs = [(0,"TEXT"),(5,handle),(8,"NOTES"),(10,1150),(20,590+index*8),(40,2),(1,label)]
        notes.extend(str(value) for pair in pairs for value in pair)
    body = source.read_text(encoding="ascii")
    ending = "0\nENDSEC\n0\nEOF"
    source.write_text(body.replace(ending, "\n".join(notes) + "\n" + ending), encoding="ascii")
    output = directory / "model"
    context = directory / "context.json"
    settings = {"source":str(source), "output_dir":str(output)}
    if gated:
        settings["detail_workflow"] = "build_and_audit"
    write(context, settings)
    return source, context, output


class WorkflowReview(unittest.TestCase):
    def test_acknowledged_assumptions_do_not_become_measured_dimensions(self):
        assumptions={"A1":"drawing does not resolve the plate tilt","A2":"width uses raw stock diameter"}
        report=review_pipeline({"items":[]},[],{},{},"source","plan",assumptions=assumptions,
            pending_confirmation=[assumptions["A2"]],
            members=[{"name":"rail","stock_od_mm":24,"unverified_finished_axes":["width"]}])
        self.assertEqual(report["pending_ids"],[])
        self.assertEqual(report["status"],"partial")
        self.assertEqual(report["engineering_assumptions"]["ids"],["A2","A1"])
        self.assertEqual(report["engineering_assumptions"]["unverified_finished_axes"][0]["axes"],["width"])

    def test_large_verify_summary_keeps_identities_and_full_local_measurements(self):
        from unittest.mock import Mock
        result={"ok":True,"plan_sha256":"plan","source_sha256":"source","workflow":{"stage":"verified",
                "status":"partial","pending_ids":[],"counts":{},"audit_open_ids":["pressed-corona"]},
                "verified":{"valid":True,"step_sha256":"step","solid_count":3,"parameter_checks":[],
                            "raw_readings":list(range(10000))},
                "detail_audit":{"checks":[{"id":"pressed-corona","status":"mismatch"}],
                                "counts":{"mismatch":1},"report_sha256":"report","source_sha256":"source",
                                "plan_sha256":"plan","step_sha256":"step"}}
        with TemporaryDirectory(dir=ROOT) as tmp:
            context=Path(tmp)/"context.json"
            mock=Mock()
            mock.call.return_value=result
            reply=frame_mcp.reply("tools/call",{"name":"verify_frame"},mock,context)
            message=reply["content"][0]["text"]
            self.assertLess(len(message.encode("utf8")),28000)
            evidence=json.loads(message)
            self.assertEqual(evidence["verified"]["step_sha256"],"step")
            self.assertEqual(evidence["workflow"]["status"],"partial")
            self.assertEqual(evidence["detail_audit"]["checks"][0]["id"],"pressed-corona")
            self.assertIn("pressed-corona",evidence["review_prompt"])
            for field in ("source_sha256","plan_sha256","step_sha256","report_sha256"):
                self.assertEqual(evidence["detail_audit"][field],result["detail_audit"][field])
            self.assertEqual(json.loads(context.with_name("verified.json").read_text(encoding="utf8")),result)

    def test_prioritized_worklist_and_dispositions(self):
        items = [{"id":f"note-{i}", "kind":"component_note","requires_review":True,
                  "label":f"Component {i}", "handles":[str(i)]} for i in range(11)]
        revision = {"id":"revision", "kind":"revision_note", "quantity_changes":[{"current":3}],
                    "label":"change assembly quantity", "handles":["AC"], "requires_review":True}
        inventory = {"items":[*items, revision, {**revision,"id":"context","requires_review":False}]}
        decisions = [{"id":"note-4", "decision":"unlocated", "reason":"Missing second view", "targets":[]}]
        methods = {"items":[{"id":"method-1", "status":"needs_review"},
                            {"id":"method-2", "status":"deferred"}]}
        features = {"feature-1":{"included":False, "exclude_reason":None},
                    "feature-2":{"included":False, "exclude_reason":"Separate fixture on the drawing"},
                    "feature-3":{"included":True, "exclude_reason":None}}
        report = review_pipeline(inventory, decisions, methods, features, "source", "plan")
        self.assertEqual(report["counts"]["required_sources"], 12)
        self.assertEqual(report["counts"]["reviewed_sources"], 1)
        self.assertEqual(report["priority_items"][0]["id"], "revision")
        self.assertLess(len(report["priority_items"]), 11)
        self.assertEqual(set(report["pending_ids"]), {
            *[r["id"] for r in items if r["id"]!="note-4"], "revision", "method-1", "feature-1"})
        self.assertEqual(set(report["deferred_ids"]), {"note-4","method-2"})
        self.assertEqual({r["id"] for r in report["method_items"]}, {"method-1","method-2"})
        self.assertEqual(report["counts"]["pending"], len(report["pending_ids"]))
        self.assertEqual(report["counts"]["deferred"], len(report["deferred_ids"]))
        self.assertTrue(report["next_action"])
        reordered = review_pipeline({"items":list(reversed(inventory["items"]))}, decisions, methods,
                                    features, "source", "plan")
        self.assertEqual(report["priority_items"], reordered["priority_items"])

    def test_scope_uses_unresolved_work_even_after_every_id_is_dispositioned(self):
        row = {"id":"note-BC", "kind":"machining_note", "label":"Counterbore one side",
               "handles":["BC"], "requires_review":True}
        choice = {"id":row["id"], "decision":"linked", "targets":["axis-bore"], "reason":"Leader to bore"}
        for decision, scan, methods, status in (
            (choice, True, {}, "reviewed"),
            ({**choice, "decision":"omitted", "targets":[]}, True, {}, "partial"),
            (choice, False, {}, "partial"),
            (choice, True, {"unassessed":{"profile":"missing detail view"}}, "partial"),
        ):
            with self.subTest(decision=decision["decision"], scan=scan, methods=methods):
                report = review_pipeline({"items":[row], "complete_scan":scan},
                                         [decision], methods, {}, "source", "plan")
                self.assertEqual(report["status"], status)
                self.assertEqual(report["pending_ids"], [])

    def test_named_source_revision_and_retired_target_invalidate_the_old_link(self):
        row = {"id":"note-AA", "kind":"machining_note", "label":"Drill both ends",
               "handles":["AA"], "locations":[{"xy":[10,20]}]}
        original = {"items":[row]}
        target = "socket-1"
        choice = {"id":row["id"], "decision":"linked", "targets":[target], "reason":"Attached leader"}
        stored, versions = merge_sources(original, [], {}, [choice], [target])
        same, same_versions = merge_sources(original, stored, versions, [], [target])
        self.assertEqual((same, same_versions), (stored, versions))
        for inventory, targets in ((original, []), ({"items":[]}, [target]),
                                   ({"items":[{**row,"label":"Drill only one end"}]}, [target]),
                                   ({"items":[{**row,"locations":[{"xy":[15,30]}]}]}, [target])):
            with self.subTest(inventory=inventory, targets=targets):
                self.assertEqual(merge_sources(inventory, stored, versions, [], targets), ([], {}))

    def test_normal_mcp_requires_accounting_and_keeps_it_through_partial_readback(self):
        with TemporaryDirectory(dir=ROOT) as temporary:
            directory = Path(temporary)
            source, context, output = workshop(directory)
            source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
            with server(context) as process:
                signed = signed_frame(process)
                plan = signed["plan_sha256"]
                args = {"plan_sha256":plan, "include_features":[],
                        "acknowledge_assumptions":list(signed["assumptions_to_review"])}
                before = signed["workflow"]
                self.assertEqual(before["stage"], "prebuild")
                self.assertEqual(json.loads((directory/"workflow.json").read_bytes()),before)
                self.assertEqual((before["source_sha256"],before["plan_sha256"]), (source_sha,plan))
                self.assertEqual(before["priority_items"][0]["id"], "note-AC1")
                self.assertIn("note-AC2", before["pending_ids"])
                blocked = json.loads(process.tool("build_frame", args, expect_error=True))
                self.assertFalse(blocked["ok"])
                self.assertFalse(blocked["built"])
                self.assertEqual(set(blocked["workflow"]["pending_ids"]), set(before["pending_ids"]))
                self.assertEqual(json.loads((directory/"workflow.json").read_bytes()), blocked["workflow"])
                self.assertFalse((output/"frame.step").exists())
                self.assertFalse((directory/"built.json").exists())
                for index, (uid, reason) in enumerate((
                    ("note-AC1","Count changes to two but projections do not place either pawl."),
                    ("note-AC2","Through drilling is specified without a location on this view."),
                ), 1):
                    update = {"id":uid, "decision":"unlocated", "targets":[], "reason":reason}
                    reply = process.tool("build_frame", {"plan_sha256":plan, "build_scope":"review_only",
                                                         "evidence_review":[update]})
                    self.assertFalse(reply["built"])
                    saved = reply["workflow"]
                    self.assertEqual(saved["counts"]["reviewed_sources"], index)
                    self.assertIn(uid, saved["deferred_ids"])
                self.assertFalse((output/"frame.step").exists())
                self.assertFalse((directory/"built.json").exists())
                self.assertEqual(json.loads((directory/"workflow.json").read_bytes()), saved)
            with server(context) as process:
                built = process.tool("build_frame", {"plan_sha256":plan, "build_scope":"partial"})
                self.assertTrue((output/"frame.step").is_file())
                self.assertTrue((output/"parametric.FCStd").is_file())
                self.assertTrue((directory/"built.json").is_file())
                for receipt in (built, process.tool("verify_frame", {"plan_sha256":plan})):
                    self.assertTrue(receipt["verified"]["valid"])
                    self.assertEqual(receipt["workflow"]["source_sha256"], source_sha)
                    self.assertEqual(receipt["workflow"]["status"], "partial")
                    self.assertEqual(set(receipt["workflow"]["deferred_ids"]), {"note-AC1","note-AC2"})
                    self.assertEqual(set(receipt["workflow"]["pending_ids"]), set(saved["pending_ids"]))
                validation = json.loads((output/"validation.json").read_bytes())
                choices = validation["drawing_plan"]["model_decision"]["source_review"]
                self.assertEqual({r["id"] for r in choices}, {"note-AC1","note-AC2"})
                verified = json.loads((directory/"verified.json").read_bytes())
                self.assertEqual(verified["workflow"]["stage"], "verified")
                self.assertEqual(verified["workflow"]["counts"]["reviewed_sources"], 2)
                self.assertTrue({"note-AC1","note-AC2"} <= set(verified["workflow"]["audit_open_ids"]))

    def test_existing_low_level_client_keeps_its_build_contract(self):
        with TemporaryDirectory(dir=ROOT) as temporary:
            _, context, output = workshop(Path(temporary), gated=False)
            with server(context) as process:
                signed = signed_frame(process)
                args = {"plan_sha256":signed["plan_sha256"], "include_features":[],
                        "acknowledge_assumptions":list(signed["assumptions_to_review"])}
                built = process.tool("build_frame", args)
                self.assertTrue(built["verified"]["valid"])
                self.assertTrue((output/"frame.step").is_file())


if __name__ == "__main__":
    unittest.main()
