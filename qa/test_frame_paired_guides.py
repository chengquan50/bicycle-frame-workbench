"""Distinguish one joined two-channel fitting from two separate circular marks."""
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"desktop"/"ezdxf-1.4.4.zip"))
from frame_agent_evidence import drawing_snapshot
from frame_paired_guides import _sections


def end_view(path,joined):
    import ezdxf
    doc=ezdxf.new("R2010");doc.units=4
    block=doc.blocks.new("Housing");space=doc.modelspace()
    for a,b in [((-9.,-4.),(-9.,4.)),((9.,4.),(9.,-4.)),
                ((-9.,-4.),(-5.,-4.)),((-3.,-4.),(3.,-4.)),((5.,-4.),(9.,-4.))]:
        block.add_line(a,b)
    if joined:
        block.add_line((-9.,4.),(9.,4.))
    for cx in (-4.,4.):
        for radius in (1.8,3.4):
            half=math.degrees(math.asin(1./radius))
            block.add_arc((cx,0),radius,-90+half,270-half)
        for sign in (-1,1):
            block.add_line((cx+sign,-4.),(cx+sign,-math.sqrt(1.8**2-1)))
    space.add_blockref("Housing",(0,0))
    doc.saveas(path)


class PairedChannels(unittest.TestCase):
    def test_two_distinct_stations_require_same_symbol_and_coincident_adjacent_native_walls(self):
        from copy import deepcopy
        import numpy as np
        from frame_stay_end_sections import guide_station_symbols
        shape={"basis":"dimensioned_taper","side_end_xz":[0,0],"axis_toward_front_xz":[1,0],
               "shoulder_distance_mm":100.,"handles":["AB"],"sides":{"positive":{"stations":[
                {"distance_mm":0,"height_mm":10},{"distance_mm":100,"height_mm":16}]}}}
        def guide(name,x,r):
            return {"member_role":"seatstay","host_side":"R","side_center_xz":[x,r],"axis_xz":[1,0],
                    "axis_foot_xz":[x,0],"length_mm":9.,"side_normal_offset_mm":r,"handles":[name],
                    "registration_constraints":{"side_handles":[name,"1","2","3","4"],"end_handles":["11","12"]}}
        a,b,c=np.array([0.,5.]),np.array([100.,8.]),np.array([260.,8.])
        walls=[("AB",a,b,()),("BC",b,c,())]
        target=guide("x",40,6.2); other=guide("y",180,8.)
        def proofs(t,second,edges=walls): return guide_station_symbols([t,*second],{"seatstay":shape},edges)
        self.assertTrue(id(target) in proofs(target,[other]))
        self.assertFalse(proofs(target,[]))
        self.assertFalse(proofs(target,[other],[walls[0],("BC",b+[4.,0.],c,())]))
        self.assertFalse(proofs(target,[other],[walls[0],("BC",b,c,("other-view",))]))
        missing=deepcopy(target);missing["side_center_xz"][1]+=.1
        self.assertFalse(proofs(missing,[other]))
        mirror=deepcopy(other);mirror["host_side"]="L"
        self.assertFalse(proofs(target,[mirror]))
        variant=deepcopy(other);variant["registration_constraints"]["side_handles"][1]="different"
        self.assertFalse(proofs(target,[variant]))

    def test_complete_solid_two_different_bore_lengths_and_missing_end_edge(self):
        import FreeCAD as App,Part
        from types import SimpleNamespace
        from frame_paired_guides_cad import make_paired_guide,measure_paired_guide,audit_paired_guide
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"test.dxf"
            end_view(path,True)
            channels,narrow,wide,_=next(_sections(drawing_snapshot(path)[1]))
            item={"axis_xz":[1,0],"axis_foot_xz":[0,0],"center_xz":[0,0],"axial_sign":-1,"wide_depth_mm":6.,
                  "length_mm":12.,"outer_arc_mid":[9.3,3.87],"od_mm":8.,"tip_radius_mm":3.3,
                  "hole_mm":3.6,"wide_bore_mm":6.8,"normal_center_mm":0.,
                  "channel_centers":[c[0] for c in channels],"back_wire":wide[1],"tip_wire":narrow[1]}
            host=Part.makeBox(18,21,8,App.Vector(-9,-10,4))
            shape=make_paired_guide(item,host)
            target=str(Path(tmp)/"guide.step");shape.exportStep(target)
            reopened=Part.read(target)
            self.assertTrue(all(c["passed"] for c in measure_paired_guide(reopened,item,host,"unit")))
            self.assertEqual(audit_paired_guide(item,[SimpleNamespace(Label="anonymous",Shape=reopened)])[0],"matched")
            self.assertEqual(audit_paired_guide(item,[])[0],"missing")
            raised=Part.makeBox(18,21,8,App.Vector(-9,-10,3.94))
            fitted=make_paired_guide(item,raised)
            self.assertTrue(all(c["passed"] for c in measure_paired_guide(fitted,item,raised,"unit")))
            self.assertLess(fitted.common(raised).Volume,.001)
            swapped={**item,"channel_centers":[[0,0],[7,0]]}
            self.assertTrue(any(not c["passed"] for c in measure_paired_guide(reopened,swapped,host,"unit")))
            end_view(path,False)
            self.assertFalse(list(_sections(drawing_snapshot(path)[1])))
