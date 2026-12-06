"""Paired section / developed-view evidence using independently drawn plate geometry."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_detail_joints import _paired_press_candidates, _pressed_geometry, _wires


def drawing(angle=.45,pitch=18.,width=4.4,offsets=(-1.1,.04),missing=None,far_face="intact",extra=False,
            relief=False,mismatched=False,marked_slot=False,foreign_instance=False):
    t=(math.cos(angle),math.sin(angle))
    n=(-t[1],t[0])
    origin=(37.,-93.)
    def world(x,y):
        return tuple(origin[i]+x*t[i]+y*n[i] for i in range(2))
    view=dict(origin=origin,l=t,n=n)
    def line(h,p,q):
        return dict(handle=h,type='LINE',centerline=False,start_xy=world(*p),end_xy=world(*q))
    def arc(h,p,r,lo,hi):
        def at(a):return world(p[0]+r*math.cos(a),p[1]+r*math.sin(a))
        return dict(handle=h,type='ARC',centerline=False,center_xy=world(*p),cos_axis_xy=[r*x for x in t],
                    sin_axis_xy=[r*x for x in n],start_parameter_rad=lo,sweep_rad=hi-lo,start_xy=at(lo),end_xy=at(hi))

    rims=[];skin=[];rise=.8;half_thickness=1.7
    for i,station in enumerate((9.,9.+pitch)):
        radius=width/2
        length=10.+i*3
        k=str(i)
        if missing!='rim'+k:
            rims.extend([arc('EA'+k,(station,-length),radius,math.pi,2*math.pi),
                         arc('FA'+k,(station,length),radius,0,math.pi),
                         line('EB'+k,(station-radius,-length),(station-radius,length)),
                         line('FB'+k,(station+radius,length),(station+radius,-length))])
        if missing=='crown'+k:
            continue
        center=station+offsets[i]
        if mismatched and i==0:
            radius*=1.4
        circ=(radius*radius+rise*rise)/(2*rise)
        alpha=math.atan2(circ-rise,radius)
        crown=arc('CA'+k,(center,half_thickness+rise-circ),circ,alpha,math.pi-alpha)
        if relief and i==0:
            crown=arc('CA'+k,(center,-half_thickness-rise+circ),circ,math.pi+alpha,2*math.pi-alpha)
        if foreign_instance and i==0:
            crown['scope']=(('another_insert',0,2),)
        skin.append(crown)
        if extra and i==0:
            skin.append(arc('AMB',(center+.12,half_thickness+rise-circ),circ,alpha,math.pi-alpha))
        if i!=0 or far_face!='open':
            skin.append(line('BACK'+k,(center-radius,-half_thickness),(center+radius,-half_thickness)))
        if i==0 and far_face=='cut_wall':
            skin.append(line('THRU',(center-radius,-half_thickness),(center-radius,half_thickness)))
    def project(p):
        q=tuple(p[i]-origin[i] for i in range(2))
        return [sum(a*b for a,b in zip(q,t)),sum(a*b for a,b in zip(q,n)),0.]
    wires=list(_wires(rims))
    bounds=(-3,24+pitch)
    skin_mid=world(0,0)
    ribs,_=_pressed_geometry(view,wires,rims,skin,n,t,skin_mid,2*half_thickness,project,
                             dict(origin_drawing_xy=[0,0]),bounds)
    texts=[('OBROUND THRU',world(9,8),'NOTE')] if marked_slot else []
    choices=_paired_press_candidates(view,wires,rims,skin,n,t,skin_mid,2*half_thickness,project,bounds,ribs,texts)
    return ribs,choices


class PairedFormingTests(unittest.TestCase):
    def test_changed_dimensions_and_rotations_expose_two_distinct_station_choices(self):
        for angle,pitch,width,offset in ((0,16.,3.5,-.8),(.57,22.,5.1,1.3),(-.8,28.,6.2,-2.1)):
            with self.subTest(angle=angle):
                strict,choices=drawing(angle,pitch,width,(offset,-.04))
                self.assertEqual(len(strict),1)
                item,=choices
                self.assertAlmostEqual(item['station_delta_mm'],offset)
                self.assertEqual((item['drawing_station_mm'],item['side_station_mm']),(9.,9.+offset))
                for choice,station in [('developed',9.),('section',9.+offset)]:
                    spec=item['options'][choice]
                    self.assertAlmostEqual(spec['width_mm'],width)
                    self.assertAlmostEqual(spec['rise_mm'],.8)
                    for point in spec['ends_xyz']:
                        self.assertAlmostEqual(point[0],station)
                self.assertIn('CA0',item['handles'])
                self.assertIn('CA1',item['anchor_handles'])

    def test_unpaired_ambiguous_open_or_wrong_sections_are_withheld(self):
        for kwargs in (dict(missing='rim1'),dict(missing='crown0'),dict(missing='crown1'),dict(extra=True),
                       dict(far_face='open'),dict(far_face='cut_wall'),dict(mismatched=True),dict(relief=True),
                       dict(offsets=(.9,-1.1)),dict(offsets=(3.9,0)),dict(marked_slot=True),dict(pitch=3.),
                       dict(foreign_instance=True)):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(drawing(**kwargs)[1],[])


if __name__=='__main__':
    unittest.main()
