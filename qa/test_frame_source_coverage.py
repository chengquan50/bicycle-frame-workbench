"""Independent tiny drawings for open-vocabulary evidence, repeated views, and fabrication tables."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_source_coverage import source_evidence


def _entity(kind, handle, *tags):
    return [(0,kind),(5,handle),*tags]


def _text(h,text,x,y):
    return _entity("TEXT",h,(10,x),(20,y),(40,1.5),(1,text))


def _block(name,entities,handle="F0",flags=0):
    return _entity("BLOCK",handle,(2,name),(70,flags),(10,0),(20,0))+entities+[(0,"ENDBLK")]


def _insert(h,name,x,y):
    return _entity("INSERT",h,(2,name),(10,x),(20,y))


def _drawing(folder,blocks,entities):
    pairs=[(0,"SECTION"),(2,"HEADER"),(9,"$ACADVER"),(1,"AC1027"),(9,"$INSUNITS"),(70,4),
           (0,"ENDSEC"),(0,"SECTION"),(2,"BLOCKS"),*blocks,(0,"ENDSEC"),
           (0,"SECTION"),(2,"ENTITIES"),*entities,(0,"ENDSEC"),(0,"EOF")]
    path=Path(folder)/"drawing.dxf"
    path.write_text("".join(f"{k}\n{v}\n" for k,v in pairs),encoding="utf-8")
    return path


class SourceCoverage(unittest.TestCase):
    def test_exploded_nested_contours_are_localized_at_different_scales_and_orders(self):
        for scale,dx,dy,order in ((1,-60,80,(0,1,2,3)),(3.25,130,-144,(3,1,0,2))):
            points=[(dx+x*scale,dy+y*scale) for x,y in ((0,0),(14,0),(10,9),(1,8))]
            ring=[]
            for i in order:
                a,b=points[i],points[(i+1)%4]
                if i%2: a,b=b,a
                ring+=_entity("LINE",f"B{i}",(10,a[0]),(20,a[1]),(11,b[0]),(21,b[1]))
            hole=_entity("CIRCLE","AC",(10,dx+5*scale),(20,dy+4*scale),(40,scale))
            with TemporaryDirectory() as d:
                items=source_evidence(_drawing(d,[],hole+ring))["items"]
            result=[r for r in items if r["kind"]=="isolated_contour"]
            self.assertEqual(len(result),1)
            self.assertEqual(result[0]["id"],"contour-B0")
            self.assertEqual(result[0]["outline_handles"],["B0","B1","B2","B3"])
            self.assertEqual(result[0]["inner_handles"],[["AC"]])
            self.assertTrue(result[0]["requires_review"])
            self.assertNotIn("quantity",result[0])

    def test_contour_rejects_document_geometry_and_crossings(self):
        def rectangle(handle,x0,y0,x1,y1):
            return _entity("LWPOLYLINE",handle,(70,1),(90,4),
                           (10,x0),(20,y0),(10,x1),(20,y0),(10,x1),(20,y1),(10,x0),(20,y1))
        outer=rectangle("FA",0,0,40,30)
        circle=_entity("CIRCLE","14",(10,12),(20,12),(40,4))
        for blocks,items in (([],outer+rectangle("FB",2,2,38,28)),
                             ([],outer+circle+_text("31","DRAFT",2,5)),
                             ([],outer+circle+_entity("LINE","15",(10,-2),(20,5),(11,42),(21,5))),
                             ([],outer+_entity("CIRCLE","14",(10,1),(20,12),(40,2))),
                             (_block("duplicate detail",circle),outer+_insert("12","duplicate detail",0,0))):
            with TemporaryDirectory() as d:
                got=source_evidence(_drawing(d,blocks,items))["items"]
            self.assertFalse(any(r["kind"]=="isolated_contour" for r in got))
        with TemporaryDirectory() as d:
            rows=source_evidence(_drawing(d,[],outer+rectangle("FB",4,8,12,19)))["items"]
        self.assertTrue(any(r["kind"]=="isolated_contour" for r in rows))

    def test_repeated_block_quantity_and_revision(self):
        circle=_entity("CIRCLE","B3",(10,1),(20,0),(40,1))
        blocks=_block("Wheel Tension Washer",circle)+_block("FRAME TITLE BLOCK",_text("4C","Part number: T-2",0,0),"4B")
        entities=(_insert("EA","Wheel Tension Washer",80,10)+_insert("EB","Wheel Tension Washer",90,40)+
                  _insert("EC","FRAME TITLE BLOCK",0,0)+_text("2A","异形垫片数量由9件改为3件",5,50)+
                  _text("2B","U-4 Special Trunnion",100,4))
        with TemporaryDirectory() as d:
            items=source_evidence(_drawing(d,blocks,entities))["items"]
        by={i["id"]:i for i in items}
        self.assertEqual(by["block-EA"]["occurrences"],2)
        self.assertNotIn("quantity",by["block-EA"])
        self.assertEqual(by["note-2A"]["quantity_changes"][0]["current"],3)
        self.assertEqual(by["note-2B"]["role"],"unclassified")
        self.assertFalse(any("4C" in i["handles"] for i in items))

    def test_cad_bom_rotation_leader_and_parameter_table(self):
        a=_text("01","Description",0,10)+_text("02","QTY",16,10)+_text("03","Spacer Ω",0,5)+_text("04","6",16,5)
        b=_text("05","Steering axis angle",0,5)+_text("06","73",16,5)
        def table(h,block):
            return _entity("ACAD_TABLE",h,(2,block),(10,100),(20,4),(11,0),(21,1))
        entities=table("20","*T1")+table("21","*T2")+_entity("LEADER","22",(10,1),(20,2),(10,3),(20,6),(340,"03"))
        with TemporaryDirectory() as d:
            items=source_evidence(_drawing(d,_block("*T1",a)+_block("*T2",b,"F1"),entities))["items"]
        by={i["id"]:i for i in items}
        row=by["table-20-03"]
        self.assertEqual((row["component_text"],row["quantity"],row["locations"][0]["xy"]),("Spacer Ω",6,[95,4]))
        self.assertFalse(by["table-21-05"]["requires_review"])
        self.assertEqual(by["leader-22"]["vertices_xy"],[[1,2],[3,6]])
        self.assertEqual(by["leader-22"]["annotation_handles"],["03"])

    def test_exploded_bom_attributes_and_xref(self):
        labels=(_text("1B","品名",10,60)+_text("1C","数量",40,60)+_text("1D","隔圈",10,50)+
                _text("1E","2",40,50)+_text("1F","10",40,-400))
        attrs=(_insert("33","EXT_PART",100,5)+_entity("ATTRIB","34",(2,"PART_NAME"),(1,"Retainer"))+
               _entity("ATTRIB","35",(2,"QTY"),(1,"4"))+[(0,"SEQEND")])
        with TemporaryDirectory() as d:
            items=source_evidence(_drawing(d,_block("EXT_PART",[],flags=4),labels+attrs))["items"]
        row=next(i for i in items if i.get("table_type")=="drawn_bill_of_materials")
        self.assertEqual((row["component_text"],row["quantity"]),("隔圈",2))
        self.assertNotIn("1F",row["handles"])
        self.assertEqual(next(i for i in items if i["kind"]=="component_record")["quantity"],4)
        self.assertTrue(any(i["kind"]=="external_reference" for i in items))

    def test_metadata_does_not_replace_unknown_hardware(self):
        labels=_text("40","制 图 Drawn by",0,0)+_text("41","日期 Date",0,5)+_text("42","审 核 Approved",0,10)
        # All its linework belongs to an anonymously named document legend.
        labels+=_entity("CIRCLE","43",(10,20),(20,5),(40,3))
        top=(_insert("01","*U761",10,0)+_text("50","一般尺寸公差 ±0.2",20,40)+
             _text("51","检验依据 ISO 8000",20,60)+_text("52","Isolation Collar",5,15)+
             _text("53","Revise clamp for weld clearance",3,80))
        with TemporaryDirectory() as d:
            items=source_evidence(_drawing(d,_block("*U761",labels),top))["items"]
        by={r["id"]:r for r in items}
        self.assertNotIn("block-01",by)
        self.assertFalse(by["note-50"]["requires_review"])
        self.assertFalse(by["note-51"]["requires_review"])
        self.assertTrue(by["note-52"]["requires_review"])
        self.assertTrue(by["note-53"]["requires_review"])


if __name__=="__main__":
    unittest.main()
