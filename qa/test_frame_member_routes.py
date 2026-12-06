"""Route choices must survive native CAD winding and preserve real joining evidence."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from qa.test_frame_agent_plan import _draw, _proposal
from frame_agent_plan import resolve_model_plan
from frame_choice_tools import cards


class MemberRouteTests(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.dxf=Path(scratch.name)/"routes.dxf"
        _draw(self.dxf)
        drawing=self.dxf.read_text(encoding="ascii").replace("%%c24*1.2T","%%c24*1.2T OVAL(20*16)")
        def line(handle,a,b):
            return f"0\nLINE\n5\n{handle}\n8\n0\n10\n{a[0]}\n20\n{a[1]}\n11\n{b[0]}\n21\n{b[1]}\n"
        lines=(line("20",(-70,145),(-360,15))+
               line("21",(-70,145),(0,130))+
               line("22",(165,44),(0,130))+
               line("23",(150,190),(0,130))+
               line("24",(165,44),(0,135)))
        self.dxf.write_text(drawing.replace("0\nENDSEC\n0\nEOF",lines+"0\nENDSEC\n0\nEOF"),encoding="ascii")
        self.plan=_proposal()
        self.tube={"name":"Long upper stay","role":"seatstay","section":"curved",
                   "segments":[{"kind":"centerline","handles":[str(n)]} for n in (20,21,22)],
                   "profile":{"stock_text":"E","oval_side_height":"first"},
                   "interpretation":"Twin rails join the front tube beyond the seat."}
        self.plan["members"].insert(0,self.tube)

    def test_reversed_entities_combined_note_and_midspan_join(self):
        side,_=resolve_model_plan(self.dxf,self.plan)
        tube=side["members"][0]
        self.assertEqual(tube["section"],"seatstay")
        self.assertEqual(tube["path"],[[165,44],[0,130],[-70,145],[-360,15]])
        self.assertEqual((tube["height_mm"],tube["width_mm"],tube["wall_mm"]),(20,16,1.2))

    def test_gap_and_declared_winding(self):
        self.tube["segments"][0]["reverse"]=False
        with self.assertRaisesRegex(ValueError,"连接"):
            resolve_model_plan(self.dxf,self.plan)
        del self.tube["segments"][0]["reverse"]
        self.tube["segments"][-1]["handles"]=["24"]
        with self.assertRaisesRegex(ValueError,"连接"):
            resolve_model_plan(self.dxf,self.plan)

    def test_open_front_end_is_rejected(self):
        self.tube["segments"][-1]["handles"]=["23"]
        self.tube["profile"]={"stock_text":"E"}
        # Move the section annotation next to the changed tube to isolate the joint check.
        text=self.dxf.read_text(encoding="ascii").replace("170\n20\n55","140\n20\n110")
        self.dxf.write_text(text,encoding="ascii")
        with self.assertRaisesRegex(ValueError,"未接到"):
            resolve_model_plan(self.dxf,self.plan)


class RouteCardTests(unittest.TestCase):
    def test_connectivity_observed_at_real_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            drawing=Path(tmp)/"branches.dxf"
            records=[(0,"SECTION"),(2,"HEADER"),(9,"$INSUNITS"),(70,4),(0,"ENDSEC"),(0,"SECTION"),(2,"ENTITIES")]
            def line(handle,a,b,layer="CENTER"):
                records.extend([(0,"LINE"),(5,handle),(8,layer),(10,a[0]),(20,a[1]),(11,b[0]),(21,b[1])])
            # First two lines join and the second is reversed. A gap breaks the third.
            line("30",(0,0),(10,0))
            line("31",(20,0),(10,0))
            line("32",(20.02,0),(30,0))
            # A fork and a through-axis crossing are both ambiguous.
            line("40",(0,10),(10,10))
            line("41",(10,10),(20,10))
            line("42",(10,10),(15,15))
            line("50",(0,20),(10,20))
            line("51",(10,20),(20,20))
            line("52",(10,16),(10,24))
            # Same coordinates on separate layers, and an elbow on one layer.
            line("60",(0,30),(10,30))
            line("61",(10,30),(20,30),"CENTER2")
            line("70",(0,40),(10,40))
            line("71",(10,40),(20,43))
            records.extend([(0,"ENDSEC"),(0,"EOF")])
            drawing.write_text("".join(f"{k}\n{v}\n" for k,v in records),encoding="ascii")
            overview=cards(drawing,{"family":"overview"})["groups"]["axes"]
            routes=[row.split("chain=")[1].split(" ")[0] for row in overview["rows"] if "chain=" in row]
            self.assertEqual(routes,["30;-31"])
            self.assertTrue({"30","31","32","42","52","61","71"}.issubset(overview["handles"]))

    def test_only_transverse_endpoints_on_a_finite_host_are_shown(self):
        from frame_choice_tools import _interior_hosts
        def axis(a,b):
            return {"start_xy":a,"end_xy":b,"bounds_xy":[min(a[0],b[0]),min(a[1],b[1]),
                                                         max(a[0],b[0]),max(a[1],b[1])]}
        host=axis((12,-20),(72,60))
        branch=axis((-17,26),(42,20))
        through=axis((32,20),(52,20))
        outside=axis((54,68),(78,68))
        collinear=axis((36,12),(42,20))
        self.assertEqual(_interior_hosts(branch,1,[host],.001),[host])
        self.assertFalse(_interior_hosts(branch,0,[host],.001))
        self.assertFalse(_interior_hosts(through,0,[host],.001))
        self.assertFalse(_interior_hosts(outside,1,[host],.001))
        self.assertFalse(_interior_hosts(collinear,1,[host],.001))


if __name__=="__main__":
    unittest.main()
