"""Editable FreeCAD frame files. Run using FreeCAD's bundled Python.

The document keeps the drawing recipe, dimensions and ordinary Part::Feature
solids. The FrameDriver recomputes those solids when the spreadsheet changes.
"""
from __future__ import annotations

import importlib
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import FreeCAD as App

BUILDERS = {
    "ES-CTC-24237": "model_es", "FRS-MTB-241222": "model_mtb",
    "FRS-MTB-241765": "model_mtb", "FRS-SWK-120204": "model_swka",
    "FRS-SWK-120784": "model_swka", "FRS-SWK-160429": "model_swka",
    "FRS-SWK-160450": "model_swkb", "FRS-SWK-180435": "model_swkb",
}


def _value_mm(value):
    if isinstance(value, (float, int)):
        result = float(value)
    else:
        quantity = App.Units.Quantity(str(value))
        result = float(quantity.Value)
        if str(quantity.Unit) and quantity.Unit != App.Units.Unit("mm"):
            raise ValueError(f"输入必须为长度或毫米数值，收到 {value}")
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"请输入正的、有限的毫米数值，收到 {value}")
    return result


class FrameDriver:
    def __init__(self):
        self._seed = None

    def dumps(self):
        return None

    def loads(self, state):
        self._seed = None

    def execute(self, obj):
        spec = json.loads(obj.DrawingRecipe)
        keys = list(obj.ParameterKeys)
        values = {k: _value_mm(obj.Dimensions.get("B" + str(i+2))) for i,k in enumerate(keys)}
        builder_name = BUILDERS.get(spec["id"])
        if not builder_name or spec.get("builder") != builder_name or set(keys) != set(spec["parameters"]):
            raise ValueError("不能识别此车架的参数定义。")
        seed = getattr(self, "_seed", None)
        self._seed = None
        if seed and seed[0] == values:
            parts = seed[1]
        else:
            parts = importlib.import_module(builder_name).build(spec, values)
        by_name = dict(parts)
        member_names = list(obj.MemberKeys)
        if len(by_name) != len(parts) or set(member_names) != set(by_name):
            raise ValueError("零件表与图纸不一致。")
        assignments = []
        for name, internal_name in zip(member_names, obj.MemberObjects):
            part = obj.Document.getObject(internal_name)
            shape = by_name[name]
            if part is None or shape.isNull() or not shape.Solids or not shape.isValid() or shape.Volume <= 0:
                raise ValueError(f"参数组合无法生成有效实体：{name}")
            assignments.append((part, shape))
        for part, shape in assignments:
            part.Shape = shape


def write_document(spec, parameters, parts, destination):
    """Save a native FCStd without a second call to the geometry builder.

    The supplied parts must correspond to this full parameter vector. File
    replacement is atomic and the caller retains its active FreeCAD document.
    """
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    spec = dict(spec)
    if spec["id"] == "ES-CTC-24237" and "traced_profiles" not in spec:
        path = Path(__file__).parent/"models"/spec["id"]/"profiles.json"
        spec["traced_profiles"] = json.loads(path.read_text(encoding="utf-8-sig"))
    params = dict(parameters)
    keys = list(spec["parameters"])
    if spec.get("builder") != BUILDERS.get(spec["id"]) or set(params) != set(keys):
        raise ValueError("参数与图纸型号不匹配。")
    params = {k: _value_mm(params[k]) for k in keys}
    parts = list(parts)
    names = [n for n,_ in parts]
    if not parts or len(set(names)) != len(parts):
        raise ValueError("该车型需要具有唯一名称的实体。")
    prior = App.ActiveDocument.Name if App.ActiveDocument else None
    doc = App.newDocument("ParametricBicycle")
    try:
        doc.Label = spec.get("name", spec["id"])
        sheet = doc.addObject("Spreadsheet::Sheet", "Dimensions")
        sheet.Label = "车架尺寸（双击编辑）"
        for address, value in (("A1","参数"),("B1","当前尺寸"),("C1","图纸依据"),("D1","原始尺寸")):
            sheet.set(address, value)
        for i,key in enumerate(keys,2):
            meta = spec.get("parameter_meta",{}).get(key,{})
            sheet.set("A"+str(i), str(meta.get("label",key)))
            sheet.set("B"+str(i), f"{params[key]:.13g} mm")
            sheet.setAlias("B"+str(i), f"FrameDim_{i-1:03}")
            sheet.set("C"+str(i), str(meta.get("evidence") or "见工作台图纸依据"))
            sheet.set("D"+str(i), f"{spec['parameters'][key]:.13g} mm")
        sheet.setColumnWidth("A",210)
        sheet.setColumnWidth("B",115)
        sheet.setColumnWidth("C",460)
        sheet.setColumnWidth("D",110)
        sheet.setStyle("A1:D1","bold","add")
        driver = doc.addObject("App::FeaturePython", "FrameRecipe")
        driver.Label = "图纸参数生成器"
        driver.addProperty("App::PropertyLink", "Dimensions","Model")
        driver.Dimensions = sheet
        driver.addProperty("App::PropertyString", "DrawingRecipe","Model")
        driver.DrawingRecipe = json.dumps(spec, ensure_ascii=False, separators=(",",":"))
        driver.addProperty("App::PropertyStringList", "ParameterKeys","Model")
        driver.ParameterKeys = keys
        driver.addProperty("App::PropertyStringList", "MemberKeys","Model")
        driver.MemberKeys = names
        driver.addProperty("App::PropertyStringList", "MemberObjects","Model")
        group = doc.addObject("App::DocumentObjectGroup","Components")
        group.Label = "车架部件"
        children = []
        for i,(name,shape) in enumerate(parts,1):
            part = doc.addObject("Part::Feature",f"Member{i:03}")
            part.Label = name
            part.addProperty("App::PropertyLink", "Generator", "Model")
            part.Generator = driver
            part.setEditorMode("Generator", 2)
            part.Shape = shape
            group.addObject(part)
            children.append(part.Name)
        driver.MemberObjects = children
        for prop in ("DrawingRecipe","ParameterKeys","MemberKeys","MemberObjects","Dimensions"):
            driver.setEditorMode(prop,2)
        proxy = FrameDriver()
        proxy._seed = (params,parts)
        driver.Proxy = proxy
        doc.recompute()
        if "Invalid" in driver.State or "Error" in driver.State:
            raise ValueError(f"FreeCAD 参数生成器未完成重算：{driver.State}")
        with TemporaryDirectory(dir=destination.parent,prefix=".fcstd-") as temp:
            path = Path(temp)/"parametric.FCStd"
            doc.saveAs(str(path))
            if not path.is_file() or path.stat().st_size == 0:
                raise OSError("FreeCAD 未生成可读的文件。")
            os.replace(path,destination)
    finally:
        App.closeDocument(doc.Name)
        if prior and prior in App.listDocuments():
            App.setActiveDocument(prior)
    return destination
