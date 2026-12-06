"""A blank-sheet, rotated tube projection with separately anchored bore and end dimension."""
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_drawing_drills import _entry_marks,drill_candidates,resolve_drills
from frame_drawing_drills_cad import apply_drill,audit_drills,measure_drill


class RadialDrills(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name)

    def sheet(self,*,angle=.43,missing="",offset=0,thread=False,host="bb",notes=(),extra_circle=False,leaders=()):
        rows=[]; origin=(322.,-127.); od=38.;length=71.; station=22.;radius=1.7
        fwd=(math.cos(angle),math.sin(angle)); side=(-fwd[1],fwd[0])
        def paper(u,v):
            return [origin[i]+u*fwd[i]+v*side[i] for i in range(2)]
        def record(name,kind,fields):
            if missing!=name:
                handle=format(len(rows)+120,"X")
                rows.extend(((0,kind),(5,handle),(8,"EDGE"),*fields))
                return handle
        def xy(key,point):
            return [(key,point[0]),(key+10,point[1])]
        def edge(name,a,b,style="Continuous"):
            record(name,"LINE",[(6,style),*xy(10,a),*xy(11,b)])
        start=95 if host=="bb" else 0
        a,b=paper(start,0),paper(start+length,0); circle=paper(start+station,0)
        for name,u in (("reference",start),("far",start+length)):
            edge(name,paper(u,-od/2),paper(u,od/2))
        for name,v in (("wall",-od/2),("other",od/2)):
            edge(name,paper(start,v),paper(start+length,v))
        if host=="bb":
            edge("axis",paper(0,0),b,"CENTER")
            record("rim","CIRCLE",[*xy(10,paper(0,0)),(40,od/2)])
        record("small","CIRCLE",[*xy(10,circle),(40,radius)])
        if thread:
            record("arc","ARC",[*xy(10,circle),(40,2.),(50,0.),(51,270)])
        record("callout","DIMENSION",[(70,3),(42,radius*2),(1,"M4" if thread else "<>"),
                                      *xy(10,paper(start+station,radius))])
        record("where","DIMENSION",[(70,1),(42,station),*xy(10,a),*xy(13,paper(start+station,offset)),*xy(14,a)])
        note_refs=[record("note"+str(i),"TEXT",[(1,text),(40,2.),*xy(10,paper(u,v))]) for i,(text,u,v) in enumerate(notes)]
        for i,(j,u,v) in enumerate(leaders):
            record("leader"+str(i),"LEADER",[(76,2),(340,note_refs[j]),*xy(10,paper(u,v)),
                                            *xy(10,paper(*notes[j][1:]))])
        if extra_circle:
            record("alternative","CIRCLE",[*xy(10,paper(start+length-station,0)),(40,radius)])
        path=self.dir/(f"{host}-{angle}-{missing}-{offset}-{thread}.dxf")
        body="\n".join(str(s) for pair in rows for s in pair)
        path.write_text("0\nSECTION\n2\nENTITIES\n"+body+"\n0\nENDSEC\n0\nEOF\n","ascii")
        model_side={"origin_drawing_xy":list(origin),"drawing_unit_to_mm":1,"x_sign":1,"z_sign":1,
                    "lateral_axis":"positive_y_rider_left","landmarks":{"bb":[0.,0.]}}
        if host=="head":
            model_side["landmarks"]={"head_bottom":[0,0],"head_top":[length*fwd[0],length*fwd[1]]}
        else:
            self.assertEqual(host,"bb")
        sections={"values":{host+"_od":od,host+"_id":30.,**({"bb_width":length} if host=="bb" else {})}}
        return path,model_side,sections

    def accepted(self,data,host="bb"):
        c,=drill_candidates(*data)
        request={**c["proposal"],"wall_scope":"entry_wall_to_lumen","reason":"test evidence on rotated broadside and end",
                 "entry_face":"toward_projection" if host=="bb" else "rider_right"}
        if host=="bb":
            request["reference_end_hand"]="rider_left"
        spec,=resolve_drills(*data,[request])
        return c,request,spec

    def test_source_registration_and_counters(self):
        for angle in (.43,1.53,-.79):
            c,request,spec=self.accepted(self.sheet(angle=angle,thread=True))
            self.assertEqual((c["marking"],spec["diameter_mm"],spec["station_mm"]),("M4",3.4,22.))
        self.accepted(self.sheet(host="head"),host="head")
        for kwargs in (dict(missing="axis"),dict(missing="rim"),dict(missing="wall"),dict(missing="small"),
                       dict(missing="other"),dict(missing="where"),dict(missing="callout"),dict(offset=1.5),
                       dict(missing="arc",thread=True)):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(drill_candidates(*self.sheet(**kwargs)),[])
        data=self.sheet()
        _,q,spec=self.accepted(data)
        with self.assertRaises(ValueError):
            resolve_drills(*data,[q,q])
        with self.assertRaises(ValueError):
            resolve_drills(*data,[{**q,"station":q["callout"]}])
        with self.assertRaises(ValueError):
            resolve_drills(*data,[{**q,"entry_face":"rider_left"}])

    def test_scope_and_revision_registration(self):
        p,s,parts=self.sheet()
        # The main-view host is registered even when an auxiliary view sits elsewhere.
        self.assertEqual(len(drill_candidates(p,{**s,"evidence":{"view_bounds":[301,-151,348,-100]}},parts)),1)
        self.assertEqual(len(drill_candidates(p,{**s,"evidence":{"view_bounds":[321,-128,360,-90]}},parts)),1)
        self.assertEqual(drill_candidates(p,{**s,"evidence":{"view_bounds":[0,0,40,30]}},parts),[])
        self.assertEqual(drill_candidates(p,{**s,"evidence":{"revision":"CLIENT REV A"}},parts),[])
        p,s,parts=self.sheet(host="head")
        marker="\n0\nTEXT\n5\nCA20\n8\nTITLE\n10\n322\n20\n-120\n40\n2\n1\nCLIENT REV A"
        p.write_text(p.read_text("ascii").replace("\n0\nENDSEC",marker+"\n0\nENDSEC"),"ascii")
        meta={"view_bounds":[270,-165,430,-50],"revision":"REV A","revision_text":{"handle":"CA20"}}
        self.assertEqual(len(drill_candidates(p,{**s,"evidence":meta},parts)),1)
        self.assertEqual(drill_candidates(p,{**s,"evidence":{**meta,"revision":"REV B"}},parts),[])

    def test_explicit_source_entry_is_independent_of_page_orientation_and_hand(self):
        title=("BB SHELL TOP VIEW - LEFT IS UP / RIGHT IS DOWN",115,27)
        top=("DIA 3.4 DRILL FROM TOP",110,28)
        bottom=("DIA 3.4 DRILL FROM BOTTOM",108,27)
        for angle in (-math.pi/2, math.pi/2):
            for note,sense in [(top,1),(bottom,-1)]:
                with self.subTest(angle=angle,note=note):
                    data=self.sheet(notes=[title,note],angle=angle)
                    c,=drill_candidates(*data);rules=c["source_constraints"]
                    expected_face="toward_projection" if math.sin(angle)*sense>0 else "away_from_projection"
                    expected_hand="rider_left" if angle<0 else "rider_right"
                    self.assertEqual(rules["entry_face"]["required"],expected_face)
                    self.assertEqual(rules["reference_end_hand"]["required"],expected_hand)
                    chosen={**c["proposal"],"wall_scope":"entry_wall_to_lumen","reason":"registered drill note",
                            "reference_end_hand":expected_hand,"entry_face":expected_face}
                    spec,=resolve_drills(*data,[chosen])
                    self.assertEqual(spec["radial"],[0.,0.,sense])
                    for key,reverse in [("entry_face","away_from_projection" if expected_face=="toward_projection" else "toward_projection"),
                                        ("reference_end_hand","rider_right" if expected_hand=="rider_left" else "rider_left")]:
                        wrong={**chosen,key:reverse}
                        with self.assertRaisesRegex(ValueError,rules[key]["required"]):
                            resolve_drills(*data,[wrong])
                        old,=resolve_drills(*data,[wrong],enforce_direction=False)
                        self.assertEqual(old["radial"],spec["radial"])
                        self.assertEqual(old["reference_sign"],spec["reference_sign"])
                        self.assertIn(rules[key]["evidence"][0]["handle"],old["selection_conflict"])
        for key,opts in [
                ("title alone",{"notes":[title]}),
                ("no view owner",{"notes":[top]}),
                ("foreign view",{"notes":[title,top,("FORK DETAIL VIEW",110,28.2)]}),
                ("foreign host in note",{"notes":[title,("SEAT TUBE DIA 3.4 DRILL FROM TOP",110,28)]}),
                ("wrong size",{"notes":[title,("DIA 7.3 DRILL FROM TOP",110,28)]}),
                ("far note",{"notes":[title,(top[0],115,85)]}),
                ("second equal opening",{"notes":[title,top],"extra_circle":True})]:
            with self.subTest(key=key):
                c,=drill_candidates(*self.sheet(angle=-math.pi/2,**opts))
                self.assertEqual(c["source_constraints"]["entry_face"]["status"],"assumed")
        for angle,notes,status in [(-math.pi/2,[title,top,bottom],"conflict"),
                                    (-math.pi/2,[title,("DIA 3.4 DO NOT DRILL FROM TOP",110,28)],"conflict"),
                                    (.43,[title,top],"unsupported")]:
            data=self.sheet(angle=angle,notes=notes)
            c,=drill_candidates(*data)
            self.assertEqual(c["source_constraints"]["entry_face"]["status"],status)
            q={**c["proposal"],"wall_scope":"entry_wall_to_lumen","reason":"negative witness",
               "reference_end_hand":"rider_left","entry_face":"toward_projection"}
            with self.assertRaises(ValueError):
                resolve_drills(*data,[q])
            row,=audit_drills(*data,[q],{})
            self.assertEqual(row["status"],"unresolved")
        self.assertEqual(_entry_marks("从顶面钻入；对壁完整"),["TOP"])
        self.assertEqual(_entry_marks("从底面向上钻孔"),["BOTTOM"])
        self.assertEqual(_entry_marks("上视图；图上方为骑手左侧"),[])
        for wording in ("DRILL FROM BOTTOM BRACKET","DRILL FROM TOP TUBE","DRILL FROM TOP LEFT",
                        "DRILL FROM TOP OF THE DRAWING","DRILL FROM BOTTOM VIEW"):
            self.assertEqual(_entry_marks(wording),[])
        def dxf_text(s):
            return "".join(c if c.isascii() else f"\\U+{ord(c):04X}" for c in s)
        zh=self.sheet(angle=math.pi/2,notes=[(dxf_text("五通俯视图，左侧在图上方"),110,27),
                                               (dxf_text("直径3.4 从底面向上钻孔"),108,30)])
        c,=drill_candidates(*zh)
        self.assertEqual(c["source_constraints"]["entry_face"]["physical_face"],"BOTTOM")
        self.assertEqual(c["source_constraints"]["reference_end_hand"]["required"],"rider_right")

    def test_reopened_wrong_side_is_measured_against_source_even_when_saved_plan_agrees_with_shape(self):
        import FreeCAD as App, Part, Import
        v=App.Vector
        blank=Part.makeCylinder(19,71,v(0,-35.5,0),v(0,1,0)).cut(
            Part.makeCylinder(15,71,v(0,-35.5,0),v(0,1,0)))
        for source_face,other_face in (("TOP","BOTTOM"),("BOTTOM","TOP")):
            data=self.sheet(angle=-math.pi/2,notes=[("BB SHELL TOP VIEW - LEFT IS UP",115,27),
                            (f"DIA 3.4 DRILL FROM {source_face}",110,28)])
            c,=drill_candidates(*data)
            q={**c["proposal"],"entry_face":c["source_constraints"]["entry_face"]["required"],
               "reference_end_hand":"rider_left","wall_scope":"entry_wall_to_lumen","reason":"source note"}
            spec,=resolve_drills(*data,[q])
            wrong={**q,"entry_face":"toward_projection" if q["entry_face"]=="away_from_projection" else "away_from_projection"}
            for mirror in (False,True):
                built={**spec,"radial":[-x for x in spec["radial"]]} if mirror else spec
                doc=App.newDocument()
                try:
                    body=doc.addObject("Part::Feature","Sleeve");body.Label="Bottom bracket"
                    body.Shape=apply_drill(blank,built);doc.recompute()
                    out=self.dir/f"{source_face}-{mirror}.step";Import.export([body],str(out))
                finally:
                    App.closeDocument(doc.Name)
                doc=App.newDocument()
                try:
                    Import.insert(str(out),doc.Name)
                    objects=[o for o in doc.Objects if o.TypeId=="Part::Feature" and o.Shape.Solids]
                    row,_=audit_drills(*data,[wrong],objects)
                    self.assertEqual(row["expected"]["physical_face"],source_face)
                    self.assertEqual(row["status"],"mismatch" if mirror else "matched")
                    self.assertEqual(row["measured"]["physical_face"],other_face if mirror else source_face)
                finally:
                    App.closeDocument(doc.Name)

    def test_explicit_leader_attachment_precedes_proximity(self):
        for tip in ((117,0),(117,1.7)):
            data=self.sheet(angle=-math.pi/2,notes=[("DRILL FROM BOTTOM",175,130)],leaders=[(0,*tip)])
            c,=drill_candidates(*data)
            self.assertEqual(c["source_constraints"]["entry_face"]["physical_face"],"BOTTOM")
        title=("BB SHELL TOP VIEW - LEFT IS UP",115,27);near=("DIA 3.4 DRILL FROM TOP",110,28)
        data=self.sheet(angle=-math.pi/2,notes=[title,near],leaders=[(1,161,-7)])
        c,=drill_candidates(*data)
        self.assertEqual(c["source_constraints"]["entry_face"]["status"],"assumed")
        mismatch=self.sheet(angle=-math.pi/2,notes=[("DIA 12 DRILL FROM BOTTOM",175,130)],leaders=[(0,117,1.7)])
        c,=drill_candidates(*mismatch)
        self.assertEqual(c["source_constraints"]["entry_face"]["status"],"conflict")

    def test_parent_dimensions_match_placed_geometry_but_sibling_dimensions_do_not(self):
        p,s,parts=self.sheet()
        records=p.read_text("ascii").partition("2\nENTITIES\n")[2].partition("0\nENDSEC")[0]
        boundary=records.index("0\nDIMENSION\n")
        geometry,annotations=records[:boundary],records[boundary:]
        def block(name,entities):
            return f"0\nBLOCK\n2\n{name}\n10\n0\n20\n0\n"+entities+"0\nENDBLK\n"
        def insert(name,h):
            return f"0\nINSERT\n5\n{h}\n8\nplaced\n2\n{name}\n10\n0\n20\n0\n"
        def sheet(blocks,entities):
            return "0\nSECTION\n2\nBLOCKS\n"+blocks+"0\nENDSEC\n0\nSECTION\n2\nENTITIES\n"+entities+"0\nENDSEC\n0\nEOF\n"
        geo=block("S",geometry); placement=insert("S","BBF")
        p.write_text(sheet(geo,placement+annotations),"ascii")
        self.assertEqual(len(drill_candidates(p,s,parts)),1)
        p.write_text(sheet(geo+block("T",annotations),placement+insert("T","CCF")),"ascii")
        self.assertEqual(drill_candidates(p,s,parts),[])

    def test_reopened_step_one_wall_and_wrong_cuts(self):
        import FreeCAD as App, Part, Import
        data=self.sheet();_,q,s=self.accepted(data)
        vec=App.Vector
        def tube(width):
            a=vec(0,-width/2,0);y=vec(0,1,0)
            return Part.makeCylinder(19,width,a,y).cut(Part.makeCylinder(15,width,a,y))
        original=tube(71); good=apply_drill(original,s)
        doc=App.newDocument()
        try:
            body=doc.addObject("Part::Feature","Sleeve");body.Label="Bottom bracket";body.Shape=good;doc.recompute()
            out=self.dir/"response.step"
            Import.export([body],str(out))
        finally:
            App.closeDocument(doc.Name)
        doc=App.newDocument()
        try:
            Import.insert(str(out),doc.Name)
            objects=[o for o in doc.Objects if o.TypeId=="Part::Feature" and o.Shape.Solids]
            drill,process=audit_drills(*data,[q],objects)
            self.assertEqual((drill["status"],process["status"]),("matched","unresolved"))
            self.assertEqual(drill["measured"]["diameter_mm"],3.4)
        finally:
            App.closeDocument(doc.Name)
        reversed_entry=apply_drill(original,{**s,"radial":[-x for x in s["radial"]]})
        both=apply_drill(reversed_entry,s)
        shifted=apply_drill(original,{**s,"station_mm":24.})
        center=vec(0,71/2-22,0);outward=vec(*s["radial"])
        blind=original.cut(Part.makeCylinder(1.7,2,center+outward*19.5,-outward))
        for wrong in (original,reversed_entry,both,shifted,blind):
            self.assertFalse(all(c["passed"] for c in measure_drill(wrong,s,1)))
        edited=apply_drill(tube(81),s,{"bb_width":81})
        self.assertTrue(all(c["passed"] for c in measure_drill(edited,s,1,{"bb_width":81})))
        self.assertFalse(all(c["passed"] for c in measure_drill(edited,s,1)))


if __name__=="__main__":
    unittest.main()
