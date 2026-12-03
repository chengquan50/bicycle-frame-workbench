"""Model-led drawing interpretation. The online catalog has no automatic frame planner."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
import uuid

from build import model_lock
from frame_agent_evidence import SURVEY_SCHEMA, sketch_evidence
from frame_agent_plan import agent_tool_arguments_schema, resolve_model_plan
from frame_choice_tools import CARDS_SCHEMA, CHOICES_SCHEMA, cards, expand_choices
from frame_detail_inventory import detail_inventory
from frame_infer_fittings import infer_fittings
from frame_infer_sections import infer_sections
from frame_new_tools import ARTIFACTS, EDITABLE, NewDrawingTools, _digest, _read, _save
from frame_tool_schema import INSPECT_TOOL, _tool
from frame_units import bound_unit, drawing_unit_info


def tool(name, description, properties, required=()):
    item = _tool(name, description, properties)
    if required:
        item["function"]["parameters"]["required"] = list(required)
    return item


ID = {"type":"string","pattern":"^(current|[0-9a-f]{64})$","description":"已提交方案的 SHA，或 current 指向本会话当前方案。"}
IDS = {"type":"array","uniqueItems":True,"items":{"type":"string"}}
inspect_tool=copy.deepcopy(INSPECT_TOOL)
for filter_name in ("kind","linetype","layer","text","near","near_on","radius","format"):
    inspect_tool["function"]["parameters"]["properties"][filter_name]=SURVEY_SCHEMA[filter_name]
TOOLS = [
    {"type":"function","function":{"name":"frame_evidence_cards",
        "description":"首次读图优先使用。按原图给出紧凑几何候选、实测坐标、截面文字及可引用的句柄，由你判断连接与角色。",
        "parameters":CARDS_SCHEMA}},
    {"type":"function","function":{"name":"submit_frame_choices",
        "description":"按证据卡上的短码提交你选择的基准、逐根管路和截面，并说明判断和未知项。与完整方案使用同一原图验证器。",
        "parameters":CHOICES_SCHEMA}},
    tool("survey_drawing","浏览当前原图的图幅、图块、标注、线型和坐标。先 overview 再 annotations，按视图范围、文字或句柄检索。",SURVEY_SCHEMA),
    inspect_tool,
    tool("inspect_frame_details","按原图清点加工或焊接注记和局部图块，按 WCS 范围查看几何。提交主体后可用 plan_sha256=current 查看有多视图依据的可建附件、安装方法及待核对项。",{
        "family":{"type":"string","enum":["overview","notes","blocks"]},"plan_sha256":ID,
        "offset":{"type":"integer","minimum":0},"limit":{"type":"integer","minimum":1,"maximum":32}}),
    {"type":"function","function":{"name":"submit_frame_plan",
        "description":"把你从当前图纸得出的车架方案提交给 CAD。亲自选定基准、逐根管件的路线和截面，说明结构判断，引用先前查看过的图元。工具检核尺寸、返回可能的附件和未决项，供你决定。",
        "parameters":agent_tool_arguments_schema()}},
    tool("build_frame","逐项检查 optional_features，在 include_features 列出要建的 ID；未选项可用 exclude_reasons 按 ID 写明图纸或工程依据。acknowledge_assumptions 列出已审阅的近似项。",{
        "plan_sha256":ID,"include_features":IDS,"acknowledge_assumptions":IDS,
        "exclude_reasons":{"type":"object","description":"如提供，请为每个未选 ID 给出省略依据。",
                           "additionalProperties":{"type":"string","minLength":1,"maxLength":1000}},
        "overrides":{"type":"object","properties":{k:{"type":"number","exclusiveMinimum":0} for k in EDITABLE},
                     "additionalProperties":False}},["plan_sha256","include_features","acknowledge_assumptions"]),
    tool("verify_frame","重新打开当前方案生成的 STEP，回报实际测量、连通性及建模依据。",{"plan_sha256":ID},["plan_sha256"]),
    tool("audit_frame_details","将当前原图的局部细节与已经生成的 STEP 独立对照。查哪些孔、板、走线座有实测支持、哪些仍缺失或位置未定。按回报调整方案和附件选择。",{"plan_sha256":ID},["plan_sha256"]),
]


def plan_id(source_hash, proposal):
    data=json.dumps({"source_sha256":source_hash,"proposal":proposal},ensure_ascii=False,
                    sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def handles(value, fields):
    found=set()
    def visit(node):
        if isinstance(node,list):
            for item in node: visit(item)
        if isinstance(node,dict):
            for key,item in node.items():
                if key in fields:
                    for candidate in (item if isinstance(item,list) else [item]):
                        if isinstance(candidate,str) and re.fullmatch("[0-9a-fA-F]+",candidate):
                            found.add(candidate.upper())
                visit(item)
    visit(value)
    return found


def feature_option(uid,category,item):
    option={"id":uid,"category":category,**{k:v for k,v in item.items() if k in (
        "name","kind","type","role","member_section","handles","width_mm","span_mm","length_mm","hole_mm",
        "id_mm","od_mm","bore_mm","center_xz","assumptions","method","thickness_mm","holes","host_side","member_role",
        "side_center_xz","section_center_offsets_mm","rear_outer_radius_mm","ear_hole_diameter_mm","strip_thickness_mm",
        "slot_width_mm","evidence_level","position_basis","slot_depth_mm","side_radial_depth_mm","relief_radius_mm",
        "assumed_cut_span_mm","wall_side","ear_relief_width_mm","ear_gap_assumed_mm","notch_diameter_mm",
        "registration_constraints")}}
    def dim(key):
        return f"{item[key]:g} mm"
    if item.get("type")=="profile_joint_plate":
        label=item.get("name") or "图示连接板"
        desc=item.get("method") or "从局部图块读取板件外轮廓及内孔，并与另一视图配准。"
        for group,fields in (("press_ribs",("width_mm","rise_mm","handles")),
                             ("edge_bends",("inner_radius_mm","outer_radius_mm","handles"))):
            if item.get(group):
                option[group]=[{k:entry[k] for k in fields if k in entry} for entry in item[group]]
    elif category=="bridge":
        supports={"seatstay":"左、右后上叉","chainstay":"左、右后下叉"}.get(item.get("role"),"图示的左右叉管")
        label=f"{supports}之间的横桥管"
        desc=f"管外径 {dim('width_mm')}"
        if item.get("hole_mm"):
            desc+=f"，横桥上有直径 {dim('hole_mm')} 的通孔"
        if item.get("span_mm"):
            desc+=f"，展开视图中两端跨度 {dim('span_mm')}"
    elif item.get("kind")=="cable_guide":
        hosts={"top":"上管","down":"下管","curved":"弯主梁","brace":"斜撑","chainstay":"后下叉","seatstay":"后上叉"}
        tube=hosts.get(item.get("member_role")) or hosts.get(item.get("member_section"),"所选管件")
        label=f"{tube}上的走线座"
        desc=f"轴向长度 {dim('length_mm')}，外径 {dim('od_mm')}，端视孔径 {dim('id_mm')}"
    elif item.get("kind")=="seat_clamp":
        label="座管上端的夹环"
        desc=f"轴向长度 {dim('length_mm')}，配合内径 {dim('bore_mm')}"
        if item.get("ear_hole_diameter_mm"):
            desc+=f"，耳孔直径 {dim('ear_hole_diameter_mm')}"
    elif item.get("kind")=="seat_mouth_slot":
        label="座管口开槽"
        desc=f"在座管本体切槽，图示轴向深度 {dim('slot_depth_mm')}、侧视径向深度 {dim('side_radial_depth_mm')}。请核对横向尺寸的依据。"
    else:
        label=item.get("name") or "局部附件"
        desc=item.get("method") or "请结合原图句柄复核"
    option.update(label_zh=label,description_zh=desc)
    return option


class FrameAgentTools(NewDrawingTools):
    definitions = TOOLS

    def __init__(self, *args, confirmed_drawing_units=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.confirmed_drawing_units=confirmed_drawing_units
        self._unit_info=None
        self.queries=[]
        self.seen=set()
        self.selected=None
        self.feature_items={}
        self.assumption_items={}
        self._restored=False

    def _units(self):
        if self._unit_info is None:
            confirmed=bound_unit(self.confirmed_drawing_units,self.sha)
            self._unit_info=drawing_unit_info(self._decode(),confirmed)
        return self._unit_info

    def _unit_args(self,args):
        info=self._units()
        if info["status"]!="resolved":
            raise ValueError(info["detail"])
        if isinstance(args,dict):
            # Unit evidence was already found in this drawing or its user's
            # source-bound decision. A model can accidentally cite a hole depth.
            args=dict(args)
            args.pop("units_text",None)
            if info["source"]=="user_confirmed":
                args.setdefault("drawing_units",info["unit"])
        return args

    def _restore_queries(self):
        if self._restored:
            return
        self._restored=True
        ledger=self.output/"agent_reads"/self.sha
        if ledger.is_dir():
            for file in sorted(ledger.glob("*.json")):
                row=_read(file)
                self.seen.update(row["handles"])
                self.queries.append(row)

    def _record(self, name, args, data):
        shown=handles(data,{"handle","handles"})
        self.seen.update(shown)
        row={"tool":name,"query":copy.deepcopy(args),"handles":sorted(shown)}
        self.queries.append(row)
        directory=self.output/"agent_reads"/self.sha
        directory.mkdir(parents=True,exist_ok=True)
        event=directory/f"{time.time_ns()}-{uuid.uuid4().hex}.json"
        temporary=event.with_suffix(".tmp")
        _save(temporary,row)
        temporary.replace(event)

    def _previous(self):
        previous=super()._previous()
        decision=previous.get("model_decision",{})
        if decision.get("provenance")!="model_submitted":
            return {}
        if self.plan and decision.get("plan_sha256")!=self.plan["model_decision"]["plan_sha256"]:
            return {}
        return previous

    def _derive(self):
        if self.selected is None:
            raise ValueError("先提交选定图元、管路与截面的方案，再构造车架。")
        return self.selected

    def _prepare(self, proposal, queries):
        path=self._decode()
        info=self._units()
        side,metadata=resolve_model_plan(path,proposal,unit_info=info)
        metadata["unit_evidence"]=dict(info)
        # Auxiliary-view matching uses millimetre drawings and a single revision.
        # For a different scale or a selected revision, resolve the submitted references
        # directly instead of taking a dimension from a neighbouring drawing.
        use_auxiliary=metadata.get("units")=="mm" and not proposal.get("revision")
        if use_auxiliary:
            sections=infer_sections(path,side,unit_info=info)
            from frame_detail_joints import infer_joint_details
            joint_detail=infer_joint_details(path,side,sections,info)
            sections["bridges"]=joint_detail["bridges"]
            sections.setdefault("transverse_paths",{}).update(joint_detail.get("transverse_paths",{}))
            sections.setdefault("assumptions",[]).extend(joint_detail.get("unresolved",[]))
            fittings=infer_fittings(path,side,sections)
        else:
            sections={"values":{},"evidence":{},"sections":{},"bridges":[],"transverse_paths":{},
                      "dropout_profile":None,"assumptions":["辅助视图未在选定版次和比例下配准。后叉横向取接头间的插值，尾片外形为近似。"]}
            fittings={"fittings":[],"unresolved":["请核对所选版次的附件详图及安装方向。"]}
        dims=side["dimensions"]
        for name, value in dims.items():
            if name in EDITABLE or name=="dropout_slot":
                sections["values"][name]=value
                sections["evidence"][name]={"method":"model_selected_drawing_geometry",
                                            "reference":proposal.get("dimensions",{}).get(name),
                                            "value_mm":value}
        needed=list(EDITABLE[:10])
        if not sections.get("dropout_profile"):
            needed.append("dropout_slot")
        missing=[key for key in needed if sections["values"].get(key) is None
                 or sections["evidence"].get(key,{}).get("method")=="assumed"]
        if missing:
            raise ValueError("当前图没有可核实的必要尺寸。请在方案中引用截面、端面或尺寸标注，或请用户补图："+"、".join(missing))
        sections["assumptions"]=[a for a in sections.get("assumptions",[])
                                 if not any(a.startswith(k+" = ") for k in dims)]
        available={}
        for index, item in enumerate(sections.pop("bridges",[]),1):
            available[f"bridge-{index}"]=("bridge",item)
        for index, item in enumerate(fittings["fittings"],1):
            available[f"fitting-{index}"]=("fitting",item)
        placement_notes=[note for _,item in available.values() for note in item.get("assumptions",[]) if isinstance(note,str)]
        unknowns=list(dict.fromkeys([*proposal["uncertainties"],*metadata.get("pending_confirmation",[]),
                    *side.get("assumptions",[]),*sections["assumptions"],*fittings["unresolved"],*placement_notes]))
        pending={f"A{i}":value for i,value in enumerate(unknowns,1)}
        key=plan_id(self.sha,proposal)
        decision={"provenance":"model_submitted","proposal":copy.deepcopy(proposal),"plan_sha256":key,
                  "source_sha256":self.sha,"topology_reasoning":proposal["topology_reasoning"],
                  "unknowns":unknowns,"evidence_queries":queries,"resolved_evidence":metadata,
                  "include_features":[],"acknowledge_assumptions":[]}
        self.feature_items=available
        self.assumption_items=pending
        self.plan={"schema":3,"mode":"new_drawing","source":self.source.name,"source_sha256":self.sha,
                   "decoder":self.converter,"units":"mm","side":side,"sections":sections,"fittings":[],
                   "unresolved_fittings":fittings["unresolved"],"model_decision":decision}
        self.selected=None
        return key

    def _submit(self,proposal,choices=None):
        self.selected=self.plan=None
        if not isinstance(proposal,dict):
            raise ValueError("需要包含图元引用的 proposal。")
        read_cards=any(q["tool"]=="frame_evidence_cards" and q["handles"] for q in self.queries)
        if not read_cards and (not any(q["tool"]=="survey_drawing" for q in self.queries) or not any(
                q["tool"]=="inspect_drawing" and q["query"].get("mode")=="geometry" and q["handles"] for q in self.queries)):
            raise ValueError("请先浏览图幅，并用 inspect_drawing 的 geometry 模式查看所选图元。")
        refs=handles(proposal,{"handle","handles","intersection","stock_text","oval_text","units_text","revision_text"})
        unseen=sorted(refs-self.seen)
        if unseen:
            raise ValueError("请先在当前图中查看方案涉及的图元："+"、".join(unseen[:32]))
        key=self._prepare(proposal,copy.deepcopy(self.queries))
        if choices is not None:
            self.plan["model_decision"]["submitted_choices"]=copy.deepcopy(choices)
        ledger=self.output/"agent_plans"
        ledger.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ledger) as folder:
            temp=Path(folder)/"accepted.json"
            _save(temp,self.plan["model_decision"])
            os.replace(temp,ledger/(key+".json"))
            current=ledger/"current"
            current.mkdir(exist_ok=True)
            _save(temp,{"source_sha256":self.sha,"plan_sha256":key})
            os.replace(temp,current/(self.sha+".json"))
        options=[feature_option(uid,*source) for uid,source in self.feature_items.items()]
        return {"ok":True,"plan_sha256":key,"provenance":"model_submitted","source_sha256":self.sha,
                "landmarks":self.plan["side"]["landmarks"],"member_count":len(self.plan["side"]["members"]),
                "dimensions_mm":self.plan["sections"]["values"],"optional_features":options,
                "feature_review":"请逐项核对以上每个 ID（包括桥管和安装件）的中文说明及 handles。按图选择要建的 ID；决定省略的请在 exclude_reasons 中记录各自依据。" if options else "本次没有检出的附件候选。",
                "assumptions_to_review":self.assumption_items}

    def _current_plan_key(self):
        ledger=self.output/"agent_plans"
        pointer=ledger/"current"/(self.sha+".json")
        if pointer.is_file():
            current=_read(pointer)
            if current.get("source_sha256")!=self.sha:
                raise ValueError("保存的当前方案与原图摘要不一致。")
            return current.get("plan_sha256")
        # Older releases saved each accepted decision (including unbuilt decisions)
        # before they supported a per-drawing current pointer.
        candidates=sorted(ledger.glob("*.json"),key=lambda p:(p.stat().st_mtime_ns,p.name),reverse=True)
        for path in candidates:
            if not re.fullmatch("[0-9a-f]{64}",path.stem):
                continue
            decision=_read(path)
            if decision.get("source_sha256")==self.sha and decision.get("provenance")=="model_submitted":
                return path.stem
        return self._previous().get("model_decision",{}).get("plan_sha256")

    def _load_plan(self,key):
        if not isinstance(key,str) or not re.fullmatch("[0-9a-f]{64}",key):
            raise ValueError("请先 submit_frame_plan 并引用其 plan_sha256。")
        if self.plan and self.plan["model_decision"]["plan_sha256"]==key:
            return
        path=self.output/"agent_plans"/(key+".json")
        decision=(_read(path) if path.is_file() else super()._previous().get("model_decision",{}))
        if not decision or decision.get("plan_sha256")!=key or decision.get("provenance")!="model_submitted":
            raise ValueError("当前会话中没有该方案。")
        if decision.get("source_sha256")!=self.sha or plan_id(self.sha,decision["proposal"])!=key:
            raise ValueError("当前原图和方案不一致，请重新读图提交。")
        if self.confirmed_drawing_units is None and decision.get("resolved_evidence",{}).get("unit_source")=="user_confirmed":
            self.confirmed_drawing_units={"source_sha256":self.sha,"unit":decision["proposal"].get("drawing_units")}
            self._unit_info=None
        self._prepare(decision["proposal"],decision["evidence_queries"])
        if "submitted_choices" in decision:
            self.plan["model_decision"]["submitted_choices"]=decision["submitted_choices"]

    @staticmethod
    def _ids(args, field, available):
        value=args.get(field)
        if not isinstance(value,list) or not all(isinstance(k,str) and k in available for k in value) or len(set(value))!=len(value):
            raise ValueError(f"{field} 应为 submit_frame_plan 返回的不重复 ID 数组。")
        return value

    def _feature_decisions(self,chosen,reasons):
        omitted=set(self.feature_items)-set(chosen)
        if reasons is not None and (not isinstance(reasons,dict) or set(reasons)!=omitted or
                any(not isinstance(v,str) or not v.strip() or len(v)>1000 for v in reasons.values())):
            expected=[f"{k}（{feature_option(k,*self.feature_items[k])['label_zh']}）" for k in sorted(omitted)]
            raise ValueError("exclude_reasons 应仅覆盖每个未选附件并给出依据："+"、".join(expected))
        return {k:{"included":k in chosen,"label_zh":feature_option(k,*item)["label_zh"],
                   "handles":item[1].get("handles",[]),"exclude_reason":(reasons or {}).get(k)}
                for k,item in self.feature_items.items()}

    def call(self, name, arguments=None):
        args={} if arguments is None else arguments
        definition=next((t["function"] for t in TOOLS if t["function"]["name"]==name),None)
        if not definition or not isinstance(args,dict):
            raise ValueError("在线新图仅支持读图、提交方案、构造和回读。")
        schema=definition["parameters"]
        if set(args)-set(schema["properties"]) or set(schema.get("required",[]))-set(args):
            raise ValueError(f"{name} 参数与工具定义不一致，所需字段为 "+", ".join(schema.get("required",[])))
        self._check_source()
        self._restore_queries()
        if name=="inspect_frame_details":
            evidence=detail_inventory(self._decode(),args.get("family","overview"),args.get("offset",0),args.get("limit",10))
            self._record(name,args,evidence)
            result={"ok":True,"source_sha256":self.sha,"evidence":evidence,"unit_resolution":self._units()}
            if "plan_sha256" in args:
                key=args["plan_sha256"]
                if key=="current":
                    key=self._current_plan_key()
                    if key is None:
                        result["plan_status"]="尚未提交主体方案。以上为原图注记和图块，主体提交后可在同一工具查看安装位置、候选尺寸和局限。"
                        return result
                self._load_plan(key)
                from frame_detail_profiles import profile_card
                result["rear_plate_profile"]=profile_card(self._decode(),self.plan["side"])
                result["optional_features"]=[feature_option(uid,*item) for uid,item in self.feature_items.items()]
                result["assumptions_to_review"]=self.assumption_items
            return result
        if name in ("inspect_drawing","survey_drawing","frame_evidence_cards"):
            if name=="frame_evidence_cards":
                result={"ok":True,"evidence":cards(self._decode(),args,unit_info=self._units())}
            elif name=="inspect_drawing" and args.get("mode","dimensions")=="dimensions" and not set(args).intersection(("kind","layer","linetype","text","near","handles","bounds")):
                result=self._inspect(args)
            else:
                filters=dict(args)
                if name=="inspect_drawing":
                    filters["mode"]="geometry" if args.get("mode","geometry")=="geometry" else "annotations"
                result={"ok":True,"evidence":sketch_evidence(self._decode(),filters)}
                if name=="inspect_drawing" and filters["mode"]=="geometry":
                    data=result["evidence"]
                    if "items" in data:
                        data["geometry"]=data.pop("items")
                        data["matched_count"]=data.get("matched",len(data["geometry"]))
            evidence=result.get("evidence",{})
            info=self._units()
            evidence["unit_resolution"]=dict(info)
            if info["status"]=="resolved":
                for key in ("units","drawing_units"):
                    if key in evidence:
                        evidence[key]=info["unit"]
            result.pop("next_step",None)
            self._record(name,args,result.get("evidence",{}))
            if not self.plan and len(self.queries) in (3,8,16,32):
                result["workflow"]=("已记录本图读过的图元。若能辨认六个基准点、主体管路和用料，请先调用 submit_frame_choices"
                    " 交付自己的可修订草案；提交仅校验引用并回报尺寸、近似和附件，还未构造。缺哪一项再按句柄查哪一项。")
            return result
        if name=="submit_frame_choices":
            return self._submit(expand_choices(self._decode(),self._unit_args(args)),choices=args)
        if name=="submit_frame_plan":
            return self._submit(self._unit_args(args["proposal"]))
        key=args["plan_sha256"]
        if key=="current":
            key=self._current_plan_key()
        self._load_plan(key)
        with model_lock(self.output), tempfile.TemporaryDirectory(dir=self.output.parent,prefix=".agent-cad-") as temp:
            if name=="build_frame":
                chosen=self._ids(args,"include_features",self.feature_items)
                decisions=self._feature_decisions(chosen,args.get("exclude_reasons"))
                reviewed=self._ids(args,"acknowledge_assumptions",self.assumption_items)
                if set(reviewed)!=set(self.assumption_items):
                    pending=[f"{k} {note}" for k,note in self.assumption_items.items() if k not in reviewed]
                    raise ValueError("请核对以下尚未审阅的近似项，在 acknowledge_assumptions 中提交完整 ID 列表；若缺关键依据请说明。\n"+"\n".join(pending))
                self.selected=copy.deepcopy(self.plan)
                self.selected["model_decision"].update(include_features=chosen,acknowledge_assumptions=reviewed,
                    feature_decisions=decisions,exclude_reasons=args.get("exclude_reasons") or {})
                self.selected["sections"]["bridges"]=[self.feature_items[k][1] for k in chosen if self.feature_items[k][0]=="bridge"]
                self.selected["fittings"]=[self.feature_items[k][1] for k in chosen if self.feature_items[k][0]=="fitting"]
                measured=self._build(args.get("overrides",{}),Path(temp))
            else:
                if self._previous().get("model_decision",{}).get("plan_sha256")!=key:
                    raise ValueError("当前会话尚未构造此方案的 STEP。")
                if name=="audit_frame_details":
                    return {"ok":True,"detail_audit":self._audit_details(key,Path(temp))}
                measured=self._verify(self.output,Path(temp))
            report=_read(self.output/"validation.json")
            decision=report["drawing_plan"]["model_decision"]
            review=[f"{k} {v['label_zh']} 已省略且未记录理由。请复核原图 {', '.join(v['handles'])}；可用同一方案编号调整选择并重新构建。"
                    for k,v in decision.get("feature_decisions",{}).items() if not v["included"] and not v["exclude_reason"]]
            result={"ok":True,"source_sha256":self.sha,"plan_sha256":key,"provenance":decision["provenance"],
                    "feature_decisions":decision.get("feature_decisions",{}),"feature_review":review,
                    "verified":measured,"unknowns":decision["unknowns"],"artifact_source":"conversation",
                    "artifacts":{key:str(self.output/file) for key,file in ARTIFACTS.items()}}
            if name=="verify_frame":
                result["detail_audit"]=self._audit_details(key,Path(temp))
                result["artifacts"]["detail_audit"]=str(self.output/"detail_audit.json")
            return result

    def _audit_details(self,key,temp):
        from frame_detail_audit import audit_drawing_step
        audit=audit_drawing_step(self._decode(),self.output,source_sha256=self.sha,python=self.python,
                                 stop=self.stop,feature_items=self.feature_items)
        if (audit.get("source_sha256")!=self.sha or audit.get("plan_sha256")!=key
                or audit.get("step_sha256")!=_digest(self.output/"frame.step")):
            raise ValueError("图纸反查结果与当前原图、方案或 STEP 不一致。")
        self._check_source()
        staged=temp/"detail_audit.json"
        _save(staged,audit)
        sha=_digest(staged)
        os.replace(staged,self.output/"detail_audit.json")
        summary={k:audit[k] for k in ("source_sha256","plan_sha256","step_sha256","counts")}
        summary["report_sha256"]=sha
        summary["checks"]=[{**{k:r[k] for k in ("id","label","status","reason","next_action") if k in r},
                            "handles":r.get("handles",[])[:10]} for r in audit["checks"]]
        return summary
