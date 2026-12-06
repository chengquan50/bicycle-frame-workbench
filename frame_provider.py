"""Resolve a local workbench runtime and the current user's DeepSeek credential."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


DEFAULT_REFERENCE = Path(__file__).resolve().parent
ORIGIN = "https://api.deepseek.com"
KIMI_ORIGIN = "https://api.moonshot.cn"
_ENTROPY = b"UniversalModelWorkbenchV5.APIKey"


class ProviderError(ValueError):
    """A message safe to show in the workbench."""


@dataclass(frozen=True)
class Provider:
    reference_dir: Path
    model: str
    timeout: int
    credential_source: str
    api_key: str = field(repr=False)
    engine: str = "deepseek"
    @property
    def origin_url(self):
        return KIMI_ORIGIN if self.engine == "kimi" else ORIGIN

    @property
    def base_url(self):
        return self.origin_url + ("/v1" if self.engine == "kimi" else "/anthropic")

    @property
    def messages_url(self):
        return self.base_url

    @property
    def chat_url(self):
        return self.origin_url + ("/v1/chat/completions" if self.engine == "kimi" else "/chat/completions")

    @property
    def key_source(self):
        return self.credential_source


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _unprotect(blob):
    if os.name != "nt":
        raise ProviderError("已保存的密钥需在保存它的 Windows 用户下读取。")
    if not blob:
        raise ProviderError("参考项目的加密密钥文件为空。")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    unprotect = crypt32.CryptUnprotectData
    unprotect.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    unprotect.restype = wintypes.BOOL
    release = kernel.LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    source = ctypes.create_string_buffer(blob)
    entropy = ctypes.create_string_buffer(_ENTROPY)
    encrypted = _Blob(len(blob), ctypes.addressof(source))
    salt = _Blob(len(_ENTROPY), ctypes.addressof(entropy))
    clear = _Blob()
    if not unprotect(ctypes.byref(encrypted), None, ctypes.byref(salt), None, None,
                     1, ctypes.byref(clear)):  # CRYPTPROTECT_UI_FORBIDDEN
        raise ProviderError("当前 Windows 用户无法解密参考项目的密钥。可在连接设置中填写本次运行使用的密钥。")
    try:
        return ctypes.string_at(clear.data, clear.size).decode("utf-8").strip()
    except UnicodeError:
        raise ProviderError("参考项目的密钥编码无效。") from None
    finally:
        ctypes.memset(clear.data, 0, clear.size)
        release(clear.data)


def _require_official_endpoint(raw):
    try:
        uri = urlsplit(raw)
        allowed = (uri.scheme == "https" and uri.hostname == "api.deepseek.com"
                   and uri.port in (None, 443) and uri.username is None and uri.password is None
                   and not uri.query and not uri.fragment
                   and uri.path.rstrip("/") in ("", "/anthropic", "/v1", "/chat/completions", "/v1/chat/completions"))
    except (ValueError, TypeError, AttributeError):
        allowed = False
    if not allowed:
        raise ProviderError("参考项目的 API 地址与 DeepSeek 官方服务不匹配，请核对连接设置。")


def load_provider(settings, key=""):
    """Resolve the workbench choice and return a short-lived provider in memory."""
    ref = Path(settings.get("reference_dir") or DEFAULT_REFERENCE).expanduser()
    engine = settings.get("engine", "deepseek")
    if engine not in ("deepseek", "kimi"):
        raise ProviderError("请选择有效的助手线路。")
    config_path = ref / "assistant_settings.json"
    config = {}
    try:
        if engine == "deepseek" and config_path.is_file():
            config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        raise ProviderError("无法读取参考项目的 assistant_settings.json。") from None
    if not isinstance(config, dict):
        raise ProviderError("参考项目的助手配置格式无效。")
    _require_official_endpoint(config.get("BaseUrl", ORIGIN))
    # Older workspaces kept a model for their separate API chat tab.
    # A selected reference supplies the model for its official Harness.
    model = "kimi-k3.1-pro" if engine == "kimi" else config.get("Model", settings.get("model") or "deepseek-flash")
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", model):
        raise ProviderError("参考项目或工作台中的模型名称无效。")
    timeout = config.get("TimeoutSeconds", 90)
    if type(timeout) is not int or not 5 <= timeout <= 300:
        raise ProviderError("参考项目的 API 超时应为 5 至 300 秒。")

    token = key.strip()
    source = "本次输入"
    if not token:
        path = ref / ("kimi_key.dpapi" if engine == "kimi" else "assistant_key.dpapi")
        variable = "MOONSHOT_API_KEY" if engine == "kimi" else "DEEPSEEK_API_KEY"
        try:
            if path.is_file():
                token = _unprotect(path.read_bytes())
                source = "参考项目 Windows 密钥"
            else:
                token = os.environ.get(variable, "").strip()
                source = "当前用户环境变量"
        except OSError:
            raise ProviderError("无法读取参考项目的加密密钥文件。") from None
    if not token:
        raise ProviderError("请在连接设置填写当前线路的访问密钥。")
    if not token.isascii() or any(ord(char) < 33 or ord(char) > 126 for char in token):
        raise ProviderError("API 密钥格式无效，请检查输入。")
    return Provider(ref, model, timeout, source, token, engine)
