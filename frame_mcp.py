"""Project-bound bicycle CAD tools over MCP stdio. Stdout is only JSON-RPC."""
import json
import sys
from pathlib import Path

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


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
             "inputSchema": item["function"]["parameters"]}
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
        if name in ("build_frame","verify_frame") and result.get("ok"):
            # Use the local result regardless of any truncation or paraphrase in the conversation.
            receipt = context_file.with_name("built.json" if name=="build_frame" else "verified.json")
            temporary = receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            temporary.replace(receipt)
        if "artifacts" in result:
            # The UI opens its locally bound directory. The model needs only the output names.
            result = {**result, "artifacts": {kind: Path(path).name
                                              for kind, path in result["artifacts"].items()}}
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False,separators=(",",":"))}],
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
                           **({"confirmed_drawing_units":context["confirmed_drawing_units"]}
                              if agent_led and context.get("confirmed_drawing_units") else {}))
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
