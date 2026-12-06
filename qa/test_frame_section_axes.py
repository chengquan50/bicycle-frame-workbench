"""Section evidence must follow finite placed walls, regardless of axis order or drawing units."""
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_agent_evidence import drawing_snapshot
from frame_section_axes import SectionAxisCheck


def drawing(path,scale,degrees,wall_height,length,mode):
    groups=[(0,"SECTION"),(2,"HEADER"),(9,"$INSUNITS"),(70,4 if scale==1 else 1),(0,"ENDSEC")]
    theta=math.radians(degrees)
    def point(x,y):
        return [(200+x*math.cos(theta)-y*math.sin(theta))/scale,
                (-90+x*math.sin(theta)+y*math.cos(theta))/scale]
    def line(handle,lo,hi,offset1,offset2,layer="PROFILE"):
        a,b=point(lo,offset1),point(hi,offset2)
        groups.extend([(0,"LINE"),(5,handle),(8,layer),(10,a[0]),(20,a[1]),(11,b[0]),(21,b[1])])
    half=wall_height/2
    if mode=="other_block":
        groups.extend([(0,"SECTION"),(2,"BLOCKS"),(0,"BLOCK"),(2,"REMOTE"),(10,0),(20,0)])
        line("B",0,length,half,half)
        line("C",0,length,-half,-half)
        groups.extend([(0,"ENDBLK"),(0,"ENDSEC")])
    groups.extend([(0,"SECTION"),(2,"ENTITIES")])
    line("A",0,length,0,0,layer="CENTER")
    if mode=="other_block":
        groups.extend([(0,"INSERT"),(5,"70"),(2,"REMOTE"),(10,0),(20,0)])
    else:
        lo,hi=(length*1.1,length*2.1) if mode=="remote" else (0,length)
        taper=.4*half if mode=="taper" else 0
        line("B",lo,hi,half-taper,half+taper)
        if mode!="single":
            line("C",lo,hi,-half+taper,-half-taper)
        if mode=="nested":
            line("D",lo,hi,half*.65,half*.65)
            line("E",lo,hi,-half*.65,-half*.65)
    groups.extend([(0,"ENDSEC"),(0,"EOF")])
    path.write_text("".join(f"{n}\n{v}\n" for n,v in groups),encoding="ascii")
    _,rows=drawing_snapshot(path)
    return {row["handle"]:row for row in rows}


class SectionAxesTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"formed-tube.dxf"
        self.member={"name":"Member","segments":[{"kind":"centerline","handles":["A"]}],
                     "profile":{"width_ref":{"handle":"F","measure":"extent2"},
                                "height_ref":{"handle":"F","measure":"extent1"}}}

    def witness(self,rows,scale):
        class Source:
            bounds=None
            def row(self,ref):
                return rows[ref]
        src=Source()
        src.scale=scale
        return SectionAxisCheck(self.path,src)

    def test_rotated_scaled_and_larger_or_smaller_side_extent(self):
        for scale,degrees,height,width,length in ((1.,31.,17.,43.,140.),(25.4,-68.,69.,28.,355.)):
            with self.subTest(scale=scale):
                rows=drawing(self.path,scale,degrees,height,length,"parallel")
                witness=self.witness(rows,scale)
                result=witness.check(self.member,width,height)
                self.assertEqual(result["status"],"supported")
                pair=result["wall_pairs"][0]
                self.assertEqual(set(pair["walls"]),{"B","C"})
                self.assertEqual(len(pair["stations"]),5)
                for s in pair["stations"]:
                    self.assertAlmostEqual(s["gap_mm"],height,places=3)
                    self.assertTrue(0<s["s_mm"]<length)
                with self.assertRaisesRegex(ValueError,"轴 A.*实线.*内部站距.*壁距"):
                    witness.check(self.member,height,width)

    def test_ambiguous_taper_single_remote_and_coincident_other_block_stay_open(self):
        for mode in ("nested","taper","single","remote","other_block"):
            with self.subTest(mode=mode):
                rows=drawing(self.path,1.,-27.,30.,115.,mode)
                result=self.witness(rows,1.).check(self.member,30.,19.5)
                self.assertEqual(result["status"],"review")
                if mode=="other_block":
                    self.assertTrue(rows["B"]["insert_path"])
                    self.assertEqual(result["wall_pairs"],[])
