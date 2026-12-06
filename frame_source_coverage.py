"""Account for placed drawing evidence before a model interprets it as physical hardware."""
from collections import Counter, defaultdict
from functools import lru_cache
import math
from pathlib import Path
import re

from frame_agent_evidence import _caption, _file_key, _readable, drawing_snapshot
from frame_drawing_evidence import _display, _header_encoding, _records, _xy
from frame_source_contours import isolated_contours


_FRAME = re.compile(r"标题栏|標題欄|图框|圖框|图样代号|圖樣代號|title.?block|sheet.?border", re.I)
_GRAPHIC = {"LINE","ARC","CIRCLE","ELLIPSE","LWPOLYLINE","POLYLINE","SPLINE"}
_TEXT = {"TEXT","MTEXT","ATTRIB"}
_QUANTITY_HEADER = re.compile(r"数量|數量|\bqty\b|\bquantity\b",re.I)
_NAME_HEADER = re.compile(r"名称|名稱|品名|零件号|零件號|物料|料号|料號|描述|part\s*(?:name|no\.?|number)|description",re.I)
_BOM_TITLE = re.compile(r"\bBOM\b|parts?\s+list|bill\s+of\s+materials?|明细表|明細表|材料表|零件表",re.I)
_REVISION = re.compile(r"更改|更正|修订|修訂|取消|改为|改為|改用|改成|改走|改缩|改縮|改压|改壓|改\d|变更|變更|替代|\b(?:revise[ds]?|chang(?:e|ed)|replac(?:e|ed)|omit|instead)\b",re.I)
_MACHINING = re.compile(r"焊|銲|钻|鑽|铰|鉸|倒角|螺纹|螺紋|开槽|開槽|冲孔|沖孔|开孔|開孔|贯穿|貫穿|全通|半通|车削|clock|weld|ream|drill|tap(?:ped)?\b|chamfer|\b(?:thru|through|machin(?:e|ed|ing))\b|\bM\s*\d+(?:\b|[X×])",re.I)
_STOCK = re.compile(r"[ØΦ∅]\s*\d+\s*(?:[.*×x]\s*[\d.]|\()|用料|原料|管材|wall thickness|\bO\.?D\.?\s*\d|\bOVAL\b|\bTP\s*[ØΦ∅]",re.I)
_SHEET_NOTE = re.compile(r"^(?:unit(?:s)?\s*[:=]|单位\s*[:：]|比例\s*[:：]|\bscale\s*[:=]|(侧视|前视|后视|右视|左视|俯视|剖视|剖面|正视)(?:图|圖)?$|[A-Z]{1,2}(?:\s*[-/]\s*[A-Z]{1,2}){1,3}$|(?:\w+ )?(side|end|front|rear|section|detail) view\b|(?:[LR]\s*){1,2}$)",re.I)
_ANONYMOUS = re.compile(r"^(?:\*|[A-Z]{1,5}\$|\$|BLOCK\d+$)",re.I)
_CHANGE_QTY = re.compile(r"(?:数量|數量|qty|quantity)\s*(?:从|從|由|from)?\s*(\d+)\s*(?:个|個|件|只|套|组|組|处|處|pcs?)?\s*(?:改[为為成]?|变为|變為|至|到|to|→)\s*(\d+)",re.I)
_EXPLICIT_QTY = re.compile(r"(?:数量|數量|\bqty\.?|\bquantity)\s*[:：=]?\s*(\d+)|(?<![\d.])(\d+)\s*(?:个|個|件|只|套|处|處|pcs?\b|pieces?\b)",re.I)
_META_LABELS = {
    "identity":("图号","图纸编号","图名","图纸名称","图样代号","drawingno","drawingnumber","drawingtitle","sheetno","sheetnumber"),
    "author":("制图","绘图","设计","制图人","设计者","修改者","绘制","建议修改者","drafter","drawer","drawnby","drawn","designedby","revisedby"),
    "approval":("审核","审定","校核","校对","批准","审核者","签字","批准人","approvedby","approval","approve","checkedby","checker","confirm","approved","checked"),
    "date":("日期","制图日期","设计日期","修改日期","审核日期","date","drawingdate","issuedate","revisiondate"),
    "revision":("版次","版本","标记","修改内容","更改记录","更改标记","修订记录","更改说明","标记处数","revision","rev","revisionhistory","revisiondescription"),
    "properties":("规格","材质","材料","比例","页次","车种","张数","数量","重量","规格尺寸","material","specification","scale","type","weight","sheet","qty","quantity"),
}
_STANDARD = re.compile(r"\b(?:ISO|EN|ASTM|DIN|ANSI|JIS|GB)\s*[/A-Z.-]*\s*\d",re.I)
_TOLERANCE = re.compile(r"未注(?:明|标注)?(?:尺寸)?公差|未标注公差|一般(?:尺寸)?公差|通用公差|一般公差|general\s+tolerances?|unspecified\s+tolerances?|unless\s+otherwise\s+specified",re.I)
_TOLERANCE_BAND = re.compile(r"^(?:(?:角度|长度|线性|angular|linear)?\s*[-\d.°]+\s*(?:[~至–—-]\s*[\d.°]+)?|角度|angular)\s*(?:±|\+/-)\s*[\d.°]+\s*(?:mm|°)?$",re.I)


def _metadata(text):
    """Recognize printed document fields, without excluding names merely containing a field word."""
    compact=re.sub(r"[\s.：:（）()_-]", "", text).casefold()
    chinese="".join(re.findall(r"[\u3400-\u9fff]",compact))
    latin="".join(re.findall(r"[a-z]+",compact))
    for group,terms in _META_LABELS.items():
        if compact in terms or (chinese in terms and latin in terms and compact in (chinese+latin,latin+chinese)):
            return group
    if _TOLERANCE.search(text) or _TOLERANCE_BAND.fullmatch(text):
        return "tolerance"
    if _STANDARD.search(text) and re.search(r"测试|检测|试验|检验|標準|标准|\b(?:tests?|testing|inspection|standards?)\b",text,re.I):
        return "standard"
    if re.search(r"(?:股份|有限)公司|\b(?:CO\.,?\s*LTD|INC\.|GMBH)\s*\.?\s*$",text,re.I):
        return "organization"
    if re.fullmatch(r"\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?",text):
        return "date"
    return None


def _id(prefix, handles):
    return f"{prefix}-{handles[0]}"


def _item(prefix, kind, text, handles, locations, role, **fields):
    return dict(id=_id(prefix,handles),kind=kind,label=text,handles=list(dict.fromkeys(handles)),
                locations=locations,occurrences=len(locations),role=role,requires_review=role!="context",**fields)


def _text_value(text):
    text=re.sub(r"\\p[^;{}]*;","",text)
    return re.sub(r"\s+"," ",re.sub(r"\\[TWQtwq][-\d.]+;","",_readable(text))).strip()


def _note_kind(label):
    if _metadata(label):
        return "drawing_annotation","context"
    if _REVISION.search(label):
        return "revision_note","design_note"
    if _MACHINING.search(label):
        return "machining_note","design_note"
    if _STOCK.search(label):
        return "material_note","design_note"
    if _SHEET_NOTE.search(label) or not re.search(r"[A-Za-z\u3400-\u9fff]",label):
        return "drawing_annotation","context"
    # An unfamiliar noun or part code still reaches the model.
    return "component_note","unclassified"


def _notes(rows,excluded):
    groups={}
    for row in rows:
        is_dim=row["type"] in ("DIMENSION","ARC_DIMENSION")
        if row["handle"] in excluded or (row["type"] not in _TEXT and not is_dim):
            continue
        text=_text_value(_caption(row))
        if is_dim and (not row.get("label_override") or
                       not (_MACHINING.search(text) or _REVISION.search(text) or _EXPLICIT_QTY.search(text))):
            continue
        if not text:
            continue
        grouped=groups.setdefault(text,([],[]))
        grouped[0].append(row["handle"])
        grouped[1].append({"handle":row["handle"],"xy":row.get("anchor_xy"),"occurrence":row["occurrence"]})
    for text,(handles,locations) in groups.items():
        kind,role=_note_kind(text)
        item=_item("note",kind,text,handles,locations,role)
        changed=list(_CHANGE_QTY.finditer(text))
        if changed:
            item["quantity_changes"]=[dict(previous=int(m[1]),current=int(m[2]),excerpt=m.group()) for m in changed]
        elif explicit:=list(_EXPLICIT_QTY.finditer(text)):
            item["stated_quantities"]=[dict(count=int(m[1] or m[2]),excerpt=m.group()) for m in explicit]
        yield item


def _blocks(rows):
    definitions=defaultdict(dict)
    for row in rows:
        chain=row.get("insert_path") or []
        if not chain or row["type"] not in _GRAPHIC:
            continue
        # Index each innermost definition; a parent wrapper is not extra hardware.
        node=chain[-1]
        key=tuple((n["handle"],n["row"],n["column"]) for n in chain)
        place=definitions[node["block"]].setdefault(key,{"handle":node["handle"],"placement":[list(k) for k in key],
                  "bounds":list(row["bounds_xy"]), "shape_types":set(),"leaf_handles":{}})
        b=place["bounds"];other=row["bounds_xy"]
        b[:]=[min(b[0],other[0]),min(b[1],other[1]),max(b[2],other[2]),max(b[3],other[3])]
        place["shape_types"].add(row["type"])
        place["leaf_handles"][row["handle"]]=None
    for name,placed in definitions.items():
        locations=list(placed.values())
        first=locations[0]
        named=not _ANONYMOUS.match(name)
        # Keep named simple geometry as well as unknown anonymous detail views.
        if not named and len(first["leaf_handles"])<2 and first["shape_types"]=={"LINE"}:
            continue
        kinds=sorted(first["shape_types"]); leaves=list(first["leaf_handles"])
        for loc in locations:
            del loc["shape_types"],loc["leaf_handles"]
            loc["xy"]=[round((loc["bounds"][i]+loc["bounds"][i+2])/2,4) for i in (0,1)]
        yield _item("block","named_block" if named else "detail_block",name,[p["handle"] for p in locations],locations,
                    "context" if _SHEET_NOTE.search(name) else "unclassified",shape_types=kinds,leaf_handles=leaves,
                    quantity_basis="occurrences 是本图投影或块放置次数，不确定实物数量。")


def _row_lines(cells):
    lines=[]
    for cell in sorted(cells,key=lambda c:(-c["xy"][1],c["xy"][0])):
        tol=max(1.e-6,cell["height"]*.45)
        if not lines or abs(lines[-1][0]["xy"][1]-cell["xy"][1])>tol:
            lines.append([])
        lines[-1].append(cell)
    return [sorted(r,key=lambda c:c["xy"][0]) for r in lines]


def _table_items(lines,parent=None):
    header=None
    row_no=0
    for line in lines:
        titles=[c["text"] for c in line]
        qty=next((i for i,t in enumerate(titles) if _QUANTITY_HEADER.search(t)),None)
        name=next((i for i,t in enumerate(titles) if _NAME_HEADER.search(t)),None)
        if qty is not None and name is not None and qty!=name:
            header=(line[name]["xy"][0],line[qty]["xy"][0])
            continue
        if len(line)<2 or any(_BOM_TITLE.fullmatch(t) for t in titles):
            continue
        owner=[parent] if parent else []
        handles=owner+[c["handle"] for c in line]
        position=line[0].get("world_xy",line[0]["xy"])
        label=" | ".join(titles)
        obj=_item("table","table_row",label,handles,[{"handle":line[0]["handle"],"xy":position}],
                  "context",table_type="reference_data",cells=titles)
        obj["id"]="table-"+("-".join([*owner,line[0]["handle"]]))
        if header:
            nearest=[min(line,key=lambda c:abs(c["xy"][0]-col)) for col in header]
            radius=abs(header[1]-header[0])*.35
            if (nearest[0] is not nearest[1] and
                all(abs(c["xy"][0]-col)<=radius for c,col in zip(nearest,header))):
                obj.update(table_type="bill_of_materials",role="design_note",requires_review=True,
                           component_text=nearest[0]["text"],quantity_text=nearest[1]["text"])
                if re.fullmatch(r"\d+(?:\.0+)?",nearest[1]["text"]):
                    obj["quantity"]=int(float(nearest[1]["text"]))
        row_no+=1
        obj["table_row_index"]=row_no
        yield obj


def _supplements(path):
    """Read native table display cells, model-space leaders and XREF flags; never follow external paths."""
    blocks={}; top=[]; data=[]; header={}; active_insert=None
    with path.open("rb") as stream:
        for section,kind,rec in _records(stream,detailed=True):
            if kind==b"_HEADER":
                header=rec
            elif section==b"BLOCKS":
                if kind==b"BLOCK":
                    data=[]
                    blocks[rec.get(2,b"").upper()]=(rec,data)
                elif kind in (b"TEXT",b"MTEXT"):
                    data.append((kind,rec))
            elif section==b"ENTITIES" and rec.get(67,b"0").strip()!=b"1" and rec.get(410,b"model").lower()==b"model":
                if kind in (b"ACAD_TABLE",b"LEADER",b"INSERT"):
                    top.append((kind,rec))
                if kind==b"INSERT":
                    active_insert=rec
                elif kind==b"ATTRIB" and active_insert is not None:
                    active_insert.setdefault("attributes",[]).append(rec)
                else:
                    active_insert=None
    enc=_header_encoding(header)
    for kind,r in top:
        handle=_display(r.get(5,b""),enc); loc=_xy(r)
        name=r.get(2,b"").upper()
        if not handle or loc is None:
            continue
        if kind==b"INSERT":
            if _FRAME.search(_display(name,enc)) or _FRAME.search(_display(r.get(8,b""),enc)):
                continue
            block=blocks.get(name)
            if block and int(block[0].get(70,0)) & 12:
                yield _item("xref","external_reference",_display(name,enc),[handle],[{"handle":handle,"xy":loc}],
                            "unclassified",geometry_status="unresolved_external_reference")
            attrs=[(_text_value(_display(a.get(2,b""),enc)).replace("_"," "),
                    _text_value(_display(a.get(1,b""),enc)),_display(a.get(5,b""),enc)) for a in r.get("attributes",[])]
            recognized=[(k,v,h) for k,v,h in attrs if h and v and (_NAME_HEADER.search(k) or _QUANTITY_HEADER.search(k))]
            if recognized:
                item=_item("attr","component_record"," | ".join(f"{k}: {v}" for k,v,_ in recognized),
                           [handle,*[h for _,_,h in recognized]],[{"handle":handle,"xy":loc}],"design_note")
                for k,v,_ in recognized:
                    if _QUANTITY_HEADER.search(k) and re.fullmatch(r"\d+(?:\.0+)?",v):
                        item["quantity"]=int(float(v))
                yield item
        elif kind==b"LEADER":
            points=[];x=None
            for code,val in r.get("leader_vertices",[]):
                if code==10:
                    x=float(val)
                elif x is not None:
                    points.append([x,float(val)]);x=None
            annotation=_display(r.get(340,b""),enc)
            direct=[annotation] if annotation and annotation!="0" else []
            yield _item("leader","leader","引出线",[handle,*direct],[{"handle":handle,"xy":loc}],
                        "unclassified",vertices_xy=points,annotation_handles=direct,
                        association="entity_link" if direct else "no_explicit_annotation_link")
        else:
            block,data=blocks.get(name,({},[]))
            base=_xy(block) or [0.,0.]
            direction=_xy(r,11) or [1.,0.]
            norm=math.hypot(*direction)
            if not norm or float(r.get(210,0)) or float(r.get(220,0)) or float(r.get(230,1))!=1:
                yield _item("table","table_unresolved","倾斜表格或缺少平面配准",[handle],[{"handle":handle,"xy":loc}],"unclassified")
                continue
            ux,uy=(v/norm for v in direction)
            cells=[]
            for typ,cell in data:
                xy=_xy(cell); h=_display(cell.get(5,b""),enc)
                if not xy or not h: continue
                dx,dy=xy[0]-base[0],xy[1]-base[1]
                raw=(cell.get("leading_text",b"") if typ==b"MTEXT" else b"")+cell.get(1,b"")
                text=_text_value(_display(raw,enc,512))
                if text:
                    cells.append(dict(handle=h,text=text,height=float(cell.get(40,1)),xy=xy,
                                      world_xy=[loc[0]+dx*ux-dy*uy,loc[1]+dx*uy+dy*ux]))
            parsed=list(_table_items(_row_lines(cells),handle))
            if parsed:
                yield from parsed
            else:
                yield _item("table","table_unresolved","表格缺少可配对的显示单元格",[handle],[{"handle":handle,"xy":loc}],"unclassified")


def _exploded_bom(rows):
    """Match a drawn parts list only below a shared Name/Quantity header, in its own columns."""
    headers=[r for r in rows if r["type"] in _TEXT and not r.get("insert_path") and r.get("anchor_xy")]
    for qty in headers:
        if not _QUANTITY_HEADER.fullmatch(_caption(qty).strip()): continue
        qx,qy=qty["anchor_xy"]
        candidates=[r for r in headers if _NAME_HEADER.fullmatch(_caption(r).strip()) and
                    abs(r["anchor_xy"][1]-qy)<=max(1.e-6,abs(r["anchor_xy"][0]-qx)*.025) and
                    r["anchor_xy"][0]!=qx]
        if not candidates: continue
        name=min(candidates,key=lambda r:abs(r["anchor_xy"][0]-qx))
        nx=name["anchor_xy"][0]; span=abs(qx-nx)
        cells=[]
        for r in headers:
            x,y=r["anchor_xy"]
            if y<=qy+.03*span and min(abs(x-qx),abs(x-nx))<.2*span:
                cells.append(dict(handle=r["handle"],text=_caption(r),xy=r["anchor_xy"],height=.08*span))
        lines=_row_lines(cells)
        previous=qy
        segment=[]
        for line in lines:
            y=line[0]["xy"][1]
            if previous-y>span or len(line)!=2: break
            segment.append(line); previous=y
        for item in _table_items(segment):
            if item["table_type"]=="bill_of_materials":
                item["table_type"]="drawn_bill_of_materials"
                item["header_handles"]=[name["handle"],qty["handle"]]
                yield item


@lru_cache(maxsize=3)
def _coverage(file_key):
    path=Path(file_key[0]); scan,rows=drawing_snapshot(path)
    fields=defaultdict(set)
    for row in rows:
        chain=row.get("insert_path") or []
        if chain and row["type"] in _TEXT:
            tag=_metadata(_text_value(_caption(row)))
            if tag:
                fields[chain[-1]["block"]].add(tag)
    document_blocks={name for name,tags in fields.items() if len(tags)>=3 and
                     (len(tags & {"author","approval","revision","date","identity"})>=2)}
    rows=[r for r in rows if not _FRAME.search(r.get("effective_layer","")) and
          not any(n["block"] in document_blocks or _FRAME.search(n["block"]) for n in r.get("insert_path",()))]
    tables=list(_exploded_bom(rows))
    cells={h for item in tables for h in item["handles"]+item["header_handles"]}
    items=[*_notes(rows,cells),*tables,*_supplements(path),*_blocks(rows),*isolated_contours(rows)]
    if file_key!=_file_key(path):
        raise ValueError("取证时原图已发生变化。")
    return {"items":items,"counts":dict(Counter(i["kind"] for i in items)),
            "review_count":sum(i["requires_review"] for i in items),
            "skipped":scan.get("skipped",{}),"complete_scan":bool(scan.get("complete_scan")),
            "scope":"模型空间原图证据；辅助视图及块放置不能直接作为实物计数。独立外环包内环可作为纯线稿线索，开放、重叠及样条轮廓没有穷举。skipped 为底层几何读取器的跳过项；顶层 LEADER 和 ACAD_TABLE 另行提取。未配准或嵌套表格、外部引用及无引线对应关系仍待判定。"}


def source_evidence(path):
    """Return a shared read-only inventory keyed to this DXF revision and primitive handles."""
    return _coverage(_file_key(Path(path).resolve()))
