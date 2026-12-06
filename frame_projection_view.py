"""Draw side-view CAD audit traces in one common millimetre coordinate system."""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

from PIL import Image, ImageDraw, ImageFont


SHEET_TITLE = "STEP 回投与原图"
OVERLAY_FILENAME = "projection_overlay.png"
INK = "#193044"
SOURCE = "#526572"
MODEL = "#29938A"
SOURCE_ONLY = "#CC481A"
MODEL_ONLY = "#7042B2"
PROBE = "#1657A1"
PROBE_STATES = {"missing":"未检出","mismatch":"不符","unresolved":"待核","review":"待复查","matched":"符合"}


def _font(size):
    for name in ("msyh.ttc", "NotoSansCJK-Regular.ttc", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _point(value):
    return (isinstance(value,(list,tuple)) and len(value)==2
            and all(isinstance(v,(int,float)) and math.isfinite(v) for v in value))


def _display_findings(projection):
    ordered = projection.get("findings",[])
    if len(ordered)<=16:
        return ordered
    # Each direction gets room even if the audit lists dozens of source-only rows first.
    groups = [[r for r in ordered if r.get("direction")==kind] for kind in ("source_only","model_only")]
    selected=[]
    for i in range(max(len(group) for group in groups)):
        for group in groups:
            if i<len(group):
                selected.append(group[i])
                if len(selected)==16:
                    return selected
    return selected


def render_projection_overlay(projection, path):
    """Return the content digest, or None when no registered comparison can be drawn."""
    if projection.get("status") not in ("review","matched"):
        return None
    plot = projection.get("plot") or {}
    layers = {}
    for name in ("source","model","differences"):
        layers[name] = [row for row in plot.get(name,[]) if len(row.get("points",[]))>=2
                        and all(_point(p) for p in row["points"])]
    if not layers["source"] or not layers["model"]:
        return None
    xmin=zmin=math.inf
    xmax=zmax=-math.inf
    for rows in layers.values():
        for row in rows:
            xs,zs=zip(*row["points"])
            xmin,xmax=min(xmin,min(xs)),max(xmax,max(xs))
            zmin,zmax=min(zmin,min(zs)),max(zmax,max(zs))
    markers = projection.get("physical_markers") or []
    shown = markers[:16]
    for marker in shown:
        if _point(marker.get("location_xz_mm")):
            x,z=marker["location_xz_mm"]
            xmin,xmax=min(xmin,x),max(xmax,x)
            zmin,zmax=min(zmin,z),max(zmax,z)
    footer_height=62+math.ceil(len(shown)/2)*48 if markers else 0
    image = Image.new("RGB",(2000,1330+footer_height),"white")
    draw = ImageDraw.Draw(image)
    title,body,small = _font(48),_font(30),_font(23)
    draw.text((46,23),"侧视图  |  原图与 STEP 回投",fill=INK,font=title)
    draw.text((1950,47),f"轮廓比较容差  {projection['tolerance_mm']:g} mm",anchor="rm",fill=INK,font=body)
    legend = [(SOURCE,"原图轮廓"),(MODEL,"STEP 投影"),(SOURCE_ONLY,"原图边未重合"),(MODEL_ONLY,"STEP 边未重合")]
    for i,(color,text) in enumerate(legend):
        x = 55+i*440
        draw.line((x,126,x+55,126),fill=color,width=7)
        draw.text((x+70,126),text,anchor="lm",font=body,fill=INK)
    left,top,right,bottom = 100,166,1950,1205
    scale = min((right-left-80)/max(xmax-xmin,1.),(bottom-top-80)/max(zmax-zmin,1.))
    midx,midz = (xmax+xmin)/2,(zmax+zmin)/2
    def pixel(point):
        return (round((left+right)/2+(point[0]-midx)*scale),
                round((top+bottom)/2-(point[1]-midz)*scale))
    draw.rectangle((left,top,right,bottom),outline="#CED9DF",width=2)
    # Use a small number of ticks at familiar 1/2/5 increments, in the model's XZ frame.
    step = 10**math.floor(math.log10(260/scale))
    tick = next(n*step for n in (1,2,5,10) if n*step*scale>=135)
    for i in range(math.ceil(xmin/tick),math.floor(xmax/tick)+1):
        x,_ = pixel((tick*i,0))
        draw.line((x,bottom,x,bottom+10),fill=INK,width=2)
        draw.text((x,bottom+14),f"{tick*i:g}",anchor="mt",font=small,fill=INK)
    for i in range(math.ceil(zmin/tick),math.floor(zmax/tick)+1):
        _,y = pixel((0,tick*i))
        draw.line((left-9,y,left,y),fill=INK,width=2)
        draw.text((left-13,y),f"{tick*i:g}",anchor="rm",font=small,fill=INK)
    for name in ("source","model","differences"):
        for row in layers[name]:
            if name=="source": color,width=SOURCE,7
            elif name=="model": color,width=MODEL,3
            elif row.get("direction")=="source_only": color,width=SOURCE_ONLY,7
            elif row.get("direction")=="model_only": color,width=MODEL_ONLY,7
            else: continue
            draw.line([pixel(p) for p in row["points"]],fill=color,width=width,joint="curve")
    badges = []
    for number,row in enumerate(_display_findings(projection),1):
        if not _point(row.get("location_xz_mm")):
            continue
        x,y=pixel(row["location_xz_mm"])
        if not (left<=x<=right and top<=y<=bottom):
            continue
        color=SOURCE_ONLY if row.get("direction")=="source_only" else MODEL_ONLY
        for dx,dy in ((28,-26),(32,26),(-32,-26),(-32,26),(66,-26),(-66,26)):
            bx,by=x+dx,y+dy
            if (left+18<bx<right-18 and top+18<by<bottom-18
                    and all(math.hypot(bx-ox,by-oy)>37 for ox,oy in badges)):
                draw.line((x,y,bx,by),fill=color,width=2)
                draw.ellipse((bx-17,by-17,bx+17,by+17),fill="white",outline=color,width=2)
                draw.text((bx,by),str(number),anchor="mm",font=small,fill=color)
                badges.append((bx,by))
                break
    for number,marker in enumerate(shown,1):
        if not _point(marker.get("location_xz_mm")):
            continue
        x,y=pixel(marker["location_xz_mm"])
        draw.ellipse((x-13,y-13,x+13,y+13),outline=PROBE,width=4)
        draw.line((x-21,y,x+21,y),fill=PROBE,width=3)
        draw.line((x,y-21,x,y+21),fill=PROBE,width=3)
        for dx,dy in ((55,-40),(-55,40),(68,42),(-68,-42),(110,-48),(110,48)):
            bx,by=x+dx,y+dy
            if (left+26<bx<right-26 and top+16<by<bottom-16
                    and all(math.hypot(bx-ox,by-oy)>43 for ox,oy in badges)):
                draw.line((x,y,bx,by),fill=PROBE,width=2)
                draw.rounded_rectangle((bx-26,by-16,bx+26,by+16),radius=5,fill=PROBE)
                draw.text((bx,by),f"P{number}",anchor="mm",font=small,fill="white")
                badges.append((bx,by))
                break
    draw.text((left,bottom+67),"模型坐标 X、Z（mm）",fill=INK,font=small)
    draw.text((right,bottom+67),"高亮为已核范围内待复查的投影差异",anchor="ra",fill=INK,font=small)
    if shown:
        draw.line((left,1310,right,1310),fill="#CED9DF",width=2)
        draw.text((left,1324),"定向复核  |  蓝色十字标出实体或辅助视图的测量位置",fill=PROBE,font=body)
        for i,marker in enumerate(shown):
            x=left+(i%2)*910; y=1382+(i//2)*48
            name=str(marker.get("label") or marker.get("id") or "定向测量")
            text=f"P{i+1}   {name} · {PROBE_STATES.get(marker.get('status'),'待核')}"
            if not _point(marker.get("location_xz_mm")): text+=" · 位置未配准"
            draw.text((x,y),text,fill=INK,font=small)
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent,suffix=".png",delete=False) as temp:
        temporary = Path(temp.name)
    try:
        image.save(temporary,format="PNG")
        checksum = hashlib.sha256(temporary.read_bytes()).hexdigest()
        os.replace(temporary,path)
        return checksum
    finally:
        temporary.unlink(missing_ok=True)


def projection_caption(projection):
    title = "STEP 回投核查"
    status = {"matched":"本次覆盖的边在容差内","review":"发现待复查的投影差异",
              "unregistered":"侧视图尚未配准","unassessed":"当前轮廓依据不足"}.get(projection.get("status"),"尚未评估")
    lines = [f"{title}　{status}"]
    coverage = projection.get("coverage") or {}
    if coverage.get("source_edges") is not None and coverage.get("model_edges") is not None:
        lines.append(f"本次对照原图 {coverage['source_edges']} 段、STEP {coverage['model_edges']} 段。"
                     + (f"容差 {projection['tolerance_mm']:g} mm。" if projection.get("tolerance_mm") is not None else ""))
    excluded=(coverage.get("excluded_drawing_entities") or {}).get("unregistered_context",0)
    if excluded:
        lines.append(f"另有 {excluded} 段图元未能归入当前侧视，已排除。")
    findings = _display_findings(projection)
    for number,row in enumerate(findings,1):
        pos = row.get("location_xz_mm")
        point = f"X {pos[0]:.1f}, Z {pos[1]:.1f} mm" if _point(pos) else ""
        state = {"source_only":"原图边未重合","model_only":"STEP 边未重合"}.get(row.get("direction"),"待核")
        refs = [f"{ref['handle']}"+(f"@{ref['occurrence']}" if ref.get("occurrence") else "")
                for ref in row.get("source_refs",[])[:4] if ref.get("handle")]
        lines.append(" · ".join(filter(None,(f"{number}. {state}",point,"图元 "+", ".join(refs) if refs else "",
                     ", ".join(row.get("parts",[])[:3]),row.get("reason")))))
    retained=len(projection.get("findings",[]))
    if retained>len(findings):
        lines.append(f"另有 {retained-len(findings)} 条候选记录，详见结果目录中的 detail_audit.json。")
    markers=projection.get("physical_markers") or []
    if markers:
        lines.append("定向复核（蓝色十字）")
    for number,row in enumerate(markers[:16],1):
        pos=row.get("location_xz_mm")
        point=f"X {pos[0]:.1f}, Z {pos[1]:.1f} mm" if _point(pos) else "位置未配准"
        lines.append(" · ".join(filter(None,(f"P{number} {row.get('label') or row.get('id','')}",
                    PROBE_STATES.get(row.get("status"),"待核"),point,row.get("reason")))))
    lines.extend(str(s) for s in projection.get("limitations",[]) if s)
    return "\n".join(lines)


def bound_projection(folder, identity, audit):
    """Prefer a separately rechecked as-built result, falling back to the official receipt."""
    try:
        sidecar=json.loads((folder/"projection_review.json").read_bytes())
    except (OSError,ValueError):
        sidecar=None
    image_hashes={}
    first=None
    keys=("source_sha256","plan_sha256","step_sha256")
    for record in (sidecar,audit):
        if not isinstance(record,dict) or not all(identity.get(k) and record.get(k)==identity[k] for k in keys):
            continue
        review=record.get("projection_review")
        if not isinstance(review,dict):
            continue
        if first is None:
            first=review
        sha=review.get("overlay_sha256")
        if not isinstance(sha,str) or len(sha)!=64 or any(c not in "0123456789abcdef" for c in sha):
            continue
        for image_path in (folder/OVERLAY_FILENAME,folder/"agent_audits"/(sha+".png")):
            if image_path not in image_hashes:
                try:
                    image_hashes[image_path]=hashlib.sha256(image_path.read_bytes()).hexdigest()
                except OSError:
                    image_hashes[image_path]=None
            if sha==image_hashes[image_path]:
                return review,(image_path,sha)
    return first,None
