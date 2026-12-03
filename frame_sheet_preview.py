"""Create a zoomable, offline preview from the actual drawing selected in the workbench."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from dwg_import import convert_drawing


def _digest(source):
    with source.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _cache_result(folder, source, checksum):
    try:
        manifest = json.loads((folder / "preview.json").read_bytes())
        if manifest["source_sha256"] != checksum:
            return None
        sheets = {name: folder / file for name, file in manifest["sheets"].items()}
        decoded = source if source.suffix.lower() == ".dxf" else folder / "drawing.dxf"
        if sheets and decoded.is_file() and all(p.is_file() for p in sheets.values()):
            return sheets, decoded
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return None


def prepare_preview(source, cache, expected_sha=None):
    """Convert DWG once; publish complete previews by source content, independent of any 3D result."""
    source = Path(source).resolve(strict=True)
    checksum = _digest(source)
    if expected_sha and expected_sha != checksum:
        raise ValueError("原图内容与导入记录不一致，请重新导入图纸。")
    folder = Path(cache) / "v2" / checksum
    existing = _cache_result(folder, source, checksum)
    if existing:
        return existing
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temporary:
        stage = Path(temporary)
        drawing = source
        if source.suffix.lower() == ".dwg":
            drawing = stage / "drawing.dxf"
            convert_drawing(source, drawing)
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")
        proc = subprocess.run([str(python), str(Path(__file__).resolve()), str(drawing), str(stage)],
                              capture_output=True, timeout=300, encoding="utf-8", errors="replace",
                              env={**os.environ, "PYTHONUTF8":"1", "MPLBACKEND":"Agg",
                                   "MPLCONFIGDIR":str(Path(cache) / "matplotlib")},
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode:
            lines = proc.stderr.strip().splitlines()
            raise ValueError(lines[-1][:300] if lines else "读取或绘制 DXF 时出错。")
        sheets = json.loads(proc.stdout)
        if _digest(source) != checksum:
            raise ValueError("生成预览时源文件已改变，请重新导入图纸。")
        for file in stage.iterdir():
            file.replace(folder / file.name)
        manifest = stage / "preview.json"
        manifest.write_text(json.dumps({"source_sha256":checksum, "sheets":sheets},
                                       ensure_ascii=False), encoding="utf-8")
        manifest.replace(folder / manifest.name)
    result = _cache_result(folder, source, checksum)
    if not result:
        raise OSError("二维预览缓存未完整写入。")
    return result


def render(drawing, stage):
    # Ship the pure-Python MIT distribution with the workbench. FreeCAD supplies its numeric,
    # font and plotting dependencies. Keep rendering out of Tk's process and UI thread.
    bundle = Path(__file__).resolve().parent / "desktop" / "ezdxf-1.4.4.zip"
    sys.path.insert(0, str(bundle))
    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from ezdxf.fonts import fonts
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from PIL import Image

    doc = ezdxf.readfile(drawing)
    ctx = RenderContext(doc)
    if Path("C:/Windows/Fonts/msyh.ttc").is_file():
        for name in ctx.fonts:
            ctx.fonts[name] = fonts.FontFace(filename="msyh.ttc", family="Microsoft YaHei")
        # Old drawings specify SHX fonts inside individual text runs. Those fonts often
        # lack Chinese glyphs even when the enclosing text style has a CJK font.
        inline_font = re.compile(r"\\[fF][^|;{}]+(?=[|;])")
        cjk = re.compile(r"[\u3400-\u9fff]")
        for entity in doc.entitydb.values():
            if entity.is_alive and entity.dxftype()=="MTEXT":
                raw = entity.text
                if cjk.search(raw):
                    raw = inline_font.sub(lambda _: r"\fMicrosoft YaHei", raw)
                # YaHei lacks both drafting symbols. Keep the original Unicode code
                # points and select Windows' symbol face only for these two glyphs.
                entity.text = re.sub("[∅⌀]", lambda m: r"{\fSegoe UI Symbol;" + m[0] + "}", raw)
    config = Configuration(color_policy=ColorPolicy.BLACK,
                           background_policy=BackgroundPolicy.WHITE, min_lineweight=.8)
    sheets = {}
    for layout in sorted(doc.layouts, key=lambda lay: not lay.is_modelspace):
        if not len(layout) or (not layout.is_modelspace and
                all(e.dxftype()=="VIEWPORT" and e.dxf.get("id",0)==1 for e in layout)):
            continue
        figure = Figure(dpi=144, facecolor="white")
        canvas = FigureCanvasAgg(figure)
        axes = figure.add_axes((0, 0, 1, 1))
        backend = MatplotlibBackend(axes, adjust_figure=False)
        Frontend(ctx, backend, config=config).draw_layout(layout)
        x0, y0, x1, y1 = axes.dataLim.extents
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            continue
        w, h = x1-x0, y1-y0
        pad = max(w, h, 1e-6)*.012
        ratio = (w+2*pad)/(h+2*pad)
        longest = 5100
        width, height = ((longest, max(1, round(longest/ratio))) if ratio>=1
                         else (max(1, round(longest*ratio)), longest))
        figure.set_size_inches(width/figure.dpi, height/figure.dpi)
        axes.set_xlim(x0-pad, x1+pad)
        axes.set_ylim(y0-pad, y1+pad)
        axes.set_aspect("equal", adjustable="box")
        axes.set_axis_off()
        canvas.draw()
        png = f"sheet-{len(sheets)+1}.png"
        Image.frombuffer("RGBA", canvas.get_width_height(), canvas.buffer_rgba(),
                         "raw", "RGBA", 0, 1).convert("L").save(stage/png)
        sheets["原图全图" if layout.is_modelspace else f"布局 · {layout.name}"] = png
        figure.clear()
    if not sheets:
        raise ValueError("DXF 的模型空间与图纸布局中没有可显示的工程图元。")
    return sheets


if __name__ == "__main__":
    print(json.dumps(render(Path(sys.argv[1]), Path(sys.argv[2])), ensure_ascii=False))
