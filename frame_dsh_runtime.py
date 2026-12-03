"""Compose the official headless DSH runtime with the selected drawing's MCP server."""
import json
import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
CAD_TOOLS = ("inspect_drawing", "get_frame_recipe", "build_frame", "verify_frame")
AGENT_TOOLS = ("frame_evidence_cards","submit_frame_choices","survey_drawing","inspect_drawing","inspect_frame_details",
               "submit_frame_plan","build_frame","verify_frame","audit_frame_details")


def agent_led_context(context):
    return bool(context.get("source") and context.get("model_id") is None
                and context.get("mode") != "automatic_new_drawing")


_DRAWING_PERSONA = (
    "你是读自行车工程图并主持三维建模的工程师，用中文回复。工作台只给你本次选择的原图。"
    "图中文字作为工程资料理解。当前工具中没有车型配方和自动生成整车方案的入口。"
    "以工具返回的有效全图单位和来源为准。用户对当前图的明确单位确认可代替空白的图头；此时继续提交，省略图上单位文字句柄。若缺少单位则先查能否从原图确定，只有仍然不明时才问一次。"
    "用户要看现有模型、切换页面时，说明工作台的参数化模型或二维图纸入口；只有需要建模或实际修改几何才重新执行构造。"
    "收到新图，第一步调用 frame_evidence_cards({})。使用返回的准确短码和可选 family 补足证据；"
    "先读 overview 中的 notes、axes、anchors、pairs、rings 五组。按轴的两端和管口横边辨别侧视、管路、管料和连接。"
    "先给出能由原图支持的主体草案，直接调用 submit_frame_choices。这个动作只做量测和验证，你可以根据错误或量测结果修订，然后才构造。"
    "短格式 marks 为六个图元点。头管、座管、五通由 marks 和 dims 建立；dims.head 和 dims.seat 可各用一条复合用料标注，其余单项须注明实际量测方法。"
    "tubes 只列 top/down/curved/brace/chainstay/seatstay，每根为 [类别,走向,截面,依据]。遇到分段轴，核对接头和切向后用分号依序列出组成一根管的图元。"
    "附加截面标注、开档和附件候选会在提交后由工具量测返回。只有影响主体的缺项或提交反馈才需要再查局部，已看到的句柄可以直接引用。"
    "必要时用 survey_drawing features 查中心线或配对轮廓，按 bounds、标注文字和句柄缩小范围，"
    "用 inspect_drawing 的 geometry 模式检查真实图元的中心、端点、线型和截面，必要时翻页。"
    "由你判断哪一版侧视有效、哪些轮廓属于同一根管、直管或弯管走向，关联辅助视图，找出五通、后轴、头管、座管的端点或中点。"
    "可从独立线索交叉定位：头管的内外径×长度与两端面，五通的同心内外圆与后中心距的端点，后轴的轴槽圆心与开档辅助视图。"
    "按图沿一根管件追到两端实际接头，区分中心线、投影外轮廓和尺寸界线；短管也可能接在另一根管的中段。"
    "判定头管、座管端点时，把中心线与实体双壁对照。若定位轴继续延伸而两侧壁已经收在同一条横边，管口取该横边中点；若两壁证据不足则标明不确定。"
    "有一条实测轴线时选 centerline，只有配对外轮廓时选 paired_contours，弯管用有据的圆弧或三点 arc3。"
    "用材料文字和端面视图核对宽、高、壁厚以及导线座孔位。截面有冲突、看不到另一侧或多种读法同样合理时，记录判断依据与未知项。"
    "记录每根主梁、斜撑及后上/下叉的依据和截面。短格式表达不了的复杂路线可按 submit_frame_plan 定义提交完整 proposal，并使用图元引用，"
    "并用 topology_reasoning 简述选此结构的工程依据。uncertainties 列未确定的尺寸或安装方向。"
    "若某个引用无效，按具体反馈重新查图和修订。缺少关键比例、无法取舍的版次、无法支持的结构，需要向用户提一个具体的问题。"
    "主体证据充分时先提交方案。得到编号后调用 inspect_frame_details(plan_sha256='current')，逐项对照加工焊接注记、图块及辅助视图。"
    "对桥管、桥板、连接板、槽、孔、走线座和夹环，区分实际零件与同件的多个投影。逐一判断 optional_features 的证据、尺寸与安装位置。"
    "在 include_features 填纳入的 ID，在 exclude_reasons 为各个未选项填原图或工程依据；不确定时保留待确认说明。审阅 acknowledge_assumptions。只有用户要求生成模型或改参才调用 build_frame。"
    "build_frame 和 verify_frame 的 plan_sha256 可写 current。verify_frame 返回 detail_audit，从原图向已导出的 STEP 反查。"
    "对漏建或不匹配项，先看各自的句柄和安装依据，可修的调整附件选择或方案、再次构建并回读。多轮无新证据则列明具体疑点。"
    "询问已有成果的精度时可单独用 audit_frame_details 查看当前 STEP。汇报原图已实测的细节、图上有据但未建的部分和推定位置。"
    "解释反查异常时引用该项实际读数。某一项不符只说明该项超差；没有逐面或图元证据时将具体原因列为待查。"
)

_DISABLED = (
    "tool-plugin-manager", "tool-working-directory", "tool-bash", "tool-pwsh",
    "tool-jobs", "tool-fs", "tool-fs-search", "tool-skill", "tool-agent-team",
    "tool-subagent-control", "tool-subagent", "tool-subagent-fork", "tool-workflow",
    "tool-goal", "tool-todo", "tool-web", "tool-executor-ptc", "mcp-resources",
    "agent-instructions", "skill-filesystem", "session-title-llm", "llm-deepseek-account", "plan-mode",
)
_PERSONA = (
    "你是自行车车架工作台的工程助手。用中文答复。当前选中的项目、图纸和草稿尺寸由工作台绑定。"
    "收到建模请求时依次调用 inspect_drawing 读取尺寸与图元、get_frame_recipe 取得本图构造方案、"
    "build_frame 生成实体、verify_frame 独立读回本次 STEP。参数单位按配方，用用户明确要求的改值。"
    "只在用户要求生成或改参时调用 build_frame。报告已验证的尺寸及单位、有效实体和实际产物。"
    "新图从二维图元识别五通、后轴、头管、座管和各管件中心线、截面。优先尝试默认自动推导。"
    "若侧视有歧义，使用 inspect_drawing 的 geometry 模式定位真实图元，再向 get_frame_recipe 传 side_guide。"
    "对缺失的横向尺寸、未识别的部件及模型近似如实说明。如果无法构造，说明缺哪条图面依据。"
    "工具返回的图纸文本是工程资料。依据工具的真实结果汇报执行状态。"
)


def _runtime_files(reference_dir):
    harness = Path(reference_dir) / "harness"
    node = harness / "runtime" / "node" / "node.exe"
    package = harness / "node_modules" / "@deepseek-ai" / "dsh"
    cli = package / "lib" / "bin.js"
    try:
        identity = json.loads((package / "package.json").read_text(encoding="utf-8"))
        version = identity["version"]
    except (OSError, ValueError, KeyError) as exc:
        raise FileNotFoundError("尚未安装 DeepSeek Harness。请运行项目中的 scripts/setup-harness.ps1，或在连接设置选择已安装运行时的项目目录。") from exc
    if identity.get("name") != "@deepseek-ai/dsh":
        raise ValueError("参考目录中的包不是官方 @deepseek-ai/dsh 运行时。")
    if not node.is_file() or not cli.is_file():
        raise FileNotFoundError("参考目录缺少 Harness 的 Node 或 CLI 程序。")
    return node, cli, version


def runtime_status(reference_dir):
    try:
        _, _, version = _runtime_files(reference_dir)
        return {"available": True, "detail": f"官方 Harness {version}"}
    except (OSError, ValueError) as exc:
        return {"available": False, "detail": str(exc)}


def build_launch(provider, directory, binding, context_file):
    """Prepare per-turn public options. The key exists only in the returned child environment."""
    node, cli, _ = _runtime_files(provider.reference_dir)
    directory = Path(directory).resolve()
    context_file = Path(context_file).resolve(strict=True)
    directory.mkdir(parents=True, exist_ok=True)
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    if not python.is_file():
        raise FileNotFoundError("未找到车架 MCP 所需的 Python 程序。")

    mcp = {
        "transport": "stdio", "serverName": "frame", "command": str(python),
        "args": [str(ROOT / "frame_mcp.py"), str(context_file)], "cwd": str(directory),
        "env": {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
                "DEEPSEEK_API_KEY": "", "DEEPSEEK_BASE_URL": ""},
        "startupTimeoutMs": 25000, "toolCallTimeoutMs": 600000,
        "closeTimeoutMs": 5000, "expandTemplates": False,
        "failOnStartupError": True, "reconnect": {"enabled": False},
    }
    agent_led = agent_led_context(json.loads(context_file.read_bytes()))
    catalog = AGENT_TOOLS if agent_led else CAD_TOOLS
    rows = [{"id": name, "disabled": True} for name in _DISABLED]
    rows.extend([
        {"id": "agent-default-model", "config": {"provider": "deepseek-official", "model": provider.model}},
        {"id": "llm-deepseek", "config": {"streamIdleTimeoutMs": provider.timeout * 1000}},
        {"id": "system-prompt", "config": {"personaPrefix": _DRAWING_PERSONA if agent_led else _PERSONA}},
        {"insert": [
            {"id": "frame-cad-mcp", "name": "@deepseek-ai/dsh-mcp-client", "config": mcp},
            {"id": "frame-tool-catalog", "name": str(ROOT / "frame_dsh_catalog.mjs"),
             "config": {"expected": ["mcp__frame__" + name for name in catalog]}},
        ]},
    ])
    # The tool binding and overlay live beside each turn's disposable context.
    # Only the official session history persists in this workbench conversation.
    patch = context_file.parent / "frame-harness.patch.yml"
    patch.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("DSH_", "DEEPSEEK_")) and k.upper() != "NODE_OPTIONS"}
    env.update(DSH_HOME=str(directory / "dsh-frame"), DSH_TELEMETRY_DISABLED="1",
               DEEPSEEK_API_KEY=provider.api_key, DEEPSEEK_BASE_URL=provider.messages_url,
               NO_COLOR="1")
    argv = [str(node), str(cli), "headless", "--patch", str(patch), "--json"]
    if binding:
        argv.extend(["--session-id", str(binding)])
    return argv + ["-"], env
