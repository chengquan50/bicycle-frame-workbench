import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dwg_import import _converters, convert_drawing


class OdaConverter(unittest.TestCase):
    def test_one_file_unicode_and_atomic_failure(self):
        dxf = b"  0\r\nSECTION\r\n  2\r\nENTITIES\r\n  0\r\nENDSEC\r\n  0\r\nEOF\r\n"
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            src = folder / "车架 甲.dwg"
            src.write_bytes(b"source")
            (folder / "旁边另一份.dwg").write_bytes(b"other")
            target = folder / "drawing.dxf"
            exe = folder / "ODAFileConverter.exe"
            exe.touch()
            with patch.dict(os.environ, {"ODA_FILE_CONVERTER": str(exe)}):
                self.assertIn(("ODA File Converter", exe), list(_converters()))
            def converter(command, **kwargs):
                tool, inputs, outputs, version, fmt, recurse, audit, mask = command
                self.assertEqual((tool, version, fmt, recurse, audit, mask),
                                 (exe, "ACAD2018", "DXF", "0", "0", "input.dwg"))
                self.assertEqual([p.name for p in inputs.iterdir()], ["input.dwg"])
                self.assertEqual((inputs / mask).read_bytes(), b"source")
                (outputs / "input.dxf").write_bytes(dxf)
                return subprocess.CompletedProcess(command, 0)
            with patch("dwg_import._converters", return_value=[("ODA File Converter", exe)]):
                with patch("dwg_import.subprocess.run", side_effect=converter):
                    self.assertEqual(convert_drawing(src, target), "ODA File Converter")
                with patch("dwg_import.subprocess.run", return_value=subprocess.CompletedProcess([], 1)):
                    with self.assertRaises(RuntimeError):
                        convert_drawing(src, target)
                self.assertEqual(target.read_bytes(), dxf)


if __name__ == "__main__":
    unittest.main()
