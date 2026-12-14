"""Layer 2 SCAN 模型调用。"""

import logging
import os
from typing import Any

from shared.llm_client import ask_llm, get_base_url


class L2ModelUnavailable(RuntimeError):
    pass


def _l2_timeout_seconds() -> float:
    """L2 需要生成严格结构，允许比其他层更长的响应时间。"""
    raw = (os.getenv("L2_LLM_TIMEOUT_SECONDS") or "60").strip()
    try:
        timeout = float(raw)
    except ValueError as exc:
        raise ValueError("L2_LLM_TIMEOUT_SECONDS 必须是数字") from exc
    if not 1 <= timeout <= 300:
        raise ValueError("L2_LLM_TIMEOUT_SECONDS 必须在 1 到 300 秒之间")
    return timeout


def _scan_request_options() -> dict[str, Any]:
    """语义抽取不需要深度思考；仅向支持该扩展参数的百炼端点发送。"""
    options: dict[str, Any] = {
        "timeout": _l2_timeout_seconds(),
        "response_format": {"type": "json_object"},
    }
    if "aliyuncs.com" in get_base_url().casefold():
        options["extra_body"] = {"enable_thinking": False}
    return options


def ask_scan_model(prompt: str) -> str:
    try:
        return ask_llm(prompt, **_scan_request_options())
    except Exception as exc:
        logging.getLogger(__name__).error("L2.scan.api_request: %s", type(exc).__name__)
        raise L2ModelUnavailable("SCAN 访谈模型不可用") from exc
