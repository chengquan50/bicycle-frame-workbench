"""Build a FreeCAD frame document or open it with the matching generator modules."""
import argparse
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent

def make_document(model_id, overrides, destination):
    from freecad_parametric import BUILDERS, write_document
    if model_id not in BUILDERS:
        raise ValueError("没有已标定的图号：" + str(model_id))
    spec=json.loads((ROOT/"models"/model_id/"model.json").read_text(encoding="utf-8-sig"))
    p=dict(spec["parameters"])
    if not isinstance(overrides,dict) or set(overrides) - set(p):
        raise ValueError("参数与图号不匹配。")
    p.update(overrides)
    parts=importlib.import_module(BUILDERS[model_id]).build(spec,p)
    return write_document(spec,p,parts,destination)

def open_document(path):
    path=Path(path).resolve(strict=True)
    if path.suffix.lower()!=".fcstd":
        raise ValueError("请选择一个 .FCStd 模型文件。")
    candidates = [Path(sys.executable).parent/"FreeCAD.exe",Path(sys.executable).parent/"freecad"]
    exe=next((x for x in candidates if x.is_file()),None)
    if not exe:
        raise FileNotFoundError("需要从 FreeCAD 自带的 Python 启动。")
    env=dict(os.environ, FRAME_WORKBENCH_DOCUMENT=str(path))
    return subprocess.Popen([str(exe),"-P",str(ROOT),str(ROOT/"OpenParametricFrame.FCMacro")],
                            cwd=str(ROOT), env=env)

if __name__=="__main__":
    cli=argparse.ArgumentParser(description="生成并打开可重算的 FreeCAD 车架文档")
    group=cli.add_mutually_exclusive_group(required=True)
    library=sorted(p.parent.name for p in (ROOT/"models").glob("*/model.json"))
    group.add_argument("--model",choices=library)
    group.add_argument("--all",action="store_true")
    group.add_argument("--open",type=Path)
    cli.add_argument("--params",type=Path)
    cli.add_argument("--output",type=Path)
    args=cli.parse_args()
    if (args.params or args.output) and not args.model:
        cli.error("--params 和 --output 仅用于单一图号")
    if args.open:
        open_document(args.open)
    else:
        opts=json.loads(args.params.read_text(encoding="utf-8-sig")) if args.params else {}
        for mid in (library if args.all else [args.model]):
            path=make_document(mid, opts, args.output or ROOT/"outputs"/mid/"parametric.FCStd")
            print(f"{mid}: {path}",flush=True)
