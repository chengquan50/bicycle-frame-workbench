"""Drawing interpretation lessons exposed to the model by the project-bound CAD MCP.

Worked examples use invented dimensions. Candidate references are read separately
from the selected drawing, after the model supplies the assembly datums.
"""

import hashlib
import json

TOPICS = {
    "pivot_carrier": {
        "question":"侧视图中的两组偏心同心圆在展开图中分别代表哪些零件？",
        "inspect":"用已选五通作基准，复测两轴中心距。到另一视图匹配五通直径、宽度和相同中心距，从中间向两端逐层读取套筒、衬套和两耳板的台阶。",
        "worked":"教学例：若横向展开图只有两端薄层采用第二个圆的孔径，而中间长段另有一对内外壁，就应分别建立长套和端部零件。",
        "counterexample":"侧面耳板沉孔的直径不能作为整根套的外径。两条相邻尺寸线也可能引自不同台肩。",
        "verify":"在导出的实体中分别量中套、衬套、翻边及耳板处的内外径，核对两孔心距和各段宽度。"
    },
    "eye_link": {
        "question":"同一装配视图中的两个孔和交错的一列小圆属于什么构件？",
        "inspect":"先验证两端圆孔、有限轴线和尺寸界点，再用两端宽度、沿轴两侧交错的簧丝截面及筒身边线确认。检查安装板及其孔是否独立于这件组件。",
        "worked":"教学例：若两端分别标宽、中央标距，可用两端孔心复测距，用横向标注确定孔眼宽度；再沿轴逐个检查丝径和相邻圈距。",
        "counterexample":"仅有一对同心圆或成排孔也可能是耳板或钻孔模板。孔距相近不足以把另一视图的弹簧装到车架上。",
        "verify":"重新打开 STEP 和可编辑模型，从两个内圆柱面量孔心和直径，查两端宽度、簧丝和有效圈段；单独列出旋向、安装间隙及内部结构的依据。"
    },
    "views": {
        "question": "侧视的纵向位置和展开视图的横向位置怎样合成一个安装点？",
        "inspect": "各选一个两个视图都画出的基准、同一轴的方向、一个可独立核对的距离。将详图中的点先变换到所在图块的实际坐标，再沿轴和垂轴分别量。",
        "worked": "教学例：展开图原点 (10,20)，单位轴向 (0.6,0.8)，垂向 (-0.8,0.6)。点 (10,30) 相对原点为 (0,10)，轴向站位是 8，横向偏移是 6。将 8 放回侧视轴，从中面偏移 6。移动整张展开图不会改变这两个数。",
        "counterexample": "两条中心线的末端可以同高却横向相隔很远。用 survey_drawing 的 point_relations 同时选取图元上的点，比对横差、纵差和间距。纸面相近的零件可能来自另一视图，同一站也可能有两个零件。找不到共同基准、方向或手性时，保留其他可能的安装位置。",
        "verify": "重开 STEP，比对实物站位、横向偏移及实际宿主的接触位置。"
    },
    "tube_section": {
        "question": "两根管标注同样的宽高，怎么知道该用椭圆还是图示截面？",
        "inspect": "沿所选管件找到截面索引或名称，读截面的可见边。用 survey_drawing 的 trace_outline 检查所选实例中各边能否拼成闭环，再核对截面尺寸、管身两壁、壁厚标注以及装配朝向。",
        "worked": "教学例：截面宽 26、高 18。一侧由两段弧向尖端收拢，另一侧是圆鼻。椭圆也能满足 26×18。逐段选原图外环和对应截面索引，提交 drawn_tube_sections；只有外环与壁厚时，单列内壁生成方式。",
        "counterexample": "相同包围框无法确认轮廓；同尺寸但对应另一根管的截面也不能替代。方位无法由图面确定时，标明所选朝向。",
        "verify": "在远离两端切口的管身截取 STEP 外环和内环。比较整圈边界，检查尖端与圆鼻所在的一侧以及壁厚。"
    },
    "turned_mount": {
        "question": "端视出现同心圆时，这是孔、柱，还是同一件的重复投影？",
        "inspect": "在另一视图找相同站位的轴和两侧阶梯轮廓。按轴向顺序量每段直径和肩部，逐个定位实例和非圆底座。若两视图均支持安装在同一管壁，可选 fit_hidden_to 指定该 member-N，并把不可见底面的贴合余量列作假设；回读工作段和实际接触间隙。",
        "worked": "教学例：两只端圆间距 66，侧影依次从宽 14 收至宽 8。轴对称的两段半径分别是 7 和 4；长度取各自肩线间沿轴距离。由端圆位置确定实例，选图元提交 turned_parts。",
        "counterexample": "两个同心圆可以表示孔口。只有端圆，或另一视图只有尺寸引线时，轴向长度、实体和孔的选择都未获证实。缺少左右编号也不能据纸面左右指定骑行者左右。",
        "verify": "测真实圆柱外表面的半径、轴长、实例间距及与宿主的连接。量到外径相同的孔内壁不能算作柱体。"
    },
    "radial_hole": {
        "question": "圆筒旁的加工标注到底属于哪件，从哪一壁钻入？",
        "inspect": "先找圆筒轴和两端面，将展开或正交投影与主体配准。核对端面到孔心的尺寸界线及指向该孔的加工标注。若原图明确标出上方、下方或左右端，将其与投影方向对照，按 source_constraints 给出的有据入口与基准端提交。分别记录实测底孔、螺纹规格和加工深度。",
        "worked": "教学例：筒长 60，孔心从有标记的一端量 16，则离筒中面 14。哪一侧取正须由装配基准判断。标注为螺纹而底孔圆实测 3.3 时，按实测孔径做可支持的钻孔，记录攻丝、盲深和入口方向各自依据。",
        "counterexample": "把旁边安装孔的直径写成圆筒内径也能生成有效实体。检查孔心、尺寸界点和筒轴；若只看得到一个入口，不要假定另一壁也钻通。",
        "verify": "在指定宿主上测真实内圆柱面，核对孔径、离端面距离、入口法向和对侧壁材料。只有螺纹说明时，底孔几何不能当成螺旋已建。"
    },
    "formed_plate": {
        "question": "板上两个长圆形到底是通槽还是凸筋？",
        "inspect": "保留平面轮廓和内环，沿同一站位去侧剖找材料是否连续、是否有抬升的弧面，再选切除或成形。通孔、折边和压筋分开提交和复核。",
        "worked": "教学例：长圆投影宽 4。另视图在同位置有拱高 1 的连续材料，可解释为压筋；若剖面有两条切断边并贯穿板厚，则支持通槽。",
        "counterexample": "改成通槽和改成压筋都能在俯视图产生闭合长圆。只看到俯视时，保留该条未决以及已确认的板体、中央孔。",
        "verify": "比较 STEP 相同站位的截面和板底连续性，逐条核对，不能以板体存在代替所有成形特征通过。"
    },
    "instances": {
        "question": "同名图块在三处出现，应建几件？",
        "inspect": "先分视图，按实际放置的轴向站位、侧别和宿主逐项配对。将带日期的数量修改与已定位站位分别记账。",
        "worked": "教学例：侧视有两个不同站，端视又画了一次同样的附件截面。先定位侧视中的两处，再用端视确定安装角。数量要求若为三件，仍缺一个站位。",
        "counterexample": "镜像的观察方向、同一块的阵列索引、旧版和新版可以产生相同轮廓。仅凭出现次数不能确定实体数量。",
        "verify": "在每个已定位站位分别匹配 STEP 的独立几何。保留数量要求与已定位数的差额。"
    },
    "readback": {
        "question": "怎样抓到外观看起来正确、实际上把管轴延长了的模型？",
        "inspect": "建模前为每种主张选一个能推翻它的测量。对管端记录肩线、壁线终止站和封口。对安装件记录宿主、横向位置和两者真实间距。",
        "worked": "教学例：两套模型都能连成一体，一套把等径管伸进叉片，另一套在原图封口处压扁。分别在管端内侧、过渡段和肩部切三刀；再在端面外探查有无多余管壁。",
        "counterexample": "整体连通、实体数相等、画面投影相似，都可能漏掉一个孔、错认一个侧别或把两件穿在一起。",
        "verify": "只引用本次方案和 STEP 的最新回读，分别说明实测、工程近似和仍缺的原图证据。"
    }
}

MODELED_TOPICS = ("tube_section", "turned_mount", "radial_hole", "formed_plate", "eye_link", "pivot_carrier")
TOPIC_FIELDS = {"tube_section":"drawn_tube_sections", "turned_mount":"turned_parts", "radial_hole":"radial_drills",
                "eye_link":"eye_links","pivot_carrier":"pivot_carriers"}


def candidate_id(topic, proposal, source_sha):
    def ref(value):
        # All three resolvers require an explicit occurrence for ambiguous references.
        return str(value).upper().replace("#","@").removesuffix("@0")
    if topic=="tube_section":
        key=[proposal.get("member"),sorted(ref(v) for v in proposal.get("outline",[]))]
    elif topic=="turned_mount":
        key=[ref(proposal.get(k,"")) for k in ("axis","end_ring","registration")]
    elif topic=="formed_plate":
        key=[proposal["bridge"],proposal["candidate"]]
    elif topic=="eye_link":
        key=[ref(proposal[k]) for k in ("axis_dimension","insert")]
    elif topic=="pivot_carrier":
        key=[ref(proposal[k]) for k in ("side_insert","transverse_insert")]
    else:
        key=[proposal.get("host"),ref(proposal.get("bore","")),ref(proposal.get("station",""))]
    data=json.dumps([source_sha,topic,key],separators=(",",":")).encode("utf-8")
    return topic+"-"+hashlib.sha256(data).hexdigest()[:12]


def discover(topic, path, plan):
    side, sections = plan["side"], plan["sections"]
    if topic == "tube_section":
        from frame_drawn_tube_sections import tube_section_candidates
        result = tube_section_candidates(path, side, sections)
    elif topic == "turned_mount":
        from frame_drawing_turns import turned_candidates
        result = turned_candidates(path, side)
    elif topic == "radial_hole":
        from frame_drawing_drills import drill_candidates
        result = drill_candidates(path, side, sections)
    elif topic == "eye_link":
        from frame_eye_links import eye_link_candidates
        result = eye_link_candidates(path, side)
    elif topic == "pivot_carrier":
        from frame_pivot_carriers import pivot_carrier_candidates
        result = pivot_carrier_candidates(path, side)
    else:
        return []
    return result["items"] if isinstance(result,dict) else result


def evidence_version(option):
    data=json.dumps(option,sort_keys=True,separators=(",",":"),ensure_ascii=False)
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def method_card(topic, plan, find_candidates, offset=0, limit=4):
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=32:
        raise ValueError("方法页 offset 应为非负整数，limit 取 1 至 32。")
    if topic=="overview":
        result={"methods":{name:card["question"] for name,card in TOPICS.items()},
                "next":"选一个相关 topic，用 inspect_frame_details(family='methods',topic=该值) 查看做法、反例和本图证据。"}
        if plan:
            counts={}
            unavailable={}
            for name in MODELED_TOPICS:
                try:
                    counts[name]=len(find_candidates(name))
                except ValueError as error:
                    unavailable[name]=str(error)
            result["drawing_candidates"]=counts
            if unavailable:
                result["unassessed"]=unavailable
            result["instruction"]="依次检查本图有候选的题目。另用 coverage 核查未被这些几何检测收录的原图要求。"
        return result
    if topic not in TOPICS:
        raise ValueError("可选方法："+", ".join(TOPICS))
    result={"topic":topic,"lesson":TOPICS[topic]}
    if topic in MODELED_TOPICS:
        result["submit_field"]="formed_plate_choices" if topic=="formed_plate" else TOPIC_FIELDS[topic]
        result["submit_tool"]="build_frame" if topic=="formed_plate" else "submit_frame_plan"
        if plan:
            try:
                choices=find_candidates(topic)
            except ValueError as error:
                result.update(status="source_unavailable",finding=str(error))
                return result
            # A candidate can include an entire placed contour. Keep each message readable.
            page=choices[offset:offset+min(limit,6)]
            end=offset+len(page)
            labeled=[]
            for row in page:
                proposal=dict(row["proposal"])
                suggestion=proposal.pop("reason",None)
                option={**row,"proposal":proposal,"candidate_id":candidate_id(topic,proposal,plan["source_sha256"])}
                option["evidence_version"]=evidence_version(row)
                if topic in ("eye_link","pivot_carrier"):
                    option["submit_arguments"]={"base_plan_sha256":"current",TOPIC_FIELDS[topic]:[
                        {**proposal,"reason":"请填写你对本图位置及两视图匹配的判断"}]}
                if suggestion:
                    option["evidence_to_check"]=suggestion
                labeled.append(option)
            result.update(candidates=labeled,total=len(choices),next_offset=end if end<len(choices) else None,
                          instruction="proposal 提供本图图元。逐个判断宿主、视图配准和手性，填写自己的 reason 与尚缺的选择后提交。有冲突时记录反证。worked 中的数值仅用于教学。")
            if topic=="formed_plate":
                result["instruction"]="核对两视图的实体和站位，在 build_frame.formed_plate_choices 中填写本页的 bridge、candidate、station_basis 和自己的 reason。采用展开位置选 developed，采用侧视位置选 section，证据不足可选 defer。"
            elif topic in ("eye_link","pivot_carrier"):
                result["instruction"]="核对本图后将要建的同类项目合为一个数组，用 submit_frame_plan 提交 submit_arguments 并填写你自己的 reason。可同次提交多类组件。收到新方案编号后再调用 build_frame；仅选普通附件不会生成此方法的总成。"
        else:
            result["next"]="先用本图基准提交主体草案，再查本方法，就会返回本图可复测的候选。"
    return result


def review_choices(plan, find_candidates, decisions, *, strict=True, versions=None, formed_choices=()):
    """An original-drawing candidate without a disposition is an inquiry, not a missing part."""
    if not isinstance(decisions,list):
        raise ValueError("method_decisions 应为数组。")
    records={}
    for decision in decisions:
        if not isinstance(decision,dict) or set(decision)!={"id","reason"}:
            raise ValueError("method_decisions 的每项需要候选 id 和 reason。")
        uid,reason=decision["id"],decision["reason"]
        if not isinstance(uid,str) or uid in records or not isinstance(reason,str) or not 1<=len(reason.strip())<=600:
            raise ValueError("方法候选 ID 不得重复，请写明简短的本图判断依据。")
        records[uid]=reason.strip()
    accepted=plan["model_decision"]["proposal"]
    rows=[]
    unassessed={}
    for topic,field in TOPIC_FIELDS.items():
        included={candidate_id(topic,x,plan["source_sha256"]) for x in accepted.get(field,[])}
        try:
            options=find_candidates(topic)
        except ValueError as error:
            unassessed[topic]=str(error)
            continue
        for option in options:
            proposal=option["proposal"]
            uid=candidate_id(topic,proposal,plan["source_sha256"])
            used=uid in included
            if strict and used and uid in records:
                raise ValueError(f"{uid} 已经进入当前方案，请移除对它的暂缓决定。")
            deferred=uid in records
            stale=deferred and versions is not None and evidence_version(option) not in versions.get(uid,())
            status="in_plan" if used else "deferred" if deferred and not stale else "needs_review"
            row={"topic":topic,"id":uid,"part":proposal.get("name") or proposal.get("member") or proposal.get("host"),
                 "status":status,"reason":records.get(uid)}
            if stale and not used:
                row["review_hint"]="上次暂缓时未见当前版本的原图证据和可选构造。请复查本页候选，再决定补建或说明仍有的依据缺口。"
                if proposal.get("fit_hidden_to"):
                    row["review_hint"]+=f" 本图可复核 fit_hidden_to={proposal['fit_hidden_to']} 的宿主接触选项；隐藏底面补量需要标作假设。"
            rows.append(row)
    unknown=set(records)-{r["id"] for r in rows}
    if strict and unknown:
        if any(uid.startswith(topic+"-") for uid in unknown for topic in unassessed):
            raise ValueError("当前原图无法核对该候选，本轮不要为它提交去向。"+str(unassessed))
        raise ValueError("以下方法候选不属于当前图和方案，请重新读方法页："+"、".join(sorted(unknown)))
    selected={(choice["bridge"],choice["candidate"]):choice for choice in formed_choices}
    try:
        forming=find_candidates("formed_plate")
    except ValueError as error:
        unassessed["formed_plate"]=str(error)
        forming=[]
    for card in forming:
        p=card["proposal"]
        choice=selected.get((p["bridge"],p["candidate"]),{})
        basis=choice.get("station_basis")
        status="in_plan" if basis in ("developed","section") else "deferred" if basis=="defer" else "needs_review"
        rows.append({"topic":"formed_plate","id":candidate_id("formed_plate",p,plan["source_sha256"]),
                     "part":p["bridge"]+" / "+p["candidate"],"status":status,"station_basis":basis,
                     "reason":choice.get("reason"),"evidence_version":evidence_version(card),
                     "review_hint":None if basis else "同一成形部位在两幅图中的站位有偏差。请在 formed_plate_choices 选定定位依据或暂缓。"})
    return {"items":rows,"unassessed":unassessed,"older_ids":sorted(unknown),"scope":"这些是原图线索和模型的取舍，几何是否成形以独立 STEP 实测为准。"}
