"""Project-bound bicycle CAD tools over MCP stdio. Stdout is only JSON-RPC."""
import json
import os
import sys
from pathlib import Path

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def _dump(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))


MODEL_RECEIPT_BYTES=24000


def _sample(value, count=6, depth=3):
    """Keep a small, valid JSON sample; the on-disk measurement stays complete."""
    if isinstance(value,str):
        return value if len(value)<=300 else value[:299]+"…"
    if isinstance(value,dict):
        return {str(k)[:100]:_sample(v,count,depth-1) for k,v in list(value.items())[:count]} if depth else {}
    if isinstance(value,list):
        return [_sample(v,count,depth-1) for v in value[:count]] if depth else []
    return value


def _model_text(name, result):
    raw=_dump(result)
    if (name not in ("submit_frame_plan","submit_frame_choices","build_frame","verify_frame","audit_frame_details")
            or len(raw.encode("utf8"))<=MODEL_RECEIPT_BYTES):
        return raw
    # Keep actual measurements and actionable drawing IDs available when large CAD reports exceed a model turn.
    # Full local build/verify receipts and the signed plan file are persisted before this projection.
    summary={k:result[k] for k in ("ok","built","plan_sha256","source_sha256","artifacts","provenance",
                                    "landmarks","dimensions_mm","member_count","source_geometry_review") if k in result}
    workflow=dict(result.get("workflow",{}))
    if "workflow" in result:
        summary["workflow"]=workflow
    for field in ("pending_ids","deferred_ids","audit_open_ids","features_without_decision"):
        if len(workflow.get(field,[]))>128:
            workflow[field+"_total"]=len(workflow[field])
            workflow[field]=workflow[field][:128]
    if "assumptions_to_review" in result:
        summary["assumptions_to_review"]={k:v[:120] for k,v in result["assumptions_to_review"].items()}
    if "review_targets" in result:
        summary["review_targets"]=result["review_targets"]
        summary["optional_features"]=[{k:r[k] for k in ("id","label_zh","handles") if k in r}
                                      for r in result.get("optional_features",[])]
        for row in summary["optional_features"]:
            row["handles"]=row.get("handles",[])[:5]
    if "verified" in result:
        measured=result["verified"]
        summary["verified"]={k:measured[k] for k in ("valid","solid_count","part_count","connected","step_sha256",
                                        "contact_tolerance_mm","assembly_status","bbox_mm","bounding_box_mm","volume_mm3") if k in measured}
        if measured.get("connected") is False:
            summary["verified"]["connected_sets"]=measured.get("connected_sets",[])
            summary["verified"]["closest_disconnections"]=measured.get("closest_disconnections",[])[:4]
        checks=measured.get("parameter_checks",[])
        summary["verified"]["parameter_checks_total"]=len(checks)
        summary["verified"]["failed_parameter_checks"]=sum(not c.get("passed") for c in checks)
        selected=sorted(checks,key=lambda r:bool(r.get("passed")))[:6]
        summary["verified"]["parameter_checks"]=[{k:r[k] for k in ("field","passed","expected","measured","unit","tolerance")
                                                 if k in r} for r in selected]
    if "detail_audit" in result:
        audit=result["detail_audit"]
        summary["detail_audit"]={k:audit[k] for k in ("source_sha256","plan_sha256","step_sha256","report_sha256",
                                                     "counts","measured_outline","projection_review") if k in audit}
        checks=sorted((r for r in audit.get("checks",[]) if r.get("status")!="matched"),
                      key=lambda r:r.get("status") not in ("missing","mismatch"))
        summary["detail_audit"]["checks"]=[
            {k:r[k] for k in ("id","label","status","reason","next_action") if k in r}
            for r in checks[:8]]
        coverage=audit.get("source_coverage",{})
        summary["detail_audit"]["source_coverage"]={k:coverage[k] for k in ("status","outstanding","counts") if k in coverage}
        if name=="verify_frame":
            from frame_assistant import _detail_followup
            summary["review_prompt"]=_detail_followup("",{"verified":result})
    summary["projection"]="分项摘要。用 inspect_frame_details(family='measurements', section='parameter_checks' 或 'checks') 分页查实测，选 item_index 读完整单项；回投用 family='projection'。完整报告见 validation.json 与 detail_audit.json。"
    if len(_dump(summary).encode("utf8"))>MODEL_RECEIPT_BYTES:
        # Pending IDs outside this sample remain available from the paginated source and method tools.
        for field in ("pending_ids","deferred_ids","audit_open_ids","features_without_decision"):
            if field in workflow:
                workflow.setdefault(field+"_total",len(workflow[field]))
                workflow[field]=workflow[field][:16]
        summary.pop("optional_features",None)
        summary.pop("review_targets",None)
        if "assumptions_to_review" in summary:
            summary["acknowledge_assumptions_ids"]=list(summary.pop("assumptions_to_review"))
        summary["projection"]+=" 完整附件、目标和假设可用 inspect_frame_details(plan_sha256=current) 获取。"
    encoded=_dump(summary)
    if len(encoded.encode("utf8"))<=MODEL_RECEIPT_BYTES:
        return encoded
    # Give required identities and counters priority over deep/crowded evidence.
    # Add each optional block only if the *serialized UTF-8 JSON* still fits.
    bounded={k:summary[k] for k in ("ok","built","source_sha256","plan_sha256","provenance","projection") if k in summary}
    def add(target,key,value):
        target[key]=value
        if len(_dump(bounded).encode("utf8"))>MODEL_RECEIPT_BYTES:
            del target[key]
    for block,fields in (
            ("verified",("valid","step_sha256","part_count","solid_count","connected","assembly_status",
                         "parameter_checks_total","failed_parameter_checks","contact_tolerance_mm")),
            ("detail_audit",("report_sha256","source_sha256","plan_sha256","step_sha256","counts")),
            ("workflow",("stage","status","source_sha256","plan_sha256","audit_counts","next_action"))):
        if block in summary:
            bounded[block]={}
            for field in fields:
                if field in summary[block]:
                    add(bounded[block],field,_sample(summary[block][field],12))
    for block,fields in (("verified",("parameter_checks","closest_disconnections","connected_sets","bbox_mm")),
                         ("detail_audit",("checks","source_coverage","measured_outline","projection_review")),
                         ("workflow",("pending_ids","deferred_ids","audit_open_ids","features_without_decision"))):
        for field in fields:
            if field in summary.get(block,{}):
                add(bounded[block],field,_sample(summary[block][field],4,3))
    for field in ("artifacts","review_prompt","dimensions_mm","member_count","acknowledge_assumptions_ids"):
        if field in summary:add(bounded,field,_sample(summary[field],12))
    return _dump(bounded)


def advertised_schema(function):
    schema = function["parameters"]
    if os.environ.get("FRAME_MCP_SCHEMA") == "kimi" and function["name"] == "submit_frame_plan":
        # Kimi Code rewrites the root anyOf into a type-less allOf which its
        # provider rejects. The tool still checks the actual submission modes.
        return {key: value for key, value in schema.items() if key != "anyOf"}
    return schema


def reply(method, params, tools, context_file):
    if method == "initialize":
        requested = params.get("protocolVersion")
        return {
            "protocolVersion": requested if requested in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "bicycle-frame-cad", "version": "1.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [
            {"name": item["function"]["name"], "description": item["function"]["description"],
             "inputSchema": advertised_schema(item["function"])}
            for item in tools.definitions
        ]}
    if method != "tools/call":
        raise LookupError("Unknown MCP method")
    try:
        name = params["name"]
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            raise ValueError("工具参数必须是 JSON 对象。")
        result = tools.call(name, arguments)
        signed=(name in ("submit_frame_plan","submit_frame_choices") and result.get("ok") and result.get("plan_sha256"))
        if (signed or (name=="build_frame" and result.get("built") is False)) and isinstance(result.get("workflow"),dict):
            receipt=context_file.with_name("workflow.json")
            temporary=receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps(result["workflow"],ensure_ascii=False),encoding="utf-8")
            temporary.replace(receipt)
        if name in ("build_frame","verify_frame") and result.get("ok") and result.get("verified"):
            # Use the local result regardless of any truncation or paraphrase in the conversation.
            receipt = context_file.with_name("built.json" if name=="build_frame" else "verified.json")
            temporary = receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            temporary.replace(receipt)
        if "artifacts" in result:
            # The UI opens its locally bound directory. The model needs only the output names.
            result = {**result, "artifacts": {kind: Path(path).name
                                              for kind, path in result["artifacts"].items()}}
        return {"content": [{"type": "text", "text": _model_text(name,result)}],
                "isError": result.get("ok") is False}
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}


class _Cancellation:
    def __init__(self, context_file):
        self.marker = context_file.with_name("cancel")

    def is_set(self):
        return self.marker.is_file()


def serve(context_file):
    context = json.loads(context_file.read_text(encoding="utf-8"))
    stop = _Cancellation(context_file)
    from frame_dsh_runtime import agent_led_context
    agent_led = agent_led_context(context)
    mode = context.pop("mode",None)
    if agent_led or context.get("model_id") is None or mode=="automatic_new_drawing":
        if agent_led:
            from frame_agent_tools import FrameAgentTools as tool_class
        else:
            from frame_new_tools import NewDrawingTools as tool_class
        tools = tool_class(context.get("source"),context["output_dir"],stop=stop,
                           python=context.get("python"),scratch=context_file.parent,
                           **{k:context[k] for k in ("confirmed_drawing_units","confirmed_dimensions","detail_workflow")
                              if agent_led and context.get(k)})
    else:
        from frame_cad_tools import FrameCADTools
        tools = FrameCADTools(**context,stop=stop)
    try:
        _serve_requests(context_file,tools)
    finally:
        if hasattr(tools,"close"):
            tools.close()


def _serve_requests(context_file,tools):
    for line in sys.stdin.buffer:
        request_id = None
        try:
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("jsonrpc") != "2.0":
                raise ValueError("Expected a JSON-RPC 2.0 request")
            if "id" not in event:  # Notifications never receive a response.
                continue
            request_id = event["id"]
            result = reply(event.get("method"), event.get("params", {}), tools, context_file)
            response = {"result": result}
        except LookupError:
            response = {"error": {"code": -32601, "message": "Method not found"}}
        except (TypeError, ValueError, AttributeError):
            response = {"error": {"code": -32600, "message": "Invalid request"}}
        except Exception:
            response = {"error": {"code": -32603, "message": "CAD tool server error"}}
        response.update(jsonrpc="2.0", id=request_id)
        sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    serve(Path(sys.argv[1]).resolve(strict=True))
