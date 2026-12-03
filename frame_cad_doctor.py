"""Exercise the local CAD installation with a temporary STEP and a drawing."""
from pathlib import Path
import sys
import tempfile


def check_geometry(folder):
    import FreeCAD
    import Part

    path = folder / "probe.step"
    Part.makeBox(3, 4, 5).exportStep(str(path))
    body = Part.read(str(path))
    if not body.isValid() or len(body.Solids) != 1 or abs(body.Volume - 60) > 1.e-6:
        raise RuntimeError("STEP 几何回读与 3 × 4 × 5 mm 的测试立方体不符。")
    print("[OK] FreeCAD " + ".".join(FreeCAD.Version()[:3]) + "，STEP 重新打开后体积为 60 mm³。")


def check_drawing(folder):
    from scipy.spatial import cKDTree
    from PIL import Image
    from frame_sheet_preview import prepare_preview
    import ezdxf

    path = folder / "probe.dxf"
    doc = ezdxf.new("R2010")
    doc.units = 4
    doc.modelspace().add_circle((0, 0), 10)
    doc.saveas(path)
    tree = cKDTree([(0., 0.), (10., 0.)])
    if tree.query([9., 0.])[0] != 1.:
        raise RuntimeError("局部几何查询失败。")
    sheets, _ = prepare_preview(path, folder / "previews")
    with Image.open(next(iter(sheets.values()))) as image:
        lo, hi = image.convert("L").getextrema()
        if lo == hi:
            raise ValueError("原图渲染为空白。")
        print(f"[OK] DXF 图元、scipy 和二维渲染，图幅 {image.width} × {image.height}。")


def main():
    print(f"FreeCAD Python: {sys.executable}", flush=True)
    sys.path.insert(0, str(Path(__file__).resolve().parent / "desktop" / "ezdxf-1.4.4.zip"))
    from dwg_import import _converters
    errors = []
    with tempfile.TemporaryDirectory(prefix="frame-cad-check-") as temp:
        folder = Path(temp)
        for name, probe in (("三维建模", check_geometry), ("二维读图", check_drawing)):
            try:
                probe(folder)
            except Exception as exc:
                errors.append(name)
                print(f"[FAIL] {name}：{type(exc).__name__}: {exc}")
    try:
        from frame_view import _import_error
        import tkinter
        window = tkinter.Tk()
        window.withdraw()
        window.destroy()
        if _import_error:
            raise ImportError(_import_error)
        print("[OK] Tk 窗口和 VTK/OpenGL 模块可加载。")
    except Exception as exc:
        errors.append("桌面预览")
        print(f"[FAIL] 桌面预览：{exc}")
    converters = list(_converters())
    if converters:
        for name, path in converters:
            print(f"[DWG] 检测到 {name}：{path}")
    else:
        print("[DWG] 未发现转换器。可以直接导入 ASCII DXF，或安装 ODA File Converter 后导入 DWG。")
    print("在线建模连接请在工作台的“连接设置”中测试。")
    return int(bool(errors))


if __name__ == "__main__":
    if len(sys.argv) == 2:
        from contextlib import redirect_stdout
        with Path(sys.argv[1]).open("w", encoding="utf-8") as report, redirect_stdout(report):
            status = main()
    else:
        status = main()
    raise SystemExit(status)
