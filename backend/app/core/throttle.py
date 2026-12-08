"""网盘防风控限速工具：带随机抖动的温和延时与限流错误检测。

约定：
- 本地盘默认延迟为 0ms，完全零开销；
- 开启「网盘模式」后自动填入温和的单文件操作间隔与扫描目录间隔，
  并在延时中加入 ±20% 随机抖动，避免固定频率请求被网盘挂载端（Alist / CD2 / rclone）判定为脚本突发；
- 遇到 429 / 限流 / 繁忙类错误时自动加倍退避。
"""

from __future__ import annotations

import random
import time
from typing import Any

_RATE_LIMIT_HINTS = (
    "429",
    "too many requests",
    "rate limit",
    "ratelimit",
    "throttl",
    "resource temporarily unavailable",
    "device or resource busy",
    "限流",
    "过于频繁",
)


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def item_delay_ms(settings: dict[str, Any] | None) -> int:
    values = settings or {}
    return _clamp_int(values.get("execution.item_delay_ms"), 0, 0, 10000)


def scan_dir_delay_ms(settings: dict[str, Any] | None) -> int:
    values = settings or {}
    return _clamp_int(values.get("execution.scan_dir_delay_ms"), 0, 0, 5000)


def scraper_write_delay_ms(settings: dict[str, Any] | None) -> int:
    """刮削写盘专属间隔（毫秒）；为 0 时由调用方回退到 execution.item_delay_ms。"""
    values = settings or {}
    return _clamp_int(values.get("scraper.write_delay_ms"), 0, 0, 10000)


def scraper_write_concurrency(settings: dict[str, Any] | None) -> int:
    """刮削全局写盘并发上限（默认 1，严格串行，范围 1~8）。"""
    values = settings or {}
    return _clamp_int(values.get("scraper.write_concurrency"), 1, 1, 8)


def sleep_jitter_ms(delay_ms: int, jitter_ratio: float = 0.2) -> float:
    """按毫秒延时并带 ±20% 随机抖动；delay_ms <= 0 时不等待，返回实际等待秒数。"""
    if delay_ms <= 0:
        return 0.0
    factor = random.uniform(max(0.1, 1.0 - jitter_ratio), 1.0 + jitter_ratio)
    seconds = (delay_ms / 1000.0) * factor
    time.sleep(seconds)
    return seconds


def is_rate_limit_error(message: str) -> bool:
    text = str(message or "").lower()
    return any(hint in text for hint in _RATE_LIMIT_HINTS)
