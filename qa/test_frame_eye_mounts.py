"""Two-view width annotations must identify independent structural mounts, including cutouts."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"desktop"/"ezdxf-1.4.4.zip"))

from frame_eye_mounts import infer_eye_mounts


def drawing(path, independent=True, dimension=True, axis=True):
    import ezdxf
    doc=ezdxf.new("R2010")
    doc.units=4
    layout=doc.modelspace()
    body=doc.blocks.new("Link")
    for p in ((0,0),(94,0)):
        for radius in (4,8):
            body.add_circle(p,radius)
    if axis:
        body.add_line((0,0),(94,0),dxfattribs={"linetype":"CENTER"})
    layout.add_blockref("Link",(46,92),dxfattribs={"rotation":90})
    ear=doc.blocks.new("Mount")
    ear.add_arc((0,0),11,-90,90)
    ear.add_line((0,11),(-30,11))
    ear.add_line((-30,11),(-30,-11))
    ear.add_line((-30,-11),(0,-11))
    ear.add_circle((0,0),3)
    ear.add_lwpolyline([(-20,-3),(-12,-3),(-14,3)],close=True)
    if independent:
        layout.add_blockref("Mount",(46,92),dxfattribs={"rotation":90})
    dim=layout.add_aligned_dim(p1=(46,92),p2=(46,186),distance=12,
                               text="18W*<>L*22W" if dimension else "<>")
    dim.dimension.dxf.actual_measurement=94
    dim.render()
    doc.saveas(path)


class EyeMounts(unittest.TestCase):
    def setUp(self):
        self.side={"x_sign":-1,"z_sign":1,"origin_drawing_xy":[71,54],"drawing_unit_to_mm":1,
                   "evidence":{"view_bounds":[0,0,300,300]},"lateral_axis":"positive_y_rider_left"}

    def test_rotated_part_reflected_frame_actual_plate_holes_and_variable_gauge(self):
        from types import SimpleNamespace
        from frame_eye_mounts_cad import make_mounts,measure_mounts,audit_mount
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"drawn.dxf"
            drawing(path)
            mount,=infer_eye_mounts(path,self.side)
            self.assertEqual(mount["center_xz"],[25.,38.])
            self.assertEqual((mount["bore_mm"],mount["span_mm"],mount["window_count"]),(6.,18.,1))
            plan={"side":self.side,"fittings":[mount]}
            params={"eye_mount_1_thickness":4.25}
            parts=dict(make_mounts(plan,params,[],[]))
            self.assertAlmostEqual(parts["Eye mount 1 L"].BoundBox.YMin,9.,places=4)
            self.assertAlmostEqual(parts["Eye mount 1 L"].BoundBox.YMax,13.25,places=4)
            self.assertTrue(all(r["passed"] for r in measure_mounts(plan,params,parts)))
            objs=[SimpleNamespace(Label="unknown"+str(i),Shape=s) for i,s in enumerate(parts.values())]
            self.assertEqual(audit_mount(mount,objs)[0],"matched")
            self.assertEqual(audit_mount(mount,objs[:1])[0],"missing")
            # Replacing an outlined cutout by a filled plate must fail end face QA.
            damaged={**mount,"holes":[w for w in mount["holes"] if len(w)==2]}
            solid=dict(make_mounts({**plan,"fittings":[damaged]},params,[],[]))
            self.assertTrue(any(not r["passed"] for r in measure_mounts(plan,params,solid)))
            objs=[SimpleNamespace(Label=k,Shape=s) for k,s in solid.items()]
            self.assertEqual(audit_mount(mount,objs)[0],"mismatch")

    def test_independent_placed_structure_widths_axis_and_selected_view_are_required(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/"drawn.dxf"
            for option in ("independent","dimension","axis"):
                drawing(path,**{option:False})
                self.assertEqual(infer_eye_mounts(path,self.side),[])
            drawing(path)
            other={**self.side,"evidence":{"view_bounds":[80,12,220,90]}}
            self.assertEqual(infer_eye_mounts(path,other),[])

    def test_tangent_and_adjacent_hidden_and_end_rails_constrain_a_coped_foot(self):
        import FreeCAD as App,Part
        from frame_eye_mounts import _backing_foot
        from frame_eye_mounts_cad import _foot_shape
        from types import SimpleNamespace
        from frame_eye_mounts_cad import _mount_interface
        place=[dict(handle="A1",row=0,column=0)]
        def line(h,a,b,style="CONTINUOUS"):
            return dict(handle=h,start_xy=a,end_xy=b,type="LINE",effective_linetype=style,insert_path=place)
        rows=[line("B1",(20.,6.),(45.,6.)),line("B2",(20.,8.),(45.,8.),"DASHED"),
              line("B3",(20.,10.),(45.,10.),"DASHED"),line("C1",(20.,6.),(20.,10.)),line("C2",(45.,6.),(45.,10.))]
        side={"members":[dict(name="Lower strut",role="main",width_mm=16.,height_mm=16.,path=[[0,0],[90,0]])]}
        item={"center_xz":[38.,24.],"span_mm":18.,"bore_mm":5.,"handles":["B1"]}
        foot=_backing_foot(rows,{"insert_path":place},item,side)
        self.assertEqual(foot["radial_levels_mm"],[6.,8.,10.])
        self.assertIsNone(_backing_foot(rows[:-1],{"insert_path":place},item,side))
        wrong=[*rows];wrong[1]=line("B2",(20.,7.6),(45.,7.6),"DASHED")
        self.assertIsNone(_backing_foot(wrong,{"insert_path":place},item,side))
        cylinder=Part.makeCylinder(8.,90.,App.Vector(),App.Vector(1,0,0))
        l=Part.makeBox(25.,2.,14.,App.Vector(20,9,6));r=Part.makeBox(25.,2.,14.,App.Vector(20,-11,6))
        shapes={"01 Lower strut":cylinder,"Eye mount 1 L":l,"Eye mount 1 R":r}
        item={**item,"backing_foot":foot}
        result=_foot_shape(item,1,{},shapes)
        objs=[SimpleNamespace(Label=n,Shape=s) for n,s in shapes.items()]
        self.assertEqual(_mount_interface(item,objs,objs[1:],side)[0],"missing")
        joined=objs+[SimpleNamespace(Label="unknown native part",Shape=result)]
        self.assertEqual(_mount_interface(item,joined,objs[1:],side)[0],"matched")
        self.assertLess(result.common(cylinder).Volume,.001)
