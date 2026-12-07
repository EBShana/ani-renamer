"""技术标签与发布组的启发式提取。"""

from __future__ import annotations

import re

from .lexicon import TECH_VERSION_RE

BRACKET_RE = re.compile(r"\[([^\[\]]+)\]")

_RESOLUTION_RE = re.compile(r"(?i)(2160p|1080p|720p|576p|480p|476p|4k|8k|(?<![0-9])([0-9]{3,4})x([0-9]{3,4})(?![0-9]))")
_CODEC_RE = re.compile(r"(?i)(x265|x264|h\.?265|h\.?264|hevc|avc|av1|vp9)")
_SOURCE_RE = re.compile(
    r"(?i)(uhdbdrip|uhdbd|blu-?ray|bdremux|bdrip|web-?dl|web-?rip|web|hdtv|dvdrip|dvd|bd)"
)
_AUDIO_RE = re.compile(r"(?i)(truehd|dts-?hd|flac|eac3|ac3|aac|opus|alac|mp3)")
_BITDEPTH_RE = re.compile(r"(?i)(ma10p|10-?bit|12-?bit|8-?bit)")
_HDR_RE = re.compile(r"(?i)(hdr10\+|hdr10|hdr|sdr|dolby.?vision|dovi)")
_SUB_RE = re.compile(r"(?i)\b(chs|cht|gb|big5|jpn|eng|jpsc|jptc|sc|tc)\b")
_KNOWN_EDITION_RE = re.compile(
    r"(?i)[\(\[（【]\s*(on\s*air|video|tv\s*ver\.?|bd\s*ver\.?|director'?s?\s*cut|extended(?:\s*cut)?"
    r"|uncensored|theatrical|imax|final\s*cut|4k\s*remastered|remastered)\s*[\)\]）】]"
)
_CUSTOM_VER_RE = re.compile(
    r"(?i)[\(\[（【]\s*([A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff\s._-]{1,36}?)(?:\s*|\.)ver\.?\s*[\)\]）】]"
)

# 用于判断方括号内容是否“整段都是技术标签”
# 合集区间（01-13 / 41-50）、连载状态（Fin / Complete / 完结 / 全集）也算标签，
# 这样 [BD 01-13 Fin]、[41-50] 这类整段是发布信息的方括号会整体丢弃，不混进作品名。
_TAG_TOKEN_RE = re.compile(
    r"(?i)(2160p|1080p|720p|576p|480p|476p|4k|8k"
    r"|x265|x264|h\.?265|h\.?264|hevc|avc|av1|vp9"
    r"|uhdbdrip|uhdbd|uhd|blu-?ray|bdremux|bdrip|web-?dl|web-?rip|web|hdtv|dvdrip|dvd|bd"
    r"|remastered|remaster|repack|proper|uncensored"
    r"|(?:truehd|dts-?hd|flac|eac3|ac3|aac|opus|alac|mp3)(?:x\d+)?"
    r"|ma10p|hi10p|hi422p|hi444pp|10-?bit|12-?bit|8-?bit"
    r"|hdr10\+|hdr10|hdr|sdr|dovi"
    r"|mp4|mkv|avi|ts|m2ts|flv|wmv|rmvb|mov"
    r"|chs|cht|gb|big5|jpn|eng|jpsc|jptc|sc|tc|multi|dub|sub"
    r"|简繁外挂|简繁内挂|简繁内封|简繁内嵌|外挂|内挂|内封|内嵌|双语|简体|繁体|简繁|国日|粤日|国语|日语|无损"
    r"|ver(?:sion)?\.?"
    r"|[0-9]{3,4}x[0-9]{3,4}"
    r"|(?:19|20)\d{2}-\d{2}-\d{2}"
    r"|(?<![A-Za-z0-9])[0-9]{1,3}\s*[-~～]\s*[0-9]{1,3}(?![0-9])"
    r"|\bfin\b|\bcomplete\b|完结|全集|合集|全\s*[0-9]{1,3}\s*[话話集])"
)
_TAG_SEP_RE = re.compile(r"[\s_.,+\-\[\]()（）【】/|]+")

PLATFORM_NAMES = {
    "baha",
    "b-global",
    "bglobal",
    "bilibili",
    "abema",
    "crunchyroll",
    "cr",
    "netflix",
    "amazon",
    "iqiyi",
    "viu",
    "hulu",
    "disney",
    "at-x",
    "atx",
    "youtube",
    "tv",
    "web",
    "tvri",
}


def _normalize_codec(raw: str) -> str:
    key = raw.lower().replace(".", "").replace("-", "")
    if key in ("x265", "h265", "hevc"):
        return "HEVC"
    if key in ("x264", "h264", "avc"):
        return "AVC"
    return key.upper()


def _normalize_bit_depth(raw: str) -> str:
    digits = re.sub(r"(?i)[^0-9]", "", raw)
    return f"{digits}bit" if digits else ""


def extract_edition(name: str) -> str:
    """提取版本/剪辑版标记（如 On Air / Video / Director's Cut / Toho Champion Festival Ver）。"""
    text = str(name or "")
    # 优先匹配自定义带 .Ver 结尾的非技术标签（如 [Toho Champion Festival.Ver]）
    for match in _CUSTOM_VER_RE.finditer(text):
        inner = match.group(1).strip(" ._")
        if not inner or is_tag_content(inner):
            continue
        return f"{re.sub(r'[._]+', ' ', inner).strip()} Ver"
    if match := _KNOWN_EDITION_RE.search(text):
        raw = re.sub(r"\s+", " ", match.group(1)).strip(" .")
        lowered = raw.lower()
        canonical = {
            "on air": "On Air",
            "video": "Video",
            "tv ver": "TV Ver",
            "bd ver": "BD Ver",
            "uncensored": "Uncensored",
            "theatrical": "Theatrical",
            "imax": "IMAX",
            "final cut": "Final Cut",
            "extended": "Extended",
            "extended cut": "Extended Cut",
            "remastered": "Remastered",
            "4k remastered": "4K Remastered",
        }
        return canonical.get(lowered, raw)
    return ""


def extract_tech(name: str) -> dict[str, str]:
    tech: dict[str, str] = {}
    if m := _RESOLUTION_RE.search(name):
        value = m.group(1).lower()
        if "x" in value:
            # 1920x1080 这种写法统一按高度折算成 1080p
            value = f"{m.group(3)}p"
        tech["resolution"] = "2160p" if value in ("4k", "8k") else value
    if m := _CODEC_RE.search(name):
        tech["codec"] = _normalize_codec(m.group(1))
    if m := _SOURCE_RE.search(name):
        tech["source"] = m.group(1).upper().replace("BDRIP", "BDRip").replace("WEBRIP", "WEBRip")
    if m := _AUDIO_RE.search(name):
        tech["audio"] = m.group(1).upper()
    if m := _BITDEPTH_RE.search(name):
        tech["bit_depth"] = _normalize_bit_depth(m.group(1))
    if m := _HDR_RE.search(name):
        tech["hdr"] = m.group(1).upper()
    if m := TECH_VERSION_RE.search(name):
        tech["version"] = m.group(1)
    if m := _SUB_RE.search(name):
        tech["sub_lang"] = m.group(1).upper()
    edition = extract_edition(name)
    if edition:
        tech["edition"] = edition
    return tech


def is_tag_content(content: str) -> bool:
    remainder = _TAG_TOKEN_RE.sub("", content)
    remainder = _TAG_SEP_RE.sub("", remainder)
    return remainder == ""


def extract_group(name: str) -> str | None:
    """取第一个“像发布组”的方括号内容。"""
    for match in BRACKET_RE.finditer(name):
        content = match.group(1).strip()
        if not content:
            continue
        if content.lower() in PLATFORM_NAMES:
            continue
        if is_tag_content(content):
            continue
        if not re.search(r"[A-Za-z]", content):
            continue
        return content
    return None


def extract_year(name: str) -> int | None:
    """取年份；1920x1080 / 2048x… 这类分辨率数字不算年份。"""
    for match in re.finditer(r"(?<![0-9])(19|20)(\d{2})(?![0-9])", name):
        tail = name[match.end() : match.end() + 2]
        if re.match(r"[xX]\d", tail) or re.match(r"[pP]", tail):
            continue
        year = int(f"{match.group(1)}{match.group(2)}")
        if 1900 <= year <= 2100:
            return year
    return None
