"""Independent registration, drawing filters, and two directions of projection error."""
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np

from frame_agent_evidence import drawing_snapshot
from frame_projection_compare import _registration,_source_edges,compare_edges,compare_isolated_parts


def edge(points, handle=None, name=None, kind="LINE"):
    result={"points":np.asarray(points),"kind":kind}
    if handle:
        result["refs"]=[{"handle":handle,"occurrence":0}]
    if name:
        result.update(part=name,parts=[name],id=name)
    return result


def ring(x,z,r):
    t=np.linspace(0,2*math.pi,73)
    return np.column_stack([x+r*np.cos(t),z+r*np.sin(t)])


class ProjectionComparison(unittest.TestCase):
    def test_isolation_identifies_an_occluded_contour_without_erasing_assembly_errors(self):
        box=[(0,0),(60,0),(60,40),(0,40),(0,0)]
        hidden=[(15,10),(45,10)]
        absent=[(15,25),(45,25)]
        result=compare_edges([edge(box,'A'),edge(hidden,'B'),edge(absent,'C')],[edge(box,name='outer')])
        coverage=dict(result['coverage'])
        compare_isolated_parts(result,[('back',[hidden]),('front',[box]),('cross',[[(30,0),(30,35)]])])
        by_handle={r['source_refs'][0]['handle']:r['isolated_projection'] for r in result['findings']}
        self.assertEqual(by_handle['B']['components'],[{'part':'back','max_gap_mm':0.}])
        self.assertEqual(by_handle['C']['status'],'no_full_match')
        self.assertEqual(result['coverage'],coverage)
        self.assertEqual(result['status'],'review')

    def test_hole_missing_and_added_model_edge(self):
        outline=[(0,0),(80,0),(80,40),(0,40),(0,0)]
        src=[edge(outline,"10"),edge(ring(18,20,3),"11",kind="CIRCLE")]
        correct=[edge(outline,name="body"),edge(ring(18,20,3),name="bore")]
        self.assertEqual(compare_edges(src,correct)["status"],"matched")
        changed=compare_edges(src,[edge(outline,name="body"),edge([(45,12),(68,12)],name="unwanted")])
        self.assertEqual(changed["status"],"review")
        source,model=changed["findings"]
        self.assertEqual(source["direction"],"source_only")
        self.assertEqual(source["source_refs"],[{"handle":"11","occurrence":0}])
        self.assertEqual(source["bounds_xz_mm"],[15.,17.,21.,23.])
        self.assertGreater(source["max_gap_mm"],10)
        self.assertEqual(model["direction"],"model_only")
        self.assertEqual(model["parts"],["unwanted"])
        self.assertEqual(model["length_mm"],23.)
        self.assertEqual({r["id"] for r in changed["findings"]},
                         {r["finding_id"] for r in changed["plot"]["differences"]})

    def test_crossing_and_colocated_reverse_edges(self):
        src=[edge([(-10,0),(10,0)],"12"),edge([(10,0),(-10,0)],"13")]
        result=compare_edges(src,[edge([(0,-10),(0,10)],name="vertical")])
        self.assertAlmostEqual(result["coverage"]["source_length_mm"],20.)
        self.assertEqual(result["coverage"]["source_matched_fraction"],0.)
        gap,= [row for row in result["findings"] if row["direction"]=="source_only"]
        self.assertEqual(gap["length_mm"],20.)
        self.assertEqual([r["handle"] for r in gap["source_refs"]],["12","13"])

    def test_multi_edge_aperture_prioritized_and_scope_or_branch_prevents_grouping(self):
        outline=[(0,0),(90,0),(90,45),(0,45),(0,0)]
        aperture=[(17,13),(38,21),(35,28),(14,20),(17,13)]
        reference=edge(outline,"11")
        piece=[edge([a,b],str(i+20)) for i,(a,b) in enumerate(zip(aperture,aperture[1:]))]
        model=[edge(outline,name="plate")]
        def results(p):
            return compare_edges([reference,*p],model)["findings"]
        item,=results(piece)
        self.assertEqual(item["geometry"],"closed_source_contour")
        self.assertEqual({r["handle"] for r in item["source_refs"]},{"20","21","22","23"})
        mixed=[*piece[:-1],{**piece[-1],"scope":(("insert-B",),"edge")}]
        self.assertTrue(all(not r.get("geometry") for r in results(mixed)))
        branch=edge([aperture[0],(15,4)],"2A")
        self.assertTrue(all(not r.get("geometry") for r in results([*piece,branch])))

    def test_independent_auxiliary_geometry_is_not_counted_as_frame_evidence(self):
        side={"members":[{"path":[[0,0],[85,0]],"height_mm":12.,"handles":[]}],"landmarks":{}}
        def row(uid,xy1,xy2):
            pts=np.array([xy1,xy2])
            return {"type":"LINE","handle":uid,"occurrence":0,"start_xy":xy1,"end_xy":xy2,
                    "bounds_xy":[*pts.min(axis=0),*pts.max(axis=0)],"effective_layer":"EDGES"}
        rows=[row("1A",[5,6],[52,6]),row("1B",[30,60],[67,60])]
        kept,exclude=_source_edges({"side":side},rows,np.zeros(2),np.ones(2),np.array([-20,-20,100,80]))
        self.assertEqual([e["refs"][0]["handle"] for e in kept],["1A"])
        self.assertEqual(exclude["unregistered_context"],1)

    def test_view_registration_rechecks_anchors_scale_mirror_and_excludes_annotations(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"assembly.dxf"
            tags=[(0,"SECTION"),(2,"ENTITIES")]
            def line(h,l,a,b):
                tags.extend([(0,"LINE"),(5,h),(8,l),(10,a[0]),(20,a[1]),(11,b[0]),(21,b[1])])
            line("1A","CENTER",(100,50),(104,50))
            line("1B","CENTER",(96,50),(96,54))
            line("1C","EDGES",(98,49),(96,49))
            line("1D","DIMENSIONS",(97,48),(96,48))
            line("1E","EDGES",(132,49),(136,49))
            tags.extend([(0,"ENDSEC"),(0,"EOF")])
            source.write_text("".join(f"{k}\n{v}\n" for k,v in tags),encoding="ascii")
            scan,rows=drawing_snapshot(source)
            refs={"bb":{"handle":"1A","point":"start"},"seat_top":{"handle":"1B","point":"end"}}
            plan={"side":{"origin_drawing_xy":[100,50],"drawing_unit_to_mm":25.4,"x_sign":-1,
                          "landmarks":{"bb":[0,0],"seat_top":[101.6,101.6]},"members":[]},
                  "model_decision":{"proposal":{"landmarks":refs,"view_bounds":[95,48,105,55],"revision":"v2"}}}
            # Include a signed section size wide enough to keep the full source line in the extent.
            plan["side"]["dimensions"]={"seat_od":30}
            origin,factors,bounds,reg=_registration(plan,rows,scan["complete_scan"])
            edges,skips=_source_edges(plan,rows,origin,factors,bounds)
            self.assertEqual([row["refs"][0]["handle"] for row in edges],["1C"])
            np.testing.assert_allclose(edges[0]["points"],[[50.8,-25.4],[101.6,-25.4]])
            self.assertEqual(reg["observer_y"],1)
            self.assertGreaterEqual(skips["axis_hidden_annotation_or_border"],2)
            plan["side"]["landmarks"]["bb"]=[8,0]
            with self.assertRaisesRegex(ValueError,"基准"):
                _registration(plan,rows,scan["complete_scan"])
            plan["side"]["landmarks"]["bb"]=[0,0]
            del plan["model_decision"]["proposal"]["view_bounds"]
            with self.assertRaisesRegex(ValueError,"版次"):
                _registration(plan,rows,scan["complete_scan"])
