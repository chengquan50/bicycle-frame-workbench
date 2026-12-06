"""Source-review contracts, independent registration, and repeated-view counterexamples."""
import unittest

from frame_coverage_review import compare_source, inventory_page, validate_review


def block(uid="block-10", **fields):
    return {"id": uid, "kind": "named_block", "label": "test geometry", "handles": ["10"],
            "leaf_handles": ["11", "12"], "requires_review": True,
            "role": "unclassified", "occurrences": 1, **fields}


def link(uid="block-10"):
    return {"id": uid, "decision": "linked", "targets": ["piece"], "reason": "geometry"}


class SourceReviewTests(unittest.TestCase):
    def test_reports_all_targets_misplaced_in_source_column(self):
        rows=[link("bridge-1"),link("fitting-2")]
        with self.assertRaisesRegex(ValueError,r"bridge-1, fitting-2.*coverage.*block-10.*include_features"):
            validate_review(rows,{"items":[block()]},["bridge-1","fitting-2"])

    def test_page_prefers_design_evidence_and_yields_every_item_once(self):
        large = block(leaf_handles=list(map(str, range(70))))
        inventory = {"items": [block("context", requires_review=False), large, block("qty", quantity=2)]}
        page = inventory_page(inventory, limit=2)
        self.assertEqual([r["id"] for r in page["items"]], ["qty", "block-10"])
        self.assertEqual(page["review_count"], 2)
        self.assertEqual(page["items"][1]["leaf_handles_total"], 70)
        self.assertEqual(len(large["leaf_handles"]), 70)
        tail = inventory_page(inventory, page["next_offset"], 2)
        self.assertEqual([r["id"] for r in tail["items"]], ["context"])
        self.assertIsNone(tail["next_offset"])
        for offset, limit in ((True, 2), (-1, 2), (0, 0)):
            with self.assertRaises(ValueError):
                inventory_page(inventory, offset, limit)

    def test_reject_unknown_duplicate_and_unexplained_decisions(self):
        inventory = {"items": [block()]}
        for records in ([link("unknown")], [link(), link()], [{**link(), "targets": ["other"]}],
                        [{**link(), "reason": "  "}], [{**link(), "decision": "not_part"}],
                        [{**link(), "targets": []}], [{**link(), "targets": ["piece", "piece"]}],
                        [{**link(), "reason": "a"*1001}], [{**link(), "measured": "pass"}]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                validate_review(records, inventory, ["piece"])
        self.assertEqual(validate_review([link()], inventory, ["piece"]), [link()])
        with self.assertRaisesRegex(ValueError, r"evidence_review\[0\].*other.*piece"):
            validate_review([{**link(), "targets": ["other"]}], inventory, ["piece"])

    def test_handle_coincidence_or_target_measurement_alone_cannot_pass(self):
        source = block()
        target = {"id": "piece", "status": "matched", "handles": ["10", "11", "12"],
                  "measured": {"component": "physical A", "od_mm": 5}}
        raw = {"id": "symbol-10", "status": "matched", "handles": ["10", "11", "12"],
               "expected": {"od_mm": 5}, "measured": {"component": "physical A", "od_mm": 5}}
        for checks in ([], [target], [raw], [target, {**raw, "handles": ["10"]}],
                       [target, {**raw, "measured": {"component": "another body"}}]):
            result = compare_source({"items": [source]}, [link()], checks)
            self.assertEqual(result["counts"]["partial"], 1)
            self.assertEqual(result["outstanding"], 1)
        result = compare_source({"items": [source]}, [link()], [target, raw])
        self.assertEqual(result["counts"]["geometry_linked"], 1)
        self.assertEqual(result["status"], "reviewed")
        both = [{**link(), "targets": ["piece", "second-feature"]}]
        counted = compare_source({"items": [block(quantity=2)]}, both, [target, {**target, "id": "second-feature"}])
        readback = counted["items"][0]["target_readback"]
        self.assertEqual(readback["target_count"], 2)
        self.assertEqual(readback["distinct_named_component_count"], 1)
        self.assertEqual(counted["outstanding"], 1)

    def test_repeats_text_and_quantities_stay_open_after_step_match(self):
        audit = {"id": "piece", "status": "matched", "handles": ["10", "11", "12"],
                 "source_refs": [{"handle": h, "role": "profile", "placement": [{"handle": "10"}]} for h in ("11", "12")],
                 "source_registration": {"lateral_basis": "raw_end_view"},
                 "measured": {"checks": [{"field": "volume", "expected": 102, "measured": 102.1, "passed": True}]}}
        for source in (block(occurrences=2), block(quantity=1), block(kind="revision_note"),
                       block(quantity_changes=[{"previous": 7, "current": 5}])):
            result = compare_source({"items": [source]}, [link()], [audit])
            self.assertEqual(result["items"][0]["status"], "partial")
        self.assertEqual(compare_source({"items": [block()]}, [link()], [audit])["outstanding"], 0)
        flag_only = {**audit, "measured": {"checks": [{"field": "volume", "passed": True}]}}
        self.assertEqual(compare_source({"items": [block()]}, [link()], [flag_only])["outstanding"], 1)
        guessed_side = {**audit, "source_registration": {"lateral_basis": "model_interpreted"}}
        self.assertEqual(compare_source({"items": [block()]}, [link()], [guessed_side])["outstanding"], 1)
        only_datums = {**audit, "source_refs": [{**r, "role": "span"} for r in audit["source_refs"]]}
        self.assertEqual(compare_source({"items": [block()]}, [link()], [only_datums])["outstanding"], 1)

    def test_context_does_not_close_engineering_or_unsupported_reference(self):
        sources = [block("metadata", requires_review=False, role="context"),
                   block("constraint", role="design_note"), block("unseen"),
                   block("reference", kind="external_reference")]
        review = [{"id": uid, "decision": "not_part", "reason": "背景", "targets": []}
                  for uid in ("constraint", "reference")]
        result = compare_source({"items": sources}, review, [])
        self.assertEqual(result["counts"]["context"], 1)
        self.assertEqual(result["counts"]["classified_context"], 2)
        self.assertEqual(result["counts"]["unreviewed"], 1)
        self.assertEqual(result["outstanding"], 3)
        dismissed=[{"id":"unseen","decision":"not_part","reason":"推测是背景","targets":[]}]
        self.assertEqual(compare_source({"items":[block("unseen")]},dismissed,[])["outstanding"],1)
        self.assertEqual(compare_source({"items": [], "complete_scan": False}, [], [])["status"], "incomplete")

    def test_retry_only_for_omitted_inner_ring_of_the_exact_selected_outline(self):
        contour = block(kind="isolated_contour", outline_handles=["10", "11"], inner_handles=[["12"]])
        refs = [{"handle": h, "placement": [], "role": "outline"} for h in ("11","10")]
        audit = {"id": "profile-1", "source_registration": {"lateral_basis": "model_interpreted"}, "source_refs": refs}
        inventory = {"items": [contour]}
        row = compare_source(inventory, [], [audit])["items"][0]
        self.assertEqual(row["retry_hint"]["missing_inner_handles"], [["12"]])
        for other in (refs[:1], refs + [{"handle": "12", "placement": [], "role": "hole"}]):
            row = compare_source(inventory, [], [{**audit, "source_refs": other}])["items"][0]
            self.assertNotIn("retry_hint", row)


if __name__ == "__main__":
    unittest.main()
