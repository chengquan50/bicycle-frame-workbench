"""Index the source drawing's fabrication notes and placed detail views in drawing coordinates."""
from collections import Counter, defaultdict
import re

from frame_agent_evidence import _caption, drawing_snapshot


_DETAIL = re.compile(r"焊|焊接|銲|铰|鉸|倒角|钻|鑽|螺纹|螺紋|开槽|開槽|夹|夾|耳|桥|橋|走线|走線|套管|通孔|贯穿|穿孔|全通|点钟|點鐘|孔|开口|開口|\b(?:weld|ream|drill|tap|slot|clamp|lug|bridge|sleeve|guide|bore|hole|chamfer)\w*\b", re.I)


def detail_inventory(path, family="overview", offset=0, limit=10):
    if family not in ("overview", "notes", "blocks") or type(offset) is not int or offset < 0 or type(limit) is not int or not 1<=limit<=32:
        raise ValueError("family 可选 overview、notes 或 blocks。offset 从 0 开始，limit 为 1 至 32。")
    _,rows=drawing_snapshot(path)
    notes=[]
    blocks={}
    for row in rows:
        if row['type'] in ('TEXT','MTEXT','ATTRIB','DIMENSION','ARC_DIMENSION'):
            caption=_caption(row)
            if _DETAIL.search(caption):
                notes.append({'handle':row['handle'],'text':caption[:220], 'xy':row.get('anchor_xy')})
        placements=row.get('insert_path',[])
        if not placements or row['type'] not in ('LINE','ARC','CIRCLE','LWPOLYLINE','POLYLINE','ELLIPSE','SPLINE'):
            continue
        placement=placements[-1]
        key=tuple((p['handle'],p.get('row',0),p.get('column',0)) for p in placements)
        box=row['bounds_xy']
        if key not in blocks:
            blocks[key]={'handle':placement['handle'],'definition':placement['block'],'bounds':list(box),'geometry':Counter()}
        item=blocks[key]; b=item['bounds']; item['geometry'][row['type']]+=1
        b[:]=[min(b[0],box[0]),min(b[1],box[1]),max(b[2],box[2]),max(b[3],box[3])]
    repeats=defaultdict(list)
    for b in blocks.values():
        repeats[b['definition']].append(b['handle'])
    table=[]
    for b in blocks.values():
        # Instances of the same definition may be views of one physical part.
        if not (b['geometry']['ARC'] or b['geometry']['CIRCLE'] or sum(b['geometry'].values())>=2):
            continue
        table.append({**b,'bounds':[round(x,3) for x in b['bounds']],
                      'same_definition':len(repeats[b['definition']])})
    table.sort(key=lambda b:(not b['geometry']['CIRCLE'],not b['geometry']['ARC'],-sum(b['geometry'].values()),b['handle']))
    result={}
    for group,items in (("notes",notes),("blocks",table)):
        if family in ("overview",group):
            result[group]={'total':len(items),'rows':items[offset:offset+limit],
                           'next_offset':offset+limit if offset+limit<len(items) else None}
    return result
