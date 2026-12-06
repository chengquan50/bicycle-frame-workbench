"""Exercise the model-plan resolver with an independently dimensioned small DXF."""
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_agent_plan import agent_tool_arguments_schema,resolve_model_plan


def _draw(path,offset=(0,0),head_rise=0.,units=4):
    groups=[]
    def add(*pairs):
        groups.extend(pairs)
    def entity(kind,handle,values):
        add((0,kind),(5,handle),(8,"0"),*values)
    def at(code,p):
        return [(code,p[0]+offset[0]),(code+10,p[1]+offset[1])]
    add((0,"SECTION"),(2,"HEADER"),(9,"$INSUNITS"),(70,units),(0,"ENDSEC"),(0,"SECTION"),(2,"ENTITIES"))
    bb=(0,0);seat=(-30,240);rear=(-360,15)
    bottom=(355,160+head_rise);top=(350,240+head_rise)
    for h,p in (("1",bb),("2",seat),("3",rear),("4",bottom),("5",top),("6",(165,44))):
        entity("POINT",h,at(10,p))
    slope=math.atan2(top[1]-seat[1],top[0]-seat[0])
    nx,ny=-math.sin(slope)*10,math.cos(slope)*10
    for handle,side in (("A",1),("B",-1)):
        entity("LINE",handle,at(10,(seat[0]+nx*side,seat[1]+ny*side))+at(11,(top[0]+nx*side,top[1]+ny*side)))
    entity("CIRCLE","C",at(10,(900,700))+[(40,15)])
    entity("LINE","D",at(10,(-45,240))+at(11,(-15,240)))
    entity("TEXT","E",at(10,(170,55))+[(40,2.5),(1,"%%c24*1.2T")])
    entity("DIMENSION","F",at(10,bottom)+at(13,bottom)+at(14,top)+[(42,math.dist(bottom,top)),(70,1),(1,"%%c30*%%c34*<>")])
    entity("LINE","10",at(10,(777,500))+at(11,(811,500)))
    entity("LINE","11",at(10,(-17,0))+at(11,(17,0)))
    entity("LINE","12",at(10,(0,-17))+at(11,(0,17)))
    for h,r in (("13",46),("14",54)):
        entity("ARC",h,at(10,(0,50))+[(40,r),(50,270),(51,360)])
    add((0,"ENDSEC"),(0,"EOF"))
    path.write_text("".join(f"{code}\n{value}\n" for code,value in groups),encoding="ascii")


def _proposal():
    def pt(h):
        return {"handle":h,"point":"anchor"}
    lm={k:pt(h) for k,h in zip(("bb","rear_axle","seat_bottom","seat_top","head_bottom","head_top"),"131245")}
    return {"topology_reasoning":"侧视图中上下梁在前端分别与头管连接，弯曲下梁连接五通。",
            "landmarks":lm,"uncertainties":[],
            "dimensions":{"head_od":{"handle":"F","measure":"head_outer"},
                          "head_id":{"handle":"C","measure":"diameter"},
                          "seat_od":{"handle":"D","measure":"length"}},
            "members":[{"name":"Top","role":"main","section":"top","interpretation":"两条外边界形成上管。",
                        "segments":[{"kind":"paired_contours","handles":["A","B"]}],"profile":{"round_from_side":True}},
                       {"name":"Bend","role":"main","section":"curved","interpretation":"三点定义下梁的圆弧。",
                        "segments":[{"kind":"arc3","points":[pt("1"),pt("6"),pt("4")]}],"profile":{"stock_text":"E"}}]}


class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"drawing.dxf"
        _draw(self.path)
        self.plan=_proposal()

    def test_seatstay_can_end_on_finite_brace_but_not_distant_brace_or_another_stay(self):
        marker="0\nENDSEC\n0\nEOF"
        def line(h,a,b):
            return f"0\nLINE\n5\n{h}\n8\n0\n10\n{a[0]}\n20\n{a[1]}\n11\n{b[0]}\n21\n{b[1]}\n"
        body=self.path.read_text("ascii")
        original=line("51",(165,44),(165,240))
        upper=line("52",(165,142),(-360,15))
        self.path.write_text(body.replace(marker,original+upper+marker),"ascii")
        def component(name,role,handle):
            return dict(name=name,role=role,section=role,interpretation="按有限原图线段。",
                        profile={"height_ref":{"handle":"C","measure":"diameter"},"round_from_side":True},
                        segments=[{"kind":"centerline","handles":[handle]}])
        self.plan["members"] += [component("Cross strut","brace","51"),component("Upper rear","seatstay","52")]
        result,_=resolve_model_plan(self.path,self.plan)
        self.assertEqual(result["members"][-1]["path"][0],[165.,142.])
        # Move the brace away from the junction while still spanning the two main tubes.
        near_head=line("51",(355,160),(350,240))
        # An added rear tube passes exactly through the declared attachment. Its
        # contour cannot stand in for the absent front brace.
        extra=line("53",(0,0),(165,142))+line("54",(165,142),(-360,15))
        self.path.write_text(body.replace(marker,near_head+upper+extra+marker),"ascii")
        with self.assertRaisesRegex(ValueError,"Upper rear.*有限轴线"):
            resolve_model_plan(self.path,self.plan)
        other=component("Lower rear","chainstay","53")
        other["segments"].append({"kind":"centerline","handles":["54"]})
        self.plan["members"].insert(-1,other)
        with self.assertRaisesRegex(ValueError,"Upper rear.*有限轴线"):
            resolve_model_plan(self.path,self.plan)

    def test_revision_conflict_reports_exact_marks_and_where_they_were_placed(self):
        marker="0\nENDSEC\n0\nEOF"
        body=self.path.read_text("ascii")
        marks="".join(f"0\nTEXT\n5\n{handle}\n8\nTITLE\n10\n{x}\n20\n20\n40\n2\n1\n{value}\n"
                      for handle,x,value in (("7A",10,"REV-B"),("7B",1200,"REV-C")))
        self.path.write_text(body.replace(marker,marks+marker),encoding="ascii")
        self.plan.update(view_bounds=[-400,-10,400,300],revision="REV-C",revision_text="7A")
        with self.assertRaises(ValueError) as failed:
            resolve_model_plan(self.path,self.plan)
        details=str(failed.exception)
        for text in ("REV-C","7A [(10, 20)，在所选侧视窗口内]","原文“REV-B”",
                     "7B@0 [(1200, 20)，在所选侧视窗口外]","topology_reasoning"):
            self.assertIn(text,details)
        self.plan["revision"]="changed to REV-B because it is longer"
        with self.assertRaisesRegex(ValueError,"逐字摘取"):
            resolve_model_plan(self.path,self.plan)
        self.plan["revision"]="REV-B"
        _,meta=resolve_model_plan(self.path,self.plan)
        self.assertIn("7A",meta["source_handles"])
        self.assertNotIn("7B",meta["source_handles"])

    def test_compound_stock_note_only_supplies_stock_and_wall(self):
        old=self.path.read_text("ascii")
        self.path.write_text(old.replace("%%c24*1.2T","%%c24(23x30)*1.2T"),encoding="ascii")
        side,_=resolve_model_plan(self.path,self.plan)
        member=side["members"][1]
        self.assertEqual((member["stock_od_mm"],member["wall_mm"]),(24,1.2))
        self.assertEqual((member["width_mm"],member["height_mm"]),(24,24))
        self.plan["members"][1]["profile"].update(oval_text="E",oval_side_height="first")
        with self.assertRaisesRegex(ValueError,r"E（TEXT.*23x30.*OVAL.*w、h"):
            resolve_model_plan(self.path,self.plan)
        self.plan["members"][1]["profile"]={"stock_text":"E"}
        self.path.write_text(old.replace("%%c24*1.2T","%%c24(23x30)"),encoding="ascii")
        with self.assertRaisesRegex(ValueError,r"E（TEXT.*23x30.*可省略 stock"):
            resolve_model_plan(self.path,self.plan)

    def test_bb_bore_needs_registered_inner_circle(self):
        # The circle C in a separate view has diameter 30 mm. On its own it proves
        # neither identity nor the installation site. An independently matching
        # concentric 34 mm outer rim can register the otherwise isolated section.
        self.plan["dimensions"]["bb_id"]={"handle":"C","measure":"diameter"}
        self.plan["dimensions"]["bb_od"]={"handle":"10","measure":"length"}
        with self.assertRaisesRegex(ValueError,"bb_id"):
            resolve_model_plan(self.path,self.plan)
        old=self.path.read_text("ascii")
        marker="0\nENDSEC\n0\nEOF"
        new_circle="0\nCIRCLE\n5\n5B\n8\nPROFILE\n10\n900\n20\n700\n40\n17\n"
        self.path.write_text(old.replace(marker,new_circle+marker),encoding="ascii")
        side,_=resolve_model_plan(self.path,self.plan)
        self.assertEqual(side["dimensions"]["bb_id"],30)

    def test_resolve_translate_and_change_layout(self):
        side,meta=resolve_model_plan(self.path,self.plan)
        self.assertEqual(side["dimensions"]["head_od"],34)
        self.assertEqual(side["dimensions"]["head_id"],30)
        self.assertEqual(side["members"][0]["width_mm"],20)
        self.assertEqual(side["members"][1]["wall_mm"],1.2)
        self.assertGreater(side["members"][1]["radius_mm"],0)
        self.assertTrue(any("仅有侧视" in note for note in meta["pending_confirmation"]))
        self.assertIn("E",meta["source_handles"])
        _draw(self.path,offset=(1470,-750))
        same,_=resolve_model_plan(self.path,self.plan)
        self.assertEqual(same["members"],side["members"])
        self.assertEqual(same["landmarks"],side["landmarks"])
        _draw(self.path,offset=(1470,-750),head_rise=18.)
        changed,_=resolve_model_plan(self.path,self.plan)
        self.assertEqual(changed["landmarks"]["head_top"][1]-same["landmarks"]["head_top"][1],18.)
        self.assertEqual(changed["members"][0]["path"][-1][1],258.)
        self.assertNotEqual(changed["members"][1]["radius_mm"],same["members"][1]["radius_mm"])

    def test_wrong_references(self):
        self.plan["members"][0]["segments"][0]["handles"][1]="FF"
        with self.assertRaisesRegex(ValueError,"FF"):
            resolve_model_plan(self.path,self.plan)
        self.plan["members"][0]["segments"][0]["handles"][1]="10"
        with self.assertRaises(ValueError):
            resolve_model_plan(self.path,self.plan)
        plan=_proposal()
        plan["view_bounds"]=[-400,-10,50,300]
        with self.assertRaisesRegex(ValueError,"范围"):
            resolve_model_plan(self.path,plan)
        plan=_proposal()
        plan["members"][0]["profile"]={}
        with self.assertRaisesRegex(ValueError,"宽高"):
            resolve_model_plan(self.path,plan)
        _draw(self.path,units=0)
        with self.assertRaisesRegex(ValueError,"单位"):
            resolve_model_plan(self.path,_proposal())

    def test_measured_route_can_stop_at_an_interior_joint_in_either_direction(self):
        # Different host slopes, drawing origins and join stations. One ray really
        # continues on the third variant and is accepted by citing its finite line.
        for offset,rise,t,backwards in (((0,0),0.,.32,False),((420,-90),-58.,.74,True)):
            with self.subTest(rise=rise):
                _draw(self.path,offset=offset,head_rise=rise)
                joint=(-30+380*t,240+rise*t)
                head=(355,160+rise)
                def line(h,a,b):
                    return (f"0\nLINE\n5\n{h}\n8\n0\n10\n{a[0]+offset[0]}\n20\n{a[1]+offset[1]}\n"
                            f"11\n{b[0]+offset[0]}\n21\n{b[1]+offset[1]}\n")
                marker="0\nENDSEC\n0\nEOF"
                near=(joint[0]+2,joint[1]+1)
                data=self.path.read_text("ascii").replace(marker,line("20",(0,0),joint)+
                    line("22",(near[0]-3,near[1]),(near[0]+3,near[1]))+marker)
                self.path.write_text(data,encoding="ascii")
                plan=_proposal()
                branch=plan["members"][1]
                branch["profile"]={"round_from_side":True,"height_ref":{"handle":"C","measure":"diameter"}}
                original={"kind":"centerline","handles":["20"],"reverse":backwards}
                branch["segments"]=[original]
                if backwards:
                    plan["members"].reverse()
                side,_=resolve_model_plan(self.path,plan)
                contact=side["evidence"]["member_junctions"][0]
                self.assertEqual(contact["host"],"Top")
                self.assertEqual(contact["source_handles"],["20"])
                self.assertLess(contact["axis_gap_mm"],.001)
                self.assertEqual(contact["point_extension_mm"],0.)
                end1,end2={"handle":"20","point":"end"},{"handle":"4","point":"anchor"}
                inferred={"kind":"points","points":[end1,end2],"reverse":backwards}
                branch["segments"]=[inferred,original] if backwards else [original,inferred]
                with self.assertRaisesRegex(ValueError,r"Bend .*20.*Top.*中段.*延伸 .*mm"):
                    resolve_model_plan(self.path,plan)
                inferred["points"][1]={"handle":"22","point":"mid"}
                short,_=resolve_model_plan(self.path,plan)
                self.assertAlmostEqual(short["evidence"]["member_junctions"][0]["point_extension_mm"],
                                       math.sqrt(5),places=3)
                self.path.write_text(data.replace(marker,line("21",joint,head)+marker),encoding="ascii")
                extension={"kind":"centerline","handles":["21"],"reverse":backwards}
                branch["segments"]=[extension,original] if backwards else [original,extension]
                resolve_model_plan(self.path,plan)

    def test_finished_extent_is_provisional_when_only_stock_diameter_supports_it(self):
        branch=self.plan["members"][1]
        branch["profile"].update(height_ref={"handle":"D","measure":"length"},
                                 width_ref={"handle":"E","measure":"stock_od"})
        side,meta=resolve_model_plan(self.path,self.plan)
        self.assertEqual(side["members"][1]["unverified_finished_axes"],["width"])
        self.assertTrue(any("横向宽度暂用料管外径 24" in n for n in meta["pending_confirmation"]))
        branch["profile"]["width_ref"]={"handle":"10","measure":"length"}
        side,meta=resolve_model_plan(self.path,self.plan)
        self.assertNotIn("unverified_finished_axes",side["members"][1])

    def test_two_printed_section_extents_are_measurable_in_either_orientation(self):
        from frame_agent_evidence import section_extent_pairs
        from frame_choice_tools import cards,_profile
        self.assertEqual(section_extent_pairs("壓扁（41×27.5）"),[(41,27.5)])
        data=self.path.read_text("ascii")
        for text,width_index,expected in (("%%c29.5(26x33)*1.6T",1,(26,33)),
                                          ("%%c29.5*1.6T OVER(26x33)",2,(33,26))):
            with self.subTest(text=text):
                self.path.write_text(data.replace("%%c24*1.2T",text),encoding="ascii")
                branch=self.plan["members"][1]
                branch["profile"]=_profile({"stock":"E","w":f"E.extent{width_index}",
                                            "h":f"E.extent{3-width_index}"},[])
                side,meta=resolve_model_plan(self.path,self.plan)
                result=side["members"][1]
                self.assertEqual((result["width_mm"],result["height_mm"]),expected)
                self.assertEqual((result["stock_od_mm"],result["wall_mm"]),(29.5,1.6))
                self.assertTrue(any("实际轮廓" in n for n in meta["pending_confirmation"]))
                note=next(v for v in cards(self.path,{"family":"notes"})["groups"]["notes"]["rows"] if v.startswith("E "))
                self.assertIn(".extent1=26,.extent2=33",note)
                self.assertIn(".stock_od/.stock_wall",note)
        self.plan["members"][1]["profile"]["height_ref"]={"measure":"extent2","handle":"E"}
        with self.assertRaisesRegex(ValueError,"同一成品轴"):
            resolve_model_plan(self.path,self.plan)
        self.plan["members"][1]["profile"]["height_ref"]["measure"]="extent1"
        for text in ("%%c29.5(26x33)*1.6T OVER 39x25","%%c29.5*1.6T LENGTH 26x33"):
            self.path.write_text(data.replace("%%c24*1.2T",text),encoding="ascii")
            with self.assertRaisesRegex(ValueError,"唯一一组"):
                resolve_model_plan(self.path,self.plan)

    def test_single_diameter_glyph_needs_registered_dimension_geometry(self):
        from frame_choice_tools import cards
        original=self.path.read_text("ascii")
        length=math.hypot(80,5)
        label=f"%%c23*28*{length:.8f}"
        self.plan["dimensions"]["head_od"]={"handle":"F","measure":"head_outer"}
        self.plan["dimensions"]["head_id"]={"handle":"F","measure":"head_inner"}
        data=original.replace("%%c30*%%c34*<>",label)
        self.path.write_text(data,encoding="ascii")
        side,_=resolve_model_plan(self.path,self.plan)
        self.assertEqual((side["dimensions"]["head_id"],side["dimensions"]["head_od"]),(23,28))
        card=next(r for r in cards(self.path,{"family":"notes"})["groups"]["notes"]["rows"] if r.startswith("F "))
        self.assertIn(".head_inner/.head_outer",card)
        # An equal-length callout attached to another tube, a wrong third field,
        # and unattributed plain text are each insufficient.
        moved=data.replace("13\n355\n23\n160.0\n14\n350\n24\n240.0",
                           "13\n255\n23\n160.0\n14\n250\n24\n240.0")
        self.assertNotEqual(data,moved)
        self.path.write_text(moved,encoding="ascii")
        with self.assertRaisesRegex(ValueError,"两个端面"):
            resolve_model_plan(self.path,self.plan)
        self.path.write_text(data.replace(label,"%%c23*28*77"),encoding="ascii")
        with self.assertRaisesRegex(ValueError,"head_inner"):
            resolve_model_plan(self.path,self.plan)
        self.path.write_text(data.replace("%%c24*1.2T",label),encoding="ascii")
        self.plan["dimensions"]["head_id"]["handle"]="E"
        with self.assertRaisesRegex(ValueError,"head_inner"):
            resolve_model_plan(self.path,self.plan)

    def test_schema_local_pointers(self):
        schema=agent_tool_arguments_schema()
        def verify(value):
            if isinstance(value,dict):
                if "$ref" in value:
                    name=value["$ref"].split("/")[-1]
                    self.assertIn(name,schema["$defs"])
                for child in value.values():
                    verify(child)
            if isinstance(value,list):
                for item in value:
                    verify(item)
        verify(schema)
        self.assertLess(len(json.dumps(schema,ensure_ascii=False)),10000)

    def test_dimension_errors_name_field_handle_method_and_recovery(self):
        from frame_agent_plan import _uses_dimension_value
        for prefix in ("BB WIDTH ","CLEAR REAR SPACING ","安装宽度："):
            self.assertTrue(_uses_dimension_value(prefix+"<>"))
        for text in ("68","42 x <>","R<>","<> inches","<> + 6", "BB <> <>"):
            self.assertFalse(_uses_dimension_value(text))
        self.plan["dimensions"]["bb_width"]={"handle":"F","measure":"dimension"}
        self.plan["dimensions"]["head_od"]={"handle":"C","measure":"dimension"}
        with self.assertRaises(ValueError) as failure:
            resolve_model_plan(self.path,self.plan)
        rows=str(failure.exception).splitlines()
        optional=next(line for line in rows if "bb_width / F.dimension" in line)
        self.assertIn("head_outer",optional)
        self.assertIn("可选覆盖",optional)
        required=next(line for line in rows if "head_od / C.dimension" in line)
        self.assertIn("CIRCLE",required)
        self.assertIn("必填引用",required)
        del self.plan["dimensions"]["bb_width"]
        with self.assertRaisesRegex(ValueError,"head_od / C.dimension"):
            resolve_model_plan(self.path,self.plan)
        self.plan["dimensions"]["head_od"]={"handle":"F","measure":"head_outer"}
        side,_=resolve_model_plan(self.path,self.plan)
        self.assertEqual(side["dimensions"]["head_od"],34)

    def test_tube_end_needs_both_terminating_walls_and_no_continuation(self):
        # A dimensioning axis reaches the BB even when the physical sleeve starts partway up it.
        unit=(-30/math.hypot(30,240),240/math.hypot(30,240)); normal=(unit[1],-unit[0])
        def station(t,n):
            return (unit[0]*t+normal[0]*n,unit[1]*t+normal[1]*n)
        def line(handle,a,b,style="Continuous"):
            return f"0\nLINE\n5\n{handle}\n8\n0\n6\n{style}\n10\n{a[0]}\n20\n{a[1]}\n11\n{b[0]}\n21\n{b[1]}\n"
        def add(entities):
            data=self.path.read_text(encoding="ascii")
            self.path.write_text(data.replace("0\nENDSEC\n0\nEOF",entities+"0\nENDSEC\n0\nEOF"),encoding="ascii")
        top=math.hypot(30,240)
        add(line("1A",station(0,0),station(top,0),"CENTER")+
            line("1A0",station(top,-15),station(top,15))+
            line("1B",station(100,-15),station(100,15))+
            line("1C",station(100,-15),station(top,-15)))
        resolve_model_plan(self.path,self.plan)  # One side wall and a cross-line are inconclusive.
        add(line("1D",station(100,15),station(top,15)))
        with self.assertRaisesRegex(ValueError,"seat_bottom.*1B"):
            resolve_model_plan(self.path,self.plan)
        self.plan["landmarks"]["seat_bottom"]={"handle":"1B","point":"mid"}
        side,_=resolve_model_plan(self.path,self.plan)
        self.assertAlmostEqual(side["dimensions"]["seat_length"],top-100,places=4)
        self.plan["landmarks"]["seat_bottom"]={"handle":"1","point":"anchor"}
        add(line("1E",station(0,-15),station(140,-15))+line("1F",station(0,15),station(140,15)))
        side,_=resolve_model_plan(self.path,self.plan)
        self.assertAlmostEqual(side["dimensions"]["seat_length"],top,places=4)

    def test_rederive_intersection_midpoint_and_paired_arc(self):
        self.plan["landmarks"]["bb"]={"intersection":["11","12"]}
        self.plan["landmarks"]["seat_top"]={"midpoint":[{"handle":"D","point":"start"},{"handle":"D","point":"end"}]}
        self.plan["members"][1]["segments"]=[{"kind":"paired_contours","handles":["13","14"]},
            {"kind":"points","points":[{"midpoint":[{"handle":"13","point":"end"},{"handle":"14","point":"end"}]},
                                      {"handle":"4","point":"anchor"}]}]
        self.plan["members"][1]["profile"]={"round_from_side":True}
        result,_=resolve_model_plan(self.path,self.plan)
        self.assertEqual(result["landmarks"]["bb"],[0,0])
        self.assertEqual(result["landmarks"]["seat_top"],[-30,240])
        self.assertAlmostEqual(result["members"][1]["height_mm"],8)
        self.assertGreater(len(result["members"][1]["path"]),10)


if __name__=="__main__":
    unittest.main()
