"""Interactive design variant of the active drawing. Tk callbacks run on the UI thread."""
import math
import tkinter as tk
from tkinter import ttk

from frame_view import FrameView
from live_geometry import MorphPreview, controls_for


PAPER, INK, MUTED, ERROR = "#ffffff", "#193044", "#51677a", "#a33126"
FONT = "Microsoft YaHei UI"
EMPTY_DRAWING = "请先选择图纸；新图请在项目助手点击“让 DeepSeek 读图建模”。"


def number(value):
    return format(float(value), ".9g")


class ParametricPage(ttk.Frame):
    """on_build(key, token, parameters), on_export(key, parameters), on_save(key, parameters)."""

    def __init__(self, parent, *, on_build, on_export, on_save=None, on_open=None):
        super().__init__(parent)
        self.on_build = on_build
        self.on_export = on_export
        self.on_save = on_save
        self.on_open = on_open
        self.key = None
        self.spec = None
        self.parameters = {}
        self.source_parameters = {}
        self.exact_parameters = {}
        self.has_exact = False
        self.preview = None
        self.controls = {}
        self.sliders = {}
        self.fields = {}
        self.token = 0
        self.requested = None
        self.dragging = False
        self.build_job = self.preview_job = self.save_job = None
        self.unsaved = False
        self.internal_edit = False
        self.editor = None
        self.status = tk.StringVar(self, EMPTY_DRAWING)
        self._layout()
        self.bind("<Map>", self._mapped)
        self.bind("<Destroy>", self._destroyed)

    def _layout(self):
        bar = tk.Frame(self, bg=PAPER)
        bar.pack(fill="x", pady=(5, 3))
        for view in ("轴测", "侧视", "俯视", "正视"):
            ttk.Button(bar, text=view, width=4,
                       command=lambda v=view: self.viewer.set_view(v)).pack(side="left", padx=(0, 2))
        self.export_button = ttk.Button(bar, text="导出派生模型", command=self._export,
                                        style="Primary.TButton")
        self.export_button.pack(side="right")
        self.export_button.state(["disabled"])
        self.viewer = FrameView(self)
        self.viewer.pack(fill="both", expand=True)
        footer = tk.Frame(self, bg=PAPER)
        footer.pack(fill="x")
        self.status_label = tk.Label(footer, textvariable=self.status, bg=PAPER, fg=MUTED,
                                     justify="left", anchor="w", font=(FONT, 9))
        self.status_label.pack(side="left", fill="x", expand=True, padx=3, pady=4)
        self.retry_button = ttk.Button(footer, text="重新计算", command=self._retry)
        self.retry_button.pack(side="right")
        self.retry_button.pack_forget()
        self.rows = tk.Frame(self, bg=PAPER)
        self.rows.pack(fill="x", pady=(0,4))
        self.rows.columnconfigure(0, weight=1, uniform="sliders")
        self.rows.columnconfigure(1, weight=1, uniform="sliders")
        options = tk.Frame(self, bg=PAPER)
        options.pack(fill="x", pady=(0,4))
        self.all_button = ttk.Button(options, text="全部尺寸…", command=self._open_editor)
        self.all_button.pack(side="left")
        self.restore_button = ttk.Button(options, text="恢复源模型尺寸", command=self.restore)
        self.restore_button.pack(side="left", padx=4)
        self.open_button = ttk.Button(options, text="在 FreeCAD 中编辑", command=self._open_native)
        if self.on_open:
            self.open_button.pack(side="right")
        self.open_button.state(["disabled"])
        self.all_button.state(["disabled"])
        self.restore_button.state(["disabled"])

    def _mapped(self, event):
        if event.widget is self and self.key and not self._ready() and self.requested != self.token:
            self._queue_build(150)

    def _destroyed(self, event):
        if event.widget is self:
            self._cancel("build_job", "preview_job", "save_job")
            self._save()

    def _cancel(self, *names):
        for name in names:
            job = getattr(self, name)
            if job is not None:
                self.after_cancel(job)
                setattr(self, name, None)

    def _save(self):
        self.save_job = None
        if self.unsaved and self.key and self.on_save:
            self.on_save(self.key, dict(self.parameters))
        self.unsaved = False

    def _ready(self):
        return bool(self.key and self.has_exact and self.parameters == self.exact_parameters)

    def _status(self, message, *, error=False):
        self.status.set(message)
        self.status_label.configure(fg=ERROR if error else MUTED)
        self.export_button.state(["!disabled"] if self._ready() else ["disabled"])
        self.open_button.state(["!disabled"] if self.on_open and self._ready() else ["disabled"])
        if error and self.key is not None:
            self.retry_button.pack(side="right")
        else:
            self.retry_button.pack_forget()

    def _rebuild_controls(self):
        for child in self.rows.winfo_children():
            child.destroy()
        self.controls = {}
        self.sliders = {}
        self.fields = {}
        if not self.spec:
            return
        for index, info in enumerate(controls_for(self.spec, self.source_parameters)):
            self.controls[info.key] = info
            row = tk.Frame(self.rows, bg=PAPER)
            row.grid(row=index // 2, column=index % 2, sticky="ew", padx=(2,8), pady=2)
            tk.Label(row, text=info.label, bg=PAPER, fg=INK, font=(FONT,9)).grid(row=0,column=0,sticky="w")
            tk.Label(row, text=info.unit, bg=PAPER, fg=MUTED, font=(FONT,8)).grid(row=0,column=2,padx=2)
            field = ttk.Entry(row, width=7, justify="right")
            field.grid(row=0, column=1, sticky="e")
            field.bind("<Return>", lambda ev,k=info.key: self._commit_field(k))
            field.bind("<FocusOut>", lambda ev,k=info.key: self._commit_field(k))
            field.bind("<Escape>", lambda ev,k=info.key: self._set_field(k))
            self.fields[info.key] = field
            row.columnconfigure(0, weight=1)
            scale = ttk.Scale(row, from_=info.minimum, to=info.maximum,
                              command=lambda val,k=info.key: self._slide(k,val))
            scale.grid(row=1, column=0, columnspan=3, sticky="ew")
            scale.bind("<ButtonPress-1>", self._press)
            scale.bind("<ButtonRelease-1>", self._release)
            self.sliders[info.key] = scale
        self._sync_widgets()

    def _set_field(self, key):
        if key not in self.fields:
            return
        f = self.fields[key]
        f.delete(0, "end")
        f.insert(0, number(self.parameters[key]))

    def _sync_widgets(self):
        self.internal_edit = True
        try:
            for key, scale in self.sliders.items():
                scale.set(self.parameters[key])
                self._set_field(key)
        finally:
            self.internal_edit = False

    def set_model(self, key, spec, parameters, mesh, *, exact_parameters=None,
                  state_available=False, source_parameters=None, force=False):
        if self.spec is not None and key == self.key and not force:
            return
        self._cancel("build_job", "preview_job", "save_job")
        self._save()
        if self.editor and self.editor.winfo_exists():
            self.editor.destroy()
        self.editor = None
        self.token += 1
        self.requested = None
        self.dragging = False
        self.key, self.spec = key, spec
        defaults = dict((spec or {}).get("parameters", {}))
        self.source_parameters = dict(defaults, **(source_parameters or {}))
        self.parameters = dict(defaults, **(parameters or {}))
        self.exact_parameters = dict(self.parameters if exact_parameters is None else exact_parameters)
        self.has_exact = bool(key is not None and mesh and state_available)
        self.preview = MorphPreview(spec, self.exact_parameters, mesh) if spec and mesh else None
        self.viewer.load(mesh, EMPTY_DRAWING)
        self._rebuild_controls()
        for button in (self.all_button, self.restore_button):
            button.state(["!disabled"] if self.spec else ["disabled"])
        if not self.spec:
            self._status(EMPTY_DRAWING)
        elif self._ready():
            self._status("精确实体已就绪，可导出当前尺寸。")
        else:
            if self.preview and self.parameters != self.exact_parameters:
                self._draw_preview()
            self._status("正在准备派生模型…")
            if self.winfo_ismapped():
                self._queue_build(150)

    def clear(self):
        self.set_model(None, None, {}, None, force=True)

    def restore(self):
        if self.key:
            self._apply(self.source_parameters)
            self._sync_widgets()

    def _press(self, _event=None):
        self.dragging = True
        self._cancel("build_job")

    def _release(self, _event=None):
        self.dragging = False
        self._cancel("save_job")
        self._save()
        if self.key and not self._ready():
            self._queue_build(220)

    def _slide(self, key, raw):
        if self.internal_edit or key not in self.controls:
            return
        info = self.controls[key]
        value = info.minimum + round((float(raw)-info.minimum)/info.step)*info.step
        value = round(max(info.minimum, min(info.maximum, value)), 7)
        self._apply({key:value})
        self._set_field(key)

    def _commit_field(self, key):
        if self.internal_edit or key not in self.fields:
            return
        info = self.controls[key]
        try:
            value = float(self.fields[key].get())
            if not math.isfinite(value) or not info.minimum <= value <= info.maximum:
                raise ValueError()
        except ValueError:
            self._set_field(key)
            self._status(f"{info.label}的输入范围为 {number(info.minimum)}–{number(info.maximum)} {info.unit}。")
            return
        self._apply({key:value})
        self._sync_widgets()

    def _apply(self, changes):
        updated = {**self.parameters, **changes}
        if updated == self.parameters:
            return
        self.token += 1
        self.requested = None
        self.parameters = updated
        self.unsaved = True
        self._cancel("save_job", "build_job")
        self.save_job = self.after(180, self._save)
        if self.preview_job is None:
            self.preview_job = self.after(12, self._draw_preview)
        if self._ready():
            self._status("精确实体已就绪，可导出当前尺寸。")
        else:
            previewable = all(key in self.controls for key in self.parameters
                              if self.parameters[key] != self.exact_parameters.get(key))
            self._status("拖动预览 · 松开后校核实体" if previewable and self.dragging
                         else "尺寸已更新，等待精确实体…")
            if not self.dragging:
                self._queue_build(320)

    def _draw_preview(self):
        self.preview_job = None
        if self.preview is not None:
            self.viewer.update_points(self.preview.points(self.parameters))

    def _queue_build(self, delay):
        self._cancel("build_job")
        self.build_job = self.after(delay, self._run_build)

    def _run_build(self):
        self.build_job = None
        if not self.key or self._ready() or self.dragging or self.requested == self.token:
            return
        self._cancel("save_job")
        self._save()
        self.requested = self.token
        self._status("正在用 CAD 内核重建并校核…")
        try:
            self.on_build(self.key, self.token, dict(self.parameters))
        except Exception as error:
            self.build_result(self.key, self.token, self.parameters, error=str(error))

    def _retry(self):
        self.token += 1
        self.requested = None
        self._queue_build(1)

    def is_current(self, key, token, params):
        return self.key == key and self.token == token and self.parameters == params

    def build_result(self, key, token, params, mesh=None, error=None):
        if not self.is_current(key, token, params):
            return False
        if error or not mesh:
            self._status("精确重建失败 · "+str(error or "未收到实体网格"), error=True)
            return False
        self._cancel("preview_job")
        self.viewer.load(mesh, "", preserve_camera=self.preview is not None)
        self.exact_parameters = dict(params)
        self.preview = MorphPreview(self.spec, self.exact_parameters, mesh)
        self.has_exact = True
        self._status("精确实体已就绪，可导出当前尺寸。")
        return True

    def _export(self):
        if self._ready():
            self.on_export(self.key, dict(self.parameters))

    def _open_native(self):
        if self.on_open and self._ready():
            self.on_open(self.key, dict(self.parameters))

    def _open_editor(self):
        if not self.key:
            return
        if self.editor and self.editor.winfo_exists():
            self.editor.lift()
            return
        win = self.editor = tk.Toplevel(self)
        win.title("派生模型尺寸 · "+str(self.spec.get("id","")))
        win.transient(self.winfo_toplevel())
        win.geometry("525x510")
        win.minsize(320,300)
        body = ttk.Frame(win, padding=8)
        body.pack(fill="both", expand=True)
        tree = ttk.Treeview(body, columns=("name","value","unit","mode"), show="headings",
                            selectmode="browse")
        for col,label,width in (("name","参数",180),("value","当前值",68),("unit","单位",43),
                                ("mode","更新方式",98)):
            tree.heading(col, text=label)
            tree.column(col,width=width,stretch=col=="name",anchor="w")
        scroll = ttk.Scrollbar(body,command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        tree.pack(fill="both",expand=True)
        labels = self.spec.get("parameter_labels", {})
        meta = self.spec.get("parameter_meta", {})
        info = tk.StringVar(win)
        mode = tk.Label(win, textvariable=info, anchor="w", justify="left", wraplength=460,
                        font=(FONT,9), fg=MUTED)
        mode.pack(fill="x",padx=10,pady=3)
        row = ttk.Frame(win,padding=8)
        row.pack(fill="x")
        entry = ttk.Entry(row,width=11)
        entry.pack(side="left")
        keys = list(self.parameters)
        def entries():
            for i,key in enumerate(keys):
                prop = meta.get(key, {})
                name = self.controls[key].label if key in self.controls else prop.get("label", labels.get(key,key))
                values = (name,number(self.parameters[key]),prop.get("unit","mm"),
                          "拖动预览" if key in self.controls else "实体重建")
                if tree.exists(str(i)):
                    tree.item(str(i),values=values)
                else:
                    tree.insert("", "end", iid=str(i), values=values)
        def select(_event=None):
            if tree.selection():
                key = keys[int(tree.selection()[0])]
                entry.delete(0,"end")
                entry.insert(0,number(self.parameters[key]))
                prop = meta.get(key,{})
                info.set(str(prop.get("evidence") or
                         (self.controls[key].description if key in self.controls else "")))
        def apply(_event=None):
            if not tree.selection():
                return
            key = keys[int(tree.selection()[0])]
            c = self.controls.get(key)
            try:
                v = float(entry.get())
                if not math.isfinite(v) or (c and not c.minimum<=v<=c.maximum):
                    raise ValueError()
            except ValueError:
                info.set(f"请输入 {number(c.minimum)}–{number(c.maximum)} {c.unit}。" if c
                         else "请输入有限数值。")
                return
            self._apply({key:v})
            self._sync_widgets()
            entries()
            select()
        ttk.Button(row,text="应用尺寸",command=apply).pack(side="left",padx=5)
        ttk.Button(row,text="完成",command=win.destroy).pack(side="right")
        tree.bind("<<TreeviewSelect>>", select)
        tree.bind("<Double-1>",lambda e: (entry.focus_set(),entry.selection_range(0,"end")))
        entry.bind("<Return>",apply)
        entries()
        if keys:
            tree.selection_set("0")
            select()
