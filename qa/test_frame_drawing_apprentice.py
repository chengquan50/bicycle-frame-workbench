"""Teaching examples never authorize drawing references or select a CAD operation."""
import unittest
from unittest.mock import Mock

from frame_drawing_apprentice import candidate_id, method_card, review_choices


class DrawingApprentice(unittest.TestCase):
    def setUp(self):
        self.plan={"source_sha256":"a"*64,"model_decision":{"proposal":{}}}
        self.part={"axis":"9A@2","end_ring":"17@1","registration":"D4","reason":"example inference"}
        self.other={**self.part,"end_ring":"17@2"}
        self.rows=[{"proposal":p,"source_refs":[{"handle":"17","occurrence":i}]}
                   for i,p in enumerate((self.part,self.other),1)]

    def find(self,topic):
        return self.rows if topic=="turned_mount" else []

    def test_unassessed_method_keeps_other_evidence_and_review(self):
        def find(topic):
            if topic=="tube_section":
                raise ValueError("missing view registration")
            return self.find(topic)
        overview=method_card("overview",self.plan,find)
        self.assertEqual(overview["drawing_candidates"],{"turned_mount":2,"radial_hole":0,"formed_plate":0,
                                                        "eye_link":0,"pivot_carrier":0})
        self.assertIn("tube_section",overview["unassessed"])
        self.assertEqual(method_card("tube_section",self.plan,find)["status"],"source_unavailable")
        audit=review_choices(self.plan,find,[])
        self.assertEqual(len(audit["items"]),2)
        self.assertIn("tube_section",audit["unassessed"])
        with self.assertRaises(ValueError):
            review_choices(self.plan,find,[{"id":"tube_section-old","reason":"unsupported"}])

    def test_before_registration_only_teaches(self):
        discover=Mock(side_effect=AssertionError("no datum has been registered"))
        result=method_card("turned_mount",None,discover)
        self.assertIn("counterexample",result["lesson"])
        self.assertNotIn("candidates",result)
        discover.assert_not_called()

    def test_forming_station_is_a_build_decision(self):
        proposal={"bridge":"bridge-3","candidate":"rib-9"}
        def find(topic):
            return [{"proposal":proposal,"station_delta_mm":.5}] if topic=="formed_plate" else []
        page=method_card("formed_plate",self.plan,find)
        self.assertEqual((page["submit_tool"],page["submit_field"]),("build_frame","formed_plate_choices"))
        self.assertEqual(review_choices(self.plan,find,[])["items"][0]["status"],"needs_review")
        for basis,status in (("section","in_plan"),("defer","deferred")):
            choices=[{**proposal,"station_basis":basis,"reason":"Both projections examined."}]
            checked=review_choices(self.plan,find,[],formed_choices=choices)["items"][0]
            self.assertEqual((checked["station_basis"],checked["status"]),(basis,status))

    def test_old_rejection_does_not_cover_new_mounting_evidence(self):
        before=method_card("turned_mount",self.plan,self.find)["candidates"][0]
        uid=before["candidate_id"]
        decision=[{"id":uid,"reason":"Previous export left a gap."}]
        versions={uid:[before["evidence_version"]]}
        self.assertEqual(review_choices(self.plan,self.find,decision,versions=versions)["items"][0]["status"],"deferred")
        self.rows[0]["proposal"]["fit_hidden_to"]="member-3"
        self.rows[0]["source_refs"].append({"handle":"50","occurrence":0})
        revised=method_card("turned_mount",self.plan,self.find)["candidates"][0]
        self.assertEqual(uid,revised["candidate_id"])
        review=review_choices(self.plan,self.find,decision,versions=versions)["items"][0]
        self.assertEqual(review["status"],"needs_review")
        self.assertIn("member-3",review["review_hint"])
        self.assertEqual(review_choices(self.plan,self.find,decision,versions={uid:[revised["evidence_version"]]})
                         ["items"][0]["status"],"deferred")

    def test_separate_occurrences_and_student_decisions(self):
        page=method_card("turned_mount",self.plan,self.find,limit=1)
        self.assertEqual(page["next_offset"],1)
        self.assertNotIn("reason",page["candidates"][0]["proposal"])
        self.assertEqual(self.part["reason"],"example inference")
        self.assertEqual(self.plan["model_decision"]["proposal"],{})
        uid=page["candidates"][0]["candidate_id"]
        self.assertNotEqual(uid,candidate_id("turned_mount",self.other,self.plan["source_sha256"]))
        self.assertNotEqual(uid,candidate_id("turned_mount",self.part,"b"*64))
        self.plan["model_decision"]["proposal"]["turned_parts"]=[dict(self.other,name="support",reason="source")]
        statuses=lambda skip:[r["status"] for r in review_choices(self.plan,self.find,skip)["items"]]
        self.assertEqual(statuses([]),["needs_review","in_plan"])
        self.assertEqual(statuses([{"id":uid,"reason":"无法确定该侧与部件的连接"}]),["deferred","in_plan"])
        with self.assertRaises(ValueError):
            statuses([{"id":"old-id","reason":"旧图"}])
