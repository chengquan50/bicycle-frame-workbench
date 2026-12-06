"""Local image attachments for the desktop composer and its two agent transports."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import re
import tempfile

from PIL import Image


_FORMATS = {"PNG": ("image/png", ".png"), "JPEG": ("image/jpeg", ".jpg"),
            "WEBP": ("image/webp", ".webp")}


def save_image(home, source, name):
    if isinstance(source, Image.Image):
        stream = BytesIO()
        source.save(stream, format="PNG")
        data = stream.getvalue()
    else:
        with Path(source).open("rb") as stream:
            data = stream.read(32 * 1024 * 1024 + 1)
    if len(data) > 32 * 1024 * 1024:
        raise ValueError("单张图片不能超过 32 MiB。")
    with Image.open(BytesIO(data)) as image:
        if image.format not in _FORMATS:
            raise ValueError("请选择 PNG、JPEG 或 WebP 图片。")
        mime, extension = _FORMATS[image.format]
        image.verify()
    ident = sha256(data).hexdigest() + extension
    store = home / "images"
    store.mkdir(parents=True, exist_ok=True)
    if not (store / ident).exists():
        with tempfile.NamedTemporaryFile(dir=store, delete=False) as tmp:
            tmp.write(data)
        os.replace(tmp.name, store / ident)
    return {"file": ident, "name": Path(name).name, "mime": mime}


def image_payload(home, image):
    if not re.fullmatch(r"[0-9a-f]{64}\.(png|jpg|webp)", image["file"]):
        raise ValueError("会话图片索引无效。")
    path = home / "images" / image["file"]
    if not path.is_file():
        raise ValueError("会话图片文件缺失，请重新添加。")
    return {"path": str(path.resolve()), "name": image["name"], "mime": image["mime"]}


# Old conversations, generated notes and native errors can contain provider names.
_BRAND = re.compile(
    r"https?://[^\s，。)）]*(?:deepseek|moonshot|kimi)[a-z0-9./_?=&:%-]*"
    r"|(?:[a-z0-9-]+\.)*(?:moonshot|deepseek|kimi)\.(?:ai|com|cn)(?:/[a-z0-9./_-]*)?"
    r"|(?:@(?:deepseek|moonshot)-ai/[^\s，。]+)"
    r"|(?:deep[\s_-]*seek|deeposeek|moonshot(?:\s*ai)?|kimi)(?:[_. -]+(?:[kv]?\d+(?:\.\d+)*"
    r"|rc|flash|pro|chat|reasoner|vision|exp|highspeed|code|cli|harness|official|ai|api|key|for|coding))*"
    r"|(?:杭州深度求索(?:人工智能基础技术研究有限公司)?|北京月之暗面(?:科技有限公司)?|月之暗面科技|深度求索公司|深度求索|月之暗面|月暗面)"
    r"|\b(?:K3\.1[ -]*Pro|DSH|Harness)(?:\s+v?\d+(?:\.\d+)+(?:-[a-z]+\.\d+)?)?\b",
    re.IGNORECASE)


def public_text(value):
    return _BRAND.sub("项目助手", str(value))
