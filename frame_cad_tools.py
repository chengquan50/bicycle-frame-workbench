"""Drawing-bound CAD tools shared by the desktop Harness and its MCP transport."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile

from build import JOURNAL_NAME, model_lock, publish_build, recover_pending, run_cad_process
from frame_tool_schema import INSPECT_TOOL, _tool
from dwg_import import convert_drawing, dxf_geometry_fingerprint


ROOT = Path(__file__).resolve().parent
ARTIFACTS = {"step": "frame.step", "parametric": "parametric.FCStd", "mesh": "mesh.json",
             "validation": "validation.json", "parameters": "parameters.json"}


TOOL_DEFINITIONS = [
    INSPECT_TOOL,
    _tool("get_frame_recipe", "取得与当前图纸指纹一致的车型、尺寸键、单位、依据、位置基准、已知近似和图纸标定记录。"),
    _tool("build_frame", "用户要求生成或修改车架时调用。用当前项目参数和覆盖值重建实体，独立核验后更新工作台 STEP、网格和可编辑 FreeCAD 模型。",
          {"overrides": {"type": "object", "description": "只填本次需要更改的尺寸，精确使用 get_frame_recipe 返回的参数键。",
                         "additionalProperties": {"type": "number"}}}),
    _tool("verify_frame", "从磁盘重新打开当前 STEP，检查实体、部件数、关键尺寸与图纸标注或改参目标，返回实测结果。"),
]

CALIBRATION_STEPS = [
    "先读图签、修订日期与尺寸覆盖文字。用已知直径或两点间距确认比例和单位，保留有冲突的标注句柄。",
    "在侧视图中定位五通中心为原点，+X 指向头管、+Z 向上。用 geometry 模式按视图框及句柄展开图块并取轴线、切点、弯曲半径。",
    "把俯视或后视展开图的五通、轴心与侧视基准配准，提取左右后叉和耳板的 Y 向位置。先确认对称性与开档。",
    "逐件对照截面和材料标注，登记外形、孔径、壁厚及轴线沿程变化。缺失的横向截面、耳厚、倒角分别标为推定或待补图。",
    "按独立部件的轨迹放样或扫掠，切内孔和开口轴槽，切出管端相贯口并核对接头。为可编辑尺寸绑定到具体部件和图元句柄。",
    "将标定的结构和尺寸写入车型配方、登记图纸内容指纹后才能重建。重新打开 STEP，测头管与后开档、检查实体/接触，并与原图投影叠合。",
]


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_values(values, defaults):
    if not isinstance(values, dict) or set(values) - set(defaults):
        raise ValueError("含未登记的尺寸键，请先调用 get_frame_recipe 并使用返回的参数键。")
    for key, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{key} 必须是有限正数。")
    return dict(defaults, **values)


class FrameCADTools:
    """The host binds all paths. Function arguments only choose measurements and dimensions."""

    definitions = TOOL_DEFINITIONS

    def __init__(self, source, model_id, output_dir, parameters=None, decoded=None, python=None, stop=None, baseline_dir=None):
        self.source = Path(source).resolve() if source else None
        self.model_id = model_id
        self.output = Path(output_dir).resolve()
        self.baseline = Path(baseline_dir).resolve() if baseline_dir else None
        self.parameters = dict(parameters) if parameters is not None else None
        self.decoded = Path(decoded).resolve() if decoded else None
        self.python = str(python or sys.executable)
        self.stop = stop
        fingerprints = ROOT / "drawing_fingerprints.json"
        index = ROOT / "drawing_index.json"
        self.fingerprints = _read(fingerprints) if fingerprints.is_file() else {}
        records = _read(index)["drawings"] if index.is_file() else []
        self.drawings = {x["id"]: x for x in records}

    def _check_stop(self):
        if self.stop is not None and self.stop.is_set():
            raise RuntimeError("车架工具调用已取消。")

    def _identity(self):
        if not self.source or not self.source.is_file():
            raise ValueError("选中的原图不存在，请选择或重新导入 DWG/DXF。")
        kind = self.source.suffix.lower().lstrip(".")
        if kind not in ("dwg", "dxf"):
            raise ValueError("请选择 DWG 或 DXF。")
        sha = _digest(self.source)
        matched = next((k for k, v in self.fingerprints.items() if sha in v.get(kind, ())), None)
        method = "sha256" if matched else None
        if not matched and kind == "dxf":
            fingerprint = dxf_geometry_fingerprint(self.source)
            matched = next((k for k, v in self.fingerprints.items() if fingerprint in v.get("dxf_geometry", ())), None)
            if matched:
                method = "dxf_geometry"
        return {"source": self.source.name, "sha256": sha, "format": kind, "matched_model": matched,
                "match_method": method, "calibrated": bool(matched and matched == self.model_id)}

    def _recipe(self, identity):
        if not identity["calibrated"]:
            raise ValueError("当前原图内容与选中车型的已标定图纸不匹配。请用 inspect_drawing 查看标注，核对版本并完成几何标定后再生成模型。")
        return _read(ROOT / "models" / self.model_id / "model.json")

    @contextmanager
    def _dxf(self, identity):
        if identity["format"] == "dxf":
            yield self.source
            return
        if identity["matched_model"]:
            model = identity["matched_model"]
            record = self.drawings[model]
            known = self.fingerprints[model]
            for p in (self.decoded, ROOT / "work" / "dxf" / record["dxf"]):
                if p and p.is_file() and (_digest(p) in known["dxf"] or
                                        dxf_geometry_fingerprint(p) in known["dxf_geometry"]):
                    yield p
                    return
        # A cached DXF for an unrecognised DWG cannot prove that the DWG has not changed.
        with tempfile.TemporaryDirectory(prefix="frame-drawing-") as temp:
            path = Path(temp) / "drawing.dxf"
            convert_drawing(self.source, path)
            yield path

    def call(self, name, arguments=None):
        arguments = {} if arguments is None else arguments
        definition = next((t["function"] for t in TOOL_DEFINITIONS if t["function"]["name"] == name), None)
        if not definition or not isinstance(arguments, dict):
            raise ValueError("无效的车架工具调用。")
        if set(arguments) - set(definition["parameters"]["properties"]):
            raise ValueError("该车架工具不接受提供的参数键。")
        self._check_stop()
        identity = self._identity()
        if name == "inspect_drawing":
            mode = arguments.get("mode", "dimensions")
            if mode not in ("dimensions", "geometry") or (mode == "dimensions" and {"handles", "bounds"} & arguments.keys()):
                raise ValueError("如需按句柄或视图范围查询，请指定 mode 为 geometry。")
            offset, limit = arguments.get("offset", 0), arguments.get("limit", 16)
            if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 32:
                raise ValueError("offset 必须为非负整数，limit 应为 1 至 32 的整数。")
            with self._dxf(identity) as dxf:
                if mode == "geometry":
                    from frame_drawing_evidence import query_geometry
                    evidence = query_geometry(dxf, handles=arguments.get("handles"), bounds=arguments.get("bounds"),
                                              offset=offset, limit=limit)
                else:
                    from frame_drawing_evidence import inspect_dxf
                    evidence = inspect_dxf(dxf, offset=offset, limit=limit)
            return {"ok": evidence.get("status") != "unsupported_binary", **identity, "evidence": evidence,
                    "calibration_steps": [] if identity["calibrated"] else CALIBRATION_STEPS,
                    "next_step": "get_frame_recipe" if identity["calibrated"] else
                    "需标定图纸版本、视图、坐标原点、截面与部件，当前无可重建的匹配配方。"}
        spec = self._recipe(identity)
        if recover_pending(self.output) is None:
            raise RuntimeError("正在发布同一模型，请稍后重试。")
        defaults = spec["parameters"]
        values = self.parameters
        directory = self.output
        if values is None:
            committed = self.output / "parameters.json"
            if not committed.is_file() and self.baseline:
                committed = self.baseline / "parameters.json"
            values = _read(committed) if committed.is_file() else defaults
        values = _validate_values(values, defaults)
        if name == "get_frame_recipe":
            record = self.drawings[self.model_id]
            return {"ok": True, "model_id": self.model_id, "drawing": identity, "name": spec["name"],
                    "drawing_parameters": defaults, "current_parameters": values, "unit": "mm",
                    "labels": spec.get("parameter_labels", {}), "parameter_meta": spec.get("parameter_meta", {}),
                    "drawing_evidence": spec.get("evidence", {}), "notes": spec.get("notes", []),
                    "datum": {"origin_dwg_xy_mm": record["origin_dwg_xy_mm"], "projection": record["model_to_dwg"]}}
        if name == "build_frame":
            values = _validate_values(arguments.get("overrides", {}), values)
            with model_lock(self.output), tempfile.TemporaryDirectory(dir=self.output.parent, prefix=".cad-turn-") as temp:
                work = Path(temp)
                stage = work / "output"
                param_file = work / "request.json"
                param_file.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
                self._run([ROOT / "build.py", "--model", self.model_id, "--params", param_file, "--output-dir", stage])
                if _read(stage / "parameters.json") != values:
                    raise RuntimeError("内核返回的参数与请求不符，未发布模型。")
                verified = self._verify(stage, identity, work)
                if _digest(self.source) != identity["sha256"]:
                    raise RuntimeError("建模期间原图已改变，请重新导入。")
                validation_file = stage / "validation.json"
                report = _read(validation_file)
                report["independent_step_check"] = verified
                validation_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                self._check_stop()
                publish_build(stage, self.output)
            self.parameters = values
        else:
            verify_chat = (self.output / "frame.step").is_file() or (self.output / JOURNAL_NAME).exists()
            if not verify_chat and self.baseline:
                directory = self.baseline
            if not (directory / "frame.step").is_file() and not (directory / JOURNAL_NAME).exists():
                raise ValueError("当前项目尚无 STEP，请先运行 build_frame。")
            with tempfile.TemporaryDirectory(prefix="frame-verify-") as temp:
                if verify_chat:
                    with model_lock(directory):
                        verified = self._verify(directory, identity, Path(temp))
                        committed_values = _read(directory / "parameters.json")
                else:
                    # Imported UI revisions may be read-only. Avoid creating a lock file there.
                    def signature():
                        if (directory / JOURNAL_NAME).exists():
                            raise RuntimeError("所选模型正在更新，请稍后重新核验。")
                        return tuple(_digest(directory / n) for n in ("frame.step", "parameters.json", "validation.json"))
                    before = signature()
                    verified = self._verify(directory, identity, Path(temp))
                    committed_values = _read(directory / "parameters.json")
                    if signature() != before:
                        raise RuntimeError("核验期间所选模型已更新，请重新核验。")
            verified["matches_requested_draft"] = values == committed_values
            values = committed_values
        return {"ok": True, "model_id": self.model_id, "source_sha256": identity["sha256"], "parameters": values,
                "verified": verified, "artifact_source": "conversation" if directory == self.output else "selected_model",
                "artifacts": {k: str(directory / v) for k, v in ARTIFACTS.items() if (directory / v).is_file()}}

    def _run(self, args):
        run_cad_process(self.python, args, self.stop)

    def _verify(self, directory, identity, work):
        if not all((directory / name).is_file() for name in ("frame.step", "parameters.json", "validation.json")):
            raise ValueError("此版本缺少建模输出，请先运行 build_frame。")
        with self._dxf(identity) as dxf:
            result = work / "measurements.json"
            self._run([Path(__file__), "--readback", directory, "--model", self.model_id, "--dxf", dxf, "--result", result])
            return _read(result)


def _measure(directory, model, dxf):
    """Read back the exported assembly in a fresh FreeCAD process and measure its surfaces."""
    import FreeCAD as App
    import Import
    from qa import inspect_step as qa

    params = _read(directory / "parameters.json")
    spec = _read(ROOT / "models" / model / "model.json")
    report = _read(directory / "validation.json")
    step = directory / "frame.step"
    sha = _digest(step)
    preview_matches = sha == report.get("preview_step_sha256")
    # One legacy release has an independently audited STEP and an earlier preview hash.
    # Only accept the exact released file at its nominal parameters; measure it again below.
    match_source = "build_readback"
    if not preview_matches and params == spec["parameters"]:
        audit_file = ROOT / "qa" / (model + ".json")
        if audit_file.is_file() and sha == _read(audit_file).get("step_sha256"):
            match_source = "released_step_audit"
    if (not preview_matches and match_source != "released_step_audit") or not report["step_readback"]["valid"]:
        raise ValueError("STEP 文件与建模核验记录不一致。")
    first, second, base, code = qa.SIDE_DATUMS[model]
    dims = qa.read_dims(dxf, (*qa.DRAWINGS[model], first, second, base))
    doc = App.newDocument("HarnessReadback")
    try:
        Import.insert(str(step), doc.Name)
        parts = [(obj.Label, obj.Shape) for obj in doc.Objects if obj.TypeId == "Part::Feature"]
        solids = sum(len(shape.Solids) for _, shape in parts)
        if not parts or len(parts) != report["part_count"] or solids != report["solid_count"] or any(
                shape.isNull() or not shape.Solids or not shape.isValid() for _, shape in parts):
            raise ValueError("独立回读发现部件数量或实体有效性异常。")
        bounds_all = [qa.bbox(shape) for _, shape in parts]
        bbox = [round((min if i < 3 else max)(b[i] for b in bounds_all), 4) for i in range(6)]
        rows = qa.drawing_checks(parts, dims, code)
        measured = {row["feature"]: row["measured"] for row in rows}
        crank = qa.named(parts, r"五通|中轴|bottom.?bracket|^BB")
        shells = [(f.Area, shape) for _, shape in crank for f in qa.cylinders(shape) if abs(f.Surface.Axis.y) > .9999]
        if shells:
            shape = max(shells, key=lambda x: x[0])[1]
            bounds = qa.bbox(shape)
            measured["bb_width"] = bounds[4] - bounds[1]
    finally:
        App.closeDocument(doc.Name)
    aliases = {"head_length": ("head_length", "头管长度"), "head_id": ("head_id", "head_bore", "头管内径"),
               "head_od": ("head_od", "头管外径"), "rear_inner_spacing": ("rear_spacing", "dropout_spacing", "dropout_gap", "后叉开档"),
               "bb_width": ("bb_width", "五通宽度")}
    checks = []
    for feature, keys in aliases.items():
        key = next(k for k in keys if k in params)
        value = measured.get(feature)
        checks.append({"field": key, "expected": params[key], "measured": value, "unit": "mm",
                       "tolerance": .1, "passed": value is not None and abs(value - params[key]) <= .1})
    failed = [x["field"] for x in checks if not x["passed"]]
    if failed:
        raise ValueError("STEP 关键尺寸与当前参数不符：" + "、".join(failed))
    nominal = params == spec["parameters"]
    if nominal and any(x["result"] != "match" for x in rows):
        raise ValueError("原图标注和基准模型实测不符，请核查量测记录。")
    return {"step_sha256": sha, "valid": True, "kernel": report["kernel"], "part_count": len(parts),
            "solid_count": solids, "bbox_mm": bbox, "parameter_checks": checks,
            "identity_record": match_source, "preview_matches_step": preview_matches,
            "matches_drawing_parameters": nominal, "original_drawing_checks": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Measure a workbench STEP with FreeCAD Python")
    parser.add_argument("--readback", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--dxf", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    opts = parser.parse_args()
    opts.result.write_text(json.dumps(_measure(opts.readback, opts.model, opts.dxf), ensure_ascii=False), encoding="utf-8")
