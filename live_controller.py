"""Manage derived frame drafts and their verified, isolated CAD revisions."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from tkinter import filedialog, messagebox

from build import model_lock, run_cad_process
from live_page import ParametricPage


DRAWING_LABELS={"head_length":"头管长度","head_od":"头管外径","head_id":"头管内径",
                "bb_width":"五通宽度","bb_od":"五通外径","bb_id":"五通内径",
                "seat_od":"座管外径","seat_wall":"座管壁厚","rear_spacing":"后叉净开档",
                "dropout_thickness":"尾片厚度","seat_ream_dia":"座管铰孔直径","seat_ream_depth":"座管铰孔深度"}


def read_json(path, fallback=None):
    if not path.is_file():
        return fallback
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     delete=False, suffix=".tmp") as file:
        json.dump(value, file, ensure_ascii=False, allow_nan=False)
        tmp = Path(file.name)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class LiveModels:
    def __init__(self, app, parent):
        self.app = app
        self.root = Path(app.root)
        self.jobs = {}
        self.events = queue.Queue()
        self.active = None
        self.drawing_source = None
        self.closed = False
        self.page = ParametricPage(parent, on_build=self.start, on_export=self.export,
                                   on_open=self.open_cad, on_save=self.save_draft)
        self.timer = self.page.after(90, self.poll)

    def directory(self, key):
        if len(key)==4:
            pid, _, chat, fingerprint = key
            return self.app.project_home(pid)/"frame_chats"/chat/"parametric"/fingerprint
        pid, mid = key
        return self.app.project_home(pid)/"parametric_models"/mid

    def save_draft(self, key, params):
        write_json(self.directory(key)/"draft.json", params)

    def flush(self):
        self.page._save()

    def revision(self, key):
        folder = self.directory(key)
        ref = read_json(folder/"current.json", {})
        name = ref.get("revision", "")
        if not isinstance(name,str) or not name.startswith("revision-") or Path(name).name != name:
            return None
        result = folder/name
        if all((result/n).is_file() for n in ("mesh.json","frame.step","parametric.FCStd","parameters.json","validation.json")):
            return result
        return None

    def select_drawing(self, pid, mid, chat, folder, drawing_name):
        """Open the original verified model, or this chat's revision of that model."""
        try:
            raw=(folder/"validation.json").read_bytes()
            fingerprint=hashlib.sha256(raw).hexdigest()[:32]
            key=(pid,mid,chat,fingerprint)
            if key==self.active:
                return
            report=json.loads(raw)
            plan=report["drawing_plan"]
            check=report["independent_step_check"]
            if plan.get("mode")!="new_drawing" or not check.get("valid"):
                raise ValueError("本会话尚无通过 STEP 回读的独立新图模型。")
            with (folder/"frame.step").open("rb") as stream:
                if hashlib.file_digest(stream,"sha256").hexdigest()!=check.get("step_sha256"):
                    raise ValueError("本会话 STEP 与尺寸核验记录不一致。")
            geometry=plan["side"]["landmarks"]
            params=read_json(folder/"parameters.json")
            if not params or not all(key in geometry for key in ("head_bottom","head_top","rear_axle")):
                raise ValueError("缺少已建模的基准点或可驱动尺寸。")
            metadata={}
            for name,evidence in plan["sections"].get("evidence",{}).items():
                if name not in params or not isinstance(evidence,dict):
                    continue
                refs=list(evidence.get("handles") or [])
                reference=evidence.get("reference") or {}
                if reference.get("handle"):
                    refs.append(reference["handle"])
                notes=[evidence.get("source_text")]
                if refs:
                    notes.append("图元 " + "、".join(map(str,refs)))
                original=plan.get("drawing_values",{}).get(name)
                if original is not None:
                    notes.append(f"源图方案值 {original:g} mm")
                metadata[name]={"evidence":" · ".join(str(s) for s in notes if s)}
            spec={"id":drawing_name,"builder":"new_drawing","parameters":params,
                  "geometry":geometry,"members":plan["side"].get("members",[]),
                  "parameter_labels":DRAWING_LABELS,"parameter_meta":metadata}
            self.select(key,spec,folder,params,drawing_source=(folder,plan))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            self.select(None,None,None,{})
            self.page._status(f"读取本会话参数化模型失败 · {exc}",error=True)

    def select(self, key, spec, source_dir, source_parameters, *, drawing_source=None):
        if key == self.active:
            return
        self.flush()
        if self.active in self.jobs:
            self.jobs.pop(self.active).set()
        self.active = key
        self.drawing_source = drawing_source
        if key is None:
            self.page.set_model(None, None, {}, None)
            return
        current = self.revision(key)
        source_ready = drawing_source and (source_dir/"parametric.FCStd").is_file()
        draft = read_json(self.directory(key)/"draft.json")
        folder = source_dir if source_ready and draft == source_parameters else current or source_dir
        params = read_json(folder/"parameters.json", source_parameters)
        mesh = read_json(folder/"mesh.json")
        if draft is None:
            draft = params
        self.page.set_model(key, spec, draft, mesh, exact_parameters=params,
                            source_parameters=source_parameters, state_available=bool(current or source_ready))

    def _drawing_revision(self, key, source, params, stage, cancel):
        folder, original=source
        plan=copy.deepcopy(original)
        baseline=read_json(folder/"parameters.json")
        if set(params)!=set(baseline):
            raise ValueError("当前尺寸字段与此图纸方案不一致。")
        if not all(math.isfinite(value) and value>0 for value in params.values()):
            raise ValueError("模型尺寸必须是大于零的有限数值。")
        source_validation=(folder/"validation.json").read_bytes()
        if hashlib.sha256(source_validation).hexdigest()[:32]!=key[3]:
            raise ValueError("此会话的原始模型已更新，请重新打开参数化页。")
        defaults=plan.get("drawing_values",{})
        changes=dict(plan.get("user_overrides",{}))
        for name,value in params.items():
            if value!=baseline[name]:
                if value==defaults.get(name):
                    changes.pop(name,None)
                else:
                    changes[name]=value
        plan["user_overrides"]=changes
        plan["sections"]["values"].update(params)
        plan["parametric_base"]={"source_sha256":plan["source_sha256"],
                                  "step_sha256":json.loads(source_validation)["independent_step_check"]["step_sha256"]}
        recipe_file=stage/"drawing_plan.json"
        write_json(recipe_file,plan)
        output=stage/"model"
        kernel=self.root/"frame_new_kernel.py"
        python=Path(sys.executable)
        if python.name.lower()=="pythonw.exe":
            python=python.with_name("python.exe")
        run_cad_process(python,[kernel,"build",recipe_file,output],cancel)
        check_file=stage/"step_check.json"
        run_cad_process(python,[kernel,"verify",output,check_file],cancel)
        check=read_json(check_file)
        if not check.get("valid"):
            raise ValueError("参数模型未通过 STEP 独立回读。")
        report=read_json(output/"validation.json")
        report["independent_step_check"]=check
        write_json(output/"validation.json",report)

    def start(self, key, token, params):
        source_drawing=self.drawing_source
        job = self.jobs.pop(key,None)
        if job:
            job.set()
        current = self.revision(key)
        if source_drawing and read_json(source_drawing[0]/"parameters.json")==params and (source_drawing[0]/"parametric.FCStd").is_file():
            self.page.build_result(key,token,params,mesh=read_json(source_drawing[0]/"mesh.json"))
            return
        if current and read_json(current/"parameters.json")==params:
            self.page.build_result(key, token, params, mesh=read_json(current/"mesh.json"))
            return
        cancel = threading.Event()
        self.jobs[key] = cancel
        folder = self.directory(key)
        folder.mkdir(parents=True, exist_ok=True)
        # Keep FreeCAD's temporary paths short on Windows. The project home is on
        # the same volume as the revision folder, so publishing still uses rename.
        stage_parent = self.app.project_home(key[0]) if source_drawing else folder
        stage = Path(tempfile.mkdtemp(prefix=".working-", dir=stage_parent))

        def run():
            handed_off = False
            try:
                source=source_drawing[0] if source_drawing else self.app.output(key[1],key[0])
                names=("parameters.json","mesh.json","frame.step","validation.json","parametric.FCStd")
                matching = False
                if not source_drawing and all((source/name).is_file() for name in names):
                    # Source rebuilds use the same advisory lock when publishing.
                    try:
                        with model_lock(source):
                            if read_json(source/"parameters.json") == params:
                                destination=stage/"model"
                                destination.mkdir()
                                for name in names:
                                    shutil.copyfile(source/name, destination/name)
                                matching = True
                    except RuntimeError:
                        pass  # A source rebuild is active. Build this revision in isolation.
                if source_drawing:
                    self._drawing_revision(key,source_drawing,params,stage,cancel)
                elif not matching:
                    write_json(stage/"input.json", params)
                    log_path=stage/"log.txt"
                    args=[sys.executable, str(self.root/"build.py"), "--model", key[1],
                          "--params", str(stage/"input.json"), "--output-dir", str(stage/"model")]
                    with log_path.open("wb") as log, subprocess.Popen(
                        args, cwd=self.root, stdout=log, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                        env=dict(os.environ,PYTHONIOENCODING="utf-8")
                    ) as proc:
                        while proc.poll() is None:
                            if cancel.wait(.1):
                                proc.terminate()
                                proc.wait()
                                break
                    if proc.returncode and not cancel.is_set():
                        diagnostic=log_path.read_text(encoding="utf-8",errors="replace").strip()
                        raise ValueError(diagnostic.splitlines()[-1] if diagnostic else "精确重建失败")
                if cancel.is_set():
                    return
                output=stage/"model"
                if read_json(output/"parameters.json") != params or not (output/"parametric.FCStd").is_file():
                    raise ValueError("模型和参数版本不一致")
                check_key="independent_step_check" if source_drawing else "step_readback"
                if not read_json(output/"validation.json")[check_key]["valid"]:
                    raise ValueError("STEP 回读校验失败")
                mesh=read_json(output/"mesh.json")
                self.events.put((key,token,dict(params),cancel,stage,mesh,None))
                handed_off=True
            except Exception as exc:
                if not cancel.is_set():
                    self.events.put((key,token,dict(params),cancel,None,None,str(exc)))
            finally:
                if not handed_off:
                    shutil.rmtree(stage,ignore_errors=True)
        threading.Thread(target=run,daemon=True).start()

    def poll(self):
        if self.closed: return
        while True:
            try: key,token,params,cancel,stage,mesh,error=self.events.get_nowait()
            except queue.Empty: break
            try:
                if self.jobs.get(key) is not cancel or cancel.is_set(): continue
                self.jobs.pop(key,None)
                if key!=self.active or not self.page.is_current(key,token,params): continue
                if not error:
                    folder=self.directory(key)
                    if self.drawing_source:
                        raw=(self.drawing_source[0]/"validation.json").read_bytes()
                        if hashlib.sha256(raw).hexdigest()[:32]!=key[3]:
                            raise ValueError("此会话的原始模型已更新，请重新打开参数化页。")
                    previous=self.revision(key)
                    digest=hashlib.sha256((stage/"model"/"parameters.json").read_bytes()).hexdigest()[:12]
                    name="revision-"+digest+"-"+stage.name.split("-",1)[1]
                    (stage/"model").rename(folder/name)
                    write_json(folder/"current.json", {"revision":name})
                    if previous and previous.name!=name:
                        shutil.rmtree(previous, ignore_errors=True)
                self.page.build_result(key,token,params,mesh=mesh,error=error)
            except (ValueError,OSError,KeyError) as exc:
                self.page.build_result(key,token,params,error=str(exc))
            finally:
                if stage: shutil.rmtree(stage,ignore_errors=True)
        self.timer=self.page.after(90,self.poll)

    def open_cad(self,key,params):
        self.export(key,params,open_after=True)

    def export(self,key,params,open_after=False):
        source=self.revision(key)
        if self.drawing_source and key==self.active:
            baseline=self.drawing_source[0]
            if read_json(baseline/"parameters.json")==params:
                source=baseline
        if not source or read_json(source/"parameters.json")!=params:
            messagebox.showinfo("导出模型","当前尺寸的精确重建尚未完成。",parent=self.page)
            return
        formats=[("可编辑 FreeCAD 模型","*.FCStd")]
        if not open_after: formats.append(("STEP 装配","*.step *.stp"))
        caption=Path(self.page.spec["id"]).stem if self.drawing_source else key[1]
        destination=filedialog.asksaveasfilename(parent=self.page,initialfile=caption+"-参数模型",
            title="另存并在 FreeCAD 中编辑" if open_after else "导出当前参数模型",
            defaultextension=".FCStd",filetypes=formats)
        if not destination:return
        dest=Path(destination)
        src=source/("parametric.FCStd" if dest.suffix.lower()==".fcstd" else "frame.step")
        if dest.suffix.lower() not in ((".fcstd",) if open_after else (".fcstd",".step",".stp")):
            messagebox.showerror("导出模型","请选择 FCStd、STEP 或 STP。", parent=self.page)
            return
        try:
            if self.drawing_source:
                chats=self.drawing_source[0].resolve().parents[1]
                if dest.resolve().is_relative_to(chats):
                    raise ValueError("请选择会话模型目录之外的导出位置，以保留已校核的模型。")
            with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False,suffix=".tmp") as out:
                stage=Path(out.name)
                with src.open("rb") as inp: shutil.copyfileobj(inp,out)
            os.replace(stage,dest)
            if open_after:
                from freecad_parametric_cli import open_document
                open_document(dest)
            self.app.status.set("已导出 " + dest.name)
        except (OSError,ValueError) as exc:
            messagebox.showerror("导出模型",str(exc),parent=self.page)
        finally:
            if "stage" in locals(): stage.unlink(missing_ok=True)

    def close(self):
        self.flush()
        self.closed=True
        if self.timer:self.page.after_cancel(self.timer)
        for cancel in self.jobs.values():cancel.set()
