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

from . import ai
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
    "other": (("其他，或者这台电脑上的模型", "Another service, or a model on this computer"), "openai-completions", ("", ""), ("", ""), (), ""),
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
    return next((k for k in FIRMS[who][4] if env.get(k)), "")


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
    """Check whether the user has made a choice, including opting out for now. Otherwise, walk them through setup."""
    return (home / FILE).exists() or bool(env.get("STATSIDE_API_KEY"))


def read(home: Path) -> dict:
    try:
        d = json.loads((home / FILE).read_text(encoding="utf-8"))
        return {"use": "", "firms": {}} | (d if isinstance(d, dict) else {})
    except (OSError, ValueError):
        return {"use": "", "firms": {}}


def _write(home: Path, d: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    tmp = home / (FILE + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, home / FILE)


def saved(home: Path, who: str) -> House | None:
    x = read(home)["firms"].get(who)
    if not x:
        return None
    key = unlock(x.get("key", ""))
    h = House(FIRMS[who][1], x.get("url") or url(who), x.get("model", ""), key, who)
    return h if key or ai.Config("", h.url).local else None


def save(home: Path, h: House) -> None:
    d = read(home)
    d["use"], d["firms"][h.who] = h.who, {"url": h.url, "model": h.model, "key": lock(h.key)}
    _write(home, d)


def off(home: Path) -> None:
    """Disable AI for now and retain saved keys."""
    _write(home, read(home) | {"use": "none"})


def house(home: Path, env=os.environ) -> House | None:
    """Get the current provider. A selection in the UI takes precedence over environment variables."""
    use = read(home)["use"]
    if use in FIRMS:
        return saved(home, use)
    if use != "none" and env.get("STATSIDE_API_KEY"):
        at = env.get("STATSIDE_API_URL") or url("deepseek")
        mine = at == url("deepseek")
        return House("deepseek" if mine else "openai-completions", at, env.get("STATSIDE_MODEL") or FIRMS["deepseek"][5], env["STATSIDE_API_KEY"], "deepseek" if mine else "other")
    return None


# ---------- List provider models and verify the key ----------

NOT_CHAT = re.compile(r"embed|tts|whisper|image|audio|realtime|moderation|rerank|dall|sora|ocr|asr|transcri|speech|video|cogview|cogvideo|veo|imagen|-live|instruct|babbage|davinci|"
                      r"translat|-mt-|wan\d|computer-use|robotics|livetranslate|omni|codex|search|guard|charglm|emohaa", re.I)


def ask_models(h: House, timeout: float = 15) -> list[str]:
    """List chat models newest first. Explain invalid keys and network failures separately."""
    ai.Config(h.key, h.url, "x").check()
    at, heads = h.url.rstrip("/") + "/models", {"Authorization": f"Bearer {h.key}"} if h.key else {}
    if h.api == "anthropic-messages":
        at, heads = h.url.rstrip("/") + "/v1/models?limit=100", {"x-api-key": h.key, "anthropic-version": "2023-06-01"}
    elif h.api == "google-generative-ai":
        at, heads = h.url.rstrip("/") + "/models?pageSize=200", {"x-goog-api-key": h.key}
    try:
        with ai.model_urlopen(urllib.request.Request(at, headers=heads | {"Accept": "application/json", "User-Agent": "statside"}), timeout=timeout) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read(2000).decode("utf-8", "replace")
        if e.code in {401, 403} or (e.code == 400 and re.search(r"api.?key", body, re.I)):
            raise ai.AIError(L("这个 Key 不对，或者已经失效了。", "That key is wrong or no longer valid.")) from None
        if e.code == 402:
            raise ai.AIError(L("Key 是对的，但账户里没有余额，要先去那家网站充值。", "The key is fine, but the account has no credit. Top it up on the provider's website.")) from None
        if e.code == 404:  # Some providers do not list models, so users must enter the model name.
            return []
        raise ai.AIError(L(f"那一家的服务出错了（{e.code}），过一会儿再试。", f"The service returned an error ({e.code}). Try again in a while.")) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ai.AIError(L("连不上那一家的服务，看看网络。有的在国内要特殊网络才能连。", "I cannot reach the service. Check your network.")) from None
    except ValueError:
        return []
    rows = d.get("data") or d.get("models") or [] if isinstance(d, dict) else []
    rows = [x for x in rows if isinstance(x, dict) and "generateContent" in x.get("supportedGenerationMethods", ["generateContent"])]
    if all(isinstance(x.get("created"), (int, float)) for x in rows):
        rows.sort(key=lambda x: -x["created"])
    names = [str(x.get("id") or x.get("name") or "").removeprefix("models/") for x in rows]
    return [n for n in dict.fromkeys(names) if n and not NOT_CHAT.search(n)]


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
