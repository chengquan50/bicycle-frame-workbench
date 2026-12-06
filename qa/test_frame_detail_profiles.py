"""The rear-plate trace must work without an INSERT and detect missing machined holes."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from frame_detail_profiles import dropout_audit,profile_card,source_profiles


def write_fixture(dst,open_slot=True,tangent_ear=False,open_rim=False):
    rows=[]
    def record(kind,codes):
        for k,v in [(0,kind),(5,format(len(rows)+100,"X")),(8,"plate"),*codes]:
            rows.extend((str(k),str(v)))
    def line(a,b):
        record("LINE",[(10,a[0]),(20,a[1]),(11,b[0]),(21,b[1])])
    for a,b in zip([(-25,-15),(40,-15),(40,15),(-25,15),(-25,5)],
                   [(40,-15),(40,15),(-25,15),(-25,5),(15,5)]):
        if tangent_ear and a==(40,15):
            line(a,(5,15));line((-5,15),b)
            if not open_rim:
                record("CIRCLE",[(10,0),(20,15),(40,5)])
            record("CIRCLE",[(10,0),(20,15),(40,1.5)])
        else:
            line(a,b)
    line((40,-15),(-25,-15))  # A repeated visible segment is not a branch.
    if open_slot:
        record("ARC",[(10,15),(20,0),(40,5),(50,270),(51,90)])
    line((15,-5),(-25,-5)); line((-25,-5),(-25,-15))
    if tangent_ear:
        record("LWPOLYLINE",[(90,2),(70,1),(10,-5),(20,0),(42,1),(10,5),(20,0),(42,1)])
    else:
        record("CIRCLE",[(10,0),(20,0),(40,5)])
    record("CIRCLE",[(10,30),(20,5),(40,2)])
    record("ARC",[(10,30),(20,5),(40,2.5),(50,90),(51,360)])
    dst.write_text("\n".join(["0","SECTION","2","ENTITIES",*rows,"0","ENDSEC","0","EOF",""]),encoding="ascii")


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file=Path(tmp.name)/"plate.dxf"
        write_fixture(self.file)
        self.side={"origin_drawing_xy":[0,0],"landmarks":{"rear_axle":[0,0]}}

    def test_split_ear_rim_with_polyline_axle_and_missing_rim(self):
        write_fixture(self.file,tangent_ear=True)
        profile,=source_profiles(self.file,[0,0])
        self.assertEqual(profile["boundary_method"],"source_endpoint_split_faces")
        self.assertAlmostEqual(max(p[1] for p in profile["outer_xy"]),20.,delta=.04)
        self.assertEqual(len(profile["hole_edges"]),2)
        self.assertEqual(profile["slot"]["width_mm"],10)
        write_fixture(self.file,tangent_ear=True,open_rim=True)
        self.assertEqual(source_profiles(self.file,[0,0]),[])

    def test_flattened_curves_close_around_a_slot_and_thread_symbol(self):
        p,=source_profiles(self.file,[0,0])
        self.assertEqual(p["source_scope"],"modelspace")
        self.assertEqual(p["slot"]["width_mm"],10)
        self.assertEqual(p["slot"]["straight_depth_mm"],40)
        self.assertEqual(len(p["hole_edges"]),1)
        self.assertEqual(p["thread_symbols"][0]["symbol_major_diameter_mm"],5)
        self.assertEqual(profile_card(self.file,self.side)["thread_symbols"][0]["bore_mm"],4)
        write_fixture(self.file,False)
        self.assertEqual(source_profiles(self.file,[0,0]),[])

    def test_audit_rejects_a_filled_or_shifted_through_hole(self):
        import FreeCAD as App
        import Part
        from frame_new_kernel import profile_shape
        profile,=source_profiles(self.file,[0,0])
        plan={"side":self.side,"sections":{"dropout_profile":profile}}
        plate=profile_shape(plan,-4,{"dropout_thickness":3},[])
        paired={"Dropout L":plate,"Dropout R":plate.translated(App.Vector(0,5,0))}
        valid=dropout_audit(self.file,self.side,paired)
        self.assertEqual(valid["status"],"matched")
        f=valid["plates"][0]["faces"][0]
        self.assertEqual((f["inner_loops"],f["slot_cap_diameter_mm"],f["thread_symbol_bores_measured_mm"]),
                         (1,10,[4]))
        # Bore has correct diameter but is in a different location.
        original=profile["hole_edges"][0]
        shifted=[{key:[p[0]+3,p[1]] for key,p in edge.items()} for edge in original]
        profile["hole_edges"]=[shifted]
        paired["Dropout R"]=profile_shape(plan,1,{"dropout_thickness":3},[])
        wrong=dropout_audit(self.file,self.side,paired)
        self.assertEqual(wrong["status"],"mismatch")
        self.assertGreater(wrong["plates"][1]["faces"][0]["max_gap_mm"],2)
        profile["hole_edges"]=[]
        paired["Dropout R"]=profile_shape(plan,1,{"dropout_thickness":3},[])
        self.assertEqual(dropout_audit(self.file,self.side,paired)["status"],"mismatch")

    def test_clear_spacing_uses_physical_inner_faces_with_either_label_order(self):
        import FreeCAD as App
        from frame_new_kernel import profile_shape
        profile,=source_profiles(self.file,[0,0])
        lower=profile_shape({"side":self.side,"sections":{"dropout_profile":profile}},
                            -58,{"dropout_thickness":3},[])
        upper=lower.translated(App.Vector(0,113,0))
        def check(left,right):
            return dropout_audit(self.file,self.side,{"Dropout L":left,"Dropout R":right})
        with patch("frame_detail_profiles._transverse_dimensions",return_value={"gap":110.,"thickness":3.,"handles":[]}):
            for left,right in [(lower,upper),(upper,lower)]:
                result=check(left,right)
                self.assertEqual((result["status"],result["measured_clear_spacing_mm"]),("matched",110.))
            wrong=check(upper.translated(App.Vector(0,5,0)),lower)
            self.assertEqual((wrong["status"],wrong["measured_clear_spacing_mm"]),("mismatch",115.))
            self.assertIn("原图 110 mm",wrong["reason"])
            overlap=check(lower.translated(App.Vector(0,1,0)),lower)
            self.assertEqual((overlap["status"],overlap["measured_clear_spacing_mm"]),("mismatch",-2.))

    def test_one_connected_stay_does_not_prove_contact_for_the_other(self):
        import FreeCAD as App, Part
        from types import SimpleNamespace
        from frame_new_kernel import profile_shape
        from frame_detail_audit import _stay_plate_checks
        body=self.file.read_text("ascii")
        mark="0\nENDSEC\n0\nEOF"
        source=""
        for h,z in (("FF9",3),("FFA",-3)):
            source+=f"0\nLINE\n5\n{h}\n8\nCENTER\n10\n38\n20\n{z}\n11\n120\n21\n{z}\n"
        self.file.write_text(body.replace(mark,source+mark),encoding="ascii")
        sheet,=source_profiles(self.file,[0,0])
        members=[{"name":"U","role":"seatstay","width_mm":10,"height_mm":10},
                 {"name":"D","role":"chainstay","width_mm":10,"height_mm":10}]
        specs=[{**m,"segments":[{"kind":"centerline","handles":[h]}]} for m,h in zip(members,("FF9","FFA"))]
        plan={"side":{**self.side,"members":members},"sections":{"dropout_profile":sheet},
              "model_decision":{"proposal":{"members":specs}}}
        objects=[]
        for hand,y in (("L",55),("R",-58)):
            plate=profile_shape(plan,y,{"dropout_thickness":3},[])
            objects.append(SimpleNamespace(Label="Dropout "+hand,Shape=plate))
            for i,(name,start,z) in enumerate((("U",40,3),("D",42,-3)),1):
                objects.append(SimpleNamespace(Label=f"{i:02d} {name} {hand}",Shape=Part.makeBox(
                    30,2,2,App.Vector(start,y,z-1))))
        pair={"gap":110,"thickness":3,"handles":["B10"]}
        audit={"status":"matched","transverse_source_mm":pair}
        trace={"mapping":"rear_to_front_fraction","stations":[[0,56.5],[1,8]],"handles":["B10","B11"]}
        # Isolate joint classification from transverse pattern detection (exercised in its own DXF tests).
        with patch("frame_infer_sections._projection_views",return_value=[{**pair,"l":[1,0]}]), \
             patch("frame_infer_sections._transverse",return_value=trace):
            results=_stay_plate_checks(self.file,plan,objects,audit)
        self.assertEqual([r["status"] for r in results],["matched","matched","mismatch","mismatch"])
        self.assertEqual([r["measured"]["terminal_gap_mm"] for r in results],[0.,0.,2.,2.])
        self.assertTrue(all(r["measured"]["closest_plate_xyz_mm"] for r in results))
        with patch("frame_infer_sections._projection_views",return_value=[]):
            unresolved=_stay_plate_checks(self.file,plan,objects,audit)
        self.assertTrue(all(r["status"]=="unresolved" and "gap_mm" in r["measured"] for r in unresolved))


if __name__=="__main__":
    unittest.main()
