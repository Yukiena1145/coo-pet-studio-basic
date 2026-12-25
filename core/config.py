"""配置：三类模型各配各的，互相不干扰。

  image   生图 / 改图      出母版、重画单个部件
  vision  视觉理解          看原图写提示词、检查拆出来的层对不对
  chat    对话 / 文本       把用户口语要求整理成专业提示词、生成表情指令

三类可以指向不同服务，也可以填同一个中转站的不同模型。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
PROJECTS = ROOT / "projects"

ROLE_LABELS = {
    "image": "生图模型",
    "vision": "视觉模型",
    "chat": "对话模型",
}

DEFAULTS: dict[str, Any] = {
    "network": {"proxy_url": ""},
    "providers": {
        "image": {"base_url": "", "api_key": "", "model": "", "timeout": 300},
        "vision": {"base_url": "", "api_key": "", "model": "", "timeout": 180},
        "chat": {"base_url": "", "api_key": "", "model": "", "timeout": 180},
    },
    "split": {
        "comfy": "http://127.0.0.1:8188",
        "output_dir": "",          # 留空 = 用工作区里的 ComfyUI/output
        "resolution": 640,          # 768/16 质量更高，640/12 更适合先快速确认结构
        "steps": 12, "depth": 256,
        "lama": False,
        "quant": "nf4",
    },
    # 中转站通常会限流。默认逐张生成，用户仍可在界面中主动提高并发。
    "master": {"candidates": 3, "workers": 1, "retries": 1, "size": "1024x1536"},
    "expr": {"mode": "deform", "items": []},
    "install": {
        "target": "",
        "auto": False,
    },
    "pack": {"density": 3.2},
}


def _merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULTS))
    if CONFIG_PATH.is_file():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(saved, dict):
                # 旧版只有一个 api 字段：把它当成 image/vision/chat 的默认值迁过来
                legacy = saved.pop("api", None)
                cfg = _merge(cfg, saved)
                if isinstance(legacy, dict) and any(legacy.values()):
                    for role in ("image", "vision", "chat"):
                        for k in ("base_url", "api_key"):
                            if legacy.get(k) and not cfg["providers"][role].get(k):
                                cfg["providers"][role][k] = legacy[k]
                    if legacy.get("image_model") and not cfg["providers"]["image"]["model"]:
                        cfg["providers"]["image"]["model"] = legacy["image_model"]
                    if legacy.get("vision_model") and not cfg["providers"]["vision"]["model"]:
                        cfg["providers"]["vision"]["model"] = legacy["vision_model"]
        except Exception:
            pass
    return cfg


MASK_CHAR = "…"


def _is_masked(v: str) -> bool:
    """public() replaces the key with 'abcd…wxyz'; writing that back would destroy the real one."""
    return bool(v) and MASK_CHAR in v


def _scrub(patch: dict) -> dict:
    """Drop masked keys from an incoming patch so the stored key survives a round-trip."""
    out = json.loads(json.dumps(patch or {}))
    provs = out.get("providers")
    if isinstance(provs, dict):
        for role, p in provs.items():
            if not isinstance(p, dict):
                continue
            key = p.get("api_key")
            if isinstance(key, str) and (_is_masked(key) or key == "已配置"):
                p.pop("api_key", None)
    return out


def save(patch: dict[str, Any]) -> dict[str, Any]:
    cfg = _merge(load(), _scrub(patch))
    tmp = CONFIG_PATH.with_suffix(".new")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(CONFIG_PATH)
    return cfg


def role_cfg(role: str, cfg: dict | None = None) -> dict[str, Any]:
    cfg = cfg or load()
    p = (cfg.get("providers") or {}).get(role) or {}
    return {"base_url": (p.get("base_url") or "").strip(),
            "api_key": (p.get("api_key") or "").strip(),
            "model": (p.get("model") or "").strip(),
            "timeout": int(p.get("timeout") or 300)}


def ready(role: str, cfg: dict | None = None) -> bool:
    p = role_cfg(role, cfg)
    return bool(p["base_url"] and p["api_key"] and p["model"])


def public(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Never ship raw keys to the browser."""
    cfg = cfg or load()
    out = json.loads(json.dumps(cfg))
    out.setdefault("network", {}).setdefault("proxy_url", "")
    for role, p in (out.get("providers") or {}).items():
        key = p.get("api_key") or ""
        if key:
            p["api_key"] = "已配置"
            p["has_key"] = True
        else:
            p["has_key"] = False
        p["ready"] = bool(p.get("base_url") and p.get("has_key") and p.get("model"))
        p["label"] = ROLE_LABELS.get(role, role)
    return out


def project_dir(pid: str) -> Path:
    safe = "".join(c for c in (pid or "") if c.isalnum() or c in "-_")[:48]
    d = PROJECTS / (safe or "untitled")
    d.mkdir(parents=True, exist_ok=True)
    return d
