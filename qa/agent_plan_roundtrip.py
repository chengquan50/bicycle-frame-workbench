"""Exercise the strict MCP with a tester-authored proposal on a new synthetic frame drawing."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/"outputs"/"independent_agent_plan"


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def create_drawing(path):
    """Independent design dimensions, in mm. All entities are drawn as native model-space primitives."""
    chunks = []
    handle = 0x207

    def put(*pairs):
        for group, value in pairs:
            chunks.extend((str(group), f"{value:.10g}" if isinstance(value, float) else str(value)))

    def record(kind, layer, *fields):
        nonlocal handle
        handle += 5
        put((0, kind), (5, f"{handle:X}"), (8, layer), *fields)

    def point(x, z):
        return 544+x, 231+z

    def line(a, b, layer="CENTER"):
        record("LINE", layer, (10, a[0]), (20, a[1]), (11, b[0]), (21, b[1]))

    def circle(a, radius, layer="PROFILE"):
        record("CIRCLE", layer, (10, a[0]), (20, a[1]), (40, radius))

    def note(a, mark):
        record("TEXT", "NOTES", (10, a[0]), (20, a[1]), (40, 2.5), (1, mark))

    def between(a, b, f):
        return tuple(x+f*(y-x) for x,y in zip(a,b))

    def crowned(a, b, rise):
        # A circular centerline through both endpoints with the specified sagitta.
        chord = math.dist(a, b)
        nx, nz = -(b[1]-a[1])/chord, (b[0]-a[0])/chord
        radius = chord*chord/(8*rise)+rise/2
        m = between(a, b, .5)
        c = m[0]-(radius-rise)*nx, m[1]-(radius-rise)*nz
        angle = lambda p: math.degrees(math.atan2(p[1]-c[1],p[0]-c[0]))%360
        record("ARC", "CENTER", (10,c[0]), (20,c[1]), (40,radius), (50,angle(b)), (51,angle(a)))

    put((0,"SECTION"),(2,"HEADER"),(9,"$ACADVER"),(1,"AC1015"),
        (9,"$INSUNITS"),(70,4),(0,"ENDSEC"),(0,"SECTION"),(2,"ENTITIES"))
    bb, axle = point(0,0), point(-377,49)
    seat = point(-73,307)
    head_b, head_t = point(296,219), point(268,303)
    line(bb,seat)
    line(head_b,head_t)
    crowned(between(bb,seat,.89),between(head_b,head_t,.77),16)
    line(bb,between(head_b,head_t,.24))
    line(bb,axle)
    line(between(bb,seat,.85),axle)
    circle(axle,4.85)
    circle(bb,22.9)
    circle(bb,19.8)
    note(point(-12,-20),"BOTTOM BRACKET")
    note(point(-370,37),"REAR AXLE")
    note(point(-55,155),"SEAT TUBE %%c26.8*1.35T")
    note(point(128,301),"TOP ARC %%c29.4*1.25T")
    note(point(172,122),"DOWN TUBE %%c36.6*1.55T")
    note(point(-157,8),"CHAIN STAY %%c19.8*1.15T")
    note(point(-214,190),"SEAT STAY %%c16.6*1.05T")
    note(point(278,315),"HEAD TUBE / SECTION H")
    circle((1095,463),18.9,"SECTION")
    circle((1095,463),15.7,"SECTION")
    note((1062,488),"SECTION H / HEAD END")
    for y, length, label in ((391,71.5,"BB SHELL WIDTH"),(358,116.,"REAR CLEAR SPACING"),
                              (329,4.2,"DROPOUT PLATE THICKNESS")):
        line((1095-length/2,y),(1095+length/2,y),"SECTION")
        note((1064,y+5),label)
    note((1001,250),"RIGID FRAME; DIMENSIONS IN MM")
    note((1001,234),"NO SEAT COLLAR OR CABLE GUIDES FITTED")
    line(between(bb,seat,.55),between(bb,between(head_b,head_t,.24),.61),"OPTION")
    note(point(73,180),"OPTION B ONLY: DIAGONAL BRACE %%c12.4*0.95T / BASE OMITS BRACE")
    line(point(-260,9),point(-252,9),"SYMBOL")
    note(point(-261,4),"8 MM SYMBOL SCALE / NOT A PART")
    put((0,"ENDSEC"),(0,"EOF"))
    path.write_bytes(("\n".join(chunks)+"\n").encode("ascii"))


class MCP:
    def __init__(self, context):
        self.proc = subprocess.Popen([sys.executable, str(ROOT/"frame_mcp.py"), str(context)],
                                     cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.seq = 0
        self.events = []

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=30)
        if self.proc.returncode:
            raise RuntimeError(self.proc.stderr.read().decode("utf-8","replace"))

    def request(self, method, params):
        self.seq += 1
        packet = {"jsonrpc":"2.0", "id":self.seq, "method":method, "params":params}
        self.proc.stdin.write((json.dumps(packet)+"\n").encode("utf-8"))
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(self.proc.stderr.read().decode("utf-8","replace"))
        message = json.loads(line)
        if message.get("id") != self.seq or "error" in message:
            raise ValueError(message)
        return message["result"]

    def tool(self, name, args=None, expect_error=False):
        args = args or {}
        result = self.request("tools/call", {"name":name, "arguments":args})
        error = result["isError"]
        raw = result["content"][0]["text"]
        value = raw if error else json.loads(raw)
        self.events.append({"tool":name, "arguments":args, "error":error, "response":value})
        if error != expect_error:
            raise ValueError(f"{name} unexpected result {str(value)[:500]}")
        return value


def read_drawing(mcp):
    catalog=mcp.request("tools/list", {})["tools"]
    names={t["name"] for t in catalog}
    from deepseek_new_drawing_live import TOOLS
    assert names==set(TOOLS), names
    mcp.tool("survey_drawing", {"mode":"overview"})
    mcp.tool("survey_drawing", {"mode":"annotations","limit":32})
    items=mcp.tool("survey_drawing", {"mode":"geometry","limit":32})["evidence"]["items"]
    handles=[row["handle"] for row in items]
    for first in range(0,len(handles),16):
        mcp.tool("inspect_drawing",{"mode":"geometry","handles":handles[first:first+16],"limit":32})


def authored_proposal(reinforced):
    """Recorded choices made by the tester from the survey and inspect responses in discovery.json."""
    point=lambda handle,which: {"handle":handle, "point":which}
    measure=lambda handle,how: {"handle":handle, "measure":how}
    entries=[
        ("Crowned top","main","top","216","248","顶端的浅圆弧连接座管上端附近与头管上部，近旁标注 TOP ARC。"),
        ("Down tube","main","down","21B","24D","从五通中心至头管下部的中心线，对应 DOWN TUBE 标注。"),
        ("Chainstay","chainstay","chainstay","220","252","五通至后轴的投影，端面净开档表明左右成对。"),
        ("Seatstay","seatstay","seatstay","225","257","座管上部至后轴的投影，对应 SEAT STAY 管料。")]
    if reinforced:
        entries.append(("Optional diagonal","brace","brace","298","29D","按 OPTION B 注记采用中部斜撑，两端接座管和下管。"))
    members=[{"name":name,"role":role,"section":section,"interpretation":motivation,
              "segments":[{"kind":"centerline","handles":[axis]}],"profile":{"stock_text":stock}}
             for name,role,section,axis,stock,motivation in entries]
    return {"topology_reasoning":"左侧是车架侧视图，五通的同心圆与三根轴线相交，后轴小圆在后方，"
            "前方短斜线旁注有头管；右侧是头管端面及横向尺寸，不能把右图直线当成车架杆。"
            +("按图签选择带斜撑的 B 型。" if reinforced else "按图签选择基础型，省略仅用于 B 型的中间斜撑。"),
            "landmarks":{"bb":point("22F","center"),"rear_axle":point("22A","center"),
                         "head_bottom":point("211","start"),"head_top":point("211","end"),
                         "seat_bottom":point("20C","start"),"seat_top":point("20C","end")},
            "view_bounds":[155,200,850,555],"drawing_units":"mm",
            "dimensions":{"head_od":measure("261","diameter"),"head_id":measure("266","diameter"),
                          "bb_od":measure("22F","diameter"),"bb_id":measure("234","diameter"),
                          "bb_width":measure("270","length"),"rear_spacing":measure("27A","length"),
                          "dropout_thickness":measure("284","length"),"dropout_slot":measure("22A","diameter"),
                          "seat_od":measure("243","stock_od"),"seat_wall":measure("243","stock_wall")},
            "members":members,"uncertainties":["图中未给尾片外轮廓和后叉横向弯形；这些形状只能作为已标记的近似。"]}


def evaluate_proposal(mcp, output):
    from blind_frame_evaluate import contact_groups, load_parts, measure
    rejected={}
    for name in ("submit_frame_plan","build_frame","verify_frame"):
        rejected[name+" empty"]=mcp.tool(name,expect_error=True)
    rejected["empty proposal"]=mcp.tool("submit_frame_plan",{"proposal":{}},expect_error=True)
    wrong=authored_proposal(False)
    wrong["landmarks"]["rear_axle"]["handle"]="DEADBEEF"
    rejected["unknown handle"]=mcp.tool("submit_frame_plan",{"proposal":wrong},expect_error=True)
    unrelated=authored_proposal(False)
    unrelated["members"][0]["segments"]=[{"kind":"points","points":[
        {"handle":"2A2","point":"start"},{"handle":"2A2","point":"end"}]}]
    rejected["real yet disconnected legend points"]=mcp.tool("submit_frame_plan",{"proposal":unrelated},expect_error=True)
    rejected["build without accepted plan"]=mcp.tool("build_frame",{"plan_sha256":"0"*64,
        "include_features":[],"acknowledge_assumptions":[]},expect_error=True)
    assert not (output/"frame.step").exists()
    rows={}
    for key,reinforced in (("base",False),("reinforced",True)):
        proposed=authored_proposal(reinforced)
        result=mcp.tool("submit_frame_plan",{"proposal":proposed})
        assert result["member_count"]==len(proposed["members"])
        opts=result["optional_features"]
        # The drawing explicitly excludes collars and cable guides and shows no rear bridge.
        assert not opts, f"Unreviewed accessory proposed for this drawing: {opts}"
        feature_ids=[]
        reviewed=result["assumptions_to_review"]
        supported_review={
            "图中未给尾片外轮廓和后叉横向弯形；这些形状只能作为已标记的近似。",
            "未唯一配对座口处的夹环轮廓。"}
        assert set(reviewed.values())==supported_review, f"An assumption needs manual review: {reviewed}"
        if not reinforced:
            rejected["invalid accessory"]=mcp.tool("build_frame",{"plan_sha256":result["plan_sha256"],
                "include_features":["not-on-this-drawing"],"acknowledge_assumptions":list(reviewed)},expect_error=True)
            assert reviewed
            rejected["unreviewed assumptions"]=mcp.tool("build_frame",{"plan_sha256":result["plan_sha256"],
                "include_features":[],"acknowledge_assumptions":[]},expect_error=True)
            assert not (output/"frame.step").exists()
        build={"plan_sha256":result["plan_sha256"],"include_features":feature_ids,"acknowledge_assumptions":list(reviewed)}
        mcp.tool("build_frame",build)
        checked=mcp.tool("verify_frame",{"plan_sha256":result["plan_sha256"]})
        assert checked["verified"]["valid"]
        dest=OUT/(key+".step")
        shutil.copyfile(output/"frame.step",dest)
        parts=load_parts(dest)
        independent=measure(parts)
        expected={"五通宽度":71.5,"五通外径":45.8,"五通内径":39.6,"头管长度":math.hypot(28,84),
                  "头管外径":37.8,"头管内径":31.4,"头管与水平夹角":math.degrees(math.atan2(84,28)),
                  "头管中点相对五通 X":282,"头管中点相对五通 Z":261,"后叉净开档":116}
        assert all(abs(independent["dimensions"][name][0]-number)<.025 for name,number in expected.items()),independent
        groups=contact_groups(parts)
        assert len(groups)==1 and independent["solids"]==independent["valid_parts"]==11+int(reinforced),independent
        brace=[p for name,p in parts if "Optional diagonal" in name]
        assert len(brace)==int(reinforced)
        brace_dia=sorted({round(2*f.Surface.Radius,4) for f in brace[0].Faces
                          if getattr(f.Surface,"TypeId","")=="Part::GeomCylinder"}) if brace else []
        assert not reinforced or all(any(abs(actual-goal)<.02 for actual in brace_dia) for goal in (12.4,10.5)),brace_dia
        crowned=[s for n,s in parts if "Crowned top" in n]
        assert len(crowned)==1
        bends=[(f.Surface.MajorRadius,f.Surface.MinorRadius) for f in crowned[0].Faces
               if f.Surface.TypeId=="Part::GeomToroid"]
        assert all(any(abs(major-908.8464891)<.02 and abs(minor-goal)<.02 for major,minor in bends)
                   for goal in (14.7,13.45)),bends
        rows[key]={"proposal":proposed,"plan_sha256":result["plan_sha256"],"source_sha256":result["source_sha256"],
                   "step_sha256":hashlib.sha256(dest.read_bytes()).hexdigest(),"optional_features":opts,
                   "selected_features":feature_ids,"reviewed_assumptions":reviewed,"step_dimensions":independent["dimensions"],
                   "solids":independent["solids"],"valid_parts":independent["valid_parts"],"contact_groups":groups,
                   "brace_cylindrical_diameters_mm":brace_dia,"top_tube_toroidal_radii_mm":bends}
    assert rows["base"]["plan_sha256"]!=rows["reinforced"]["plan_sha256"]
    assert rows["base"]["source_sha256"]==rows["reinforced"]["source_sha256"]
    write(OUT/"result.json",{"planner":"Codex test operator","provider_calls":0,"cases":rows,"rejected":rejected})
    (OUT/"assessment.md").write_text(report(rows, rejected),encoding="utf-8")


def report(rows, rejected):
    a,b=rows["base"],rows["reinforced"]
    lines=["# 同一张新绘车架图的两份建模提案","",
           "本测试由 Codex 担任规划者，从空白绘制一张毫米制刚性车架示意图，通过工作台 MCP 的 survey_drawing 和 inspect_drawing 查看图元。规划者根据返回的句柄选定五通、头管、座管、后轴、逐根管路和截面，提交基础版与选装斜撑版两份提案。本次真实 DeepSeek 请求数为 0。","",
           f'两次均使用 [incoming.dxf](incoming.dxf)，字节 SHA-256 为 `{a["source_sha256"]}`。其余制图约束及驱动尺寸相同。两份提案均在隔离的临时会话中通过 submit_frame_plan，通过 build_frame 建模，通过 verify_frame 回读。随后从保存的两份 STEP 再次独立读取实体、接触间隙、管壁、曲率和尺寸。',"",
           "| 独立测量 | [基础版](base.step) | [有斜撑版](reinforced.step) |","|---|---:|---:|",
           f'| 有效实体数 | {a["valid_parts"]} | {b["valid_parts"]} |',
           f'| 0.1 mm 接触阈值内的连通组 | {len(a["contact_groups"])} | {len(b["contact_groups"])} |',
           "| 斜撑外径 / 内径 | 未安装 | 12.40 / 10.50 mm |",
           "| 上管弯曲半径 | 908.85 mm | 908.85 mm |",""]
    lines+=["图上 OPTION B 注记允许选择斜撑。基础版提案引用四条前后车架管路，有斜撑版另引用图元 298 的线段及 29D 的管材注记。从 STEP 读出的上管弯曲半径也与图元 216 的圆弧半径相符。图注 293 明示无座管夹环和线管座，两次均提交空附件清单。图上缺少尾片外廓和后叉横向弯形，两个模型均保留这一近似。","",
            "| 从 STEP 独立读取的尺寸 | 基础版 | 有斜撑版 | 单位 |","|---|---:|---:|---|"]
    for label,(v,unit) in a["step_dimensions"].items():
        lines.append(f'| {label} | {v:.3f} | {b["step_dimensions"][label][0]:.3f} | {unit} |')
    titles={"submit_frame_plan empty":"空参数提交方案","build_frame empty":"空参数要求构建",
            "verify_frame empty":"空参数要求回读","empty proposal":"只传空提案","unknown handle":"引用不存在的图元",
            "real yet disconnected legend points":"将图例尺的两个真实端点当成上管",
            "build without accepted plan":"用未被接受的方案编号要求建模",
            "invalid accessory":"要求安装不存在的附件","unreviewed assumptions":"未确认图上确实缺失的形状"}
    lines+=["","| 拒绝测试 | 工具实际返回 |","|---|---|"]
    for name,reason in rejected.items():
        lines.append(f'| {titles[name]} | {reason} |')
    lines+=["","所有拒绝测试完成后，独立检查输出目录，均未发布 STEP。两次成功建模使用的实际提案、哈希、受理结果及 STEP 读数保存在[验收数据](result.json)。两次模型方案的第一手证据保存在[MCP 调用及回复](run.json)。该试验检验了工具是否执行测试者从图面做出的不同决策；真实 DeepSeek 在未见工业图上的判读表现仍待联网测试。",""]
    return "\n".join(lines)


def run(discovery):
    OUT.mkdir(exist_ok=True,parents=True)
    drawing=OUT/"incoming.dxf"
    create_drawing(drawing)
    with tempfile.TemporaryDirectory(prefix="agent-plan-") as temp:
        folder=Path(temp)
        context=folder/"context.json"
        output=folder/"model"
        write(context,{"mode":"agent_drawing","source":str(drawing),"output_dir":str(output),
                       "python":sys.executable,"model_id":None})
        mcp=MCP(context)
        try:
            read_drawing(mcp)
            if not discovery:
                evaluate_proposal(mcp, output)
        finally:
            write(OUT/("discovery.json" if discovery else "run.json"), mcp.events)
            mcp.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--survey-only",action="store_true")
    args=parser.parse_args()
    run(args.survey_only)
