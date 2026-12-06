"""Geometry regression for round tubes along selected native compound paths."""
import math
from pathlib import Path
import sys
import tempfile
import unittest

import FreeCAD as App
import Part

ROOT=Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT))
from frame_agent_plan import resolve_model_plan
from frame_new_kernel import source_round_tube
from qa.test_frame_agent_plan import _draw, _proposal


class SourceRoundTubeTests(unittest.TestCase):
    def test_resolution_keeps_native_arc_and_line_in_model_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"sample.dxf"
            _draw(path)
            end="0\nENDSEC\n0\nEOF"
            line="0\nLINE\n5\nF1\n8\n0\n10\n50\n20\n240\n11\n50\n21\n50\n"
            path.write_text(path.read_text("ascii").replace(end,line+end),encoding="ascii")
            plan=_proposal()
            plan["members"][1]["profile"]={"round_from_side":True}
            plan["members"][1]["segments"]=[{"kind":"paired_contours","handles":["13","14"]},
                                            {"kind":"centerline","handles":["F1"]}]
            side,_=resolve_model_plan(path,plan)
            member=side["members"][1]
            arc,line=member["source_path_segments"]
            self.assertEqual([arc["kind"],line["kind"]],["arc","line"])
            self.assertEqual(member["path"][arc["last_station"]],[50,50])
            self.assertEqual(member["path"][line["last_station"]],[50,240])
            self.assertNotIn("source_path_segments",side["members"][0])

    def assert_hollow_section(self,solid,origin,normal,radius,wall):
        normal=normal/normal.Length
        wires=solid.slice(normal,normal.dot(origin))
        radii=sorted(w.Length/(2*math.pi) for w in wires if w.isClosed() and (w.CenterOfMass-origin).Length<.04)
        self.assertEqual(len(radii),2)
        for measured,expected in zip(radii,[radius-wall,radius]):
            self.assertAlmostEqual(measured,expected,delta=.02)
        up=App.Vector(0,1,0)
        self.assertFalse(solid.isInside(origin,.001,False))
        self.assertTrue(solid.isInside(origin+up*(radius-wall/2),.001,False))
        self.assertFalse(solid.isInside(origin+up*(radius+.05),.001,False))

    def test_reopened_compound_path_in_both_directions(self):
        # Different radius, turn, proportions, rotation and origin from any frame.
        radius=49.
        theta=math.radians(63)
        spin=.28
        start=App.Vector(-21,13,34)
        def direction(angle):
            return App.Vector(math.cos(spin+angle),0,math.sin(spin+angle))
        def turn(angle):
            return start+direction(0)*(radius*math.sin(angle))+direction(math.pi/2)*(radius*(1-math.cos(angle)))
        arc=[turn(theta*i/8) for i in range(9)]
        lead=start-direction(0)*170
        tail=arc[-1]+direction(theta)*87
        path=[lead,*arc,tail]
        length=170+radius*theta+87
        for reverse in (False,True):
            with self.subTest(reverse=reverse), tempfile.TemporaryDirectory() as tmp:
                chosen=path[::-1] if reverse else path
                segs=[{"kind":"line","last_station":1},{"kind":"arc","last_station":9},{"kind":"line","last_station":10}]
                body,_=source_round_tube(chosen,segs,17.6,1.8)
                filename=str(Path(tmp)/"tube.step")
                body.exportStep(filename)
                reread=Part.read(filename)
                self.assertEqual(len(reread.Solids),1)
                solid=reread.Solids[0]
                self.assertTrue(solid.isValid())
                self.assertAlmostEqual(solid.Volume,math.pi*(8.8**2-7.0**2)*length,delta=.02)
                for p,t in [(lead+direction(0)*.25,direction(0)),((lead+start)/2,direction(0)),
                            (turn(theta/2),direction(theta/2)),((arc[-1]+tail)/2,direction(theta)),
                            (tail-direction(theta)*.25,direction(theta))]:
                    self.assert_hollow_section(solid,p,t,8.8,1.8)

    def test_corner_and_incomplete_primitive_sequence_are_reported(self):
        points=[App.Vector(0,0,0),App.Vector(12,0,0),App.Vector(12,0,15)]
        with self.assertRaisesRegex(ValueError,"未相切"):
            source_round_tube(points,[{"kind":"line","last_station":1},{"kind":"line","last_station":2}],6,1)
        with self.assertRaisesRegex(ValueError,"完整中心线"):
            source_round_tube(points,[{"kind":"line","last_station":1}],6,1)

    def test_adjacent_arcs_turning_in_opposite_directions(self):
        def at(angle):
            return App.Vector(math.cos(angle),0,math.sin(angle))
        pivot=App.Vector(5,-7,10)
        angles=[0.,.32,.64]
        left=[pivot+App.Vector(39*math.sin(a),0,39*(1-math.cos(a))) for a in angles]
        joint=left[-1]
        right=[joint+at(.64)*(53*math.sin(a))-at(.64+math.pi/2)*(53*(1-math.cos(a))) for a in (0.,.47,.94)]
        path=[*left,*right[1:]]
        segments=[{"kind":"arc","last_station":2},{"kind":"arc","last_station":4}]
        body,_=source_round_tube(path,segments,12,1)
        self.assertAlmostEqual(body.Volume,math.pi*(6**2-5**2)*(39*.64+53*.94),delta=.02)
        self.assert_hollow_section(body,left[1],at(.32),6,1)
        self.assert_hollow_section(body,right[1],at(.64-.47),6,1)


if __name__=="__main__":
    unittest.main()
