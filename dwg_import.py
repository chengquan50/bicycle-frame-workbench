"""Read a DWG with an installed CAD converter and preserve the original drawing."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def dxf_geometry_fingerprint(path):
    """Identify matching ASCII DXF geometry across repeated exports of one DWG.

    Hash model space, all block definitions, layer/style tables, drawing units,
    datum and identity. Proprietary display caches and edit timers may vary on
    export. A binary or structurally unrecognized file gets no match.
    """
    selected = {b'TABLES', b'BLOCKS', b'ENTITIES'}
    fields = {b'$INSUNITS', b'$INSBASE', b'$MEASUREMENT', b'$FINGERPRINTGUID'}
    found = set()
    section = obj = subclass = header_field = b''
    refs = None
    reading_section = False
    saw_eof = False
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        if stream.read(18).startswith(b'AutoCAD Binary DXF'):
            return ''
        stream.seek(0)
        while True:
            group, line = stream.readline(), stream.readline()
            if not group or not line:
                break
            code, value = group.strip(), line.rstrip(b'\r\n')
            if code == b'0':
                obj, subclass = value, b''
                if value == b'SECTION':
                    reading_section = True
                    continue
                if value == b'ENDSEC':
                    section = b''
                    continue
                if value == b'EOF':
                    saw_eof = True
                    break
            if reading_section:
                if code != b'2':
                    return ''
                section, reading_section = value, False
                found.add(section)
            if section == b'HEADER':
                if code == b'9':
                    header_field = value
                if header_field not in fields:
                    continue
            elif section not in selected:
                continue
            if code == b'100':
                subclass = value
            if code == b'310' and subclass == b'AcDbEntity' and obj in (
                    b'ARC_DIMENSION', b'ACAD_TABLE', b'MULTILEADER'):
                # Autodesk stores a regenerated display cache above the actual
                # subclass data. The dimension/leader/table definition follows.
                continue
            if obj == b'BLOCK_RECORD' and code == b'102' and value == b'{BLKREFS':
                refs = []
            elif refs is not None and code == b'331':
                refs.append(value)
                continue
            elif refs is not None and code == b'102' and value == b'}':
                # This reverse index is an unordered set of INSERT handles.
                for ref in sorted(refs):
                    h.update(b'331\n' + ref + b'\n')
                refs = None
            h.update(code + b'\n' + value + b'\n')
    if not saw_eof or not (selected | {b'HEADER'}).issubset(found):
        return ''
    return 'dxf-geometry-v1-' + h.hexdigest()


def _converters():
    seen = set()
    for variable, tool in (("CREO_DWG_CONVERTER", "Creo RealDWG"),
                           ("LIBREDWG_DWG2DXF", "GNU LibreDWG"),
                           ("ODA_FILE_CONVERTER", "ODA File Converter")):
        if os.environ.get(variable):
            path = Path(os.environ[variable].strip('"'))
            if path.is_file():
                seen.add(str(path).casefold())
                yield tool, path

    libre = shutil.which("dwg2dxf")
    if libre and libre.casefold() not in seen:
        yield "GNU LibreDWG", Path(libre)

    oda = shutil.which("ODAFileConverter")
    if oda and oda.casefold() not in seen:
        seen.add(oda.casefold())
        yield "ODA File Converter", Path(oda)
    for location in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(location)
        if base:
            folder = Path(base) / "Programs" if location == "LOCALAPPDATA" else Path(base)
            for path in sorted((folder / "ODA").glob("ODAFileConverter*/ODAFileConverter.exe"), reverse=True):
                if path.is_file() and str(path).casefold() not in seen:
                    seen.add(str(path).casefold())
                    yield "ODA File Converter", path

    bases = [Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "PTC",
             Path("D:/PTC"), Path("C:/PTC")]
    for base in bases:
        for path in sorted(base.glob("Creo */Common Files/applications/REALDWG/pro_dwgconv.exe"), reverse=True):
            if str(path).casefold() not in seen:
                yield "Creo RealDWG", path


def _looks_like_dxf(path):
    if not path.is_file() or path.stat().st_size < 32:
        return False
    with path.open("rb") as stream:
        first = stream.read(4096)
        if first.startswith(b"AutoCAD Binary DXF\r\n\x1a\x00"):
            return True
        stream.seek(-min(1024, path.stat().st_size), os.SEEK_END)
        tail = stream.read()
    return b"SECTION" in first and tail.rstrip().endswith(b"EOF")


def _ascii_from_binary(source, destination):
    # Re-encode the tag stream, preserving handles, block records and dimension
    # witnesses; rebuilding a document could regenerate proprietary entities.
    bundle=str(Path(__file__).resolve().parent / "desktop" / "ezdxf-1.4.4.zip")
    if bundle not in sys.path:
        sys.path.insert(0,bundle)
    from ezdxf.lldxf.tagger import binary_tags_loader
    from ezdxf.lldxf.tagwriter import TagWriter
    from ezdxf.lldxf.validator import binary_dxf_info
    data=source.read_bytes()
    info=binary_dxf_info(data)
    encoding="utf-8" if info.version>="AC1021" else info.encoding
    with destination.open("w",encoding=encoding,errors="surrogateescape",newline="\n") as stream:
        writer=TagWriter(stream,dxfversion=info.version)
        for tag in binary_tags_loader(data):
            writer.write_tag(tag)
    if not _looks_like_dxf(destination):
        raise ValueError("二进制 DXF 未能转换为完整的工作副本。")


def convert_drawing(source, destination):
    """Convert a single DWG/DXF atomically. Return the converter name."""
    src, dst = Path(source).resolve(strict=True), Path(destination).resolve()
    kind = src.suffix.lower()
    if kind not in (".dwg", ".dxf") or dst.suffix.lower() != ".dxf":
        raise ValueError("输入应为 DWG 或 DXF，输出应为 DXF。")
    if src == dst:
        if kind == ".dxf" and _looks_like_dxf(src):
            return "DXF"
        raise ValueError("输入文件与输出文件不能相同。")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cad-reader-", dir=dst.parent) as temp:
        output = Path(temp) / "output.dxf"
        if kind == ".dxf":
            if not _looks_like_dxf(src):
                raise ValueError("DXF 文件缺少有效的文件头或结束标志。")
            with src.open("rb") as stream:
                binary=stream.read(22)==b"AutoCAD Binary DXF\r\n\x1a\x00"
            if binary:
                _ascii_from_binary(src,output)
            else:
                shutil.copyfile(src, output)
            os.replace(output, dst)
            return "ezdxf (binary to ASCII)" if binary else "DXF"
        errors = []
        for name, exe in _converters():
            candidate = output
            if name == "Creo RealDWG":
                args = [exe, src, output, "ACAD2018", "DXF"]
            elif name == "ODA File Converter":
                # ODA converts directories. Give it just this input so siblings
                # and filenames with wildcard characters never affect conversion.
                input_dir = Path(temp) / "oda-in"
                output_dir = Path(temp) / "oda-out"
                input_dir.mkdir(exist_ok=True)
                output_dir.mkdir(exist_ok=True)
                local = input_dir / "input.dwg"
                if not local.exists():
                    shutil.copyfile(src, local)
                candidate = output_dir / "input.dxf"
                args = [exe, input_dir, output_dir, "ACAD2018", "DXF", "0", "0", local.name]
            else:
                args = [exe, "-o", output, src]
            try:
                result = subprocess.run(args, cwd=temp, capture_output=True, timeout=180,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if result.returncode == 0 and _looks_like_dxf(candidate):
                    os.replace(candidate, dst)
                    return name
                errors.append(f"{name} 返回 {result.returncode}，未生成完整 DXF。")
            except (OSError, subprocess.TimeoutExpired) as error:
                errors.append(f"{name}: {error}")
            candidate.unlink(missing_ok=True)
    if errors:
        try:
            free = shutil.disk_usage(dst.parent).free
            errors.append(f"DXF 临时转换目标 {dst.anchor or dst.parent} 剩余 {free / (1024**2):.1f} MiB；"
                          "转换可能需要比输入 DWG 更大的空间。")
        except OSError:
            pass
        raise RuntimeError("\n".join(errors))
    raise RuntimeError("未找到 DWG 转换器。可以直接导入 ASCII DXF；使用 DWG 时，可安装 ODA File Converter"
                       "（自定义位置可设置 ODA_FILE_CONVERTER），将 dwg2dxf 加入 PATH，"
                       "或将 CREO_DWG_CONVERTER 指向本机的 pro_dwgconv.exe。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="将工程图转换为 DXF")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    opts = parser.parse_args()
    print(convert_drawing(opts.source, opts.destination))
