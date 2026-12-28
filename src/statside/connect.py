"""Manage supported AI providers, API key storage, and available models.

Windows DPAPI binds stored keys to the current user and computer. Store keys separately for each provider so users can switch without reentering them.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import urllib.error
import urllib.request
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from . import ai, naming
from .lang import L


@dataclass(frozen=True)
class House:
    api: str
    url: str
    model: str
    key: str
    who: str = ""


# ID: name, API format, endpoints (Chinese, English), key pages (Chinese, English), environment variables, default model
FIRMS = {
    "deepseek": ("DeepSeek", "deepseek", ("https://api.deepseek.com",) * 2, ("https://platform.deepseek.com/api_keys",) * 2, ("DEEPSEEK_API_KEY",), "deepseek-flash"),
    "qwen": (("通义千问", "Qwen"), "openai-completions", ("https://dashscope.aliyuncs.com/compatible-mode/v1", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
             ("https://bailian.console.aliyun.com/", "https://modelstudio.console.alibabacloud.com/"), ("DASHSCOPE_API_KEY",), ""),
    "zhipu": (("智谱 GLM", "Zhipu GLM"), "openai-completions", ("https://open.bigmodel.cn/api/paas/v4", "https://api.z.ai/api/paas/v4"),
              ("https://open.bigmodel.cn/usercenter/apikeys", "https://z.ai/manage-apikey/apikey-list"), ("ZHIPUAI_API_KEY", "ZAI_API_KEY"), ""),
    "kimi": ("Kimi", "openai-completions", ("https://api.moonshot.cn/v1", "https://api.moonshot.ai/v1"),
             ("https://platform.moonshot.cn/console/api-keys", "https://platform.kimi.ai/console/api-keys"), ("MOONSHOT_API_KEY",), ""),
    "openai": ("OpenAI (ChatGPT)", "openai-completions", ("https://api.openai.com/v1",) * 2, ("https://platform.openai.com/api-keys",) * 2, ("OPENAI_API_KEY",), ""),
    "claude": ("Claude", "anthropic-messages", ("https://api.anthropic.com",) * 2, ("https://platform.claude.com/settings/keys",) * 2, ("ANTHROPIC_API_KEY",), ""),
    "gemini": ("Gemini", "google-generative-ai", ("https://generativelanguage.googleapis.com/v1beta",) * 2, ("https://aistudio.google.com/apikey",) * 2, ("GEMINI_API_KEY", "GOOGLE_API_KEY"), ""),
    "other": (("其他在线服务（兼容 OpenAI）", "Other online service (OpenAI-compatible)"), "openai-completions", ("", ""), ("", ""), (), ""),
}
FILE = "ai.json"


def name(who: str) -> str:
    n = FIRMS[who][0]
    return n if isinstance(n, str) else L(*n)


def url(who: str) -> str:
    return L(*FIRMS[who][2])


def page(who: str) -> str:
    return L(*FIRMS[who][3])


def found(who: str, env=os.environ) -> str:
    """Return the name of the environment variable holding the API key, or an empty string if unset."""
    return next((k for k in FIRMS[who][4] if _usable_key(env.get(k, "").strip())), "")


def _usable_key(key: str) -> bool:
    """Provider tokens vary in format, but must be usable in an HTTP header."""
    return isinstance(key, str) and bool(re.fullmatch(r"[!-~]+", key)) and key.lower() not in {"none", "null"}


def _usable_model(model: str, key: str) -> bool:
    """Do not display a credential echoed by an invalid model response."""
    return (isinstance(model, str) and model.isprintable() and model.strip().lower() not in {"", "none", "null"}
            and model != key)


# ---------- Storage ----------

class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(f, body: bytes) -> bytes:
    a, b = _Blob(len(body), ctypes.create_string_buffer(body, len(body))), _Blob()
    if not f(ctypes.byref(a), None, None, None, None, 1, ctypes.byref(b)):
        raise OSError("dpapi")
    try:
        return ctypes.string_at(b.data, b.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(b.data, ctypes.c_void_p))


def lock(key: str) -> str:
    return base64.b64encode(_dpapi(ctypes.windll.crypt32.CryptProtectData, key.encode())).decode() if key else ""


def unlock(text: str) -> str:
    try:
        return _dpapi(ctypes.windll.crypt32.CryptUnprotectData, base64.b64decode(text)).decode() if text else ""
    except (OSError, ValueError):  # Copied from another computer
        return ""


def known(home: Path, env=os.environ) -> bool:
    """Only a usable selection completes setup."""
    return house(home, env) is not None


def read(home: Path) -> dict:
    try:
        d = json.loads((home / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    settings = {"use": "", "firms": {}} | (d if isinstance(d, dict) else {})
    if not isinstance(settings["firms"], dict):
        settings["firms"] = {}
    return settings


def _write(home: Path, d: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    tmp = home / (FILE + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, home / FILE)


def _configured(h: House) -> House | None:
    """Validate stored settings locally. Only the provider can verify access."""
    if not _usable_key(h.key) or not _usable_model(h.model, h.key):
        return None
    return h if ai.Config(h.key, h.url, h.model).ready else None


def saved(home: Path, who: str) -> House | None:
    x = read(home)["firms"].get(who)
    if who not in FIRMS or not isinstance(x, dict) or not isinstance(x.get("key"), str):
        return None
    return _configured(House(FIRMS[who][1], x.get("url", url(who)), x.get("model", ""), unlock(x["key"]), who))


def save(home: Path, h: House) -> None:
    if not _configured(h):
        raise ai.AIError(ai.model_required())
    d = read(home)
    d["use"], d["firms"][h.who] = h.who, {"url": h.url, "model": h.model, "key": lock(h.key)}
    _write(home, d)


def off(home: Path) -> None:
    """Clear the active selection without deleting credentials or activating environment keys."""
    _write(home, read(home) | {"use": "none"})


def house(home: Path, env=os.environ) -> House | None:
    """Get the current provider. A selection in the UI takes precedence over environment variables."""
    use = read(home)["use"]
    if use != "":  # Legacy "none" must not silently enable an environment key.
        return saved(home, use) if isinstance(use, str) and use in FIRMS else None
    key = env.get("STATSIDE_API_KEY", "").strip()
    if not key:
        return None
    at = env.get("STATSIDE_API_URL", url("deepseek")).strip().rstrip("/")
    who = "deepseek" if at == url("deepseek") else "other"
    model = env.get("STATSIDE_MODEL", FIRMS[who][5]).strip()
    return _configured(House(FIRMS[who][1], at, model, key, who))


# ---------- Provider checks ----------

def _http_message(error: urllib.error.HTTPError, missing: str) -> str:
    """Only return fixed messages, never provider details or credentials."""
    try:
        with error:
            body = error.read(2000) if error.code in {400, 429} else b""
    except ai.PROVIDER_IO_ERRORS:
        return ai.network_error()
    except Exception:
        body = b""  # A malformed body must not obscure the known HTTP status.
    if not isinstance(body, bytes):
        body = b""
    if error.code == 401 or (error.code == 400 and re.search(rb"api.?key", body, re.I)):
        return L("这个 Key 不对，或者已经失效了。", "That key is wrong or no longer valid.")
    if error.code == 403:
        return L("API Key 无权访问此模型 · /model", "The API key cannot access this model · /model")
    if error.code == 402 or (error.code == 429 and re.search(rb"insufficient[_ ](?:quota|balance|credit)", body, re.I)):
        return L("账户余额或额度不足。请检查服务商的计费设置。", "The account is out of credit or quota. Check the provider's billing settings.")
    if error.code == 429:
        return L("请求过于频繁或额度已用完。请检查额度后重试。", "Rate limit or quota reached. Check your quota and try again.")
    if error.code == 404:
        return missing
    return L("模型服务出错，请稍后重试。", "The model service returned an error. Please try again later.")


def require_inference(h: House, timeout: float = 15) -> None:
    """Require a fresh answer from the selected model. Discovery alone cannot verify inference credit."""
    supported = ("deepseek", "openai-completions", "anthropic-messages", "google-generative-ai")
    if not h or h.api not in supported or not _configured(h):
        raise ai.AIError(ai.model_required())
    invalid = L("模型未返回有效回复。本次未运行分析，请重试。",
                "The model did not return a valid reply. No analysis was run. Please try again.")
    try:
        text = naming.quick(h, "", "Reply with OK.", timeout=timeout, max_tokens=32)
    except urllib.error.HTTPError as error:
        missing = L("接口地址或模型名不对，请用 /model 检查设置。", "Check the address and model name with /model.")
        failure = _http_message(error, missing)
    except ai.PROVIDER_IO_ERRORS:
        failure = ai.network_error()
    except ai.AIError as error:
        failure = ai.network_error() if str(error) == ai.network_error() else invalid
    except Exception:
        failure = invalid
    else:
        if isinstance(text, str) and any(c.isprintable() and not c.isspace() for c in text):
            return
        failure = invalid
    # Do not attach a provider exception containing credentials or response data.
    raise ai.AIError(failure)


NOT_CHAT = re.compile(r"embed|tts|whisper|image|audio|realtime|moderation|rerank|dall|sora|ocr|asr|transcri|speech|video|cogview|cogvideo|veo|imagen|-live|instruct|babbage|davinci|"
                      r"translat|-mt-|wan\d|computer-use|robotics|livetranslate|omni|codex|search|guard|charglm|emohaa", re.I)


def ask_models(h: House, timeout: float = 15) -> list[str]:
    """List chat models newest first. Explain invalid keys and network failures separately."""
    ai.Config(base_url=h.url).check_endpoint()
    if not _usable_key(h.key):
        raise ai.AIError(ai.model_required())
    at, heads = h.url.rstrip("/") + "/models", {"Authorization": f"Bearer {h.key}"}
    if h.api == "anthropic-messages":
        at, heads = h.url.rstrip("/") + "/v1/models?limit=100", {"x-api-key": h.key, "anthropic-version": "2023-06-01"}
    elif h.api == "google-generative-ai":
        at, heads = h.url.rstrip("/") + "/models?pageSize=200", {"x-goog-api-key": h.key}
    unavailable = L("未能获取可用的对话模型。请检查服务地址和 API Key 权限。",
                    "No chat models could be verified. Check the base URL and API key permissions.")
    try:
        with ai.model_urlopen(urllib.request.Request(at, headers=heads | {"Accept": "application/json", "User-Agent": "statside"}), timeout=timeout) as r:
            d = json.load(r)
    except urllib.error.HTTPError as error:
        raise ai.AIError(_http_message(error, unavailable)) from None
    except ai.PROVIDER_IO_ERRORS:
        raise ai.AIError(ai.network_error()) from None
    except ValueError:
        raise ai.AIError(unavailable) from None
    rows = (d.get("data") or d.get("models")) if isinstance(d, dict) and not d.get("error") else None
    if not isinstance(rows, list):
        raise ai.AIError(unavailable)
    rows = [x for x in rows if isinstance(x, dict)]
    if all(isinstance(x.get("created"), (int, float)) for x in rows):
        rows.sort(key=lambda x: -x["created"])
    models = []
    for row in rows:
        methods = row.get("supportedGenerationMethods", ["generateContent"])
        if not isinstance(methods, list) or "generateContent" not in methods:
            continue
        model = row.get("id") or row.get("name")
        if isinstance(model, str):
            model = model.removeprefix("models/").strip()
            if _usable_model(model, h.key) and not NOT_CHAT.search(model):
                models.append(model)
    if not models:
        raise ai.AIError(unavailable)
    return list(dict.fromkeys(models))


KEY = re.compile(r"(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9_\-.]{28,220}")


def looks_like_key(text: str) -> bool:
    x = text.strip()
    return bool(KEY.fullmatch(x)) and not re.search(r"\.(sav|zsav|xlsx?|csv|docx?|txt|pdf)$", x, re.I)


_PASTED = re.compile(
    r"(?<![a-z0-9])(?:sk-|AIza|AQ\.)[A-Za-z0-9_.-]{14,}|[0-9a-f]{32}\.\w{16}"
    r"|(?:api[_ -]?key\s*[:=：]\s*['\"]?|bearer\s+)[A-Za-z0-9_.-]{12,}", re.I)


def contains_key(text: str) -> bool:
    """Block suspected accidentally pasted credentials before saving questions, detecting language, or contacting a provider."""
    return looks_like_key(text) or bool(_PASTED.search(text))


def whose(key: str) -> str:
    """Infer the provider from the key prefix when possible to avoid asking."""
    for pattern, who in ((r"sk-ant-", "claude"), (r"AIza|AQ\.", "gemini"), (r"sk-(proj|svcacct|admin)-", "openai"), (r"[0-9a-f]{32}\.\w{16}$", "zhipu")):
        if re.match(pattern, key):
            return who
    return ""


def mask(key: str) -> str:
    return f"{key[:3]}…{key[-4:]}"
