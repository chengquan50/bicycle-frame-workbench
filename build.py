"""Rebuild a calibrated frame model with the FreeCAD Python interpreter."""
import argparse
from contextlib import contextmanager
import filecmp
import importlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parent
BUILD_FILES = ("frame.step", "mesh.json", "validation.json", "parametric.FCStd", "parameters.json")
JOURNAL_NAME = ".frame-publish-journal"


def run_cad_process(python, args, stop=None):
    """Run a local kernel command with cooperative cancellation and bounded execution."""
    if stop is not None and stop.is_set():
        raise RuntimeError("车架工具调用已取消。")
    with subprocess.Popen([str(python), *map(str, args)], cwd=ROOT,
                          env=dict(os.environ, PYTHONIOENCODING="utf-8"), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
        started = time.monotonic()
        try:
            while True:
                try:
                    output = proc.communicate(timeout=.25)[0]
                    break
                except subprocess.TimeoutExpired:
                    if stop is not None and stop.is_set():
                        raise RuntimeError("车架工具调用已取消。")
                    if time.monotonic() - started > 600:
                        raise RuntimeError("CAD 内核在 10 分钟内未返回。")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        if proc.returncode:
            detail = output.decode("utf-8",errors="replace").strip().splitlines()
            raise RuntimeError("CAD 内核执行失败：" + (detail[-1][:500] if detail else str(proc.returncode)))


class ModelBusy(RuntimeError):
    pass


def _restore_journal(out):
    journal = out / JOURNAL_NAME
    if not journal.exists():
        return
    manifest_file = journal / "manifest.json"
    if (not journal.is_dir() or journal.resolve() != out.resolve() / JOURNAL_NAME
            or manifest_file.is_symlink() or not manifest_file.is_file()):
        raise ValueError("模型发布记录无法识别，请保留目录以便核对。")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("模型发布记录无效，请保留备份以便核对。")
    previous = manifest.get("previous")
    if (manifest.get("version") != 1 or not isinstance(previous, list)
            or not all(isinstance(n, str) and n in BUILD_FILES for n in previous)
            or set(p.name for p in journal.iterdir()) != {"manifest.json", *previous}
            or any(p.is_symlink() or not p.is_file() for p in journal.iterdir())):
        raise ValueError("模型发布记录不完整，请保留备份以便核对。")
    # Keep every backup until the entire rollback succeeds. Recovery itself can be restarted.
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".restore-frame-") as tmp:
        work = Path(tmp)
        for name in BUILD_FILES:
            target, backup = out / name, journal / name
            if name not in previous:
                target.unlink(missing_ok=True)
            elif not (target.is_file() and not target.is_symlink() and filecmp.cmp(backup, target, shallow=False)):
                shutil.copyfile(backup, work / name)
                os.replace(work / name, target)
        journal.rename(work / "restored")


@contextmanager
def model_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".rebuild.lock").open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ModelBusy("该型号正在重建，请在完成后重试。") from error
        _restore_journal(directory)
        yield


def recover_pending(directory):
    """Recover a killed publisher before displaying a model; None means retry an active writer."""
    if not (directory / JOURNAL_NAME).exists():
        return False
    try:
        with model_lock(directory):
            return True
    except ModelBusy:
        return None


def publish_build(stage, out):
    """Install a complete build under model_lock(out); the journal survives process termination."""
    original = stage / "previous"
    original.mkdir()
    previous = []
    for name in BUILD_FILES:
        if not (stage / name).is_file():
            raise ValueError("Missing build output: " + name)
        if (out / name).is_file():
            shutil.copyfile(out / name, original / name)
            previous.append(name)
    (original / "manifest.json").write_text(json.dumps({"version": 1, "previous": previous}), encoding="utf-8")
    journal = out / JOURNAL_NAME
    original.rename(journal)
    try:
        for name in BUILD_FILES:
            os.replace(stage / name, out / name)
        journal.rename(original)
    except BaseException:
        _restore_journal(out)
        raise


def rebuild(model_id, overrides, output_dir=None):
    from cad_kernel import export_model
    available = {p.parent.name: p for p in (ROOT/"models").glob("*/model.json")}
    if model_id not in available:
        raise ValueError("未识别的型号 " + model_id)
    spec = json.loads(available[model_id].read_text(encoding="utf-8-sig"))
    from freecad_parametric import BUILDERS, write_document
    if spec["id"] != model_id or spec["builder"] != BUILDERS.get(model_id):
        raise ValueError("无效的模型定义")
    p = dict(spec["parameters"])
    if not isinstance(overrides, dict) or set(overrides) - set(p):
        raise ValueError("参数名称与当前型号不匹配")
    p.update(overrides)
    for key,value in p.items():
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError(f"{key} 需要有限数值")
    out = Path(output_dir).resolve() if output_dir else ROOT/"outputs"/model_id
    with model_lock(out), tempfile.TemporaryDirectory(dir=out.parent,prefix=".build-") as temp:
        stage=Path(temp)
        builder=importlib.import_module(spec["builder"])
        parts=builder.build(spec,p)
        report=export_model(parts,stage)
        write_document(spec,p,parts,stage/"parametric.FCStd")
        (stage/"parameters.json").write_text(json.dumps(p,indent=2,ensure_ascii=False),encoding="utf-8")
        publish_build(stage, out)
    print(f"{model_id}: {report['part_count']} parts / {report['solid_count']} solids, STEP readback OK",flush=True)


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description="依图号重建车架 STEP、三角网格与核验记录")
    group=cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--model")
    group.add_argument("--all",action="store_true")
    cli.add_argument("--output-dir", type=Path, help="当前项目的独立模型输出目录")
    cli.add_argument("--params",type=Path,help="包含需要覆盖的数值参数的 JSON 文件")
    args=cli.parse_args()
    if args.output_dir and args.all: cli.error("--output-dir 仅可用于一个型号")
    if args.params and args.all: cli.error("--params 仅可用于一个型号")
    overrides=json.loads(args.params.read_text(encoding="utf-8-sig")) if args.params else {}
    for mid in (sorted(x.parent.name for x in (ROOT/"models").glob("*/model.json")) if args.all else [args.model]):
        rebuild(mid,overrides,args.output_dir)
