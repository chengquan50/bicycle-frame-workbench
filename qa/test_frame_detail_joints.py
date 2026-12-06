"""Geometric controls for multiview registration and formed details on bridge plates."""
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_detail_joints import _measured_stay, _pressed_geometry, _registered_views, _wires, infer_joint_details


def line(handle,start,end,center=False):
    return dict(handle=handle,type='LINE',scope=(),centerline=center,start_xy=start,end_xy=end)


def arc(handle,center,r,start,end):
    def at(t):return [center[0]+r*math.cos(t),center[1]+r*math.sin(t)]
    return dict(handle=handle,type='ARC',scope=(),centerline=False,center_xy=center,
                start_xy=at(start),end_xy=at(end),cos_axis_xy=[r,0],sin_axis_xy=[0,r],
                start_parameter_rad=start,sweep_rad=end-start)


class JointEvidenceTests(unittest.TestCase):
    def test_width_dimension_requires_both_plate_edges_and_mirrored_axes(self):
        angle=.48;t=(math.cos(angle),math.sin(angle));n=(-t[1],t[0]);o=(141.2,-68.8)
        def paper(u,v):return [o[0]+u*t[0]+v*n[0],o[1]+u*t[1]+v*n[1]]
        dims=[dict(handle='1',scope=(),measurement=88.,extension1_xy=paper(0,-44),extension2_xy=paper(0,44))]
        raw=[line(str(i),paper(-8,y),paper(16,y)) for i,y in enumerate((44,47,-44,-47),2)]
        side={'origin_drawing_xy':[0.,0.],'landmarks':{'rear_axle':paper(0,-80)},
              'members':[{'role':'chainstay','path':[paper(0,-80),paper(180,-80)]}]}
        sections={'values':{'rear_spacing':88.,'dropout_thickness':3.}}
        self.assertFalse(list(_registered_views(dims,raw[1:],side,sections)))
        view,=list(_registered_views(dims,raw,side,sections))
        axes=[line('A',paper(18,40),paper(109,21),True),line('B',paper(109,-21),paper(18,-40),True)]
        self.assertIsNone(_measured_stay(view,axes[:1]))
        measured=_measured_stay(view,axes)
        self.assertEqual([s[1] for s in measured['stations']],[40,30.5,21])
        self.assertEqual(set(measured['handles'])-set(view['handles']),{'A','B'})
        # Exercise the public production dispatcher, including the no-evidence fallback.
        for sketch,expected in ((raw+axes,measured), (raw[1:]+axes,None), (raw+axes[:1],None)):
            with patch("frame_detail_joints._read_annotations",return_value=(dims,[],sketch)):
                details=infer_joint_details(None,side,dict(sections,sections={}))
            self.assertEqual(details["transverse_paths"].get("chainstay"),expected)

    def test_capsule_without_registered_side_arc_is_not_an_emboss(self):
        view={'origin':[0,0],'l':[1,0],'n':[0,1]}; lo=arc('1',[30,-8],2,math.pi,2*math.pi)
        hi=arc('2',[30,8],2,0,math.pi); a=line('3',hi['end_xy'],lo['start_xy']);b=line('4',lo['end_xy'],hi['start_xy'])
        group=[lo,hi,a,b];wires=list(_wires(group));angle=math.atan2(1.5,2.)
        def detect(x):
            g=arc('5',[x,.5],2.5,angle,math.pi-angle)
            return _pressed_geometry(view,wires,group,[g],(0,1),(1,0),(0,1),2.,lambda p:[p[0],p[1],0.],
                                     {'origin_drawing_xy':[0,0]},(0,90))[0]
        self.assertEqual(detect(35.),[])
        rib,=detect(30.)
        self.assertEqual((rib['width_mm'],rib['rise_mm'],rib['radius_mm'],rib['side']),(4.,1.,2.5,1))

    def test_gap_dimension_registers_two_placed_instances_and_refuses_mixed_halves(self):
        dims=[dict(handle='A',scope=(),measurement=106.,extension1_xy=[0,53],extension2_xy=[0,-53])]
        side={'origin_drawing_xy':[0,0],'landmarks':{'rear_axle':[0,0]},
              'members':[{'role':'seatstay','path':[[0,0],[220,0]]}]}
        sections={'values':{'rear_spacing':106.,'dropout_thickness':3.5}}
        raw=[]
        for name,sign in [('F1',1),('F2',-1)]:
            for uid,offset in [('E1',0),('E2',3.5)]:
                y=sign*(53+offset)
                raw.append(dict(line(uid,[-13,y],[19,y]),scope=((name,0,0),)))
        view,=_registered_views(dims,raw,side,sections)
        self.assertEqual(set(view['handles']),{'A','F1','F2','E1','E2'})
        raw[-1]['scope']=(('F3',0,0),)
        self.assertEqual(list(_registered_views(dims,raw,side,sections)),[])

    def test_notch_readback_uses_actual_radius_and_registered_center(self):
        try:
            import FreeCAD as App
            import Part
            from frame_detail_joints_cad import measure_plate
        except ImportError:
            self.skipTest('FreeCAD runtime required')
        gauge=2.5
        sheet=Part.makeBox(24,20,gauge,App.Vector(0,-10,0))
        shape=sheet.cut(Part.makeCylinder(4.5,gauge+2,App.Vector(0,0,-1)))
        plate=dict(name='Synthetic connector',normal_xz=[0,1],thickness_mm=gauge,holes=[],
                   notch_datum={'center_xyz':[0,0,gauge/2]},notch_diameter_mm=10.)
        targets={};measured={}
        measure_plate(shape,plate,1,targets,measured)
        self.assertEqual(targets['bridge_1_seat_notch_diameter'],10.)
        self.assertAlmostEqual(measured['bridge_1_seat_notch_diameter'],9.)
        plate['notch_datum']['center_xyz'][0]=1.
        with self.assertRaises(ValueError):measure_plate(shape,plate,1,{}, {})


if __name__=='__main__':unittest.main()
