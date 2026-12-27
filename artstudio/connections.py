"""Custom connections: the user's own AI endpoints, cloud or local, beside the built-in ComfyUI and Codex.

A connection is a small record in ``studio.config.json`` (never a key):

    {"id": "api-my-server", "name": "...", "type": "openai_image", "enabled": true, "base_url": "...", "model": "...",
     "key_env": "MY_KEY" | "", "options": {...type specific...}}

The API key is stored apart (``artstudio.secrets``) or read from the environment variable named in ``key_env``.
Image connections become providers (``providers/custom.py``) and appear everywhere a generator can be chosen; text
connections can write action prompts. Everything is explicit: a connection is only used when a person or a route in
AI flow picks it, and it counts against the generation budget and the daily limit like any other generator.
"""
from __future__ import annotations

import json
import os
import re

from . import secrets
from .config import save_config_tree
from .settings import check_url
from .util import StudioError, check_id, new_id, slug

F_MODEL = {"key": "model", "label": "Model", "label_zh": "模型", "type": "model"}


def _opt(key, label, zh, type_="str", default=None, help_="", help_zh="", choices=None, adv=False):
    return {"key": key, "label": label, "label_zh": zh, "type": type_, "default": default, "help": help_, "help_zh": help_zh,
            **({"choices": choices} if choices else {}), "advanced": adv}


TYPES: dict[str, dict] = {
    "openai_image": {
        "name": "OpenAI-compatible images", "name_zh": "OpenAI 兼容图像接口", "role": "image", "key": "optional",
        "hint": "Any service or local server with /v1/images/generations (OpenAI, gateways, LocalAI …).",
        "hint_zh": "任何提供 /v1/images/generations 的服务或本地服务器（OpenAI、各类中转网关、LocalAI 等）。",
        "base_url": "https://api.openai.com/v1", "model_required": True,
        "options": [
            _opt("size", "Image size", "图像尺寸", default="1024x1024", help_="As the service writes it, e.g. 1024x1024 or auto.", help_zh="按服务要求填写，如 1024x1024 或 auto。"),
            _opt("edits", "Can edit images (/images/edits)", "支持改图（/images/edits）", "bool", True,
                 "Needed to keep a character identical and for AI remix.", "保持角色一致、AI 改图都需要它。"),
            _opt("extra", "Extra request fields (JSON)", "额外请求字段（JSON）", "json", {},
                 'Merged into every request, e.g. {"background":"transparent"}.', '合并进每次请求，例如 {"background":"transparent"}。', adv=True)]},
    "gemini_image": {
        "name": "Google Gemini images", "name_zh": "Google Gemini 图像", "role": "image", "key": "required",
        "hint": "Gemini models that return images (generateContent). Takes reference images.",
        "hint_zh": "能返回图片的 Gemini 模型（generateContent），支持参考图。",
        "base_url": "https://generativelanguage.googleapis.com/v1beta", "model_required": True,
        "options": [_opt("extra", "Extra request fields (JSON)", "额外请求字段（JSON）", "json", {}, adv=True)]},
    "a1111": {
        "name": "Stable Diffusion WebUI / Forge", "name_zh": "Stable Diffusion WebUI / Forge", "role": "image", "key": "none",
        "hint": "A local WebUI started with --api.", "hint_zh": "用 --api 参数启动的本地 WebUI。",
        "base_url": "http://127.0.0.1:7860", "model_required": False,
        "options": [
            _opt("steps", "Steps", "步数", "int", 24), _opt("cfg_scale", "CFG", "CFG", "float", 6.5),
            _opt("sampler_name", "Sampler", "采样器", default=""), _opt("width", "Width", "宽", "int", 1024), _opt("height", "Height", "高", "int", 1024),
            _opt("denoise", "Redraw strength", "重绘幅度", "float", 0.6),
            _opt("extra", "Extra request fields (JSON)", "额外请求字段（JSON）", "json", {}, adv=True)]},
    "comfyui": {
        "name": "Another ComfyUI server", "name_zh": "另一台 ComfyUI", "role": "image", "key": "optional",
        "hint": "For example a desktop with a stronger GPU. Uses the studio's workflow templates.",
        "hint_zh": "例如显卡更强的另一台电脑。使用工作室的工作流模板。",
        "base_url": "http://127.0.0.1:8188", "model_required": False, "options": []},
    "http_json": {
        "name": "Custom HTTP endpoint", "name_zh": "自定义 HTTP 接口", "role": "image", "key": "optional",
        "hint": "Your own service: you write the request body and say where the image is in the answer.",
        "hint_zh": "你自己的服务：自行编写请求内容，并指明图片在返回结果中的位置。",
        "base_url": "http://127.0.0.1:9000/generate", "model_required": False,
        "options": [
            _opt("body", "Request body (JSON)", "请求内容（JSON）", "json", {"prompt": "{{prompt}}", "negative_prompt": "{{negative}}", "seed": "{{seed}}"},
                 "Placeholders: {{prompt}} {{negative}} {{seed}} {{width}} {{height}} {{model}} {{strength}} {{image}} (base64) {{image_url}} (data URL).",
                 "可用占位符：{{prompt}} {{negative}} {{seed}} {{width}} {{height}} {{model}} {{strength}} {{image}}（base64）{{image_url}}（data URL）。"),
            _opt("image_path", "Image in the answer", "图片在返回中的位置", default="image",
                 help_="Dotted path, e.g. data.0.b64_json. The value may be base64, a data URL or a link. Leave empty if the answer IS the image.",
                 help_zh="用点号写路径，如 data.0.b64_json；值可以是 base64、data URL 或链接。若返回本身就是图片则留空。"),
            _opt("width", "Width", "宽", "int", 1024), _opt("height", "Height", "高", "int", 1024),
            _opt("takes_image", "Accepts a reference image", "接受参考图", "bool", False),
            _opt("auth_header", "Key header", "密钥请求头", default="Authorization", adv=True),
            _opt("auth_prefix", "Key prefix", "密钥前缀", default="Bearer ", adv=True),
            _opt("poll_url", "Result address for queued jobs", "排队任务的结果地址", default="",
                 help_="For services that answer with a job id: an address containing {{id}}.", help_zh="若服务先返回任务编号：填写含 {{id}} 的查询地址。", adv=True),
            _opt("id_path", "Job id in the answer", "任务编号的位置", default="id", adv=True),
            _opt("status_path", "Status in the result", "状态字段的位置", default="status", adv=True),
            _opt("done", "Finished states", "表示完成的状态", default="succeeded,completed,done,success", adv=True),
            _opt("failed", "Failed states", "表示失败的状态", default="failed,error,cancelled,canceled", adv=True)]},
    "openai_chat": {
        "name": "OpenAI-compatible text (prompt writer)", "name_zh": "OpenAI 兼容文本接口（写提示词）", "role": "text", "key": "optional",
        "hint": "Writes action prompts: OpenAI-style chat services, Ollama, LM Studio, vLLM …",
        "hint_zh": "用来编写动作提示词：OpenAI 风格的对话服务、Ollama、LM Studio、vLLM 等。",
        "base_url": "http://127.0.0.1:11434/v1", "model_required": True,
        "options": [
            _opt("vision", "Model can see images", "模型能看图", "bool", True,
                 "On: the reference image is sent. Off: only the character description is.", "开启：会发送参考图；关闭：只发送角色描述。"),
            _opt("temperature", "Temperature", "随机度", "float", 0.4),
            _opt("extra", "Extra request fields (JSON)", "额外请求字段（JSON）", "json", {}, adv=True)]},
}


def describe_types() -> list[dict]:
    return [{"id": k, **v} for k, v in TYPES.items()]


def secret_name(cid: str) -> str:
    return f"connection:{cid}"


def key_for(c: dict) -> str:
    if c.get("key_env"):
        return os.environ.get(c["key_env"], "")
    return secrets.get_secret(secret_name(c["id"]))


def public(c: dict) -> dict:
    """The record for the UI: says whether a key is there, never what it is."""
    env = c.get("key_env") or ""
    return {**c, "key_set": bool(key_for(c)), "key_hint": (env if env else secrets.hint(secret_name(c["id"]))),
            "role": TYPES[c["type"]]["role"]}


def _coerce(spec: dict, v):
    t, name = spec["type"], spec["label"]
    if v is None or v == "":
        return spec["default"] if spec["default"] is not None or t != "str" else ""
    try:
        if t == "int":
            return int(v)
        if t == "float":
            return float(v)
    except (TypeError, ValueError):
        raise StudioError(f"{name} must be a number", code="bad_setting") from None
    if t == "bool":
        return bool(v)
    if t == "json":
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError as e:
                raise StudioError(f"{name} is not valid JSON: {e}", code="bad_setting") from None
        if not isinstance(v, dict):
            raise StudioError(f"{name} must be a JSON object", code="bad_setting")
        return v
    return str(v)[:2000]


def normalize(raw: dict) -> dict:
    t = raw.get("type")
    if t not in TYPES:
        raise StudioError(f"Unknown connection type {t}", code="bad_request")
    spec = TYPES[t]
    name = str(raw.get("name") or "").strip()[:60]
    if not name:
        raise StudioError("Give the connection a name", code="bad_setting")
    url = check_url(str(raw.get("base_url") or spec["base_url"]))
    model = str(raw.get("model") or "").strip()[:200]
    if spec["model_required"] and not model:
        raise StudioError("Enter the model name", code="bad_setting")
    key_env = str(raw.get("key_env") or "").strip()
    if key_env and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key_env):
        raise StudioError("The variable name may only contain letters, digits and _ (enter the name, not the key)", code="bad_setting")
    opts = raw.get("options") or {}
    known = {o["key"] for o in spec["options"]}
    if set(opts) - known:
        raise StudioError(f"Unknown options {sorted(set(opts) - known)}", code="bad_setting")
    out = {"id": raw.get("id") or "api-" + slug(name)[:24].strip("-") + "-" + new_id()[:4], "name": name, "type": t,
           "enabled": bool(raw.get("enabled", True)), "base_url": url, "model": model, "key_env": key_env,
           "timeout_s": max(5, min(3600, int(raw.get("timeout_s") or 300))),
           "options": {o["key"]: _coerce(o, opts.get(o["key"])) for o in spec["options"]}}
    check_id(out["id"], "connection id")
    if t == "http_json" and out["options"]["poll_url"]:
        check_url(out["options"]["poll_url"].replace("{{id}}", "x"), "Result address")
        if "{{id}}" not in out["options"]["poll_url"]:
            raise StudioError("The result address must contain {{id}}", code="bad_setting")
    return out


def load(cfg) -> list[dict]:
    """Valid connections from the config; a hand-edited broken entry is skipped, not fatal."""
    out = []
    for c in cfg.connections or []:
        try:
            if isinstance(c, dict) and c.get("id"):
                out.append(normalize(c))
        except (StudioError, ValueError, TypeError):
            continue
    return out


def _store(studio, lst: list[dict]) -> None:
    save_config_tree({"connections": lst}, studio.config_path)
    studio.cfg.connections = lst
    studio.reload_providers()


def save(studio, raw: dict, key: str | None = None) -> dict:
    """Create or update. key: None = keep, "" = remove, text = store."""
    c = normalize(raw)
    lst = load(studio.cfg)
    old = next((x for x in lst if x["id"] == c["id"]), None)
    if raw.get("id") and not old:
        raise StudioError("Unknown connection", code="bad_request")
    if old and key is None and not c["key_env"] and old["base_url"].split("/")[2] != c["base_url"].split("/")[2] \
            and secrets.get_secret(secret_name(c["id"])):
        raise StudioError("The server changed: enter the API key again (a stored key is never sent to a new server)", code="key_again")
    if key is not None:
        secrets.set_secret(secret_name(c["id"]), key)
    _store(studio, [c if x["id"] == c["id"] else x for x in lst] if old else [*lst, c])
    return public(c)


def delete(studio, cid: str) -> dict:
    lst = load(studio.cfg)
    if not any(x["id"] == cid for x in lst):
        raise StudioError("Unknown connection", code="bad_request")
    secrets.set_secret(secret_name(cid), "")
    _store(studio, [x for x in lst if x["id"] != cid])
    return {"deleted": cid}


def test(studio, raw: dict | None = None, cid: str | None = None, key: str | None = None) -> dict:
    """Reach the server and list its models (no image is generated, nothing is charged)."""
    from .providers.custom import probe
    c = normalize(raw) if raw else next((x for x in load(studio.cfg) if x["id"] == cid), None)
    if not c:
        raise StudioError("Unknown connection", code="bad_request")
    if key is None and raw and raw.get("id"):       # editing: use the stored key only for the server it was entered for
        old = next((x for x in load(studio.cfg) if x["id"] == raw["id"]), None)
        same = old and old["base_url"].split("/")[2] == c["base_url"].split("/")[2]
        key = key_for(c) if same or c["key_env"] else ""
    return probe(c, key if key is not None else key_for(c))
