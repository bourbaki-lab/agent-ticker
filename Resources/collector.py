#!/usr/bin/env python3
"""
AgentTicker Local Collector & Privacy-First Headline Summarizer.
Collects live status from Antigravity, Claude Code, Codex, local macOS system metrics,
and an optional custom push/webhook feed (~/.agent-ticker/custom.json), applies strict
secret/path redaction, and emits concise single-line news-ticker headlines.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HOME = Path.home()
STATE_DIR = HOME / ".agent-ticker"
CUSTOM_FEED_PATH = STATE_DIR / "custom.json"
APPROVALS_PATH = STATE_DIR / "approvals.json"
QUOTA_CACHE_PATH = STATE_DIR / "quota-cache.json"
CLAUDE_PASSIVE_QUOTA_PATH = STATE_DIR / "claude-quota.json"
AGY_QUOTA_TTL = 300.0
CLAUDE_QUOTA_TTL = 900.0
APPROVAL_HOOK_TTL = 1200.0
_HOOK_CMD_MARKER = "agent-ticker-approval-hook"
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

MAX_AGE_SECONDS = 6 * 3600
ACTIVE_WINDOW_SECONDS = 110
LONG_RUNNING_GRACE_SECONDS = 15 * 60
RECENT_DONE_SECONDS = 35 * 60
DONE_BLINK_SECONDS = 5 * 60
VALID_SOURCES = ("antigravity", "claude", "codex", "quota", "system", "custom")

# ---------- Bilingual Strings (EN / KO) ----------

_I18N: Dict[str, Dict[str, str]] = {
    "en": {
        "just_now": "just now",
        "min_ago": "{n}m ago",
        "hr_ago": "{n}h ago",
        "phase_edit": "Editing files",
        "phase_cmd": "Running command",
        "phase_read": "Analyzing code",
        "phase_web": "Web lookup",
        "phase_subagent": "Subagent",
        "phase_work": "Working",
        "phase_reason": "Reasoning",
        "phase_reply": "Wrapping up",
        "thinking": "Thinking",
        "running": "Running",
        "aborted": "Aborted",
        "approval_wait": "Approval needed",
        "plan_approval": "Plan approval",
        "question_wait": "Input needed",
        "done_report": "Done",
        "work_done": "Task completed",
        "work_progress": "In progress",
        "agy_fallback": "Agent session",
        "claude_fallback": "Claude session",
        "codex_fallback": "Codex session",
        "session_active": "Session #{n} active",
        "session_thinking": "Session #{n} reasoning",
        "session_approval": "Session #{n} awaiting approval",
        "session_done": "Session #{n} done",
        "session_idle": "Session #{n} idle",
        "claude_active": "Claude #{n} active",
        "claude_thinking": "Claude #{n} reasoning",
        "claude_approval": "Claude #{n} awaiting approval",
        "claude_done": "Claude #{n} done",
        "claude_idle": "Claude #{n} idle",
        "codex_active": "Codex worker #{n} active",
        "codex_thinking": "Codex worker #{n} reasoning",
        "codex_approval": "Codex worker #{n} awaiting approval",
        "codex_multi_active": "Codex {w} workers active",
        "codex_multi_thinking": "Codex {w} workers reasoning",
        "codex_multi_approval": "Codex {w} workers awaiting approval",
        "codex_aborted": "Codex worker #{n} aborted",
        "codex_done": "Codex worker #{n} done",
        "codex_idle": "Codex worker #{n} idle",
        "custom_meta": "Custom feed",
        "custom_blind": "Custom feed #{n}",
        "standby_title": "Monitoring AI agents & local Mac metrics",
        "standby_blind": "SYSTEM STANDBY · ALL QUIET",
        "mac_host": "macOS",
        "quota_meta": "Remaining",
        "quota_low": "Low quota!",
    },
    "ko": {
        "just_now": "방금",
        "min_ago": "{n}분 전",
        "hr_ago": "{n}시간 전",
        "phase_edit": "파일 편집",
        "phase_cmd": "명령 실행",
        "phase_read": "코드 분석",
        "phase_web": "웹 조회",
        "phase_subagent": "서브에이전트",
        "phase_work": "작업 진행",
        "phase_reason": "추론 중",
        "phase_reply": "응답 정리",
        "thinking": "추론",
        "running": "실행중",
        "aborted": "중단",
        "approval_wait": "승인 대기",
        "plan_approval": "계획 승인 대기",
        "question_wait": "응답 대기",
        "done_report": "보고 완료",
        "work_done": "작업 완료",
        "work_progress": "작업 진행",
        "agy_fallback": "작업 세션",
        "claude_fallback": "클로드 작업 세션",
        "codex_fallback": "코덱스 작업 세션",
        "session_active": "세션 #{n} 작업 진행 중",
        "session_thinking": "세션 #{n} 추론 진행 중",
        "session_approval": "세션 #{n} 승인 대기 중",
        "session_done": "세션 #{n} 최근 완료",
        "session_idle": "세션 #{n} 대기",
        "claude_active": "클로드 세션 #{n} 실행 중",
        "claude_thinking": "클로드 세션 #{n} 추론 중",
        "claude_approval": "클로드 세션 #{n} 승인 대기 중",
        "claude_done": "클로드 세션 #{n} 완료",
        "claude_idle": "클로드 세션 #{n} 대기",
        "codex_active": "코덱스 워커 #{n} 실행 중",
        "codex_thinking": "코덱스 워커 #{n} 추론 중",
        "codex_approval": "코덱스 워커 #{n} 승인 대기 중",
        "codex_multi_active": "코덱스 워커 {w}건 실행 중",
        "codex_multi_thinking": "코덱스 워커 {w}건 추론 중",
        "codex_multi_approval": "코덱스 워커 {w}건 승인 대기 중",
        "codex_aborted": "코덱스 워커 #{n} 중단",
        "codex_done": "코덱스 워커 #{n} 완료",
        "codex_idle": "코덱스 워커 #{n} 대기",
        "custom_meta": "사용자 피드",
        "custom_blind": "외부 피드 #{n}",
        "standby_title": "활성 AI 에이전트 및 Mac 리소스 모니터링 대기 중",
        "standby_blind": "SYSTEM STANDBY · ALL QUIET",
        "mac_host": "macOS",
        "quota_meta": "잔여 한도",
        "quota_low": "한도 주의!",
    },
}


def _t(lang: str, key: str, **kwargs: Any) -> str:
    table = _I18N.get("ko" if lang == "ko" else "en", _I18N["en"])
    tmpl = table.get(key, _I18N["en"].get(key, key))
    return tmpl.format(**kwargs) if kwargs else tmpl


def _normalize_lang(lang: Optional[str]) -> str:
    if lang and lang.lower().startswith("ko"):
        return "ko"
    return "en"


# ---------- Privacy Firewall & Headline Compression ----------

_PATH_PATTERNS = [
    re.compile(r"(?:/(?:Users|Volumes|private|var|tmp|opt|etc|Applications|Library)(?:/[^\n\"'`,;)]*?\.[A-Za-z0-9]{1,8}))"),
    re.compile(r"(?:/(?:Users|Volumes|private|var|tmp|opt|etc|Applications|Library)(?:/[^\s/\"'`,;)]+(?:\s+[^\s/\"'`,;)]+){0,2})*/[^\s\"'`,;)]+)"),
    re.compile(r"(?:/(?:Users|Volumes|private|var|tmp|opt|etc|Applications|Library)/[^\s\"'`,;)]+)"),
    re.compile(r"(?:~/[^\s\"'`,;)]+)"),
    re.compile(r"(?:[A-Za-z]:\\[^\s\"'`,;)]+)"),
]

_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z0-9 ]*KEY-----", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9_\-])(?:sk|pk|rk)[-_][A-Za-z0-9_\-]{12,}(?![A-Za-z0-9_\-])"),
    re.compile(r"(?<![A-Za-z0-9_\-])AIza[0-9A-Za-z\-_]{20,}(?![A-Za-z0-9_\-])"),
    re.compile(r"(?<![A-Za-z0-9_\-])(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_\-])xox[baprs]-[A-Za-z0-9\-]{12,}(?![A-Za-z0-9\-])"),
    re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}(?:\.[A-Za-z0-9_\-]+)?(?![A-Za-z0-9_\-])"),
    re.compile(r"(?<![A-Za-z0-9_])(?:Authorization\s*:\s*)?Bearer\s+[A-Za-z0-9._\-]{8,}(?![A-Za-z0-9._\-])", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9_])[A-Z0-9_]*(?:TOKEN|SECRET|KEY|PASSWORD|PASSWD|AUTH)[A-Z0-9_]*\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"(?<!\d)\d{6}-[1-4]\d{6}(?!\d)"),
    re.compile(r"(?<![A-Fa-f0-9])[A-Fa-f0-9]{28,}(?![A-Fa-f0-9])"),
    re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{36,}={0,2}(?![A-Za-z0-9+/=])"),
]

_PII_AND_NOISE_PATTERNS = [
    re.compile(r"```[\s\S]*?```"),
    re.compile(r"`[^`]{24,}`"),
    re.compile(r"https?://\S+"),
    re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])"),
    re.compile(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?!\d)"),
    re.compile(r"(?<!\d)(?:(?:\+82[-.\s]?0?1[016789])|(?:01[016789]))[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"),
    re.compile(r"</?[A-Za-z_][A-Za-z0-9_\-]*[^>]*>"),
    re.compile(r"\[Image:[^\]]*\]"),
    re.compile(r"(?<![0-9A-Fa-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9A-Fa-f])", re.IGNORECASE),
]


def _redact_pii_and_secrets_only(text: str) -> str:
    """Strip secrets/PII/URLs/tags from folder or file names while preserving valid identifier characters like '_' and '-'."""
    if not text:
        return ""
    s = unicodedata.normalize("NFC", str(text))
    s = s.replace("\u2028", " ").replace("\u2029", " ")
    for pat in _SECRET_PATTERNS:
        s = pat.sub("", s)
    for pat in _PII_AND_NOISE_PATTERNS:
        s = pat.sub(" ", s)
    s = re.sub(r"[<>\"'`]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .,:;-—/_")
    return s

_LEADING_FLUFF = re.compile(
    r"^(?:\[[^\]]{1,24}\]\s*|#+\s*|[-*•]\s*|안녕(?:하세요)?[.!?\s]*|저기\s*|혹시\s*|그냥\s*|일단\s*|지금\s*)"
)

_BASE_JUNK_WORKSPACE_NAMES = {
    "", "users", "tmp", "private", "library", "application support",
    "claude", "scratch", "scratch-workspaces", "desktop", "downloads", "documents",
}


def _junk_workspace_names() -> set[str]:
    names = set(_BASE_JUNK_WORKSPACE_NAMES)
    for dynamic in (Path.home().name, os.environ.get("USER", ""), os.environ.get("LOGNAME", "")):
        if dynamic:
            names.add(dynamic.lower())
    return names


def redact_and_compress(text: str, max_chars: int = 28) -> str:
    """Strictly redact secrets, paths, URLs, PII, code blobs, and compress to a crisp 1-line headline."""
    if not text:
        return ""
    s = unicodedata.normalize("NFC", str(text))
    s = s.replace("\u2028", " ").replace("\u2029", " ")
    for pat in _PATH_PATTERNS:
        s = pat.sub(" ", s)
    for pat in _SECRET_PATTERNS:
        s = pat.sub("", s)
    for pat in _PII_AND_NOISE_PATTERNS:
        s = pat.sub(" ", s)
    s = re.sub(r"\(\s*\)|\[\s*\]", "", s)
    s = re.sub(r"[<>]", " ", s)

    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    chosen = ""
    for ln in lines:
        cleaned = re.sub(r"[`*_~#>{}\[\]|\\\"']", " ", ln)
        cleaned = re.sub(r"\(\s*\)", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,:;-—/")
        cleaned = _LEADING_FLUFF.sub("", cleaned).strip()
        if len(cleaned) >= 2:
            chosen = cleaned
            break

    if not chosen:
        return ""

    if len(chosen) > max_chars:
        min_snap = max(8, int(max_chars * 0.55))
        for sep in ["? ", "! ", ". ", " — ", " - ", " / ", " · ", ", "]:
            idx = chosen.rfind(sep, 0, max_chars)
            if min_snap <= idx <= max_chars:
                chosen = chosen[:idx].strip()
                break

    if len(chosen) > max_chars:
        cut = chosen[: max_chars - 1].rstrip()
        if " " in cut and len(cut) - cut.rfind(" ") <= 8 and cut[-1].isascii() and chosen[max_chars - 1].isascii():
            cut = cut[: cut.rfind(" ")].rstrip()
        chosen = cut + "…"

    return chosen


REASONING_SNIPPET_MAX = 96
REASONING_HEADLINE_MAX = 112
REASONING_TOOL_MAX = 72

_REASONING_FILLER_RE = re.compile(
    r"^(?:(?:oh|whoa|aha|hmm+|okay|ok|alright|sure|well|wait|now|so|yes|good|great|let me|let's see|"
    r"좋아|음+|잠깐|일단|자|네|알겠습니다)[,.\s!—\-:]*)+",
    re.IGNORECASE,
)


_DANGLING_PREPOSITIONS = {"with", "from", "for", "in", "on", "at", "to", "of", "by", "into", "using", "the", "a", "an"}


def extract_reasoning_snippet(text: str, max_chars: int = REASONING_SNIPPET_MAX) -> str:
    """Extract a privacy-redacted, informative single-line reasoning thought from thinking/summary/assistant text."""
    if not text:
        return ""
    s = unicodedata.normalize("NFC", str(text))
    s = s.replace("\u2028", " ").replace("\u2029", " ")
    for pat in _PATH_PATTERNS:
        s = pat.sub(" ", s)
    for pat in _SECRET_PATTERNS:
        s = pat.sub("", s)
    for pat in _PII_AND_NOISE_PATTERNS:
        s = pat.sub(" ", s)
    s = re.sub(r"\(\s*\)|\[\s*\]", "", s)

    # Prefer bold summary heading (**...**) often emitted by reasoning summaries / structured progress notes
    bold_matches = re.findall(r"\*\*([^*]{10,110})\*\*", s)
    for bm in reversed(bold_matches):
        cand = redact_and_compress(_REASONING_FILLER_RE.sub("", bm).strip(), max_chars)
        if len(cand) >= 10:
            return cand

    # Otherwise inspect non-empty lines/sentences and join consecutive substantive clauses up to max_chars
    s = re.sub(r"[<>]", " ", s)
    candidates: List[str] = []
    for raw_ln in s.splitlines():
        ln = re.sub(r"^[#>*\-•\d.)\s]+", "", raw_ln).strip()
        if not ln:
            continue
        parts = re.split(r"(?<=[.!?])\s+", ln)
        for p in parts:
            cleaned = re.sub(r"[`*_~#>{}\[\]|\\\"']", " ", p)
            cleaned = re.sub(r"\(\s*\)", "", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,:;-—/")
            cleaned = _REASONING_FILLER_RE.sub("", cleaned).strip(" .,:;-—/")
            words = cleaned.split()
            # Skip hollow redacted fragments like "check with" or "open from"
            if len(cleaned) < 8:
                continue
            if words and words[-1].lower() in _DANGLING_PREPOSITIONS and len(cleaned) < 18:
                continue
            candidates.append(cleaned)
        if len(candidates) >= 8:
            break

    if not candidates:
        return ""

    combined = candidates[0]
    for nxt in candidates[1:]:
        if len(combined) >= max_chars - 12:
            break
        sep = " " if combined[-1] in ".!?" else ". "
        joined = f"{combined}{sep}{nxt}"
        if len(joined) <= max_chars:
            combined = joined
        else:
            if max_chars - len(combined) >= 24:
                combined = joined
            break

    return redact_and_compress(combined, max_chars)


def _format_reasoning_headline(prefix: str, thought: str, max_chars: int = REASONING_HEADLINE_MAX) -> str:
    thought_clean = redact_and_compress(thought, max_chars)
    if not thought_clean:
        return redact_and_compress(prefix, max_chars)
    p = redact_and_compress(prefix, 16) if prefix else ""
    if not p or p.lower() in thought_clean.lower():
        return thought_clean
    avail = max(24, max_chars - len(p) - 3)
    body = redact_and_compress(thought_clean, avail)
    return f"{p} ▸ {body}"


def clean_workspace_name(cwd: Optional[str]) -> str:
    if not cwd:
        return ""
    p = cwd.rstrip("/")
    base = unicodedata.normalize("NFC", os.path.basename(p))
    # Redact emails, phone numbers, IPs, secrets, and UUIDs embedded in folder names
    base = _redact_pii_and_secrets_only(base)
    if not base:
        return ""
    low = base.lower()
    if low in _junk_workspace_names():
        return ""
    if re.match(r"^[0-9a-f\-]{16,}$", low):
        return ""
    if low.startswith("scratch-"):
        return ""
    if len(base) > 20:
        base = base[:19] + "…"
    return base


TERMINAL_FALLBACKS: List[str] = [
    "Ghostty",
    "cmux",
    "iTerm",
    "Warp",
    "WezTerm",
    "Alacritty",
    "Kitty",
    "Terminal",
]


def _resolve_agent_root(env_key: str, default_subpath: Tuple[str, ...]) -> Path:
    """Respect standard agent env vars in production while keeping patched HOME isolated in tests."""
    if HOME != Path.home():
        return HOME.joinpath(*default_subpath)
    custom = os.environ.get(env_key, "").strip()
    if custom:
        return Path(custom).expanduser()
    return HOME.joinpath(*default_subpath)


def format_age(mtime: float, now: float, lang: str = "en") -> str:
    diff = max(0, int(now - mtime))
    if diff < 60:
        return _t(lang, "just_now")
    if diff < 3600:
        return _t(lang, "min_ago", n=diff // 60)
    return _t(lang, "hr_ago", n=diff // 3600)


def format_age_blind(mtime: float, now: float) -> str:
    diff = max(0, int(now - mtime))
    if diff < 60:
        return "NOW"
    if diff < 3600:
        return f"{diff // 60}m ago"
    return f"{diff // 3600}h ago"


_HEAD_TAIL_CACHE: Dict[Tuple[str, int, int], Tuple[Tuple[int, int, int], List[str], List[str]]] = {}
_HEAD_TAIL_CACHE_MAX = 192


def _format_done_meta(mt: float, now: float, lang: str, turn_sig: str = "") -> Tuple[str, bool, str]:
    fresh = bool(now - mt <= DONE_BLINK_SECONDS)
    age = format_age(mt, now, lang)
    meta = f"{_t(lang, 'done_report')} · {age}" if fresh else age
    ack_token = turn_sig or f"{int(mt)}"
    return meta, fresh, ack_token


def read_head_tail(path: str, head_bytes: int = 65536, tail_bytes: int = 98304) -> Tuple[List[str], List[str]]:
    """Fast O(1) bounded file reader with stat-coherent cache for unchanged JSONL logs."""
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        cache_key = (path, head_bytes, tail_bytes)
        cached = _HEAD_TAIL_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            return list(cached[1]), list(cached[2])

        size = st.st_size
        with open(path, "rb") as f:
            if size <= head_bytes + tail_bytes:
                raw = f.read().decode("utf-8", errors="ignore")
                lines = raw.splitlines()
                head_lines, tail_lines = lines[:40], lines[-180:]
            else:
                head_raw = f.read(head_bytes).decode("utf-8", errors="ignore")
                f.seek(max(0, size - tail_bytes))
                tail_raw = f.read(tail_bytes).decode("utf-8", errors="ignore")
                head_lines = head_raw.splitlines()[:-1] if "\n" in head_raw else head_raw.splitlines()
                tail_lines = tail_raw.splitlines()[1:] if "\n" in tail_raw else tail_raw.splitlines()

        if len(_HEAD_TAIL_CACHE) >= _HEAD_TAIL_CACHE_MAX and cache_key not in _HEAD_TAIL_CACHE:
            _HEAD_TAIL_CACHE.pop(next(iter(_HEAD_TAIL_CACHE)), None)
        _HEAD_TAIL_CACHE[cache_key] = (sig, head_lines, tail_lines)
        return list(head_lines), list(tail_lines)
    except OSError:
        return [], []


def _unquote_json_val(val: Any) -> Any:
    if isinstance(val, str):
        s = val.strip()
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("[") and s.endswith("]")) or (s.startswith("{") and s.endswith("}")):
            try:
                return json.loads(s)
            except Exception:
                return val
    return val


_CASUAL_SHORT_RE = re.compile(
    r"^(?:ㅇ+|응+|어+|네+|예+|좋아|오케이|ok|yes|no|yep|sure|go|진행|고고|해줘|바꿔봐|확인|감사|고마워|thanks|thx)[.!?~\s]*$",
    re.IGNORECASE,
)


def _is_substantive_gist(text: str) -> bool:
    if not text or len(text) < 5:
        return False
    if _CASUAL_SHORT_RE.match(text):
        return False
    if len(text) <= 8 and any(w in text for w in ("ㅇㅇ", "바꿔", "해줘", "진행", "확인", "좋아", "응")):
        return False
    return True


def tool_name_to_phase(name: str, lang: str = "en") -> str:
    n = (name or "").lower()
    if any(k in n for k in ("edit", "write", "patch", "replace", "notebook")):
        return _t(lang, "phase_edit")
    if any(k in n for k in ("bash", "command", "exec", "shell", "terminal")):
        return _t(lang, "phase_cmd")
    if any(k in n for k in ("read", "grep", "glob", "search", "find", "list", "view")):
        return _t(lang, "phase_read")
    if any(k in n for k in ("web", "browser", "fetch")):
        return _t(lang, "phase_web")
    if any(k in n for k in ("subagent", "agent", "workflow", "swarm")):
        return _t(lang, "phase_subagent")
    return _t(lang, "phase_work")


def _atomic_write_private_json(path: Path, obj: Any) -> None:
    """Atomically write JSON with strict 0o600 permissions inside temp fd before os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    if path.is_symlink():
        path.unlink(missing_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


# ---------- Source 1: Antigravity (Desktop App + agy CLI) ----------

def _prioritize_agent_items(items: List[Dict[str, Any]], limit: int = 3) -> List[Dict[str, Any]]:
    """Prioritize awaiting-approval (APPROVAL), active (RUN), and warning (WARN) sessions above DONE/IDLE."""
    non_idle = [it for it in items if it.get("state") != "IDLE"]
    if non_idle:
        pool = non_idle
    else:
        pool = items[:1]
    pool.sort(key=lambda x: (
        3 if x.get("state") == "APPROVAL" else (2 if x.get("state") == "RUN" else (1 if x.get("state") == "WARN" else 0)),
        x.get("ts", 0),
    ), reverse=True)
    return pool[:limit]


def _normalize_cwd_for_match(cwd: Optional[str]) -> str:
    if not cwd or not isinstance(cwd, str):
        return ""
    try:
        return unicodedata.normalize("NFC", os.path.realpath(cwd) if os.path.exists(cwd) else os.path.normpath(cwd)).lower()
    except OSError:
        return unicodedata.normalize("NFC", os.path.normpath(cwd)).lower()


def _cwd_match_hash(norm_cwd: str) -> str:
    if not norm_cwd:
        return ""
    return hashlib.sha256(norm_cwd.encode("utf-8")).hexdigest()[:16]


def _load_active_approvals(now: float) -> List[Dict[str, Any]]:
    if not APPROVALS_PATH.is_file() or APPROVALS_PATH.is_symlink():
        return []
    try:
        raw = json.loads(APPROVALS_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        kept: List[Dict[str, Any]] = []
        for x in raw:
            if not isinstance(x, dict):
                continue
            try:
                exp = float(x.get("expiresAt", 0))
                ts = float(x.get("ts", 0))
            except (TypeError, ValueError):
                continue
            if exp > now and ts <= now + 60.0:
                kept.append(x)
        return kept
    except Exception:
        return []


def _match_hook_approval(
    approvals: List[Dict[str, Any]],
    provider: str,
    session_id: str,
    norm_cwd: str,
    file_mtime: float,
    is_terminal_done: bool = False,
) -> Optional[Dict[str, Any]]:
    if not approvals:
        return None
    cwd_h = _cwd_match_hash(norm_cwd)
    for entry in approvals:
        if entry.get("provider") != provider:
            continue
        try:
            ets = float(entry.get("ts", 0))
        except (TypeError, ValueError):
            continue
        # Auto-expire if transcript file received new events after the approval prompt was shown
        if is_terminal_done and file_mtime >= ets:
            continue
        if file_mtime > ets + 1.5:
            continue
        esid = str(entry.get("sessionId") or "")
        ecwd = str(entry.get("cwdHash") or "")
        if session_id and esid and session_id == esid:
            return entry
        if not esid and cwd_h and ecwd and cwd_h == ecwd:
            return entry
    return None


def _record_hook_event(provider: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Process an official agent lifecycle hook event (PermissionRequest / Elicitation / PostToolUse / Stop)."""
    norm_provider = str(provider or "").strip().lower()
    if norm_provider not in ("claude", "codex", "antigravity"):
        raise ValueError("unsupported hook provider")
    if not isinstance(payload, dict):
        raise ValueError("hook payload must be a JSON object")

    event = str(payload.get("hook_event_name") or payload.get("hookEventName") or payload.get("event") or "").strip()
    notif_type = str(payload.get("notification_type") or payload.get("notificationType") or "").strip().lower()
    ev_low = event.lower()

    is_set = (
        ev_low in ("permissionrequest", "permission_request", "elicitation")
        or (ev_low == "notification" and notif_type in ("permission_prompt", "elicitation_dialog"))
    )
    is_clear = ev_low in (
        "posttooluse", "post_tool_use",
        "posttoolusefailure", "post_tool_use_failure",
        "userpromptsubmit", "user_prompt_submit",
        "stop", "stopfailure", "stop_failure",
        "sessionend", "session_end",
        "postinvocation", "post_invocation",
        "clear", "clearapproval",
    )
    if not is_set and not is_clear:
        return {"ok": True, "action": "ignored", "event": event}

    raw_sid = (
        payload.get("session_id")
        or payload.get("sessionId")
        or payload.get("thread_id")
        or payload.get("threadId")
        or payload.get("conversation_id")
        or payload.get("conversationId")
        or ""
    )
    session_id = re.sub(r"[^A-Za-z0-9_\-]", "", str(raw_sid).strip())[:64]

    raw_cwd = payload.get("cwd") or ""
    if not raw_cwd and isinstance(payload.get("workspacePaths"), list) and payload["workspacePaths"]:
        raw_cwd = str(payload["workspacePaths"][0] or "")
    cwd_hash = _cwd_match_hash(_normalize_cwd_for_match(str(raw_cwd)))

    if not session_id and not cwd_hash:
        return {"ok": True, "action": "ignored_no_id"}

    raw_tool = payload.get("tool_name") or payload.get("toolName") or ""
    if not raw_tool and isinstance(payload.get("toolCall"), dict):
        raw_tool = payload["toolCall"].get("name") or ""
    clean_tool = re.sub(r"[^A-Za-z0-9_:\-]", "", str(raw_tool))[:36]

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(STATE_DIR, 0o700)
    except OSError:
        pass
    lock_path = STATE_DIR / ".approvals.lock"
    with open(lock_path, "a+") as lock_f:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            now = time.time()
            existing = _load_active_approvals(now)
            kept: List[Dict[str, Any]] = []
            for x in existing:
                if x.get("provider") != norm_provider:
                    kept.append(x)
                    continue
                xsid = str(x.get("sessionId") or "")
                xcwd = str(x.get("cwdHash") or "")
                same_sid = bool(session_id and xsid and session_id == xsid)
                same_cwd = bool(not session_id and cwd_hash and xcwd == cwd_hash) or bool(is_clear and cwd_hash and not xsid and xcwd == cwd_hash)
                if same_sid or same_cwd:
                    continue
                kept.append(x)

            if is_set:
                kept.insert(0, {
                    "provider": norm_provider,
                    "sessionId": session_id,
                    "cwdHash": cwd_hash,
                    "tool": clean_tool,
                    "kind": "question" if ev_low == "elicitation" or notif_type == "elicitation_dialog" else "approval",
                    "ts": now,
                    "expiresAt": now + APPROVAL_HOOK_TTL,
                })
                kept = kept[:24]
            _atomic_write_private_json(APPROVALS_PATH, kept)
            return {"ok": True, "action": "set" if is_set else "cleared", "provider": norm_provider}
        finally:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)


def _extract_question_preview(raw_args: Any) -> str:
    """Safely extract and redact a short question snippet from ask_question / AskUserQuestion / request_user_input args."""
    obj = _unquote_json_val(raw_args)
    if not isinstance(obj, dict):
        return ""
    for key in ("question", "prompt", "message"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return redact_and_compress(val, REASONING_TOOL_MAX)
    qs = obj.get("questions")
    if isinstance(qs, list) and qs:
        first = qs[0]
        if isinstance(first, dict):
            for key in ("question", "header", "prompt"):
                val = first.get(key)
                if isinstance(val, str) and val.strip():
                    return redact_and_compress(val, REASONING_TOOL_MAX)
        elif isinstance(first, str) and first.strip():
            return redact_and_compress(first, REASONING_TOOL_MAX)
    return ""


def _find_recent_codex_session_files(now: float, max_age: float) -> List[Tuple[float, Path]]:
    """Walk ~/.codex/sessions/YYYY/MM/DD/*.jsonl so resumed sessions created days ago are still detected."""
    sess_root = _codex_root() / "sessions"
    if not sess_root.is_dir():
        return []
    files: List[Tuple[float, Path]] = []
    try:
        year_entries = sorted((e for e in os.scandir(sess_root) if e.is_dir()), key=lambda e: e.name, reverse=True)
    except OSError:
        return []
    for y_ent in year_entries[:3]:
        try:
            month_entries = sorted((e for e in os.scandir(y_ent.path) if e.is_dir()), key=lambda e: e.name, reverse=True)
        except OSError:
            continue
        for m_ent in month_entries:
            try:
                day_entries = sorted((e for e in os.scandir(m_ent.path) if e.is_dir()), key=lambda e: e.name, reverse=True)
            except OSError:
                continue
            for d_ent in day_entries:
                try:
                    for f in os.scandir(d_ent.path):
                        if not f.is_file() or not f.name.endswith(".jsonl"):
                            continue
                        try:
                            st = f.stat()
                        except OSError:
                            continue
                        if now - st.st_mtime <= max_age:
                            files.append((st.st_mtime, Path(f.path)))
                except OSError:
                    continue
    files.sort(key=lambda x: x[0], reverse=True)
    return files


def _find_last_codex_task_state(path: str, max_scan_bytes: int = 8 * 1024 * 1024) -> str:
    """Fast backward scan for task_started/task_complete/turn_aborted when long logs push them past tail_bytes."""
    try:
        size = os.path.getsize(path)
        if size <= 0:
            return "unknown"
        chunk_size = 262144
        scanned = 0
        pos = size
        carry = b""
        with open(path, "rb") as f:
            while pos > 0 and scanned < max_scan_bytes:
                read_len = min(chunk_size, pos)
                pos -= read_len
                f.seek(pos)
                buf = f.read(read_len) + carry
                scanned += read_len
                lines = buf.splitlines()
                if pos > 0 and lines:
                    carry = lines[0]
                    lines = lines[1:]
                else:
                    carry = b""
                for raw_ln in reversed(lines):
                    if (
                        b"task_started" not in raw_ln
                        and b"task_complete" not in raw_ln
                        and b"turn_aborted" not in raw_ln
                    ):
                        continue
                    try:
                        o = json.loads(raw_ln.decode("utf-8", errors="ignore"))
                    except Exception:
                        continue
                    if not isinstance(o, dict) or o.get("type") != "event_msg":
                        continue
                    p = o.get("payload")
                    if not isinstance(p, dict):
                        continue
                    pt = p.get("type")
                    if pt == "task_started":
                        return "started"
                    if pt == "task_complete":
                        return "complete"
                    if pt == "turn_aborted":
                        return "aborted"
    except OSError:
        return "unknown"
    return "unknown"


def collect_antigravity(now: float, lang: str = "en", reasoning_mode: bool = True) -> List[Dict[str, Any]]:
    app_brain = _resolve_agent_root("ANTIGRAVITY_APP_DATA_DIR", (".gemini", "antigravity")) / "brain"
    cli_brain = _resolve_agent_root("ANTIGRAVITY_CLI_DATA_DIR", (".gemini", "antigravity-cli")) / "brain"

    brain_roots: List[Tuple[str, Path]] = []
    seen_roots: set[Path] = set()
    for surface, root in (("desktop", app_brain), ("cli", cli_brain)):
        if not root.is_dir():
            continue
        try:
            resolved = root.resolve()
        except OSError:
            resolved = root
        if resolved in seen_roots:
            continue
        seen_roots.add(resolved)
        brain_roots.append((surface, root))

    if not brain_roots:
        return []

    candidates: List[Tuple[float, str, Path, Path]] = []
    for surface, brain_root in brain_roots:
        try:
            for entry in os.scandir(brain_root):
                if not entry.is_dir() or entry.name == "tempmediaStorage" or entry.name.startswith("."):
                    continue
                tpath = Path(entry.path) / ".system_generated" / "logs" / "transcript.jsonl"
                if not tpath.is_file():
                    continue
                try:
                    mt = tpath.stat().st_mtime
                except OSError:
                    continue
                if now - mt <= MAX_AGE_SECONDS:
                    candidates.append((mt, surface, Path(entry.path), tpath))
        except OSError:
            continue

    candidates.sort(key=lambda x: x[0], reverse=True)
    deduped: List[Tuple[float, str, Path, Path]] = []
    seen_conv_ids: set[str] = set()
    for cand in candidates:
        cid = cand[2].name
        if cid in seen_conv_ids:
            continue
        seen_conv_ids.add(cid)
        deduped.append(cand)

    items: List[Dict[str, Any]] = []
    approvals = _load_active_approvals(now)

    for idx, (mt, surface, conv_dir, tpath) in enumerate(deduped[:10]):
        head_lines, tail_lines = read_head_tail(str(tpath))
        headline = ""
        focus_title = ""
        active_step = ""
        last_tool = ""
        last_tool_summary = ""
        last_thinking = ""
        last_type = ""
        last_has_tool_call = False
        user_gist = ""
        pending_approval_kind = ""
        turn_requested_feedback = False
        approval_snippet = ""

        for ln in head_lines:
            try:
                o = json.loads(ln)
            except Exception:
                continue
            if not isinstance(o, dict):
                continue
            if o.get("type") == "USER_INPUT" and not user_gist:
                content = o.get("content", "")
                if isinstance(content, str):
                    g = redact_and_compress(content, 24)
                    if _is_substantive_gist(g):
                        user_gist = g

        turn_events = 0
        last_turn_line = ""
        for ln in tail_lines:
            try:
                o = json.loads(ln)
            except Exception:
                continue
            if not isinstance(o, dict):
                continue
            t = o.get("type", "")
            if t in ("USER_INPUT", "PLANNER_RESPONSE", "GENERIC"):
                turn_events += 1
                last_turn_line = ln[:240]
            last_type = t if isinstance(t, str) else ""
            step_status = str(o.get("status") or "").upper()
            if t == "USER_INPUT":
                # New user turn starts: clear stale reasoning/tool text from prior completed turn
                last_thinking = ""
                last_tool = ""
                last_tool_summary = ""
                focus_title = ""
                last_has_tool_call = False
                pending_approval_kind = ""
                turn_requested_feedback = False
                approval_snippet = ""
                c = o.get("content", "")
                if isinstance(c, str):
                    g = redact_and_compress(c, 24)
                    if _is_substantive_gist(g) and not user_gist:
                        user_gist = g
            elif t == "GENERIC":
                if step_status in ("WAITING", "WAITING_FOR_USER", "PENDING_APPROVAL", "AWAITING_APPROVAL"):
                    pending_approval_kind = "approval"
                else:
                    pending_approval_kind = ""
            elif t == "PLANNER_RESPONSE":
                pending_approval_kind = (
                    "approval" if step_status in ("WAITING", "WAITING_FOR_USER", "PENDING_APPROVAL", "AWAITING_APPROVAL") else ""
                )
                th = o.get("thinking")
                if isinstance(th, str) and th.strip():
                    snip = extract_reasoning_snippet(th, REASONING_SNIPPET_MAX)
                    if snip:
                        last_thinking = snip
                tcs = o.get("tool_calls") or []
                if not isinstance(tcs, list):
                    tcs = []
                last_has_tool_call = bool(tcs)
                for tc in tcs:
                    if not isinstance(tc, dict):
                        continue
                    fn = tc.get("name") or tc.get("tool_name") or ""
                    args = _unquote_json_val(tc.get("arguments") or tc.get("args") or {})
                    if fn == "ask_question":
                        pending_approval_kind = "question"
                        q_snip = _extract_question_preview(args)
                        if q_snip:
                            approval_snippet = q_snip
                    elif fn in ("write_file", "edit_file") and isinstance(args, dict):
                        am = _unquote_json_val(args.get("ArtifactMetadata"))
                        if isinstance(am, dict) and am.get("RequestFeedback") is True:
                            turn_requested_feedback = True
                            pending_approval_kind = "plan"
                    if fn == "update_focus" and isinstance(args, dict) and args.get("focus"):
                        fv = _unquote_json_val(args["focus"])
                        focus_title = redact_and_compress(str(fv), REASONING_TOOL_MAX)
                    elif fn == "update_steps" and isinstance(args, dict) and args.get("steps"):
                        steps_val = _unquote_json_val(args["steps"])
                        if isinstance(steps_val, list):
                            cur = ""
                            last_done = ""
                            for st in steps_val:
                                if isinstance(st, dict) and st.get("title"):
                                    if st.get("status") == "in_progress":
                                        cur = redact_and_compress(str(st["title"]), 26)
                                    elif st.get("status") == "done":
                                        last_done = redact_and_compress(str(st["title"]), 26)
                            if cur or last_done:
                                active_step = cur or last_done
                    elif fn and fn not in ("update_focus", "update_steps"):
                        last_tool = tool_name_to_phase(str(fn), lang)
                        if isinstance(args, dict) and args.get("toolSummary"):
                            ts_val = _unquote_json_val(args["toolSummary"])
                            ts_clean = redact_and_compress(str(ts_val), REASONING_TOOL_MAX)
                            if ts_clean:
                                last_tool_summary = ts_clean

        if not active_step and not focus_title:
            task_md = conv_dir / "task.md"
            if task_md.is_file():
                try:
                    first = task_md.read_text(errors="ignore").splitlines()[:5]
                    for fl in first:
                        if fl.strip().startswith("#"):
                            headline = redact_and_compress(fl, 26)
                            break
                except OSError:
                    pass
        if not active_step and not focus_title and not headline and not user_gist:
            for mf in sorted(conv_dir.glob("*.metadata.json")):
                try:
                    mo = json.loads(mf.read_text(errors="ignore"))
                    if isinstance(mo, dict) and mo.get("Summary"):
                        headline = redact_and_compress(str(mo["Summary"]), 26)
                        if headline:
                            break
                except Exception:
                    continue

        base_headline = active_step or focus_title or headline or user_gist or _t(lang, "agy_fallback")
        if (
            not pending_approval_kind
            and turn_requested_feedback
            and last_type == "PLANNER_RESPONSE"
            and not last_has_tool_call
            and (now - mt <= RECENT_DONE_SECONDS)
        ):
            pending_approval_kind = "plan"

        hook_hit = _match_hook_approval(
            approvals,
            "antigravity",
            conv_dir.name,
            "",
            mt,
            is_terminal_done=(last_type == "PLANNER_RESPONSE" and not last_has_tool_call and not turn_requested_feedback),
        )
        if hook_hit and not pending_approval_kind:
            pending_approval_kind = str(hook_hit.get("kind") or "approval")

        is_awaiting_approval = bool(pending_approval_kind) and (now - mt <= RECENT_DONE_SECONDS)
        agy_open_turn = bool(last_type) and (last_has_tool_call or last_type != "PLANNER_RESPONSE")
        is_running = (not is_awaiting_approval) and (
            (agy_open_turn and (now - mt <= LONG_RUNNING_GRACE_SECONDS))
            or ((not agy_open_turn) and (now - mt <= ACTIVE_WINDOW_SECONDS) and (last_type != "PLANNER_RESPONSE"))
        )
        is_recent_done = (not is_awaiting_approval) and (not is_running) and (not agy_open_turn) and (now - mt <= RECENT_DONE_SECONDS)
        is_reasoning = False
        fresh_done = False
        ack_key = ""

        if is_awaiting_approval:
            state, tone, icon = "APPROVAL", "gold", "✦"
            prompt_body = approval_snippet or base_headline
            display_title = (
                _format_reasoning_headline("", prompt_body, REASONING_HEADLINE_MAX)
                if (reasoning_mode and approval_snippet)
                else redact_and_compress(base_headline, 28)
            )
            if pending_approval_kind == "plan":
                meta = _t(lang, "plan_approval")
            elif pending_approval_kind == "question":
                meta = _t(lang, "question_wait")
            else:
                meta = _t(lang, "approval_wait")
            blind_title = _t(lang, "session_approval", n=len(items) + 1)
            blind_meta = "APPROVAL"
        elif is_running:
            state, tone = "RUN", "cyan"
            thought = last_thinking or focus_title or last_tool_summary
            if reasoning_mode and thought:
                is_reasoning = True
                icon = "💭"
                display_title = _format_reasoning_headline("", thought, REASONING_HEADLINE_MAX)
                meta = last_tool or _t(lang, "thinking")
                blind_title = _t(lang, "session_thinking", n=len(items) + 1)
                blind_meta = "THINKING"
            else:
                icon = "●"
                display_title = redact_and_compress(base_headline, 28)
                meta = last_tool or _t(lang, "running")
                blind_title = _t(lang, "session_active", n=len(items) + 1)
                blind_meta = "ACTIVE"
        elif is_recent_done:
            state, tone, icon = "DONE", "green", "✓"
            display_title = redact_and_compress(base_headline, 28)
            agy_sig = hashlib.sha1(f"{turn_events}|{last_turn_line}".encode("utf-8", "ignore")).hexdigest()[:12]
            meta, fresh_done, ack_key = _format_done_meta(mt, now, lang, turn_sig=agy_sig)
            blind_title = _t(lang, "session_done", n=len(items) + 1)
            blind_meta = format_age_blind(mt, now)
        else:
            state, tone, icon = "IDLE", "amber", "◌"
            display_title = redact_and_compress(base_headline, 28)
            meta = format_age(mt, now, lang)
            blind_title = _t(lang, "session_idle", n=len(items) + 1)
            blind_meta = format_age_blind(mt, now)

        conv_uuid = conv_dir.name if _UUID_RE.match(conv_dir.name) else ""
        is_cli = surface == "cli"
        action_obj = {
            "type": "session" if conv_uuid else "app",
            "provider": "antigravity-cli" if is_cli else "antigravity",
            "surface": surface,
            "sessionId": conv_uuid,
            "target": TERMINAL_FALLBACKS[0] if is_cli else "Antigravity",
            "windowHint": redact_and_compress(base_headline, 20),
            "fallbacks": TERMINAL_FALLBACKS[1:] if is_cli else [],
        }
        items.append({
            "id": f"agy-cli-{conv_dir.name}" if is_cli else f"agy-{conv_dir.name}",
            "source": "antigravity",
            "tag": "AGY CLI" if is_cli else "AGY",
            "state": state,
            "tone": tone,
            "icon": icon,
            "reasoning": is_reasoning,
            "title": display_title,
            "meta": meta,
            "blindTitle": blind_title,
            "blindMeta": blind_meta,
            "freshDone": fresh_done,
            "ackKey": ack_key,
            "action": action_obj,
            "priority": 108 if state == "APPROVAL" else (100 if state == "RUN" else 60),
            "ts": mt,
        })

    return _prioritize_agent_items(items, limit=3)


# ---------- Source 2: Claude Code ----------

def collect_claude(now: float, lang: str = "en", reasoning_mode: bool = True) -> List[Dict[str, Any]]:
    roots: List[Path] = []
    primary_root = _resolve_agent_root("CLAUDE_CONFIG_DIR", (".claude",)) / "projects"
    roots.append(primary_root)
    default_root = HOME / ".claude" / "projects"
    if default_root != primary_root:
        roots.append(default_root)
    alt_accounts = HOME / ".claude-accounts"
    if alt_accounts.is_dir():
        for p in alt_accounts.glob("*/projects"):
            if p.is_dir() and p not in roots:
                roots.append(p)

    candidates: List[Tuple[float, Path]] = []
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for proj in os.scandir(root):
                if not proj.is_dir():
                    continue
                try:
                    for f in os.scandir(proj.path):
                        if not f.is_file() or not f.name.endswith(".jsonl"):
                            continue
                        st = f.stat()
                        if now - st.st_mtime <= MAX_AGE_SECONDS:
                            candidates.append((st.st_mtime, Path(f.path)))
                except OSError:
                    continue
        except OSError:
            continue

    candidates.sort(key=lambda x: x[0], reverse=True)
    items: List[Dict[str, Any]] = []
    approvals = _load_active_approvals(now)

    for mt, path in candidates[:24]:
        head_lines, tail_lines = read_head_tail(str(path))
        custom_title = ""
        cwd = ""
        entrypoint = ""
        last_tool = ""
        last_tool_desc = ""
        last_thinking = ""
        last_midturn_text = ""
        last_event_type = ""
        assistant_stop = False
        pending_approval_kind = ""
        approval_snippet = ""

        for ln in head_lines:
            try:
                o = json.loads(ln)
            except Exception:
                continue
            if not isinstance(o, dict):
                continue
            if not cwd and isinstance(o.get("cwd"), str):
                cwd = o["cwd"]
            if not entrypoint and isinstance(o.get("entrypoint"), str):
                entrypoint = o["entrypoint"]
            if o.get("type") == "custom-title" and o.get("customTitle"):
                custom_title = str(o["customTitle"])

        claude_turn_events = 0
        last_claude_turn_line = ""
        for ln in tail_lines:
            try:
                o = json.loads(ln)
            except Exception:
                continue
            if not isinstance(o, dict):
                continue
            t = o.get("type", "")
            if t in ("user", "assistant"):
                claude_turn_events += 1
                last_claude_turn_line = ln[:240]
            if t in ("user", "assistant", "call-started", "tools-used"):
                last_event_type = t
            elif t in ("system", "last-prompt", "custom-title") and not last_event_type:
                last_event_type = t
            if not cwd and isinstance(o.get("cwd"), str):
                cwd = o["cwd"]
            if not entrypoint and isinstance(o.get("entrypoint"), str):
                entrypoint = o["entrypoint"]
            if t == "custom-title" and o.get("customTitle"):
                custom_title = str(o["customTitle"])
            elif t in ("user", "call-started", "tools-used"):
                # A new user message or tool cycle re-opens the turn after a prior end_turn
                assistant_stop = False
                pending_approval_kind = ""
                approval_snippet = ""
                if t == "user":
                    msg = o.get("message") or {}
                    content = msg.get("content") if isinstance(msg, dict) else None
                    is_tool_result_only = (
                        isinstance(content, list)
                        and len(content) > 0
                        and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
                    )
                    if not is_tool_result_only:
                        last_thinking = ""
                        last_midturn_text = ""
                        last_tool_desc = ""
                        last_tool = ""
            elif t in ("permission-request", "elicitation") or o.get("subtype") in ("permission_prompt", "elicitation_dialog"):
                pending_approval_kind = "question" if (t == "elicitation" or o.get("subtype") == "elicitation_dialog") else "approval"
                assistant_stop = False
            elif t == "assistant":
                pending_approval_kind = ""
                approval_snippet = ""
                msg = o.get("message") or {}
                if isinstance(msg, dict):
                    stop_r = msg.get("stop_reason")
                    assistant_stop = stop_r == "end_turn"
                    for blk in (msg.get("content") or []):
                        if not isinstance(blk, dict):
                            continue
                        bt = blk.get("type")
                        if bt == "thinking":
                            th = blk.get("thinking")
                            if isinstance(th, str) and th.strip():
                                snip = extract_reasoning_snippet(th, REASONING_SNIPPET_MAX)
                                if snip:
                                    last_thinking = snip
                        elif bt == "text":
                            tx = blk.get("text")
                            if isinstance(tx, str) and tx.strip():
                                snip = extract_reasoning_snippet(tx, REASONING_SNIPPET_MAX)
                                if snip:
                                    last_midturn_text = snip
                        elif bt == "tool_use":
                            tname = str(blk.get("name", ""))
                            last_tool = tool_name_to_phase(tname, lang)
                            assistant_stop = False
                            inp = blk.get("input")
                            if tname in ("AskUserQuestion", "ask_user_question"):
                                pending_approval_kind = "question"
                                q_snip = _extract_question_preview(inp)
                                if q_snip:
                                    approval_snippet = q_snip
                            elif tname in ("ExitPlanMode", "exit_plan_mode"):
                                pending_approval_kind = "plan"
                            if isinstance(inp, dict):
                                desc = inp.get("description")
                                if isinstance(desc, str) and desc.strip():
                                    dc = redact_and_compress(desc, REASONING_TOOL_MAX)
                                    if dc:
                                        last_tool_desc = dc
                                elif isinstance(inp.get("file_path"), str) and inp["file_path"]:
                                    bn = _redact_pii_and_secrets_only(os.path.basename(inp["file_path"]))
                                    if bn and len(bn) <= 24:
                                        last_tool_desc = f"{bn} · {last_tool}"

        ws = clean_workspace_name(cwd)
        title_clean = redact_and_compress(custom_title, 26)
        if not title_clean:
            if ws:
                title_clean = f"{ws} · {last_tool or _t(lang, 'claude_fallback')}"
            else:
                title_clean = last_tool or _t(lang, "claude_fallback")
        elif ws and ws.lower() not in title_clean.lower() and len(title_clean) <= 18:
            title_clean = f"{ws} · {title_clean}"

        ep_low = entrypoint.lower()
        is_cli = bool(ep_low) and ("desktop" not in ep_low) and ("cli" in ep_low)
        surface = "cli" if is_cli else "desktop"

        norm_cwd = ""
        if cwd:
            try:
                norm_cwd = unicodedata.normalize("NFC", os.path.realpath(cwd) if os.path.exists(cwd) else os.path.normpath(cwd)).lower()
            except OSError:
                norm_cwd = unicodedata.normalize("NFC", os.path.normpath(cwd)).lower()

        dedupe_key = f"{surface}:{norm_cwd}:{title_clean.lower()}"

        claude_uuid = path.stem if _UUID_RE.match(path.stem) else ""
        hook_hit = _match_hook_approval(
            approvals,
            "claude",
            claude_uuid or path.stem,
            norm_cwd,
            mt,
            is_terminal_done=assistant_stop,
        )
        if hook_hit and not pending_approval_kind:
            pending_approval_kind = str(hook_hit.get("kind") or "approval")
            if hook_hit.get("tool") and not last_tool:
                last_tool = tool_name_to_phase(str(hook_hit["tool"]), lang)

        is_awaiting_approval = bool(pending_approval_kind) and (now - mt <= RECENT_DONE_SECONDS)
        claude_open_turn = (not assistant_stop) and (last_event_type in ("user", "call-started", "tools-used", "assistant"))
        is_running = (not is_awaiting_approval) and (
            (claude_open_turn and (now - mt <= LONG_RUNNING_GRACE_SECONDS))
            or ((not claude_open_turn) and (now - mt <= ACTIVE_WINDOW_SECONDS) and (not assistant_stop))
        )
        is_recent_done = (not is_awaiting_approval) and (not is_running) and (not claude_open_turn) and (now - mt <= RECENT_DONE_SECONDS)
        is_reasoning = False
        fresh_done = False
        ack_key = ""

        if is_awaiting_approval:
            state, tone, icon = "APPROVAL", "gold", "✦"
            prefix = ws or redact_and_compress(custom_title, 14)
            prompt_thought = approval_snippet or last_tool_desc or last_midturn_text
            if reasoning_mode and prompt_thought:
                display_title = _format_reasoning_headline(prefix, prompt_thought, REASONING_HEADLINE_MAX)
            else:
                display_title = title_clean
            if pending_approval_kind == "plan":
                meta = _t(lang, "plan_approval")
            elif pending_approval_kind == "question":
                meta = _t(lang, "question_wait")
            else:
                meta = _t(lang, "approval_wait")
            blind_title = _t(lang, "claude_approval", n=len(items) + 1)
            blind_meta = "APPROVAL"
        elif is_running:
            state, tone = "RUN", "amber"
            thought = last_thinking or last_midturn_text or last_tool_desc
            if reasoning_mode and thought:
                is_reasoning = True
                icon = "💭"
                prefix = ws or redact_and_compress(custom_title, 14)
                display_title = _format_reasoning_headline(prefix, thought, REASONING_HEADLINE_MAX)
                meta = last_tool or _t(lang, "thinking")
                blind_title = _t(lang, "claude_thinking", n=len(items) + 1)
                blind_meta = "THINKING"
            else:
                icon = "●"
                display_title = title_clean
                meta = last_tool or _t(lang, "running")
                blind_title = _t(lang, "claude_active", n=len(items) + 1)
                blind_meta = "ACTIVE"
        elif is_recent_done:
            state, tone, icon = "DONE", "green", "✓"
            display_title = title_clean
            cl_sig = hashlib.sha1(f"{claude_turn_events}|{last_claude_turn_line}".encode("utf-8", "ignore")).hexdigest()[:12]
            meta, fresh_done, ack_key = _format_done_meta(mt, now, lang, turn_sig=cl_sig)
            blind_title = _t(lang, "claude_done", n=len(items) + 1)
            blind_meta = format_age_blind(mt, now)
        else:
            state, tone, icon = "IDLE", "amber", "◌"
            display_title = title_clean
            meta = format_age(mt, now, lang)
            blind_title = _t(lang, "claude_idle", n=len(items) + 1)
            blind_meta = format_age_blind(mt, now)

        items.append({
            "id": f"claude-{path.stem}",
            "source": "claude",
            "tag": "CLAUDE CLI" if is_cli else "CLAUDE",
            "state": state,
            "tone": tone,
            "icon": icon,
            "reasoning": is_reasoning,
            "title": display_title,
            "meta": meta,
            "blindTitle": blind_title,
            "blindMeta": blind_meta,
            "freshDone": fresh_done,
            "ackKey": ack_key,
            "action": {
                "type": "session" if claude_uuid else "app",
                "provider": "claude",
                "surface": surface,
                "sessionId": claude_uuid,
                "target": TERMINAL_FALLBACKS[0] if is_cli else "Claude",
                "windowHint": redact_and_compress(custom_title or ws, 20),
                "fallbacks": TERMINAL_FALLBACKS[1:] if is_cli else list(TERMINAL_FALLBACKS),
            },
            "priority": 105 if state == "APPROVAL" else (95 if state == "RUN" else 55),
            "ts": mt,
            "_dedupe_key": dedupe_key,
        })

    # Rank APPROVAL > RUN > WARN > DONE > IDLE BEFORE deduplicating so a completed session can never hide an active/approval one
    items.sort(key=lambda x: (
        4 if x.get("state") == "APPROVAL" else (3 if x.get("state") == "RUN" else (2 if x.get("state") == "WARN" else (1 if x.get("state") == "DONE" else 0))),
        x.get("ts", 0),
    ), reverse=True)
    deduped_items: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()
    for it in items:
        dk = it.pop("_dedupe_key", "")
        if dk and dk in seen_keys:
            continue
        if dk:
            seen_keys.add(dk)
        deduped_items.append(it)

    return _prioritize_agent_items(deduped_items, limit=3)


# ---------- Source 3: Codex ----------

def _codex_root() -> Path:
    return _resolve_agent_root("CODEX_HOME", (".codex",))


def _load_codex_history_map() -> Dict[str, str]:
    hist = _codex_root() / "history.jsonl"
    result: Dict[str, str] = {}
    if not hist.is_file():
        return result
    _, tail_lines = read_head_tail(str(hist), head_bytes=0, tail_bytes=65536)
    for ln in tail_lines:
        try:
            o = json.loads(ln)
            if not isinstance(o, dict):
                continue
            sid = o.get("session_id")
            txt = o.get("text")
            if sid and txt:
                c = redact_and_compress(str(txt), 22)
                if c:
                    result[str(sid)] = c
        except Exception:
            continue
    return result


def _extract_codex_summary_text(summary_field: Any) -> str:
    if isinstance(summary_field, str) and summary_field.strip():
        return extract_reasoning_snippet(summary_field, REASONING_SNIPPET_MAX)
    if isinstance(summary_field, list):
        for elem in reversed(summary_field):
            if isinstance(elem, dict):
                txt = elem.get("text") or elem.get("summary_text")
                if isinstance(txt, str) and txt.strip():
                    snip = extract_reasoning_snippet(txt, REASONING_SNIPPET_MAX)
                    if snip:
                        return snip
            elif isinstance(elem, str) and elem.strip():
                snip = extract_reasoning_snippet(elem, REASONING_SNIPPET_MAX)
                if snip:
                    return snip
    return ""


def collect_codex(now: float, lang: str = "en", reasoning_mode: bool = True) -> List[Dict[str, Any]]:
    candidates = _find_recent_codex_session_files(now, MAX_AGE_SECONDS)
    if not candidates:
        return []

    history_map = _load_codex_history_map()
    approvals = _load_active_approvals(now)

    items: List[Dict[str, Any]] = []
    seen_ws: Dict[str, int] = {}

    for mt, path in candidates[:24]:
        head_lines, tail_lines = read_head_tail(str(path))
        cwd = ""
        session_id = ""
        originator = ""
        source_kind = ""
        last_phase = ""
        last_reasoning_summary = ""
        last_agent_thought = ""
        task_state = "unknown"
        saw_active_tail_activity = False
        first_user_msg = ""
        pending_approval_kind = ""
        approval_snippet = ""
        pending_input_calls: Dict[str, str] = {}

        for ln in head_lines:
            try:
                o = json.loads(ln)
            except Exception:
                if not cwd:
                    m = re.search(r'"cwd"\s*:\s*"([^"]+)"', ln)
                    if m:
                        cwd = m.group(1)
                if not session_id:
                    m = re.search(r'"(?:session_id|id)"\s*:\s*"([0-9a-f\-]{16,})"', ln)
                    if m:
                        session_id = m.group(1)
                continue
            if not isinstance(o, dict):
                continue
            t = o.get("type")
            p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            if t in ("session_meta", "turn_context"):
                if not cwd and isinstance(p.get("cwd"), str):
                    cwd = p["cwd"]
                if not session_id and isinstance(p.get("id") or p.get("session_id"), str):
                    session_id = str(p.get("id") or p.get("session_id"))
                if not originator and isinstance(p.get("originator"), str):
                    originator = p["originator"]
                if not source_kind and isinstance(p.get("source"), str):
                    source_kind = p["source"]
            elif t == "response_item" and p.get("type") == "message" and p.get("role") == "user" and not first_user_msg:
                for blk in (p.get("content") or []):
                    if isinstance(blk, dict) and blk.get("type") in ("input_text", "text") and blk.get("text"):
                        txt = str(blk["text"])
                        if not txt.startswith("# AGENTS.md") and "<environment_context>" not in txt:
                            first_user_msg = redact_and_compress(txt, 22)
                            if first_user_msg:
                                break

        codex_turn_events = 0
        last_codex_turn_line = ""
        for ln in tail_lines:
            try:
                o = json.loads(ln)
            except Exception:
                continue
            if not isinstance(o, dict):
                continue
            t = o.get("type")
            p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            pt = p.get("type")
            if (t == "event_msg" and pt in ("task_started", "task_complete", "turn_aborted")) or (
                t == "response_item" and pt == "message"
            ):
                codex_turn_events += 1
                last_codex_turn_line = ln[:240]
            if t == "event_msg":
                if pt == "task_started":
                    task_state = "started"
                    # Clear stale reasoning/phase/approval from any previous completed turn
                    last_phase = ""
                    last_reasoning_summary = ""
                    last_agent_thought = ""
                    pending_approval_kind = ""
                    approval_snippet = ""
                    pending_input_calls.clear()
                elif pt == "task_complete":
                    task_state = "complete"
                    pending_approval_kind = ""
                    pending_input_calls.clear()
                elif pt == "turn_aborted":
                    task_state = "aborted"
                    pending_approval_kind = ""
                    pending_input_calls.clear()
                elif pt in (
                    "exec_approval_request",
                    "apply_patch_approval_request",
                    "patch_approval_request",
                    "mcp_tool_call_approval_request",
                    "approval_requested",
                    "elicitation_request",
                    "request_user_input",
                ):
                    saw_active_tail_activity = True
                    pending_approval_kind = "question" if pt in ("elicitation_request", "request_user_input") else "approval"
                    q_snip = _extract_question_preview(p)
                    if q_snip:
                        approval_snippet = q_snip
                elif pt == "item_completed":
                    saw_active_tail_activity = True
                    pending_approval_kind = ""
                    item = p.get("item") if isinstance(p.get("item"), dict) else {}
                    itype = item.get("type", "")
                    if itype == "CommandExecution":
                        last_phase = _t(lang, "phase_cmd")
                    elif itype == "Reasoning":
                        last_phase = _t(lang, "phase_reason")
                        rs = _extract_codex_summary_text(item.get("summary") or item.get("summary_text") or item.get("content"))
                        if rs:
                            last_reasoning_summary = rs
                    elif itype == "AgentMessage":
                        last_phase = _t(lang, "phase_reply")
                        for blk in (item.get("content") or []):
                            if isinstance(blk, dict) and blk.get("text"):
                                snip = extract_reasoning_snippet(str(blk["text"]), REASONING_SNIPPET_MAX)
                                if snip:
                                    last_agent_thought = snip
                    elif itype == "FileChange":
                        last_phase = _t(lang, "phase_edit")
                elif pt in ("token_count", "agent_reasoning"):
                    saw_active_tail_activity = True
            elif t == "response_item":
                if pt == "message" and p.get("role") == "user":
                    pending_approval_kind = ""
                    approval_snippet = ""
                    pending_input_calls.clear()
                elif pt == "reasoning":
                    saw_active_tail_activity = True
                    last_phase = _t(lang, "phase_reason")
                    rs = _extract_codex_summary_text(p.get("summary"))
                    if rs:
                        last_reasoning_summary = rs
                elif pt == "message" and p.get("role") == "assistant":
                    saw_active_tail_activity = True
                    for blk in (p.get("content") or []):
                        if isinstance(blk, dict) and blk.get("text"):
                            snip = extract_reasoning_snippet(str(blk["text"]), REASONING_SNIPPET_MAX)
                            if snip:
                                last_agent_thought = snip
                elif pt in ("custom_tool_call", "function_call"):
                    saw_active_tail_activity = True
                    fname = str(p.get("name", ""))
                    last_phase = tool_name_to_phase(fname, lang)
                    if fname in ("request_user_input", "request_user_input_async", "ask_user_question", "ask_question", "confirm"):
                        cid = str(p.get("call_id") or p.get("id") or fname)
                        q_snip = _extract_question_preview(p.get("arguments") or p.get("input"))
                        pending_input_calls[cid] = q_snip or fname
                        if q_snip:
                            approval_snippet = q_snip
                elif pt in ("custom_tool_call_output", "function_call_output"):
                    saw_active_tail_activity = True
                    pending_approval_kind = ""
                    cid = str(p.get("call_id") or p.get("id") or "")
                    if cid:
                        pending_input_calls.pop(cid, None)
                    else:
                        pending_input_calls.clear()

        # If a long turn pushed task_started past the 96KB tail window, scan backwards to recover exact state
        if task_state == "unknown":
            recovered = _find_last_codex_task_state(str(path))
            if recovered != "unknown":
                task_state = recovered
            elif saw_active_tail_activity:
                task_state = "started"

        # An explicitly started Codex turn without task_complete/turn_aborted must not flip to DONE at 111s
        if pending_input_calls and not pending_approval_kind:
            pending_approval_kind = "question"

        orig_low = originator.lower()
        src_low = source_kind.lower()
        is_cli = ("desktop" not in orig_low) and (
            src_low in ("cli", "exec") or "cli" in orig_low or "exec" in orig_low
        )
        surface = "cli" if is_cli else "desktop"

        ws = clean_workspace_name(cwd)
        norm_cwd = _normalize_cwd_for_match(cwd)
        ws_identity = norm_cwd or (ws.lower() if ws else f"sess-{session_id[:6]}")
        ws_key = f"{surface}:{ws_identity}"

        hook_hit = _match_hook_approval(
            approvals,
            "codex",
            session_id or path.stem,
            norm_cwd,
            mt,
            is_terminal_done=(task_state in ("complete", "aborted")),
        )
        if hook_hit and not pending_approval_kind:
            pending_approval_kind = str(hook_hit.get("kind") or "approval")

        is_awaiting_approval = (
            bool(pending_approval_kind)
            and task_state not in ("complete", "aborted")
            and (now - mt <= RECENT_DONE_SECONDS)
        )
        task_in_progress = task_state == "started"
        is_running = (not is_awaiting_approval) and (
            (task_in_progress and (now - mt <= LONG_RUNNING_GRACE_SECONDS))
            or (task_state == "unknown" and (now - mt <= ACTIVE_WINDOW_SECONDS))
        )
        thought = last_reasoning_summary or last_agent_thought

        codex_uuid = session_id if _UUID_RE.match(session_id) else ""
        base_tag = "CODEX CLI" if is_cli else "CODEX"
        action_obj = {
            "type": "session" if codex_uuid else "app",
            "provider": "codex",
            "surface": surface,
            "sessionId": codex_uuid,
            "target": TERMINAL_FALLBACKS[0] if is_cli else "Codex",
            "windowHint": ws,
            "fallbacks": TERMINAL_FALLBACKS[1:] if is_cli else (["ChatGPT"] + list(TERMINAL_FALLBACKS)),
        }

        gist = history_map.get(session_id, "") or first_user_msg
        if ws and gist and ws.lower() not in gist.lower() and len(gist) <= 16:
            base_title = f"{ws} · {gist}"
        elif ws:
            fallback_phase = _t(lang, "work_done") if task_state == "complete" else _t(lang, "work_progress")
            base_title = f"{ws} · {last_phase or fallback_phase}"
        elif gist:
            base_title = gist
        else:
            base_title = f"Codex · {last_phase or _t(lang, 'codex_fallback')}"

        approval_meta = _t(lang, "question_wait") if pending_approval_kind == "question" else _t(lang, "approval_wait")

        if ws_key in seen_ws:
            existing = items[seen_ws[ws_key]]
            if is_awaiting_approval:
                existing["_approval_workers"] = existing.get("_approval_workers", 0) + 1
                existing["_active_workers"] = existing.get("_active_workers", 0) + 1
                if existing["state"] != "APPROVAL":
                    existing["id"] = f"codex-{session_id or path.stem}"
                    existing["state"] = "APPROVAL"
                    existing["tone"] = "gold"
                    existing["icon"] = "✦"
                    existing["reasoning"] = False
                    existing["freshDone"] = False
                    existing["ackKey"] = ""
                    existing["priority"] = 106
                    existing["ts"] = mt
                    existing["action"] = action_obj
                    prompt_body = approval_snippet or thought
                    existing["title"] = (
                        _format_reasoning_headline(ws, prompt_body, REASONING_HEADLINE_MAX)
                        if (reasoning_mode and prompt_body)
                        else redact_and_compress(base_title, 30)
                    )
                    existing["meta"] = approval_meta
                    existing["blindTitle"] = _t(lang, "codex_approval", n=seen_ws[ws_key] + 1)
                    existing["blindMeta"] = "APPROVAL"
                continue
            if is_running:
                existing["_active_workers"] = existing.get("_active_workers", 0) + 1
            if is_running and existing["state"] not in ("RUN", "APPROVAL"):
                existing["id"] = f"codex-{session_id or path.stem}"
                existing["state"] = "RUN"
                existing["tone"] = "amber"
                existing["freshDone"] = False
                existing["ackKey"] = ""
                existing["priority"] = 90
                existing["ts"] = mt
                existing["action"] = action_obj
                if reasoning_mode and thought:
                    existing["title"] = _format_reasoning_headline(ws, thought, REASONING_HEADLINE_MAX)
                    existing["icon"] = "💭"
                    existing["reasoning"] = True
                    existing["meta"] = last_phase or _t(lang, "thinking")
                    existing["blindTitle"] = _t(lang, "codex_thinking", n=seen_ws[ws_key] + 1)
                    existing["blindMeta"] = "THINKING"
                else:
                    existing["title"] = redact_and_compress(base_title, 30)
                    existing["icon"] = "●"
                    existing["reasoning"] = False
                    existing["meta"] = last_phase or _t(lang, "running")
                    existing["blindTitle"] = _t(lang, "codex_active", n=seen_ws[ws_key] + 1)
                    existing["blindMeta"] = "ACTIVE"
            elif is_running and existing["state"] == "RUN" and reasoning_mode and thought and not existing.get("reasoning"):
                existing["id"] = f"codex-{session_id or path.stem}"
                existing["title"] = _format_reasoning_headline(ws, thought, REASONING_HEADLINE_MAX)
                existing["icon"] = "💭"
                existing["reasoning"] = True
                existing["meta"] = last_phase or _t(lang, "thinking")
                existing["blindTitle"] = _t(lang, "codex_thinking", n=seen_ws[ws_key] + 1)
                existing["blindMeta"] = "THINKING"
                existing["action"] = action_obj
                existing["ts"] = mt
            elif is_running and existing["state"] == "RUN" and existing["action"].get("type") != "session" and action_obj.get("type") == "session":
                existing["action"] = action_obj
            continue

        is_reasoning = False
        fresh_done = False
        ack_key = ""
        if is_awaiting_approval:
            state, tone, icon = "APPROVAL", "gold", "✦"
            prompt_body = approval_snippet or thought
            if reasoning_mode and prompt_body:
                display_title = _format_reasoning_headline(ws, prompt_body, REASONING_HEADLINE_MAX)
            else:
                display_title = redact_and_compress(base_title, 30)
            meta = approval_meta
            blind_title = _t(lang, "codex_approval", n=len(items) + 1)
            blind_meta = "APPROVAL"
        elif is_running:
            state, tone = "RUN", "amber"
            if reasoning_mode and thought:
                is_reasoning = True
                icon = "💭"
                display_title = _format_reasoning_headline(ws, thought, REASONING_HEADLINE_MAX)
                meta = last_phase or _t(lang, "thinking")
                blind_title = _t(lang, "codex_thinking", n=len(items) + 1)
                blind_meta = "THINKING"
            else:
                icon = "●"
                display_title = redact_and_compress(base_title, 30)
                meta = _t(lang, "running") if (last_phase and last_phase in display_title) else (last_phase or _t(lang, "running"))
                blind_title = _t(lang, "codex_active", n=len(items) + 1)
                blind_meta = "ACTIVE"
        elif task_state == "aborted":
            state, tone, icon = "WARN", "red", "!"
            display_title = redact_and_compress(base_title, 30)
            meta = f"{_t(lang, 'aborted')} · {format_age(mt, now, lang)}"
            blind_title = _t(lang, "codex_aborted", n=len(items) + 1)
            blind_meta = format_age_blind(mt, now)
        elif task_state != "started" and now - mt <= RECENT_DONE_SECONDS:
            state, tone, icon = "DONE", "green", "✓"
            display_title = redact_and_compress(base_title, 30)
            cx_sig = hashlib.sha1(f"{codex_turn_events}|{last_codex_turn_line}".encode("utf-8", "ignore")).hexdigest()[:12]
            meta, fresh_done, ack_key = _format_done_meta(mt, now, lang, turn_sig=cx_sig)
            blind_title = _t(lang, "codex_done", n=len(items) + 1)
            blind_meta = format_age_blind(mt, now)
        else:
            state, tone, icon = "IDLE", "amber", "◌"
            display_title = redact_and_compress(base_title, 30)
            meta = format_age(mt, now, lang)
            blind_title = _t(lang, "codex_idle", n=len(items) + 1)
            blind_meta = format_age_blind(mt, now)

        seen_ws[ws_key] = len(items)
        items.append({
            "id": f"codex-{session_id or path.stem}",
            "source": "codex",
            "tag": base_tag,
            "state": state,
            "tone": tone,
            "icon": icon,
            "reasoning": is_reasoning,
            "title": display_title,
            "meta": meta,
            "blindTitle": blind_title,
            "blindMeta": blind_meta,
            "freshDone": fresh_done,
            "ackKey": ack_key,
            "action": action_obj,
            "priority": 106 if state == "APPROVAL" else (90 if state == "RUN" else 50),
            "ts": mt,
            "_active_workers": 1 if state in ("RUN", "APPROVAL") else 0,
            "_approval_workers": 1 if state == "APPROVAL" else 0,
        })

    for idx, it in enumerate(items):
        active_w = it.pop("_active_workers", 1 if it.get("state") in ("RUN", "APPROVAL") else 0)
        appr_w = it.pop("_approval_workers", 1 if it.get("state") == "APPROVAL" else 0)
        if it["state"] == "APPROVAL":
            if active_w > 1:
                it["tag"] = f"{it['tag']}×{active_w}"
            if appr_w > 1:
                it["blindTitle"] = _t(lang, "codex_multi_approval", w=appr_w)
            else:
                it["blindTitle"] = _t(lang, "codex_approval", n=idx + 1)
        elif it["state"] == "RUN":
            if active_w > 1:
                it["tag"] = f"{it['tag']}×{active_w}"
                key = "codex_multi_thinking" if it.get("reasoning") else "codex_multi_active"
                it["blindTitle"] = _t(lang, key, w=active_w)
            else:
                key = "codex_thinking" if it.get("reasoning") else "codex_active"
                it["blindTitle"] = _t(lang, key, n=idx + 1)

    return _prioritize_agent_items(items, limit=3)


# ---------- Source 4: Remaining Quota / Rate Limits (Codex · Antigravity · Claude) ----------

_QUOTA_REFRESH_LOCK = threading.Lock()
_QUOTA_REFRESH_INFLIGHT = False
_QUOTA_LAST_ASYNC_ATTEMPT = 0.0
_QUOTA_ASYNC_MIN_INTERVAL = 15.0


def _load_quota_cache() -> Dict[str, Any]:
    if not QUOTA_CACHE_PATH.is_file() or QUOTA_CACHE_PATH.is_symlink():
        return {}
    try:
        raw = json.loads(QUOTA_CACHE_PATH.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_quota_cache(cache: Dict[str, Any]) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(STATE_DIR, 0o700)
        except OSError:
            pass
        lock_path = STATE_DIR / ".quota.lock"
        with open(lock_path, "a+") as lock_f:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
            try:
                _atomic_write_private_json(QUOTA_CACHE_PATH, cache)
            finally:
                fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass


def _clamp_pct(val: Any) -> Optional[int]:
    if type(val) not in (int, float) or not math.isfinite(val):
        return None
    return max(0, min(100, int(round(val))))


def _parse_reset_timestamp(val: Any) -> Optional[float]:
    """Parse Unix seconds/millis or ISO-8601 UTC reset timestamp."""
    if type(val) in (int, float) and math.isfinite(val) and val > 0:
        return float(val) / 1000.0 if float(val) > 1e12 else float(val)
    if isinstance(val, str) and val.strip():
        s = val.strip()
        try:
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            return datetime.fromisoformat(s).timestamp()
        except Exception:
            return None
    return None


def _safe_ts(entry: Any) -> float:
    """Safely extract numeric Unix timestamp from a cache entry, returning 0.0 on corrupt data."""
    if not isinstance(entry, dict):
        return 0.0
    ts = entry.get("ts", 0.0)
    if type(ts) in (int, float) and math.isfinite(ts):
        return float(ts)
    return 0.0


def _is_cache_fresh(entry: Any, now: float, ttl: float) -> bool:
    if not isinstance(entry, dict):
        return False
    ts = _safe_ts(entry)
    if ts <= 0.0:
        return False
    age = now - ts
    return -60.0 <= age < ttl


def _normalize_cached_quota_entry(
    entry: Any,
    default_label: str,
    now: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Ensure cached quota entries carry valid label/text/minPct and auto-clear expired reset windows."""
    if not isinstance(entry, dict):
        return None
    text = entry.get("text")
    if not isinstance(text, str) or not text:
        return None
    out = dict(entry)
    out["label"] = str(entry.get("label") or default_label)

    # Re-evaluate persisted 5h/7d reset timestamps so cached 0% alerts clear as soon as reset passes
    windows = entry.get("windows")
    if now is not None and isinstance(windows, dict):
        fh = windows.get("5h") if isinstance(windows.get("5h"), dict) else None
        sd = windows.get("7d") if isinstance(windows.get("7d"), dict) else None
        fh_r: Optional[int] = None
        sd_r: Optional[int] = None
        if fh is not None and _clamp_pct(fh.get("rem")) is not None:
            fh_reset = _parse_reset_timestamp(fh.get("resetsAt"))
            fh_r = 100 if (fh_reset is not None and fh_reset <= now) else _clamp_pct(fh.get("rem"))
        if sd is not None and _clamp_pct(sd.get("rem")) is not None:
            sd_reset = _parse_reset_timestamp(sd.get("resetsAt"))
            sd_r = 100 if (sd_reset is not None and sd_reset <= now) else _clamp_pct(sd.get("rem"))
        vals = [v for v in (fh_r, sd_r) if v is not None]
        if vals:
            if fh_r is not None and sd_r is not None:
                out["text"] = f"{fh_r}%/{sd_r}%"
            elif fh_r is not None:
                out["text"] = f"{fh_r}%(5h)"
            else:
                out["text"] = f"{sd_r}%(7d)"
            out["minPct"] = min(vals)
            return out

    raw_min = out.get("minPct")
    if type(raw_min) in (int, float) and math.isfinite(raw_min):
        out["minPct"] = max(0, min(100, int(round(raw_min))))
    else:
        out["minPct"] = 100
    return out


def _read_codex_quota_passive(now: float) -> Optional[Dict[str, Any]]:
    """Read remaining Codex rate_limits directly from the newest local session JSONL (0 network)."""
    files = _find_recent_codex_session_files(now, max_age=7 * 86400)
    if not files:
        return None

    for _, path in files[:6]:
        _, tail = read_head_tail(str(path), head_bytes=0, tail_bytes=98304)
        for ln in reversed(tail):
            try:
                o = json.loads(ln)
            except Exception:
                continue
            if not isinstance(o, dict) or o.get("type") != "event_msg":
                continue
            p = o.get("payload")
            if not isinstance(p, dict) or p.get("type") != "token_count":
                continue
            rl = p.get("rate_limits")
            if not isinstance(rl, dict):
                continue
            windows: List[Tuple[str, int]] = []
            for key in ("primary", "secondary"):
                w = rl.get(key)
                if not isinstance(w, dict):
                    continue
                used = _clamp_pct(w.get("used_percent"))
                if used is None:
                    continue
                reset_ts = _parse_reset_timestamp(w.get("resets_at"))
                if reset_ts is not None and reset_ts <= now:
                    rem = 100
                else:
                    rem = max(0, 100 - used)
                mins = w.get("window_minutes")
                label = "5h" if mins == 300 else ("7d" if mins == 10080 else (f"{int(mins // 60)}h" if type(mins) in (int, float) and mins >= 60 else ""))
                windows.append((label, rem))
            if windows:
                min_rem = min(r for _, r in windows)
                parts = [f"{r}%({lbl})" if lbl else f"{r}%" for lbl, r in windows[:2]]
                return {"label": "CODEX", "text": "/".join(parts), "minPct": min_rem, "ts": now}
    return None


def _find_agy_bin() -> Optional[str]:
    for cand in [
        shutil.which("agy"),
        str(HOME / ".local" / "bin" / "agy"),
        str(HOME / ".gemini" / "antigravity" / "bin" / "agy"),
    ]:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _parse_agy_usage_response(resp_text: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    if not resp_text:
        return None
    five_h: Optional[int] = None
    weekly: Optional[int] = None
    five_h_reset: Optional[float] = None
    weekly_reset: Optional[float] = None
    for ln in resp_text.splitlines():
        cols = [c.strip() for c in ln.split("\t")]
        if len(cols) < 3:
            continue
        group, metric, pct_s = cols[0].lower(), cols[1].lower(), cols[2].rstrip("%")
        if not pct_s.isdigit():
            continue
        pct = max(0, min(100, int(pct_s)))
        reset_ts = _parse_reset_timestamp(cols[3]) if len(cols) >= 4 else None
        if now is not None and reset_ts is not None and reset_ts <= now:
            pct = 100
        if "gemini" in group or (five_h is None and weekly is None):
            if "five hour" in metric or "5" in metric:
                if five_h is None or pct < five_h:
                    five_h = pct
                    five_h_reset = reset_ts
            elif "week" in metric:
                if weekly is None or pct < weekly:
                    weekly = pct
                    weekly_reset = reset_ts
    vals = [v for v in (five_h, weekly) if v is not None]
    if not vals:
        return None
    if five_h is not None and weekly is not None:
        text = f"{five_h}%/{weekly}%"
    elif five_h is not None:
        text = f"{five_h}%(5h)"
    else:
        text = f"{weekly}%(7d)"
    windows: Dict[str, Any] = {}
    if five_h is not None:
        windows["5h"] = {"rem": five_h, "resetsAt": five_h_reset}
    if weekly is not None:
        windows["7d"] = {"rem": weekly, "resetsAt": weekly_reset}
    return {"label": "AGY", "text": text, "minPct": min(vals), "windows": windows}


def _build_quota_fallback(
    cached: Optional[Dict[str, Any]],
    default_label: str,
    now: float,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """Build cache fallback entry on refresh error while preserving label, minPct, and windows/resetsAt."""
    if cached:
        fallback: Dict[str, Any] = {
            "ts": now,
            "label": cached["label"],
            "text": cached["text"],
            "minPct": cached.get("minPct", 100),
        }
        if isinstance(cached.get("windows"), dict):
            fallback["windows"] = cached["windows"]
        return fallback, fallback
    empty: Dict[str, Any] = {"ts": now, "label": default_label, "text": ""}
    return None, empty


def _read_agy_quota(now: float, cache: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Read Antigravity quota via official `agy usage --json`, cached for 5 minutes."""
    cached = _normalize_cached_quota_entry(cache.get("antigravity"), "AGY", now=now)
    raw_cached = cache.get("antigravity")
    if _is_cache_fresh(raw_cached, now, AGY_QUOTA_TTL):
        return cached, False
    if HOME != Path.home():
        return None, False
    agy_bin = _find_agy_bin()
    if not agy_bin:
        ret, entry = _build_quota_fallback(cached, "AGY", now)
        cache["antigravity"] = entry
        return ret, True
    try:
        r = subprocess.run([agy_bin, "usage", "--json"], capture_output=True, text=True, timeout=4.0)
        if r.returncode == 0 and r.stdout.strip():
            obj = json.loads(r.stdout)
            parsed = _parse_agy_usage_response(str(obj.get("response") or ""), now=now) if isinstance(obj, dict) else None
            if parsed:
                parsed["ts"] = now
                cache["antigravity"] = parsed
                return parsed, True
    except Exception:
        pass
    ret, entry = _build_quota_fallback(cached, "AGY", now)
    cache["antigravity"] = entry
    return ret, True


def _read_claude_keychain_token(config_dir: Path) -> Optional[str]:
    if sys.platform != "darwin" or HOME != Path.home():
        return None
    default_dir = HOME / ".claude"
    try:
        if os.path.realpath(config_dir) == os.path.realpath(default_dir):
            svc = "Claude Code-credentials"
        else:
            h8 = hashlib.sha256(str(config_dir).encode("utf-8")).hexdigest()[:8]
            svc = f"Claude Code-credentials-{h8}"
        r = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", svc, "-w"],
            capture_output=True, text=True, timeout=2.5,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return None
        obj = json.loads(r.stdout.strip())
        oa = obj.get("claudeAiOauth") if isinstance(obj, dict) else None
        if not isinstance(oa, dict):
            return None
        tok = oa.get("accessToken")
        exp = oa.get("expiresAt") or 0
        if not isinstance(tok, str) or not tok:
            return None
        exp_sec = float(exp) / 1000.0 if float(exp) > 1e12 else float(exp)
        if exp_sec and exp_sec < time.time() + 30:
            return None
        return tok
    except Exception:
        return None


def _format_claude_quota(
    five_h_used: Any,
    seven_d_used: Any,
    now: Optional[float] = None,
    five_h_resets_at: Any = None,
    seven_d_resets_at: Any = None,
) -> Optional[Dict[str, Any]]:
    fh_u = _clamp_pct(five_h_used)
    sd_u = _clamp_pct(seven_d_used)
    fh_r = (100 - fh_u) if fh_u is not None else None
    sd_r = (100 - sd_u) if sd_u is not None else None
    fh_reset = _parse_reset_timestamp(five_h_resets_at)
    sd_reset = _parse_reset_timestamp(seven_d_resets_at)
    if now is not None:
        if fh_r is not None and fh_reset is not None and fh_reset <= now:
            fh_r = 100
        if sd_r is not None and sd_reset is not None and sd_reset <= now:
            sd_r = 100
    vals = [v for v in (fh_r, sd_r) if v is not None]
    if not vals:
        return None
    if fh_r is not None and sd_r is not None:
        text = f"{fh_r}%/{sd_r}%"
    elif fh_r is not None:
        text = f"{fh_r}%(5h)"
    else:
        text = f"{sd_r}%(7d)"
    windows: Dict[str, Any] = {}
    if fh_r is not None:
        windows["5h"] = {"rem": fh_r, "resetsAt": fh_reset}
    if sd_r is not None:
        windows["7d"] = {"rem": sd_r, "resetsAt": sd_reset}
    return {"label": "CLAUDE", "text": text, "minPct": min(vals), "windows": windows}


def _read_claude_quota(now: float, cache: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Read Claude Code quota from passive hook file (~/.agent-ticker/claude-quota.json) or 15m cached OAuth."""
    # Source A: passive local hook file
    passive = _read_claude_passive_quota(now)
    if passive:
        return passive, False

    raw_cached = cache.get("claude")
    cached = _normalize_cached_quota_entry(raw_cached, "CLAUDE", now=now)
    if _is_cache_fresh(raw_cached, now, CLAUDE_QUOTA_TTL):
        return cached, False
    if HOME != Path.home():
        return None, False

    # Source B: 15-minute TTL cached OAuth usage query
    config_dirs: List[Path] = []
    primary = _resolve_agent_root("CLAUDE_CONFIG_DIR", (".claude",))
    config_dirs.append(primary)
    alt = HOME / ".claude-accounts"
    if alt.is_dir():
        for p in sorted(alt.iterdir()):
            if p.is_dir() and p not in config_dirs:
                config_dirs.append(p)
    default_dir = HOME / ".claude"
    if default_dir not in config_dirs:
        config_dirs.append(default_dir)

    tok = None
    for cdir in config_dirs[:4]:
        tok = _read_claude_keychain_token(cdir)
        if tok:
            break
    if not tok:
        ret, entry = _build_quota_fallback(cached, "CLAUDE", now)
        cache["claude"] = entry
        return ret, True

    try:
        req = urllib.request.Request(
            "https://api.anthropic.com/api/oauth/usage",
            headers={
                "Authorization": f"Bearer {tok}",
                "Content-Type": "application/json",
                "anthropic-beta": "oauth-2025-04-20",
                "User-Agent": "claude-code/2.1.300",
            },
        )
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            u = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if isinstance(u, dict):
            fh = u.get("five_hour") if isinstance(u.get("five_hour"), dict) else {}
            sd = u.get("seven_day") if isinstance(u.get("seven_day"), dict) else {}
            parsed = _format_claude_quota(
                fh.get("utilization"),
                sd.get("utilization"),
                now=now,
                five_h_resets_at=fh.get("resets_at"),
                seven_d_resets_at=sd.get("resets_at"),
            )
            if parsed:
                parsed["ts"] = now
                cache["claude"] = parsed
                return parsed, True
    except Exception:
        pass

    ret, entry = _build_quota_fallback(cached, "CLAUDE", now)
    cache["claude"] = entry
    return ret, True


def _read_claude_passive_quota(now: float) -> Optional[Dict[str, Any]]:
    if CLAUDE_PASSIVE_QUOTA_PATH.is_file() and not CLAUDE_PASSIVE_QUOTA_PATH.is_symlink():
        try:
            st = CLAUDE_PASSIVE_QUOTA_PATH.stat()
            if now - st.st_mtime <= 1800:
                raw = json.loads(CLAUDE_PASSIVE_QUOTA_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    parsed = _format_claude_quota(
                        raw.get("five_hour_used"),
                        raw.get("seven_day_used"),
                        now=now,
                        five_h_resets_at=raw.get("five_hour_resets_at"),
                        seven_d_resets_at=raw.get("seven_day_resets_at"),
                    )
                    if parsed:
                        parsed["ts"] = st.st_mtime
                        return parsed
        except Exception:
            pass
    return None


def _run_quota_refresh_background() -> None:
    global _QUOTA_REFRESH_INFLIGHT
    try:
        now = time.time()
        cache = _load_quota_cache()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_agy = pool.submit(_read_agy_quota, now, cache)
            f_cl = pool.submit(_read_claude_quota, now, cache)
            _, agy_dirty = f_agy.result()
            _, cl_dirty = f_cl.result()
        if agy_dirty or cl_dirty:
            _save_quota_cache(cache)
    except Exception:
        pass
    finally:
        with _QUOTA_REFRESH_LOCK:
            _QUOTA_REFRESH_INFLIGHT = False


def _trigger_async_quota_refresh(now: float) -> bool:
    global _QUOTA_REFRESH_INFLIGHT, _QUOTA_LAST_ASYNC_ATTEMPT
    if HOME != Path.home():
        return False
    with _QUOTA_REFRESH_LOCK:
        if _QUOTA_REFRESH_INFLIGHT:
            return False
        if now - _QUOTA_LAST_ASYNC_ATTEMPT < _QUOTA_ASYNC_MIN_INTERVAL:
            return False
        _QUOTA_REFRESH_INFLIGHT = True
        _QUOTA_LAST_ASYNC_ATTEMPT = now
    t = threading.Thread(target=_run_quota_refresh_background, daemon=True)
    t.start()
    return True


def collect_quota(now: float, lang: str = "en", non_blocking: bool = False) -> List[Dict[str, Any]]:
    cache = _load_quota_cache()
    codex_q = _read_codex_quota_passive(now)

    if non_blocking:
        raw_agy = cache.get("antigravity")
        agy_stale = not _is_cache_fresh(raw_agy, now, AGY_QUOTA_TTL)
        agy_q = _normalize_cached_quota_entry(raw_agy, "AGY", now=now)

        cl_q = _read_claude_passive_quota(now)
        cl_stale = False
        if cl_q is None:
            raw_cl = cache.get("claude")
            cl_stale = not _is_cache_fresh(raw_cl, now, CLAUDE_QUOTA_TTL)
            cl_q = _normalize_cached_quota_entry(raw_cl, "CLAUDE", now=now)

        if agy_stale or cl_stale:
            _trigger_async_quota_refresh(now)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_agy = pool.submit(_read_agy_quota, now, cache)
            f_cl = pool.submit(_read_claude_quota, now, cache)
            agy_q, agy_dirty = f_agy.result()
            cl_q, cl_dirty = f_cl.result()

        if agy_dirty or cl_dirty:
            _save_quota_cache(cache)

    entries = [q for q in (agy_q, codex_q, cl_q) if isinstance(q, dict) and q.get("text")]
    if not entries:
        return []

    summary = " · ".join(f"{e.get('label') or 'QUOTA'} {e['text']}" for e in entries)
    min_pct = min(int(e.get("minPct", 100)) for e in entries)
    if min_pct < 15:
        state, tone, icon = "ERR", "red", "!"
        meta = _t(lang, "quota_low")
    elif min_pct < 40:
        state, tone, icon = "WARN", "amber", "⚡"
        meta = _t(lang, "quota_meta")
    else:
        state, tone, icon = "OK", "green", "⚡"
        meta = _t(lang, "quota_meta")

    return [{
        "id": "quota-summary",
        "source": "quota",
        "tag": "QUOTA",
        "state": state,
        "tone": tone,
        "icon": icon,
        "reasoning": False,
        "title": summary,
        "meta": meta,
        "blindTitle": summary,
        "blindMeta": "QUOTA",
        "action": {"type": "none", "target": ""},
        "priority": 88 if state == "ERR" else 78,
        "ts": now,
    }]


# ---------- Source 5: Local Mac System Metrics (Zero External Dependencies) ----------

def _read_cpu_pct() -> Optional[int]:
    try:
        ncpu = max(1, os.cpu_count() or 1)
        out = subprocess.check_output(["ps", "-A", "-o", "%cpu"], text=True, timeout=1.2)
        total = 0.0
        for ln in out.splitlines()[1:]:
            try:
                v = float(ln.strip())
                if math.isfinite(v) and v >= 0:
                    total += v
            except ValueError:
                continue
        pct = int(round(min(100.0, max(0.0, total / ncpu))))
        return pct
    except Exception:
        try:
            load1 = os.getloadavg()[0]
            ncpu = max(1, os.cpu_count() or 1)
            return int(round(min(100.0, max(0.0, (load1 / ncpu) * 100.0))))
        except Exception:
            return None


_HW_MEMSIZE_CACHE: Optional[int] = None
_MAC_CHIP_CACHE: Optional[str] = None


def _read_mem_pct() -> Optional[int]:
    global _HW_MEMSIZE_CACHE
    try:
        if _HW_MEMSIZE_CACHE is None:
            _HW_MEMSIZE_CACHE = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=1.0).strip())
        total_bytes = _HW_MEMSIZE_CACHE
        if total_bytes <= 0:
            return None
        vm_out = subprocess.check_output(["vm_stat"], text=True, timeout=1.0)
        page_size = 16384
        m_ps = re.search(r"page size of (\d+) bytes", vm_out)
        if m_ps:
            page_size = int(m_ps.group(1))
        pages: Dict[str, int] = {}
        for ln in vm_out.splitlines():
            if ":" not in ln:
                continue
            k, v = ln.split(":", 1)
            digits = v.strip().rstrip(".")
            if digits.isdigit():
                pages[k.strip()] = int(digits)
        used_pages = (
            pages.get("Pages active", 0)
            + pages.get("Pages wired down", 0)
            + pages.get("Pages occupied by compressor", 0)
        )
        pct = int(round(min(100.0, max(0.0, (used_pages * page_size / total_bytes) * 100.0))))
        return pct
    except Exception:
        return None


def _read_battery_str() -> str:
    try:
        out = subprocess.check_output(["pmset", "-g", "batt"], text=True, timeout=1.0)
        m = re.search(r"(\d{1,3})%;\s*([^;\n]+)", out)
        if not m:
            return ""
        pct = int(m.group(1))
        status = m.group(2).strip().lower()
        if "charging" in status and "discharging" not in status:
            return f"⚡{pct}%"
        return f"BAT {pct}%"
    except Exception:
        return ""


def _read_mac_chip() -> str:
    global _MAC_CHIP_CACHE
    if _MAC_CHIP_CACHE is not None:
        return _MAC_CHIP_CACHE
    try:
        brand = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=1.0).strip()
        brand = re.sub(r"^Apple\s+", "", brand)
        _MAC_CHIP_CACHE = redact_and_compress(brand, 14) or "macOS"
        return _MAC_CHIP_CACHE
    except Exception:
        return "macOS"


def collect_system(now: float, lang: str = "en") -> List[Dict[str, Any]]:
    cpu = _read_cpu_pct()
    mem = _read_mem_pct()
    batt = _read_battery_str()
    parts: List[str] = []
    if cpu is not None:
        parts.append(f"CPU {cpu}%")
    if mem is not None:
        parts.append(f"RAM {mem}%")
    if batt:
        parts.append(batt)
    if not parts:
        return []

    summary = " · ".join(parts)
    high = (mem is not None and mem >= 92) or (cpu is not None and cpu >= 92)
    warm = (mem is not None and mem >= 82) or (cpu is not None and cpu >= 80)
    tone = "red" if high else ("amber" if warm else "green")
    chip = _read_mac_chip()

    return [{
        "id": "sys-mac",
        "source": "system",
        "tag": "MAC",
        "state": "LOAD" if (high or warm) else "OK",
        "tone": tone,
        "icon": "■",
        "title": summary,
        "meta": chip,
        "blindTitle": summary,
        "blindMeta": _t(lang, "mac_host"),
        "action": {"type": "app", "target": "Activity Monitor"},
        "priority": 75,
        "ts": now,
    }]


# ---------- Source 5: Custom Push / Webhook Feed (~/.agent-ticker/custom.json) ----------

def collect_custom(now: float, lang: str = "en") -> List[Dict[str, Any]]:
    if not CUSTOM_FEED_PATH.is_file() or CUSTOM_FEED_PATH.is_symlink():
        return []
    try:
        data = json.loads(CUSTOM_FEED_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    entries = data if isinstance(data, list) else (data.get("items") if isinstance(data, dict) else [])
    if not isinstance(entries, list):
        return []

    out: List[Dict[str, Any]] = []
    for idx, it in enumerate(entries[:8]):
        if not isinstance(it, dict):
            continue
        exp = it.get("expiresAt")
        if type(exp) in (int, float) and math.isfinite(exp) and exp < now:
            continue
        title = redact_and_compress(str(it.get("title") or ""), 30)
        if not title:
            continue
        try:
            raw_prio = it.get("priority", 85)
            if isinstance(raw_prio, bool):
                continue
            priority = int(raw_prio)
        except (TypeError, ValueError, OverflowError):
            continue
        tag = re.sub(r"[^A-Za-z0-9가-힣_\-×]", "", str(it.get("tag") or "FEED"))[:10].upper() or "FEED"
        item_state = str(it.get("state") or "INFO").upper()
        default_tone = "gold" if item_state == "APPROVAL" else ("green" if item_state == "DONE" else "amber")
        tone = str(it.get("tone") or default_tone)
        if tone not in ("amber", "green", "cyan", "red", "gold"):
            tone = default_tone
        blind_raw = it.get("blindTitle")
        blind_title = redact_and_compress(str(blind_raw), 24) if blind_raw is not None else _t(lang, "custom_blind", n=idx + 1)
        default_meta = (
            _t(lang, "approval_wait")
            if item_state == "APPROVAL"
            else (_t(lang, "done_report") if item_state == "DONE" else _t(lang, "custom_meta"))
        )
        default_icon = "✦" if item_state == "APPROVAL" else ("✓" if item_state == "DONE" else "◆")
        out.append({
            "id": str(it.get("id") or f"custom-{idx}"),
            "source": "custom",
            "tag": tag,
            "state": item_state,
            "tone": tone,
            "icon": str(it.get("icon") or default_icon)[:2],
            "title": title,
            "meta": redact_and_compress(str(it.get("meta") or default_meta), 14),
            "blindTitle": blind_title,
            "blindMeta": "APPROVAL" if item_state == "APPROVAL" else ("DONE" if item_state == "DONE" else "FEED"),
            "freshDone": bool(item_state == "DONE"),
            "ackKey": str(it.get("ackKey") or it.get("expiresAt") or title) if item_state == "DONE" else "",
            "action": it.get("action") if isinstance(it.get("action"), dict) else {"type": "none", "target": ""},
            "priority": priority,
            "ts": now,
        })
    return out


# ---------- Aggregator ----------

def _load_configured_sources() -> Optional[List[str]]:
    """Respect enabledSources from ~/.agent-ticker/config.json when caller omits explicit sources."""
    cfg_path = STATE_DIR / "config.json"
    if not cfg_path.is_file() or cfg_path.is_symlink():
        return None
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        srcs = raw.get("enabledSources")
        if not isinstance(srcs, list):
            return None
        valid = set(VALID_SOURCES)
        filtered = [str(s) for s in srcs if isinstance(s, str) and s in valid]
        return filtered if filtered else None
    except Exception:
        return None


def collect_all(
    enabled_sources: Optional[List[str]] = None,
    lang: str = "en",
    reasoning_mode: bool = True,
    non_blocking_quota: bool = False,
) -> Dict[str, Any]:
    now = time.time()
    norm_lang = _normalize_lang(lang)
    if enabled_sources is not None:
        enabled = set(enabled_sources)
    else:
        configured = _load_configured_sources()
        enabled = set(configured) if configured is not None else set(VALID_SOURCES)

    items: List[Dict[str, Any]] = []
    if "antigravity" in enabled:
        items.extend(collect_antigravity(now, norm_lang, reasoning_mode=reasoning_mode))
    if "claude" in enabled:
        items.extend(collect_claude(now, norm_lang, reasoning_mode=reasoning_mode))
    if "codex" in enabled:
        items.extend(collect_codex(now, norm_lang, reasoning_mode=reasoning_mode))
    if "quota" in enabled:
        items.extend(collect_quota(now, norm_lang, non_blocking=non_blocking_quota))
    if "system" in enabled:
        items.extend(collect_system(now, norm_lang))
    if "custom" in enabled:
        items.extend(collect_custom(now, norm_lang))

    items.sort(key=lambda x: (
        4 if x.get("state") == "ERR" else (
            3 if x.get("state") == "APPROVAL" else (
                2 if (x.get("state") == "DONE" and x.get("freshDone")) or x.get("source") == "custom" else (
                    1 if x.get("state") == "RUN" else 0
                )
            )
        ),
        x.get("priority", 0),
        x.get("ts", 0),
    ), reverse=True)

    items = items[:12]

    if not items:
        items.append({
            "id": "standby",
            "source": "system",
            "tag": "STANDBY",
            "state": "IDLE",
            "tone": "amber",
            "icon": "◆",
            "title": _t(norm_lang, "standby_title"),
            "meta": datetime.now().strftime("%H:%M"),
            "blindTitle": _t(norm_lang, "standby_blind"),
            "blindMeta": datetime.now().strftime("%H:%M"),
            "action": {"type": "none", "target": ""},
            "priority": 1,
            "ts": now,
        })

    active_count = sum(1 for it in items if it.get("state") == "RUN")
    approval_count = sum(1 for it in items if it.get("state") == "APPROVAL")
    alert_count = sum(1 for it in items if it.get("state") == "ERR")

    return {
        "apiVersion": 2,
        "generatedAt": int(now * 1000),
        "clock": datetime.now().strftime("%H:%M:%S"),
        "stats": {
            "total": len(items),
            "active": active_count,
            "approvals": approval_count,
            "alerts": alert_count,
        },
        "items": items,
    }


# ---------- Local Push / Webhook HTTP API ----------

MAX_PUSH_BODY_BYTES = 16384
_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def _is_local_host_header(host_header: Optional[str]) -> bool:
    if not host_header:
        return True
    h = host_header.strip().lower()
    if h.startswith("[::1]"):
        rest = h[5:]
        return rest == "" or (rest.startswith(":") and rest[1:].isdigit())
    if ":" in h:
        host_part, port_part = h.rsplit(":", 1)
        if not port_part.isdigit():
            return False
        h = host_part
    return h in _ALLOWED_HOSTS


def _upsert_custom_item(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(STATE_DIR, 0o700)
    except OSError:
        pass
    lock_path = STATE_DIR / ".custom.lock"
    with open(lock_path, "a+") as lock_f:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            now = time.time()
            existing: List[Dict[str, Any]] = []
            if CUSTOM_FEED_PATH.is_file() and not CUSTOM_FEED_PATH.is_symlink():
                try:
                    raw = json.loads(CUSTOM_FEED_PATH.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        raw = raw.get("items")
                    if isinstance(raw, list):
                        existing = raw
                except Exception:
                    existing = []

            ttl = float(payload.get("ttlSeconds", 1800))
            if not math.isfinite(ttl):
                ttl = 1800.0
            raw_id = payload.get("id")
            item_id = str(raw_id) if raw_id else f"push-{int(now)}-{uuid.uuid4().hex[:8]}"
            item: Dict[str, Any] = {
                "id": item_id,
                "tag": str(payload.get("tag") or "PUSH"),
                "title": str(payload.get("title") or ""),
                "meta": str(payload.get("meta") or "now"),
                "tone": str(payload.get("tone") or "amber"),
                "state": str(payload.get("state") or "INFO"),
                "icon": str(payload.get("icon") or "◆"),
                "blindTitle": str(payload.get("blindTitle") or "Custom notification"),
                "priority": int(payload.get("priority", 95)),
                "expiresAt": now + max(10.0, ttl),
            }
            if isinstance(payload.get("action"), dict):
                item["action"] = payload["action"]

            kept: List[Dict[str, Any]] = []
            for x in existing:
                if not isinstance(x, dict) or x.get("id") == item["id"]:
                    continue
                exp = x.get("expiresAt", now + 1)
                try:
                    if float(exp) <= now:
                        continue
                except (TypeError, ValueError):
                    pass
                kept.append(x)

            kept.insert(0, item)
            kept = kept[:10]
            _atomic_write_private_json(CUSTOM_FEED_PATH, kept)
            return item
        finally:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)


class _LocalPushServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _watch_parent_pid(srv: ThreadingHTTPServer, parent_pid: int) -> None:
    """Exit server cleanly if parent process dies or reparents to launchd (pid 1)."""
    while True:
        time.sleep(0.4)
        try:
            if os.getppid() != parent_pid:
                break
            os.kill(parent_pid, 0)
        except ProcessLookupError:
            break
        except PermissionError:
            continue
        except OSError:
            break
    try:
        srv.shutdown()
    except Exception:
        os._exit(0)


def _parse_feed_query(
    raw_path: str,
    default_lang: str,
    default_reasoning: bool,
) -> Tuple[Optional[List[str]], str, bool]:
    """Parse optional ?sources=...&lang=...&compact=1 query parameters for GET /api/feed."""
    parsed = urllib.parse.urlsplit(raw_path)
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)

    req_lang = _normalize_lang(qs["lang"][0]) if "lang" in qs and qs["lang"] else default_lang
    req_sources: Optional[List[str]] = None
    if "sources" in qs and qs["sources"]:
        valid = {"antigravity", "claude", "codex", "quota", "system", "custom"}
        parts = [s.strip() for s in qs["sources"][0].split(",") if s.strip() in valid]
        if parts:
            req_sources = parts

    req_reasoning = default_reasoning
    if "compact" in qs and qs["compact"]:
        req_reasoning = qs["compact"][0].strip().lower() not in ("1", "true", "yes")
    elif "reasoning" in qs and qs["reasoning"]:
        req_reasoning = qs["reasoning"][0].strip().lower() not in ("0", "false", "no")

    return req_sources, req_lang, req_reasoning


def run_server(port: int, parent_pid: int = 0, lang: str = "en", reasoning_mode: bool = True) -> None:
    norm_lang = _normalize_lang(lang)

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(5.0)

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, obj: Any) -> None:
            body = _safe_json_dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _check_local_security(self) -> bool:
            if not _is_local_host_header(self.headers.get("Host")):
                self._send_json(403, {"error": "forbidden host"})
                return False
            if self.headers.get("Origin"):
                self._send_json(403, {"error": "cross-origin requests forbidden"})
                return False
            return True

        def do_GET(self) -> None:
            if not self._check_local_security():
                return
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/api/feed":
                req_sources, req_lang, req_reasoning = _parse_feed_query(
                    self.path, default_lang=norm_lang, default_reasoning=reasoning_mode
                )
                self._send_json(
                    200,
                    collect_all(
                        enabled_sources=req_sources,
                        lang=req_lang,
                        reasoning_mode=req_reasoning,
                        non_blocking_quota=True,
                    ),
                )
                return
            if parsed.path == "/health":
                self._send_json(200, {"ok": True, "apiVersion": 2, "pid": os.getpid()})
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._check_local_security():
                return
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/api/push" or parsed.path.startswith("/api/hook/"):
                raw_len = self.headers.get("Content-Length", "0")
                try:
                    length = int(raw_len)
                except ValueError:
                    self._send_json(400, {"error": "invalid content-length"})
                    return
                if length < 0:
                    self._send_json(400, {"error": "negative content-length"})
                    return
                if length > MAX_PUSH_BODY_BYTES:
                    self._send_json(413, {"error": "payload too large"})
                    return
                raw = self.rfile.read(length)
                try:
                    payload = json.loads(raw.decode("utf-8"))
                    if parsed.path == "/api/push":
                        saved = _upsert_custom_item(payload)
                        self._send_json(200, {"ok": True, "item": saved})
                    else:
                        prov = parsed.path[len("/api/hook/"):].strip("/")
                        res = _record_hook_event(prov, payload)
                        self._send_json(200, res)
                except Exception as e:
                    self._send_json(400, {"error": str(e)})
                return
            self._send_json(404, {"error": "not found"})

    srv = _LocalPushServer(("127.0.0.1", port), Handler)
    if parent_pid > 1:
        watcher = threading.Thread(target=_watch_parent_pid, args=(srv, parent_pid), daemon=True)
        watcher.start()
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def _safe_json_dumps(obj: Any) -> str:
    """Emit JSON safe for direct JS evaluation (escapes U+2028, U+2029, and </)."""
    return (
        json.dumps(obj, ensure_ascii=False)
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
        .replace("</", "<\\/")
    )


def _hook_command_for_provider(provider: str) -> str:
    return (
        f'[ -x "$HOME/.local/bin/agent-ticker" ] && "$HOME/.local/bin/agent-ticker" hook {provider} '
        f'|| printf \'{{}}\\n\' # {_HOOK_CMD_MARKER}'
    )


def _has_ticker_hook_in_event_list(entries: Any) -> bool:
    if not isinstance(entries, list):
        return False
    for group in entries:
        if not isinstance(group, dict):
            continue
        if _HOOK_CMD_MARKER in str(group.get("command") or ""):
            return True
        for h in (group.get("hooks") or []):
            if isinstance(h, dict) and _HOOK_CMD_MARKER in str(h.get("command") or ""):
                return True
    return False


def _merge_or_remove_hooks_in_file(path: Path, provider: str, events: Tuple[str, ...], install: bool) -> bool:
    if path.is_symlink():
        return False
    data: Dict[str, Any] = {}
    orig_mode: Optional[int] = None
    if path.is_file():
        try:
            orig_mode = path.stat().st_mode & 0o777
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                return False
            data = loaded
        except Exception:
            return False
    elif not install:
        return True

    hooks_obj = data.get("hooks")
    if not isinstance(hooks_obj, dict):
        if not install:
            return True
        hooks_obj = {}
        data["hooks"] = hooks_obj

    cmd = _hook_command_for_provider(provider)
    for ev in events:
        cur_list = hooks_obj.get(ev)
        if not isinstance(cur_list, list):
            if not install:
                continue
            cur_list = []
        # Strip any existing agent-ticker hook entries first (idempotent)
        cleaned: List[Any] = []
        for grp in cur_list:
            if not isinstance(grp, dict):
                cleaned.append(grp)
                continue
            if _HOOK_CMD_MARKER in str(grp.get("command") or ""):
                continue
            if isinstance(grp.get("hooks"), list):
                rem = [h for h in grp["hooks"] if not (isinstance(h, dict) and _HOOK_CMD_MARKER in str(h.get("command") or ""))]
                if not rem:
                    continue
                new_grp = dict(grp)
                new_grp["hooks"] = rem
                cleaned.append(new_grp)
            else:
                cleaned.append(grp)
        if install:
            cleaned.append({
                "hooks": [{"type": "command", "command": cmd, "timeout": 3}],
            })
        if cleaned:
            hooks_obj[ev] = cleaned
        else:
            hooks_obj.pop(ev, None)

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, orig_mode if orig_mode is not None else 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp_name, path)
        return True
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return False


def get_approval_hooks_status() -> Dict[str, Any]:
    claude_cfg = _resolve_agent_root("CLAUDE_CONFIG_DIR", (".claude",)) / "settings.json"
    codex_cfg = _codex_root() / "hooks.json"
    claude_on = False
    codex_on = False
    if claude_cfg.is_file() and not claude_cfg.is_symlink():
        try:
            d = json.loads(claude_cfg.read_text(encoding="utf-8"))
            h = d.get("hooks") if isinstance(d, dict) else {}
            claude_on = isinstance(h, dict) and _has_ticker_hook_in_event_list(h.get("PermissionRequest"))
        except Exception:
            claude_on = False
    if codex_cfg.is_file() and not codex_cfg.is_symlink():
        try:
            d = json.loads(codex_cfg.read_text(encoding="utf-8"))
            h = d.get("hooks") if isinstance(d, dict) else {}
            codex_on = isinstance(h, dict) and _has_ticker_hook_in_event_list(h.get("PermissionRequest"))
        except Exception:
            codex_on = False
    return {
        "installed": bool(claude_on and codex_on),
        "claude": claude_on,
        "codex": codex_on,
    }


def set_approval_hooks_installed(install: bool) -> Dict[str, Any]:
    claude_cfg = _resolve_agent_root("CLAUDE_CONFIG_DIR", (".claude",)) / "settings.json"
    codex_cfg = _codex_root() / "hooks.json"
    claude_events = (
        "PermissionRequest", "Elicitation", "Notification",
        "PostToolUse", "PostToolUseFailure", "UserPromptSubmit", "Stop",
    )
    codex_events = ("PermissionRequest", "PostToolUse", "UserPromptSubmit", "Stop")
    ok_cl = _merge_or_remove_hooks_in_file(claude_cfg, "claude", claude_events, install=install)
    ok_cx = _merge_or_remove_hooks_in_file(codex_cfg, "codex", codex_events, install=install)
    if not install and APPROVALS_PATH.is_file() and not APPROVALS_PATH.is_symlink():
        try:
            APPROVALS_PATH.unlink()
        except OSError:
            pass
    st = get_approval_hooks_status()
    st["ok"] = bool(ok_cl and ok_cx)
    return st


def main() -> None:
    parser = argparse.ArgumentParser(description="AgentTicker local status collector")
    parser.add_argument("--once", action="store_true", help="Print one snapshot JSON to stdout")
    parser.add_argument("--sources", default="", help="Comma-separated enabled sources")
    parser.add_argument("--lang", default="en", help="UI language (en or ko)")
    parser.add_argument("--compact", action="store_true", help="Disable live reasoning stream and emit compact status only")
    parser.add_argument("--serve", type=int, default=0, help="Run local HTTP push/feed API on 127.0.0.1:PORT")
    parser.add_argument("--parent-pid", type=int, default=0, help="Auto-exit --serve when parent PID terminates")
    parser.add_argument("--push", default="", help="Push a custom one-line headline into ~/.agent-ticker/custom.json")
    parser.add_argument("--tag", default="NEWS", help="Tag for --push")
    parser.add_argument("--tone", default="amber", choices=["amber", "green", "cyan", "red", "gold"])
    parser.add_argument("--state", default="INFO", choices=["INFO", "RUN", "APPROVAL", "DONE", "WARN", "ERR"])
    parser.add_argument("--ttl", type=int, default=1800, help="TTL seconds for --push")
    parser.add_argument("--hook", default="", help="Ingest lifecycle hook JSON from stdin for claude|codex|antigravity")
    parser.add_argument("--hooks-action", default="", choices=["", "status", "install", "uninstall"])
    args = parser.parse_args()
    reasoning_mode = not args.compact

    if args.hook:
        try:
            raw_in = sys.stdin.buffer.read(65536).decode("utf-8", errors="ignore").strip()
            if raw_in:
                parsed_in = json.loads(raw_in)
                if isinstance(parsed_in, dict):
                    _record_hook_event(args.hook, parsed_in)
        except Exception:
            pass
        # Always emit valid empty JSON object and exit 0 so agent hooks never fail or block
        sys.stdout.write("{}\n")
        return

    if args.hooks_action:
        if args.hooks_action == "status":
            print(_safe_json_dumps(get_approval_hooks_status()))
        elif args.hooks_action == "install":
            print(_safe_json_dumps(set_approval_hooks_installed(True)))
        elif args.hooks_action == "uninstall":
            print(_safe_json_dumps(set_approval_hooks_installed(False)))
        return

    if args.push:
        push_tone = "gold" if (args.state == "APPROVAL" and args.tone == "amber") else args.tone
        saved = _upsert_custom_item({
            "tag": args.tag,
            "title": args.push,
            "tone": push_tone,
            "state": args.state,
            "icon": "✦" if args.state == "APPROVAL" else "◆",
            "ttlSeconds": args.ttl,
        })
        print(_safe_json_dumps({"ok": True, "item": saved}))
        return

    if args.serve > 0:
        run_server(args.serve, parent_pid=args.parent_pid, lang=args.lang, reasoning_mode=reasoning_mode)
        return

    sources = [s.strip() for s in args.sources.split(",") if s.strip()] if args.sources else None
    print(_safe_json_dumps(collect_all(sources, lang=args.lang, reasoning_mode=reasoning_mode)))


if __name__ == "__main__":
    main()
