import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from frame_chat_media import image_payload, public_text, save_image
from frame_mcp import advertised_schema
from frame_provider import load_provider


class AssistantRoutes(unittest.TestCase):
    def test_each_route_uses_its_own_credential_and_official_host(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "MOONSHOT_API_KEY": "example-b", "DEEPSEEK_API_KEY": "example-a"}):
            a = load_provider({"reference_dir": folder})
            b = load_provider({"reference_dir": folder, "engine": "kimi"})
            self.assertEqual((a.api_key, a.base_url), ("example-a", "https://api.deepseek.com/anthropic"))
            self.assertEqual((b.api_key, b.model, b.base_url),
                             ("example-b", "kimi-k3.1-pro", "https://api.moonshot.cn/v1"))
            self.assertEqual(load_provider({"reference_dir": folder, "engine": "kimi"}, "temporary").api_key,
                             "temporary")

    def test_images_survive_source_changes_and_duplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "drawing.png"
            Image.new("RGB",(20,20),"purple").save(source)
            saved = save_image(root,source,source.name)
            self.assertEqual(save_image(root,source,source.name), saved)
            source.unlink()
            payload = image_payload(root,saved)
            with Image.open(payload["path"]) as actual:
                self.assertEqual(actual.getpixel((1,1)), (128,0,128))
            with self.assertRaises(ValueError):
                image_payload(root,{**saved,"file":"../drawing.png"})

    def test_history_and_endpoints_render_without_identity(self):
        for label in ("DeepSeek Harness 0.2.2-rc.3", "DeepSeek-V4.1-Flash-1017",
                      "kimi-k3.1-pro", "Moonshot AI", "api.moonshot.cn",
                      "https://api.deepseek.com/anthropic", "深度求索"):
            self.assertEqual(public_text(label), "项目助手")
        self.assertEqual(public_text("头管内径 34 mm"), "头管内径 34 mm")

    def test_kimi_tool_catalog_keeps_runtime_validation_intact(self):
        schema={"type":"object","anyOf":[{"required":["proposal"]}],"properties":{}}
        fn={"name":"submit_frame_plan","parameters":schema}
        with patch.dict(os.environ,FRAME_MCP_SCHEMA="kimi"):
            actual=advertised_schema(fn)
            self.assertEqual(actual,{"type":"object","properties":{}})
        self.assertIn("anyOf",schema)


if __name__ == "__main__":
    unittest.main()
