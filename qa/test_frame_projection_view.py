"""A local projection overlay must show both differences and belong to the selected drawing."""
import hashlib
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest

from PIL import Image, ImageColor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from frame_app import DrawingView, Workbench, write
from frame_projection_view import (MODEL_ONLY, SOURCE_ONLY, PROBE, OVERLAY_FILENAME, SHEET_TITLE,
                                   bound_projection, projection_caption, render_projection_overlay)


def example():
    return {"status":"review","view":"side_xz","tolerance_mm":0.6,
            "plot":{"source":[{"points":[[-35,-9],[25,-9],[25,19]]}],
                    "model":[{"part":"Tube","points":[[-35,-9],[25,-9],[34,16]]}],
                    "differences":[{"direction":"source_only","points":[[25,-3],[25,19]]},
                                   {"direction":"model_only","points":[[28,-2],[34,16]]}]},
            "findings":[{"direction":"source_only","location_xz_mm":[25,14],
                         "source_refs":[{"handle":"B4","occurrence":2}],"reason":"侧视图可见缺段。"},
                        {"direction":"model_only","location_xz_mm":[34,16],"parts":["Tube"]}],
            "physical_markers":[{"id":"drill-D","label":"安装孔","status":"missing",
                                 "location_xz_mm":[10,-3],"view":"auxiliary","reason":"孔轴仍有材料。"}],
            "coverage":{"source_edges":3,"model_edges":2}}


class ProjectionViewTests(unittest.TestCase):
    def test_both_error_directions_plotted_and_identified(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/OVERLAY_FILENAME
            review=example()
            sha=render_projection_overlay(review,path)
            self.assertEqual(sha,hashlib.sha256(path.read_bytes()).hexdigest())
            with Image.open(path) as image:
                # Only count plot-body strokes, independently of the coloured legend.
                colors={rgb for _,rgb in image.crop((105,172,1945,1200)).getcolors(100000)}
                for c in (SOURCE_ONLY,MODEL_ONLY,PROBE):
                    self.assertIn(ImageColor.getrgb(c),colors)
            caption=projection_caption(review)
            for needle in ("1. 原图边未重合","2. STEP 边未重合","B4@2","Tube","P1 安装孔","孔轴仍有材料"):
                self.assertIn(needle,caption)
            self.assertIsNone(render_projection_overlay({**review,"status":"unregistered"},path))

    def test_signed_image_and_sheet_switch(self):
        window=tk.Tk()
        window.withdraw()
        try:
            with tempfile.TemporaryDirectory() as temp:
                folder=Path(temp)
                app=Workbench.__new__(Workbench)
                app.active="drawing"
                app.unknown={"drawing":{"path":"drawing.dxf"}}
                app.request=app.new_readout_stamp=app.projection_sheet=None
                app.sheets={}
                app.params=ttk.Treeview(window)
                app.projection_btn=ttk.Button(window)
                pane=tk.Frame(window)
                pane.pack()
                app.notes_box=tk.Text(pane)
                app.notes_box.pack()
                app.sheet=ttk.Combobox(window)
                app.drawing=DrawingView(window)
                app.dxf_btn=ttk.Button(window)
                app.decoded_path=lambda:None
                app.current_result=lambda:folder
                ids={"source_sha256":"a"*64,"plan_sha256":"b"*64,"step_sha256":"c"*64}
                chat={"id":"current","drawing_agent":"deepseek"}
                write(folder/"validation.json",{"drawing_plan":{"source_sha256":ids["source_sha256"],
                      "model_decision":{"plan_sha256":ids["plan_sha256"],"topology_reasoning":"参考轮廓"}},
                      "independent_step_check":{"step_sha256":ids["step_sha256"]}})
                path=folder/OVERLAY_FILENAME
                review=example()
                review["overlay_sha256"]=render_projection_overlay(review,path)
                del review["plot"]
                write(folder/"detail_audit.json",{**ids,"projection_review":review})
                app.show_new_evidence(folder,chat)
                self.assertEqual(app.projection_sheet,(path,review["overlay_sha256"]))
                self.assertIn("STEP 回投核查",app.notes_box.get("1.0","end"))
                app.set_sheets({SHEET_TITLE:path})
                self.assertIsNotNone(app.drawing.source)
                path.write_bytes(b"another overlay")
                app.show_sheet()
                self.assertIsNone(app.drawing.source)
                self.assertIn("回投图已改变",app.drawing.notice)
                for key in ids:
                    write(folder/"detail_audit.json",{**ids,key:"f"*64,"projection_review":review})
                    app.new_readout_stamp=None
                    app.show_new_evidence(folder,chat)
                    self.assertIsNone(app.projection_sheet)
                write(folder/"detail_audit.json",ids)
                app.new_readout_stamp=None
                app.show_new_evidence(folder,chat)
                self.assertIsNone(app.projection_sheet)
        finally:
            for callback in window.tk.splitlist(window.tk.call("after","info")):
                window.tk.call("after","cancel",callback)
            window.destroy()

    def test_sidecar_cannot_hide_valid_official_result_with_an_unrelated_or_wrong_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            ids={"source_sha256":"a"*64,"plan_sha256":"b"*64,"step_sha256":"c"*64}
            path=folder/OVERLAY_FILENAME
            sha=render_projection_overlay(example(),path)
            accepted={"status":"matched","overlay_sha256":sha}
            historical={**ids,"projection_review":accepted}
            sidecar={**ids,"projection_review":{"status":"review","overlay_sha256":sha}}
            for bad in ({**sidecar,"step_sha256":"d"*64},
                        {**sidecar,"projection_review":{"overlay_sha256":"d"*64}}):
                write(folder/"projection_review.json",bad)
                self.assertEqual(bound_projection(folder,ids,historical),(accepted,(path,sha)))
            write(folder/"projection_review.json",sidecar)
            self.assertEqual(bound_projection(folder,ids,historical),(sidecar["projection_review"],(path,sha)))
            archive=folder/"agent_audits"/(sha+".png")
            archive.parent.mkdir()
            path.rename(archive)
            path.write_bytes(b"later overlay")
            write(folder/"projection_review.json",{**sidecar,"step_sha256":"d"*64})
            self.assertEqual(bound_projection(folder,ids,historical),(accepted,(archive,sha)))
