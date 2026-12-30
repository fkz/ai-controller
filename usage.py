"""Count only final ACP prompt results, estimate API cost equivalents, and project weekly budget shares."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import math
import re
import time

FIELDS = (
    "totalTokens",
    "inputTokens",
    "cachedReadTokens",
    "cachedWriteTokens",
    "outputTokens",
    "thoughtTokens",
)

WEEK_SECONDS = 7 * 86400
CALIBRATION_MIN_PERCENT = 5
CALIBRATION_MIN_RATIO = 0.5
CALIBRATION_HALF_LIFE_DAYS = 21.0
CALIBRATION_MAX_AGE_DAYS = 90
WINDOW_RESET_CLUSTER_SECONDS = 6 * 3600


@dataclass(frozen=True)
class Rate:
    """API token pricing in USD per 1,000,000 tokens."""

    input: float
    cached_read: float
    cache_write: float
    output: float


# Specific model prefixes ordered from most specific to least specific.
MODEL_RATES = (
    # OpenAI / Codex (GPT-6 family)
    ("gpt-6.3-astra", Rate(8.00, 0.40, 8.00, 40.00)),
    ("gpt-6.2-astra", Rate(8.00, 0.40, 8.00, 40.00)),
    ("gpt-6.1-astra", Rate(10.00, 0.50, 10.00, 50.00)),
    ("gpt-6-astra", Rate(10.00, 1.00, 10.00, 50.00)),
    ("gpt-6.3-sol", Rate(2.00, 0.10, 2.00, 10.00)),
    ("gpt-6.2-sol", Rate(2.00, 0.10, 2.00, 10.00)),
    ("gpt-6.1-sol", Rate(2.00, 0.10, 2.00, 10.00)),
    ("gpt-6-sol", Rate(2.00, 0.20, 2.00, 10.00)),
    ("gpt-6.3-terra", Rate(1.00, 0.05, 1.00, 5.00)),
    ("gpt-6.2-terra", Rate(1.00, 0.05, 1.00, 5.00)),
    ("gpt-6.1-terra", Rate(1.00, 0.05, 1.00, 5.00)),
    ("gpt-6-terra", Rate(1.00, 0.10, 1.00, 5.00)),
    ("gpt-6.3-luna", Rate(0.10, 0.01, 0.10, 0.50)),
    ("gpt-6.2-luna", Rate(0.10, 0.01, 0.10, 0.50)),
    ("gpt-6.1-luna", Rate(0.10, 0.01, 0.10, 0.50)),
    ("gpt-6-luna", Rate(0.10, 0.01, 0.10, 0.50)),
    # OpenAI / Codex (GPT-5 family)
    ("gpt-5.6-cyber", Rate(12.50, 1.25, 12.50, 75.00)),
    ("gpt-5.6-sol", Rate(4.00, 0.40, 4.00, 20.00)),
    ("gpt-5.6-terra", Rate(2.00, 0.20, 2.00, 12.00)),
    ("gpt-5.6-luna", Rate(0.20, 0.02, 0.20, 1.20)),
    ("gpt-5.5-pro", Rate(30.00, 3.00, 30.00, 180.00)),
    ("gpt-5.5", Rate(5.00, 0.50, 5.00, 30.00)),
    ("gpt-5.4-nano", Rate(0.20, 0.02, 0.20, 1.25)),
    ("gpt-5.4-mini", Rate(0.75, 0.075, 0.75, 4.50)),
    ("gpt-5.4", Rate(2.50, 0.25, 2.50, 15.00)),
    ("gpt-5.3", Rate(1.75, 0.175, 1.75, 14.00)),
    ("gpt-5.2", Rate(1.75, 0.175, 1.75, 14.00)),
    ("gpt-5.1-codex-mini", Rate(0.25, 0.025, 0.25, 2.00)),
    ("gpt-5.1-mini", Rate(0.25, 0.025, 0.25, 2.00)),
    ("gpt-5.1", Rate(1.25, 0.125, 1.25, 10.00)),
    ("gpt-5-nano", Rate(0.05, 0.005, 0.05, 0.40)),
    ("gpt-5-mini", Rate(0.25, 0.025, 0.25, 2.00)),
    ("gpt-5", Rate(1.25, 0.125, 1.25, 10.00)),
    # OpenAI / Codex (GPT-4 / o-series / legacy codex)
    ("codex-mini", Rate(1.50, 0.375, 1.50, 6.00)),
    ("o4-mini", Rate(1.10, 0.275, 1.10, 4.40)),
    ("o3-pro", Rate(20.00, 5.00, 20.00, 80.00)),
    ("o3-mini", Rate(1.10, 0.275, 1.10, 4.40)),
    ("o3", Rate(2.00, 0.50, 2.00, 8.00)),
    ("o1-mini", Rate(1.10, 0.55, 1.10, 4.40)),
    ("o1", Rate(15.00, 7.50, 15.00, 60.00)),
    ("gpt-4.1-nano", Rate(0.10, 0.025, 0.10, 0.40)),
    ("gpt-4.1-mini", Rate(0.40, 0.10, 0.40, 1.60)),
    ("gpt-4.1", Rate(2.00, 0.50, 2.00, 8.00)),
    ("gpt-4o-mini", Rate(0.15, 0.075, 0.15, 0.60)),
    ("gpt-4o", Rate(2.50, 1.25, 2.50, 10.00)),
    # Google / Gemini / Antigravity
    ("gemini-4-carbon", Rate(4.00, 0.20, 4.00, 20.00)),
    ("gemini-4-neon", Rate(3.00, 0.15, 3.00, 15.00)),
    ("gemini-4-helium", Rate(1.50, 0.075, 1.50, 7.50)),
    ("gemini-4-hydrogen", Rate(1.50, 0.075, 1.50, 7.50)),
    ("gemini-3.8-flash", Rate(0.50, 0.05, 0.50, 3.00)),
    ("gemini-3.5-flash", Rate(0.50, 0.05, 0.50, 3.00)),
    ("gemini-3-flash", Rate(0.50, 0.05, 0.50, 3.00)),
    ("gemini-3.1-pro", Rate(2.00, 0.20, 2.00, 12.00)),
    ("gemini-3-pro", Rate(2.00, 0.20, 2.00, 12.00)),
    ("gemini-2.5-flash-lite", Rate(0.10, 0.01, 0.10, 0.40)),
    ("gemini-2.5-flash", Rate(0.30, 0.03, 0.30, 2.50)),
    ("gemini-2.5-pro", Rate(1.25, 0.125, 1.25, 10.00)),
    ("gemini-2.0-flash-lite", Rate(0.075, 0.01875, 0.075, 0.30)),
    ("gemini-2.0-flash", Rate(0.10, 0.025, 0.10, 0.40)),
    # Anthropic Claude (partner models in Antigravity)
    ("claude-opus-5-6", Rate(4.00, 0.20, 5.00, 20.00)),
    ("claude-opus-5.6", Rate(4.00, 0.20, 5.00, 20.00)),
    ("claude-opus-5-5", Rate(4.00, 0.20, 5.00, 20.00)),
    ("claude-opus-5.5", Rate(4.00, 0.20, 5.00, 20.00)),
    ("claude-5-6-opus", Rate(4.00, 0.20, 5.00, 20.00)),
    ("claude-5.6-opus", Rate(4.00, 0.20, 5.00, 20.00)),
    ("claude-5-5-opus", Rate(4.00, 0.20, 5.00, 20.00)),
    ("claude-5.5-opus", Rate(4.00, 0.20, 5.00, 20.00)),
    ("claude-sonnet-5-6", Rate(2.00, 0.10, 2.50, 10.00)),
    ("claude-sonnet-5.6", Rate(2.00, 0.10, 2.50, 10.00)),
    ("claude-sonnet-5-5", Rate(2.00, 0.10, 2.50, 10.00)),
    ("claude-sonnet-5.5", Rate(2.00, 0.10, 2.50, 10.00)),
    ("claude-5-6-sonnet", Rate(2.00, 0.10, 2.50, 10.00)),
    ("claude-5.6-sonnet", Rate(2.00, 0.10, 2.50, 10.00)),
    ("claude-5-5-sonnet", Rate(2.00, 0.10, 2.50, 10.00)),
    ("claude-5.5-sonnet", Rate(2.00, 0.10, 2.50, 10.00)),
    ("claude-opus-4-6", Rate(5.00, 0.50, 6.25, 25.00)),
    ("claude-opus-4.6", Rate(5.00, 0.50, 6.25, 25.00)),
    ("claude-opus-4-5", Rate(5.00, 0.50, 6.25, 25.00)),
    ("claude-opus-4.5", Rate(5.00, 0.50, 6.25, 25.00)),
    ("claude-4-6-opus", Rate(5.00, 0.50, 6.25, 25.00)),
    ("claude-4.6-opus", Rate(5.00, 0.50, 6.25, 25.00)),
    ("claude-4-5-opus", Rate(5.00, 0.50, 6.25, 25.00)),
    ("claude-4.5-opus", Rate(5.00, 0.50, 6.25, 25.00)),
    ("claude-opus-4", Rate(15.00, 1.50, 18.75, 75.00)),
    ("claude-4-opus", Rate(15.00, 1.50, 18.75, 75.00)),
    ("claude-sonnet-4", Rate(3.00, 0.30, 3.75, 15.00)),
    ("claude-4-sonnet", Rate(3.00, 0.30, 3.75, 15.00)),
    ("claude-4.5-sonnet", Rate(3.00, 0.30, 3.75, 15.00)),
    ("claude-4.6-sonnet", Rate(3.00, 0.30, 3.75, 15.00)),
    ("claude-3-7-sonnet", Rate(3.00, 0.30, 3.75, 15.00)),
    ("claude-3.7-sonnet", Rate(3.00, 0.30, 3.75, 15.00)),
    ("claude-3-5-sonnet", Rate(3.00, 0.30, 3.75, 15.00)),
    ("claude-3.5-sonnet", Rate(3.00, 0.30, 3.75, 15.00)),
    ("claude-haiku-4", Rate(1.00, 0.10, 1.25, 5.00)),
    ("claude-4-haiku", Rate(1.00, 0.10, 1.25, 5.00)),
    ("claude-4.5-haiku", Rate(1.00, 0.10, 1.25, 5.00)),
    ("claude-3-5-haiku", Rate(0.80, 0.08, 1.00, 4.00)),
    ("claude-3.5-haiku", Rate(0.80, 0.08, 1.00, 4.00)),
    # Mistral / Vibe
    ("mistral-large-4", Rate(2.00, 0.20, 2.00, 6.00)),
    ("mistral-large", Rate(2.00, 0.20, 2.00, 6.00)),
    ("mistral-medium-3.5", Rate(1.50, 0.15, 1.50, 7.50)),
    ("mistral-medium", Rate(0.40, 0.04, 0.40, 2.00)),
    ("mistral-vibe-cli", Rate(1.50, 0.15, 1.50, 7.50)),
    ("mistral-5-flash", Rate(0.30, 0.03, 0.30, 1.50)),
    ("mistral-5-nano", Rate(0.10, 0.01, 0.10, 0.40)),
    ("mistral-small", Rate(0.10, 0.01, 0.10, 0.30)),
    ("devstral-small", Rate(0.10, 0.01, 0.10, 0.30)),
    ("devstral-medium", Rate(0.40, 0.04, 0.40, 2.00)),
    ("devstral-2", Rate(0.40, 0.04, 0.40, 2.00)),
    ("devstral", Rate(0.40, 0.04, 0.40, 2.00)),
    ("codestral", Rate(0.30, 0.03, 0.30, 0.90)),
    ("magistral-medium", Rate(2.00, 0.20, 2.00, 5.00)),
    ("magistral-small", Rate(0.50, 0.05, 0.50, 1.50)),
)

MODEL_RATES_MAP = dict(MODEL_RATES)

DEFAULT_AUTH_MODEL = {
    "chatgpt": "gpt-6.2-sol",
    "api-key": "gpt-6.2-sol",
    "google": "gemini-4-neon",
    "gemini-api-key": "gemini-4-neon",
    "mistral": "devstral-2",
    "mistral-api-key": "devstral-2",
}

SUBSCRIPTION_PROVIDERS = {
    "chatgpt": ("chatgpt", "ChatGPT (Codex)"),
    "google": ("antigravity", "Antigravity (Google)"),
    "mistral": ("vibe", "Mistral Vibe"),
}

# Heuristic API-equivalent weekly subscription budgets in USD.
WEEKLY_BUDGET_USD = {
    "chatgpt": {
        "free": 10.0,
        "go": 25.0,
        "plus": 80.0,
        "edu": 80.0,
        "team": 120.0,
        "business": 120.0,
        "edu plus": 120.0,
        "pro lite": 250.0,
        "pro": 600.0,
        "edu pro": 600.0,
        "pro max": 1200.0,
        "enterprise": 1200.0,
    },
    "google": {
        "free": 15.0,
        "pro": 90.0,
        "ai pro": 90.0,
        "google ai pro": 90.0,
        "team standard": 120.0,
        "standard": 90.0,
        "ultra": 450.0,
        "ai ultra": 450.0,
        "google ai ultra": 450.0,
        "team premium": 450.0,
    },
    "mistral": {
        "free": 5.0,
        "student": 15.0,
        "pro": 30.0,
        "team": 50.0,
        "max": 150.0,
        "enterprise": 250.0,
    },
}

DEFAULT_WEEKLY_BUDGET = {
    "chatgpt": (80.0, "Plus"),
    "google": (90.0, "Google AI Pro"),
    "mistral": (30.0, "Pro"),
}

# Pool-specific heuristic baselines when a provider splits weekly quotas by model group.
WEEKLY_BUDGET_POOL_USD = {
    ("google", "partner"): {
        "free": 5.0,
        "pro": 40.0,
        "ai pro": 40.0,
        "google ai pro": 40.0,
        "team standard": 50.0,
        "standard": 40.0,
        "ultra": 200.0,
        "ai ultra": 200.0,
        "google ai ultra": 200.0,
        "team premium": 200.0,
    },
}

DEFAULT_WEEKLY_BUDGET_POOL = {
    ("google", "partner"): (40.0, "Google AI Pro"),
}

POOL_LABELS = {
    ("google", "gemini"): "Gemini",
    ("google", "partner"): "Claude & GPT",
    ("chatgpt", "spark"): "Spark",
}

# Fallback context window sizes (in tokens) when ACP usage_update omits `size`.
MODEL_CONTEXT_WINDOWS = (
    ("gpt-6", 1_050_000),
    ("gpt-5.6-cyber", 400_000),
    ("gpt-5.6", 1_050_000),
    ("gpt-5.5", 1_050_000),
    ("gpt-5.4-nano", 400_000),
    ("gpt-5.4-mini", 400_000),
    ("gpt-5.4", 1_050_000),
    ("gpt-5", 400_000),
    ("gpt-4.1", 1_047_576),
    ("gpt-4o", 128_000),
    ("codex-mini", 200_000),
    ("o4-mini", 200_000),
    ("o3", 200_000),
    ("o1", 200_000),
    ("gemini-", 1_000_000),
    ("claude-", 200_000),
    ("devstral", 262_144),
    ("mistral-vibe", 262_144),
    ("mistral-large", 262_144),
    ("mistral-medium", 262_144),
    ("mistral-5", 262_144),
    ("mistral-small", 128_000),
    ("codestral", 256_000),
    ("magistral", 128_000),
)

PURPOSE_LABELS = {
    "user": "Antwort auf Nutzereingabe",
    "steer": "Umleitung (Steer)",
    "queue": "Warteschlange",
    "followup": "Antwort auf Rückfrage",
    "suggestion": "Vorschlag nächste Chateingabe",
    "title_and_suggestion": "Titel & Vorschlag nächste Eingabe",
    "title": "Chat-Titel generieren",
    "compaction": "Compaction",
}


def lookup_context_window(model, auth=None):
    """Return fallback context window size in tokens for a model or auth default."""
    norm = _normalize_model(model)
    if norm:
        for prefix, size in MODEL_CONTEXT_WINDOWS:
            if norm == prefix or norm.startswith(prefix) or (prefix.endswith("-") and prefix in norm):
                return size
        if "gemini" in norm:
            return 1_000_000
        if "claude" in norm:
            return 200_000
        if "codex" in norm:
            return 400_000
        if "mistral" in norm or "devstral" in norm or "codestral" in norm:
            return 262_144
    if auth in DEFAULT_AUTH_MODEL:
        return lookup_context_window(DEFAULT_AUTH_MODEL[auth], auth=None)
    return None


def build_context_usage(used, size=None, model=None, auth=None, *, estimated=False):
    """Build a normalized context-window occupancy snapshot."""
    if type(used) is not int or used < 0:
        return None
    size_estimated = False
    if type(size) is not int or size <= 0:
        size = lookup_context_window(model, auth=auth)
        size_estimated = size is not None
    percent = round((used / size) * 100.0, 1) if size and size > 0 else None
    return dict(
        used=used,
        size=size,
        percent=percent,
        estimated=bool(estimated),
        sizeEstimated=size_estimated,
    )


PURPOSE_CATEGORY_LABELS = {
    **PURPOSE_LABELS,
    "user_tools": "Nutzereingabe mit Tool-Aufrufen",
}


def _purpose_category(item):
    purpose = item.get("purpose") or "user"
    if purpose == "user" and (item.get("toolCalls") or 0) > 0:
        return "user_tools"
    return purpose if purpose in PURPOSE_CATEGORY_LABELS else "user"


def _add_bucket_stats(bucket, item, cost, weekly_pct):
    bucket["prompts"] += 1
    if item["usage"] is not None:
        bucket["measured"] += 1
        for field in FIELDS:
            val = item["usage"].get(field)
            if type(val) is int and val >= 0 and field in bucket:
                bucket[field] = (bucket[field] or 0) + val
    if cost is not None:
        bucket["costUsd"] = round((bucket["costUsd"] or 0.0) + cost["usd"], 6)
    if weekly_pct is not None:
        bucket["weeklyBudgetPercent"] = round(
            (bucket["weeklyBudgetPercent"] or 0.0) + weekly_pct, 2
        )


def format_reason(purpose, tool_calls=0, compacted=False):
    """Return a concise German label describing why an LLM call occurred."""
    base = PURPOSE_LABELS.get(purpose) or PURPOSE_LABELS["user"]
    parts = []
    if purpose in ("user", "steer", "queue", "followup") and tool_calls > 0:
        lead = {
            "user": "Nutzereingabe",
            "steer": "Umleitung (Steer)",
            "queue": "Warteschlange",
            "followup": "Antwort auf Rückfrage",
        }[purpose]
        noun = "Tool-Aufruf" if tool_calls == 1 else "Tool-Aufrufe"
        parts.append(f"{lead} · inkl. {tool_calls} {noun}")
    else:
        parts.append(base)
    if compacted and purpose != "compaction":
        parts.append("inkl. Compaction")
    return " · ".join(parts)


def extract_usage_counts(e):
    counts = e.get("usage")
    quota = (e.get("_meta") or {}).get("quota") or {}
    models = quota.get("model_usage") or []
    quota_model = models[0].get("model") if models and isinstance(models[0], dict) else None
    if not counts and quota.get("token_count"):
        counts = dict(quota["token_count"])
        for src, dst in [
            ("cachedInputTokens", "cachedReadTokens"),
            ("cacheWriteInputTokens", "cachedWriteTokens"),
            ("reasoningOutputTokens", "thoughtTokens"),
        ]:
            if src in counts:
                counts[dst] = counts[src]
    if (
        not isinstance(counts, dict)
        or type(counts.get("totalTokens")) != int
        or counts["totalTokens"] < 0
    ):
        return None, quota_model
    cleaned = {}
    for field in FIELDS:
        value = counts.get(field)
        if type(value) == int and value >= 0:
            cleaned[field] = value
    return cleaned, quota_model


_extract_usage_counts = extract_usage_counts


def infer_user_purpose(e):
    explicit = e.get("purpose")
    if isinstance(explicit, str) and explicit in PURPOSE_LABELS:
        return explicit
    raw_text = e.get("text")
    if isinstance(raw_text, str) and raw_text.strip().lower().startswith("/compact"):
        return "compaction"
    return "user"


_infer_user_purpose = infer_user_purpose


def context_usage(events, model=None, auth=None):
    """Determine latest context-window usage for a single chat's ordered events."""
    last_model = model
    latest_update = None
    latest_update_seq = -1
    latest_single_turn = None
    latest_single_turn_seq = -1
    in_turn = False
    turn_tools = set()
    turn_had_update = False

    for idx, row in enumerate(events):
        e = row.get("event") if isinstance(row, dict) else None
        if not isinstance(e, dict) or e.get("vmEvent"):
            continue
        seq = row.get("seq", idx)
        if e.get("usageCall"):
            continue
        if e.get("role") == "user":
            if isinstance(e.get("model"), str) and e["model"]:
                last_model = e["model"]
            in_turn = _infer_user_purpose(e) != "compaction"
            turn_tools = set()
            turn_had_update = False
            continue
        update_kind = e.get("sessionUpdate")
        if update_kind == "usage_update":
            used = e.get("used")
            size = e.get("size")
            if type(used) is int and used >= 0:
                latest_update = (used, size if (type(size) is int and size > 0) else None)
                latest_update_seq = seq
                if in_turn:
                    turn_had_update = True
            continue
        if in_turn and update_kind in ("tool_call", "tool_call_update"):
            tid = e.get("toolCallId") or f"anon-{seq}"
            turn_tools.add(tid)
            continue
        if "stopReason" in e and in_turn:
            counts, qmodel = _extract_usage_counts(e)
            if isinstance(qmodel, str) and qmodel:
                last_model = qmodel
            if not turn_had_update and not turn_tools and counts is not None:
                latest_single_turn = counts["totalTokens"]
                latest_single_turn_seq = seq
            in_turn = False
            turn_tools = set()
            turn_had_update = False

    if latest_update is not None and latest_update_seq >= latest_single_turn_seq:
        return build_context_usage(
            latest_update[0],
            size=latest_update[1],
            model=last_model,
            auth=auth,
            estimated=False,
        )
    if latest_single_turn is not None:
        return build_context_usage(
            latest_single_turn,
            size=None,
            model=last_model,
            auth=auth,
            estimated=True,
        )
    return None


def _normalize_model(model):
    if not isinstance(model, str):
        return ""
    s = model.strip().lower()
    if not s:
        return ""
    # Strip provider / resource path prefixes like "models/" or "openai/".
    if "/" in s:
        s = s.rsplit("/", 1)[-1]
    # Strip parenthesized reasoning suffixes like "Gemini Neon (High)".
    s = re.sub(r"\s*\([^)]*\)\s*", " ", s).strip()
    s = re.sub(r"[\s_]+", "-", s)
    # Strip trailing date versions like -2025-04-14 or -20250514.
    s = re.sub(r"-(?:20\d{2}-\d{2}-\d{2}|20\d{6})$", "", s)
    return s


def lookup_pricing(model, auth=None):
    """Return (Rate, matched_model_key, is_fallback) or None if unpriceable."""
    norm = _normalize_model(model)
    if norm:
        for prefix, rate in MODEL_RATES:
            if norm == prefix or norm.startswith(prefix + "-"):
                return rate, prefix, False
        # Handle short Antigravity display names like "gemini-neon" or "gemini-carbon".
        for short, target in (
            ("carbon", "gemini-4-carbon"),
            ("neon", "gemini-4-neon"),
            ("helium", "gemini-4-helium"),
            ("hydrogen", "gemini-4-hydrogen"),
        ):
            if "gemini" in norm and short in norm:
                return MODEL_RATES_MAP[target], target, False
        # Family-level fallbacks for newer or differently-named variants.
        if "gpt-6" in norm:
            if "astra" in norm:
                return MODEL_RATES_MAP["gpt-6.3-astra"], "gpt-6.3-astra", True
            if "terra" in norm:
                return MODEL_RATES_MAP["gpt-6.1-terra"], "gpt-6.1-terra", True
            if "luna" in norm or "nano" in norm or "mini" in norm:
                return MODEL_RATES_MAP["gpt-6-luna"], "gpt-6-luna", True
            return MODEL_RATES_MAP["gpt-6.2-sol"], "gpt-6.2-sol", True
        if "gpt-5" in norm or "codex" in norm:
            if "nano" in norm:
                return MODEL_RATES_MAP["gpt-5.4-nano"], "gpt-5.4-nano", True
            if "mini" in norm:
                return MODEL_RATES_MAP["gpt-5.4-mini"], "gpt-5.4-mini", True
            return MODEL_RATES_MAP["gpt-5.4"], "gpt-5.4", True
        if "gemini" in norm:
            if "flash-lite" in norm or "lite" in norm:
                return MODEL_RATES_MAP["gemini-2.5-flash-lite"], "gemini-2.5-flash-lite", True
            if "flash" in norm:
                return MODEL_RATES_MAP["gemini-3-flash"], "gemini-3-flash", True
            if "pro" in norm:
                return MODEL_RATES_MAP["gemini-3-pro"], "gemini-3-pro", True
        if "claude" in norm:
            if "opus" in norm:
                return MODEL_RATES_MAP["claude-opus-4-6"], "claude-opus-4-6", True
            if "haiku" in norm:
                return MODEL_RATES_MAP["claude-haiku-4-5"], "claude-haiku-4-5", True
            if "sonnet" in norm:
                return MODEL_RATES_MAP["claude-sonnet-4"], "claude-sonnet-4", True
        if "mistral" in norm or "devstral" in norm or "codestral" in norm or "magistral" in norm:
            if "small" in norm or "nano" in norm:
                return MODEL_RATES_MAP["devstral-small"], "devstral-small", True
            if "large" in norm:
                return MODEL_RATES_MAP["mistral-large"], "mistral-large", True
            return MODEL_RATES_MAP["devstral-2"], "devstral-2", True
    if auth in DEFAULT_AUTH_MODEL:
        target = DEFAULT_AUTH_MODEL[auth]
        return MODEL_RATES_MAP[target], target, True
    return None


def prompt_cost(counts, model=None, auth=None):
    """Compute API-equivalent USD cost breakdown for one prompt's usage counts."""
    return _priced_cost(counts, lookup_pricing(model, auth=auth))


def _priced_cost(counts, pricing):
    if not isinstance(counts, dict):
        return None
    total = counts.get("totalTokens")
    if type(total) is not int or total < 0:
        return None
    if pricing is None:
        return None
    rate, rate_model, fallback = pricing
    if total == 0:
        return dict(
            usd=0.0,
            uncachedInputTokens=0,
            billableOutputTokens=0,
            inputUsd=0.0,
            cachedReadUsd=0.0,
            cachedWriteUsd=0.0,
            outputUsd=0.0,
            rateModel=rate_model,
            fallback=fallback,
        )

    inp = counts.get("inputTokens")
    cr = counts.get("cachedReadTokens")
    cw = counts.get("cachedWriteTokens")
    out = counts.get("outputTokens")
    thought = counts.get("thoughtTokens")

    if inp is None and out is None and thought is None:
        return None

    cr_val = cr or 0
    cw_val = cw or 0

    if out is not None and thought is not None:
        if inp is not None:
            sum_without = inp + cr_val + cw_val + out
            sum_with = sum_without + thought
            billable_output = (
                out + thought
                if abs(total - sum_with) < abs(total - sum_without)
                else max(out, thought)
            )
        else:
            billable_output = max(out, thought)
    elif out is not None:
        billable_output = out
    elif thought is not None:
        billable_output = thought
    else:
        billable_output = max(0, total - inp - cr_val - cw_val)

    if inp is None:
        uncached_input = max(0, total - cr_val - cw_val - billable_output)
    elif (
        cr_val > 0
        and inp >= cr_val
        and abs(total - (inp + cw_val + billable_output))
        < abs(total - (inp + cr_val + cw_val + billable_output))
    ):
        # Some adapters report inputTokens inclusive of cachedReadTokens.
        uncached_input = inp - cr_val
    else:
        uncached_input = inp

    input_usd = uncached_input * rate.input / 1_000_000
    cached_read_usd = cr_val * rate.cached_read / 1_000_000
    cached_write_usd = cw_val * rate.cache_write / 1_000_000
    output_usd = billable_output * rate.output / 1_000_000
    total_usd = input_usd + cached_read_usd + cached_write_usd + output_usd

    return dict(
        usd=round(total_usd, 6),
        uncachedInputTokens=uncached_input,
        billableOutputTokens=billable_output,
        inputUsd=round(input_usd, 6),
        cachedReadUsd=round(cached_read_usd, 6),
        cachedWriteUsd=round(cached_write_usd, 6),
        outputUsd=round(output_usd, 6),
        rateModel=rate_model,
        fallback=fallback,
    )


def _is_weekly_window(win):
    if not isinstance(win, dict):
        return False
    if win.get("windowMins") == 10080:
        return True
    label = (win.get("label") or "").lower()
    bid = (win.get("bucketId") or "").lower()
    return (
        "wochenfenster" in label
        or "weekly" in label
        or "7-tage" in label
        or "weekly" in bid
    )


def _norm_plan(plan):
    if not isinstance(plan, str) or not plan.strip():
        return None
    return re.sub(r"[\s_-]+", " ", plan.strip().lower())


def _is_partner_model(norm):
    if not norm:
        return False
    if any(tok in norm for tok in ("claude", "anthropic", "gpt", "codex", "openai")):
        return True
    return bool(re.search(r"(?:^|-)o[134](?:-|$)", norm))


def model_quota_pool(auth, model=None, *, available_pools=None):
    """Map an (auth, model) pair to its canonical weekly quota pool key."""
    if auth == "google":
        norm = _normalize_model(model) or _normalize_model(DEFAULT_AUTH_MODEL["google"])
        pool = "partner" if _is_partner_model(norm) else "gemini"
        if available_pools and pool not in available_pools and "default" in available_pools:
            return "default"
        return pool
    if auth == "chatgpt":
        norm = _normalize_model(model)
        if "spark" in norm and available_pools and "spark" in available_pools:
            return "spark"
        return "default"
    return "default"


def _classify_group_pool(auth, group, win, total_weekly_groups):
    parts = [
        group.get("name"),
        group.get("id"),
        group.get("limitId"),
        win.get("bucketId") if isinstance(win, dict) else None,
        win.get("label") if isinstance(win, dict) else None,
    ]
    text = " ".join(str(p).strip().lower() for p in parts if isinstance(p, str) and p.strip())

    if auth == "google":
        raw_models = group.get("models")
        if isinstance(raw_models, list):
            norms = [_normalize_model(m) for m in raw_models if isinstance(m, str) and m.strip()]
            norms = [n for n in norms if n]
            if norms:
                partner_flags = [_is_partner_model(n) for n in norms]
                if all(partner_flags):
                    return "partner"
                if not any(partner_flags):
                    return "gemini"
        has_partner = any(
            tok in text for tok in ("claude", "anthropic", "gpt", "openai", "partner", "third-party", "third party")
        ) or bool(re.search(r"(?:^|[^a-z0-9])3p(?:$|[^a-z0-9])", text))
        has_gemini = any(tok in text for tok in ("gemini", "neon", "carbon", "hydrogen", "helium"))
        if has_partner and not has_gemini:
            return "partner"
        if has_gemini and not has_partner:
            return "gemini"
        if total_weekly_groups == 1:
            return "default"
        return None

    if auth == "chatgpt":
        if "spark" in text and total_weekly_groups > 1:
            return "spark"
        if "codex" in text or "chatgpt" in text or total_weekly_groups == 1:
            return "default"
        return None

    return "default" if total_weekly_groups == 1 else None


def _window_used_exact(win):
    if not isinstance(win, dict):
        return None
    for key in ("usedPercentExact", "usedPercent"):
        raw = win.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and 0 <= raw <= 100:
            return float(raw)
    return None


def extract_weekly_pools(provider_limits, auth, now=None):
    """Extract (plan, {pool_key: pool_info}) for all active weekly quota windows."""
    if not isinstance(provider_limits, dict):
        return None, {}
    if provider_limits.get("state") != "connected":
        return None, {}
    now = time.time() if now is None else now
    plan = provider_limits.get("plan")
    plan = plan.strip() if isinstance(plan, str) and plan.strip() else None

    pairs = []
    for group in provider_limits.get("groups") or []:
        if not isinstance(group, dict):
            continue
        for win in group.get("windows") or []:
            if _is_weekly_window(win) and not win.get("disabled"):
                pairs.append((group, win))

    classified = []
    pool_counts = {}
    for group, win in pairs:
        pool = _classify_group_pool(auth, group, win, len(pairs))
        if pool is None:
            continue
        pool_counts[pool] = pool_counts.get(pool, 0) + 1
        classified.append((pool, group, win))

    pools = {}
    for pool, group, win in classified:
        if pool in pools:
            continue
        raw_reset = win.get("resetsAt")
        resets_at = (
            int(raw_reset)
            if isinstance(raw_reset, (int, float)) and not isinstance(raw_reset, bool) and raw_reset > 0
            else None
        )
        expired = resets_at is not None and resets_at <= now
        used_exact = None if expired else _window_used_exact(win)
        used_int = int(round(used_exact)) if used_exact is not None else None
        if expired:
            resets_at = None
        window_start = int(resets_at - WEEK_SECONDS) if resets_at is not None else None
        group_name = (group.get("name") or "").strip() or None
        pools[pool] = dict(
            pool=pool,
            groupName=group_name,
            usedPercent=used_int,
            usedPercentExact=used_exact,
            resetsAt=resets_at,
            windowStart=window_start,
            calibratable=(pool_counts.get(pool) == 1 and not expired and used_exact is not None),
        )
    return plan, pools


def extract_weekly_samples(limits_payload, sampled_at=None):
    """Extract persistable weekly quota samples from a /limits payload."""
    if not isinstance(limits_payload, dict):
        return []
    ts = sampled_at
    if ts is None:
        raw_fetched = limits_payload.get("fetchedAt")
        ts = float(raw_fetched) if isinstance(raw_fetched, (int, float)) and raw_fetched > 0 else time.time()
    else:
        ts = float(ts)
    out = []
    for auth, (limits_key, _) in SUBSCRIPTION_PROVIDERS.items():
        plan, pools = extract_weekly_pools(limits_payload.get(limits_key), auth, now=ts)
        for pool, info in pools.items():
            if not info["calibratable"] or info["usedPercentExact"] is None:
                continue
            out.append(
                dict(
                    provider=auth,
                    pool=pool,
                    groupName=info["groupName"],
                    plan=plan,
                    sampledAt=ts,
                    windowStart=info["windowStart"],
                    resetsAt=info["resetsAt"],
                    usedPercent=info["usedPercentExact"],
                )
            )
    return out


class SpendSeries:
    """Sorted (ts, usd) prefix sums per (provider, pool) for O(log N) range queries."""

    def __init__(self, entries_by_key=None):
        self._data = {}
        for key, items in (entries_by_key or {}).items():
            if not items:
                continue
            ordered = sorted(items, key=lambda x: x[0])
            ts_list = [x[0] for x in ordered]
            prefix = [0.0]
            acc = 0.0
            for _, usd in ordered:
                acc += usd
                prefix.append(acc)
            self._data[key] = (ts_list, prefix)

    def _keys_for(self, provider, pool):
        if pool == "default":
            return [k for k in self._data if k[0] == provider]
        key = (provider, pool)
        return [key] if key in self._data else []

    def range_usd(self, provider, pool, start_ts, end_ts, *, include_start=True):
        if end_ts < start_ts:
            return 0.0
        total = 0.0
        for key in self._keys_for(provider, pool):
            ts_list, prefix = self._data[key]
            lo = bisect_left(ts_list, start_ts) if include_start else bisect_right(ts_list, start_ts)
            hi = bisect_right(ts_list, end_ts)
            if hi > lo:
                total += prefix[hi] - prefix[lo]
        return total


def active_weekly_windows(limits, now=None):
    """Return {(auth, pool): window_start_ts} for all active weekly quota windows."""
    if not isinstance(limits, dict):
        return {}
    now = time.time() if now is None else now
    out = {}
    for auth, (limits_key, _) in SUBSCRIPTION_PROVIDERS.items():
        _, pools = extract_weekly_pools(limits.get(limits_key), auth, now=now)
        for pool, info in pools.items():
            window_start = (
                info["windowStart"]
                if info["windowStart"] is not None
                else int(now - WEEK_SECONDS)
            )
            out[(auth, pool)] = window_start
    return out


def calibration_earliest_ts(limits=None, limit_samples=None, now=None):
    """Return earliest prompt timestamp needed for current windows and historical calibration."""
    now = time.time() if now is None else now
    cutoff = now - CALIBRATION_MAX_AGE_DAYS * 86400
    earliest = None

    def consider(ts):
        nonlocal earliest
        if ts is None:
            return
        if earliest is None or ts < earliest:
            earliest = ts

    for ws in active_weekly_windows(limits, now=now).values():
        consider(ws)
    for sample in limit_samples or ():
        if not isinstance(sample, dict):
            continue
        st = sample.get("sampledAt")
        if not isinstance(st, (int, float)) or st < cutoff:
            continue
        ws = sample.get("windowStart")
        if isinstance(ws, (int, float)) and ws > 0:
            consider(ws)
        else:
            consider(st - WEEK_SECONDS)
    return earliest


def _plan_baseline_usd(auth, plan, pool="default"):
    table = WEEKLY_BUDGET_POOL_USD.get((auth, pool)) or WEEKLY_BUDGET_USD[auth]
    if isinstance(plan, str) and plan.strip():
        norm = _norm_plan(plan)
        if norm in table:
            return table[norm], plan.strip(), True
        for key, value in sorted(table.items(), key=lambda kv: len(kv[0]), reverse=True):
            if key in norm:
                return value, plan.strip(), True
    default_usd, default_plan = DEFAULT_WEEKLY_BUDGET_POOL.get(
        (auth, pool), DEFAULT_WEEKLY_BUDGET[auth]
    )
    return default_usd, (plan.strip() if isinstance(plan, str) and plan.strip() else default_plan), False


def _cluster_weekly_samples(samples):
    """Group sorted quota samples into weekly window clusters."""
    ordered = sorted(samples, key=lambda s: (s["sampledAt"], s["usedPercent"]))
    windows = []
    for s in ordered:
        ts = float(s["sampledAt"])
        used = float(s["usedPercent"])
        resets_at = s.get("resetsAt")
        resets_at = float(resets_at) if isinstance(resets_at, (int, float)) and resets_at > 0 else None
        ws = s.get("windowStart")
        ws = float(ws) if isinstance(ws, (int, float)) and ws > 0 else (
            resets_at - WEEK_SECONDS if resets_at is not None else None
        )

        joined = False
        if windows:
            prev = windows[-1]
            prev_ts, prev_used = prev["points"][-1]
            non_decreasing = used + 1.0 >= prev_used
            if non_decreasing:
                if resets_at is not None and prev["resetsAt"] is not None:
                    same_cycle = abs(resets_at - prev["resetsAt"]) <= WINDOW_RESET_CLUSTER_SECONDS
                elif resets_at is None and prev["resetsAt"] is None:
                    same_cycle = (ts - prev["points"][0][0]) < WEEK_SECONDS
                else:
                    same_cycle = False
                if same_cycle:
                    clamped_used = max(prev_used, used)
                    if prev_used >= 100.0 and clamped_used >= 100.0:
                        # Keep first timestamp when 100% cap was hit to avoid post-cap overage bias.
                        pass
                    elif abs(clamped_used - prev_used) < 1e-4 and abs(ts - prev_ts) < 1e-4:
                        pass
                    else:
                        prev["points"].append((ts, clamped_used))
                    if resets_at is not None:
                        prev["resetsAt"] = resets_at
                        prev["windowStart"] = resets_at - WEEK_SECONDS
                    joined = True
        if not joined:
            windows.append(
                dict(
                    resetsAt=resets_at,
                    windowStart=ws,
                    points=[(ts, used)],
                )
            )
    return windows


def _extract_window_observations(auth, pool, win, baseline_usd, spend_series, is_current):
    """Extract valid (spend_usd, delta_pct, end_ts, is_current) observations from one weekly window."""
    points = win["points"]
    if not points:
        return []
    ws = win["windowStart"]
    min_implied = CALIBRATION_MIN_RATIO * baseline_usd

    # Path A: Whole-window measurement (with leading zero-spend external prefix trimmed).
    if ws is not None:
        anchor_ts = ws
        anchor_used = 0.0
        include_start = True
        for t_i, u_i in points:
            if u_i <= anchor_used:
                continue
            if spend_series.range_usd(auth, pool, ws, t_i, include_start=True) <= 1e-9:
                anchor_ts = t_i
                anchor_used = u_i
                include_start = False
            else:
                break

        # Prefer latest unsaturated reading if it already covers >= CALIBRATION_MIN_PERCENT.
        best_end = points[-1]
        for t_i, u_i in reversed(points):
            if u_i < 99.999 and (u_i - anchor_used) >= CALIBRATION_MIN_PERCENT:
                if spend_series.range_usd(auth, pool, anchor_ts, t_i, include_start=include_start) > 0:
                    best_end = (t_i, u_i)
                    break

        t_end, u_end = best_end
        delta_pct = u_end - anchor_used
        if delta_pct >= CALIBRATION_MIN_PERCENT:
            spend = spend_series.range_usd(auth, pool, anchor_ts, t_end, include_start=include_start)
            if spend > 0 and (spend / (delta_pct / 100.0)) >= min_implied:
                return [(spend, delta_pct, t_end, is_current)]

    # Path B: Disjoint >= 5% sub-intervals (fallback when external usage contaminated part of the week,
    # or when windowStart is unknown).
    if ws is None and len(points) == 1:
        t_only, u_only = points[0]
        if u_only >= CALIBRATION_MIN_PERCENT:
            spend = spend_series.range_usd(auth, pool, t_only - WEEK_SECONDS, t_only, include_start=True)
            if spend > 0 and (spend / (u_only / 100.0)) >= min_implied:
                return [(spend, u_only, t_only, is_current)]
        return []

    observations = []
    if ws is not None:
        anchor_ts, anchor_used, include_start = ws, 0.0, True
        start_idx = 0
    else:
        anchor_ts, anchor_used, include_start = points[0][0], points[0][1], False
        start_idx = 1

    for t_i, u_i in points[start_idx:]:
        delta = u_i - anchor_used
        if delta <= 0:
            continue
        spend = spend_series.range_usd(auth, pool, anchor_ts, t_i, include_start=include_start)
        if spend <= 1e-9:
            anchor_ts, anchor_used, include_start = t_i, u_i, False
            continue
        if delta >= CALIBRATION_MIN_PERCENT:
            implied = spend / (delta / 100.0)
            if implied >= min_implied:
                observations.append((spend, delta, t_i, is_current))
            anchor_ts, anchor_used, include_start = t_i, u_i, False

    return observations


def _calibrate_from_samples(
    auth,
    pool,
    baseline_usd,
    current_plan,
    samples,
    spend_series,
    now,
    current_resets_at=None,
):
    """Calibrate weekly USD budget from current + historical quota samples."""
    if not samples or spend_series is None:
        return None
    cutoff = now - CALIBRATION_MAX_AGE_DAYS * 86400
    cur_plan_norm = _norm_plan(current_plan)

    filtered = []
    for s in samples:
        if not isinstance(s, dict):
            continue
        if s.get("provider") != auth or s.get("pool") != pool:
            continue
        st = s.get("sampledAt")
        used = s.get("usedPercent")
        if not isinstance(st, (int, float)) or not isinstance(used, (int, float)):
            continue
        if st < cutoff or st > now + 300:
            continue
        if used < 0 or used > 100:
            continue
        s_plan_norm = _norm_plan(s.get("plan"))
        if cur_plan_norm and s_plan_norm and s_plan_norm != cur_plan_norm:
            continue
        filtered.append(s)

    if not filtered:
        return None

    clusters = _cluster_weekly_samples(filtered)
    valid_obs = []
    contributing_windows = set()
    for idx, win in enumerate(clusters):
        w_reset = win["resetsAt"]
        is_current = bool(
            (
                current_resets_at is not None
                and w_reset is not None
                and abs(w_reset - current_resets_at) <= WINDOW_RESET_CLUSTER_SECONDS
            )
            or (w_reset is not None and w_reset > now)
        )
        obs = _extract_window_observations(auth, pool, win, baseline_usd, spend_series, is_current)
        if obs:
            contributing_windows.add(idx)
            valid_obs.extend(obs)

    if not valid_obs:
        return None

    num = 0.0
    den = 0.0
    used_current = False
    for spend, delta_pct, end_ts, is_current in valid_obs:
        age_days = max(0.0, (now - end_ts) / 86400.0)
        weight = 1.0 if is_current else (0.5 ** (age_days / CALIBRATION_HALF_LIFE_DAYS))
        num += weight * spend
        den += weight * (delta_pct / 100.0)
        if is_current:
            used_current = True

    if den <= 0:
        return None
    return dict(
        estimatedWeeklyUsd=round(num / den, 2),
        calibratedWeeks=len(contributing_windows),
        calibratedSamples=len(valid_obs),
        calibratedFromHistory=not used_current,
    )


def estimate_provider_budget(
    auth,
    limits=None,
    controller_window_usd=None,
    now=None,
    *,
    pool="default",
    limit_samples=None,
    spend_series=None,
):
    """Return heuristic weekly budget model for a subscription (auth, pool)."""
    if auth not in SUBSCRIPTION_PROVIDERS:
        return None
    now = time.time() if now is None else now
    limits_key, label = SUBSCRIPTION_PROVIDERS[auth]
    provider_limits = (limits or {}).get(limits_key)
    plan_raw, pools = extract_weekly_pools(provider_limits, auth, now=now)

    # Resolve matching pool info (if provider only has a single "default" pool, reuse it).
    info = pools.get(pool)
    resolved_pool = pool
    if info is None and pool != "default" and "default" in pools and len(pools) == 1:
        info = pools["default"]
        resolved_pool = "default"

    # Fall back to most recent compatible sample's plan if live limits are absent or omit plan.
    if not plan_raw and limit_samples:
        for s in reversed(limit_samples):
            if (
                isinstance(s, dict)
                and s.get("provider") == auth
                and s.get("pool") in (pool, resolved_pool)
                and isinstance(s.get("plan"), str)
                and s["plan"].strip()
            ):
                plan_raw = s["plan"].strip()
                break

    baseline_usd, plan_label, matched_plan = _plan_baseline_usd(auth, plan_raw, pool=resolved_pool)

    resets_at = info["resetsAt"] if info else None
    live_used = info["usedPercent"] if info else None
    live_used_exact = info["usedPercentExact"] if info else None
    window_start = int(resets_at - WEEK_SECONDS) if resets_at is not None else int(now - WEEK_SECONDS)

    # Combine historical samples with current live reading (if not already present).
    combined_samples = list(limit_samples or ())
    if info and info["calibratable"] and live_used_exact is not None:
        raw_fetched = (limits or {}).get("fetchedAt")
        live_ts = (
            float(raw_fetched)
            if isinstance(raw_fetched, (int, float)) and raw_fetched > 0
            else float(now)
        )
        # If fetchedAt is integer seconds and coincides with now, avoid subsecond truncation.
        if isinstance(raw_fetched, int) and abs(now - raw_fetched) < 2.0:
            live_ts = max(live_ts, float(now))
        already = any(
            isinstance(s, dict)
            and s.get("provider") == auth
            and s.get("pool") == resolved_pool
            and abs(float(s.get("sampledAt", 0)) - live_ts) < 60
            and abs(float(s.get("usedPercent", -1)) - live_used_exact) < 1e-3
            and (
                (s.get("resetsAt") is None and resets_at is None)
                or (
                    isinstance(s.get("resetsAt"), (int, float))
                    and resets_at is not None
                    and abs(s["resetsAt"] - resets_at) <= WINDOW_RESET_CLUSTER_SECONDS
                )
            )
            for s in combined_samples
        )
        if not already:
            combined_samples.append(
                dict(
                    provider=auth,
                    pool=resolved_pool,
                    groupName=info["groupName"],
                    plan=plan_raw,
                    sampledAt=live_ts,
                    windowStart=info["windowStart"],
                    resetsAt=resets_at,
                    usedPercent=live_used_exact,
                )
            )

    estimated_usd = baseline_usd
    source = "plan" if matched_plan else "default"
    calibrated_weeks = 0
    calibrated_samples = 0
    calibrated_from_history = False

    ctrl_usd = None
    if spend_series is not None:
        ctrl_usd = spend_series.range_usd(auth, resolved_pool, window_start, now, include_start=True)
    elif isinstance(controller_window_usd, dict):
        if (auth, resolved_pool) in controller_window_usd:
            ctrl_usd = controller_window_usd[(auth, resolved_pool)]
        elif auth in controller_window_usd:
            ctrl_usd = controller_window_usd[auth]

    cal = _calibrate_from_samples(
        auth,
        resolved_pool,
        baseline_usd,
        plan_raw,
        combined_samples,
        spend_series,
        now,
        current_resets_at=resets_at,
    )
    if cal is not None:
        estimated_usd = cal["estimatedWeeklyUsd"]
        source = "calibrated"
        calibrated_weeks = cal["calibratedWeeks"]
        calibrated_samples = cal["calibratedSamples"]
        calibrated_from_history = cal["calibratedFromHistory"]
    elif (
        spend_series is None
        and info
        and info["calibratable"]
        and live_used_exact is not None
        and live_used_exact >= CALIBRATION_MIN_PERCENT
        and isinstance(ctrl_usd, (int, float))
        and ctrl_usd > 0
    ):
        implied = ctrl_usd / (live_used_exact / 100.0)
        if implied >= CALIBRATION_MIN_RATIO * baseline_usd:
            estimated_usd = round(implied, 2)
            source = "calibrated"
            calibrated_weeks = 1
            calibrated_samples = 1
            calibrated_from_history = False

    pool_label = None
    if resolved_pool != "default":
        group_name = info["groupName"] if info else None
        if not group_name and limit_samples:
            for s in reversed(limit_samples):
                if (
                    isinstance(s, dict)
                    and s.get("provider") == auth
                    and s.get("pool") == resolved_pool
                    and isinstance(s.get("groupName"), str)
                    and s["groupName"].strip()
                ):
                    group_name = s["groupName"].strip()
                    break
        pool_label = group_name or POOL_LABELS.get((auth, resolved_pool))

    return dict(
        provider=auth,
        pool=resolved_pool,
        poolLabel=pool_label,
        label=label,
        plan=plan_label,
        estimatedWeeklyUsd=estimated_usd,
        source=source,
        calibratedWeeks=calibrated_weeks,
        calibratedSamples=calibrated_samples,
        calibratedFromHistory=calibrated_from_history,
        windowStart=window_start,
        windowResetAt=resets_at,
        liveUsedPercent=live_used,
        controllerWindowUsd=round(ctrl_usd, 6) if isinstance(ctrl_usd, (int, float)) else None,
    )


def report(
    events,
    now=None,
    *,
    chat_id=None,
    chat_meta=None,
    limits=None,
    controller_window_usd=None,
    limit_samples=None,
    spend_series=None,
    context_override=None,
):
    now = time.time() if now is None else now
    chat_meta = chat_meta or {}
    totals = {field: None for field in FIELDS}
    prompts, machines = [], {}
    pending = {}
    chat_events = [] if chat_id is not None else None

    def apply_result(item, e):
        item["stop"] = e["stopReason"]
        counts, qmodel = _extract_usage_counts(e)
        if qmodel:
            item["model"] = qmodel
        if counts is None:
            return
        item["usage"] = counts
        for field, value in counts.items():
            totals[field] = (totals[field] or 0) + value

    for row in events:
        cid = row.get("chatId", "main")
        e = row["event"]
        if chat_events is not None and cid == chat_id:
            chat_events.append(row)
        if e.get("forked"):
            continue
        if e.get("vmEvent") == "start":
            machines.setdefault(e["vm"], {"start": e["at"], "end": None})
        if e.get("vmEvent") == "end" and e["vm"] in machines:
            machines[e["vm"]]["end"] = row["time"]
        if chat_id is not None and cid != chat_id:
            continue
        if e.get("usageCall"):
            meta = chat_meta.get(cid) or {}
            purpose = e.get("purpose") if e.get("purpose") in PURPOSE_LABELS else "user"
            item = {
                "seq": row["seq"],
                "chatId": cid,
                "time": row["time"],
                "usage": None,
                "model": e.get("model"),
                "purpose": purpose,
                "toolCalls": 0,
                "compacted": purpose == "compaction",
                "_toolIds": set(),
            }
            event_auth = e.get("auth") or meta.get("auth")
            if event_auth:
                item["auth"] = event_auth
            if meta.get("name"):
                item["chatName"] = meta["name"]
            prompts.append(item)
            if "stopReason" in e:
                apply_result(item, e)
            else:
                pending[cid] = item
            continue
        if e.get("role") == "user":
            meta = chat_meta.get(cid) or {}
            purpose = _infer_user_purpose(e)
            item = {
                "seq": row["seq"],
                "chatId": cid,
                "time": row["time"],
                "usage": None,
                "model": e.get("model"),
                "purpose": purpose,
                "toolCalls": 0,
                "compacted": purpose == "compaction",
                "_toolIds": set(),
            }
            event_auth = e.get("auth") or meta.get("auth")
            if event_auth:
                item["auth"] = event_auth
            if meta.get("name"):
                item["chatName"] = meta["name"]
            prompts.append(item)
            pending[cid] = item
            continue
        if cid in pending:
            update_kind = e.get("sessionUpdate")
            if update_kind in ("tool_call", "tool_call_update"):
                tid = e.get("toolCallId") or f"anon-{row.get('seq', len(prompts))}"
                pending[cid]["_toolIds"].add(tid)
                pending[cid]["toolCalls"] = len(pending[cid]["_toolIds"])
            elif update_kind in ("compaction_update", "compaction_summary_chunk") or e.get("compaction"):
                pending[cid]["compacted"] = True
        if "stopReason" not in e or cid not in pending:
            continue
        item = pending.pop(cid)
        apply_result(item, e)

    window_usage = None
    if chat_id is not None:
        meta = chat_meta.get(chat_id) or {}
        window_usage = (
            context_override
            if context_override is not None
            else context_usage(
                chat_events or [],
                model=meta.get("model"),
                auth=meta.get("auth"),
            )
        )
    return _finalize_report(
        prompts,
        machines,
        totals,
        now=now,
        chat_id=chat_id,
        chat_meta=chat_meta,
        limits=limits,
        controller_window_usd=controller_window_usd,
        limit_samples=limit_samples,
        spend_series=spend_series,
        window_usage=window_usage,
    )


def _finalize_report(
    prompts,
    machines,
    totals,
    *,
    now,
    chat_id,
    chat_meta,
    limits,
    controller_window_usd,
    limit_samples,
    spend_series,
    window_usage,
):
    for item in prompts:
        item.pop("_toolIds", None)
        item["reason"] = format_reason(
            item.get("purpose", "user"),
            tool_calls=item.get("toolCalls", 0),
            compacted=bool(item.get("compacted")),
        )

    # Determine available pools per subscription provider from live limits + historical samples.
    available_pools = {auth: set() for auth in SUBSCRIPTION_PROVIDERS}
    for auth, (limits_key, _) in SUBSCRIPTION_PROVIDERS.items():
        _, pools = extract_weekly_pools((limits or {}).get(limits_key), auth, now=now)
        available_pools[auth].update(pools.keys())
    for s in limit_samples or ():
        if isinstance(s, dict) and s.get("provider") in available_pools and s.get("pool"):
            available_pools[s["provider"]].add(s["pool"])

    # Price prompts first so we can build a fallback local SpendSeries if caller didn't pass one.
    priced_items = []
    local_entries = {}
    for item in prompts:
        cid = item["chatId"]
        meta = chat_meta.get(cid) or {}
        auth = item.get("auth") or meta.get("auth")
        pricing = lookup_pricing(item.get("model"), auth=auth)
        cost = _priced_cost(item["usage"], pricing)
        pool = (
            model_quota_pool(auth, item.get("model"), available_pools=available_pools.get(auth))
            if auth in SUBSCRIPTION_PROVIDERS
            else None
        )
        priced_items.append((item, auth, pool, pricing, cost))
        if cost is not None and auth in SUBSCRIPTION_PROVIDERS:
            local_entries.setdefault((auth, pool), []).append((item["time"], cost["usd"]))

    effective_series = spend_series
    if effective_series is None and controller_window_usd is None and (limit_samples or limits):
        effective_series = SpendSeries(local_entries)

    budget_models = {}

    def get_budget_model(auth, pool):
        key = (auth, pool)
        if key not in budget_models:
            budget_models[key] = estimate_provider_budget(
                auth,
                limits=limits,
                controller_window_usd=controller_window_usd,
                now=now,
                pool=pool,
                limit_samples=limit_samples,
                spend_series=effective_series,
            )
        return budget_models[key]

    cost_totals = {
        "totalUsd": 0.0,
        "inputUsd": 0.0,
        "cachedReadUsd": 0.0,
        "cachedWriteUsd": 0.0,
        "outputUsd": 0.0,
    }
    priced_prompts = 0
    fallback_prompts = 0
    unpriced_prompts = 0
    pool_usd = {}
    pool_window_usd = {}
    pools_seen = set()
    api_key_usd = 0.0
    chat_buckets = {}
    model_buckets = {}
    purpose_buckets = {}

    for item, auth, pool, pricing, cost in priced_items:
        cid = item["chatId"]
        item["cost"] = cost
        item["weeklyBudgetPercent"] = None

        if item["usage"] is not None:
            if cost is not None:
                priced_prompts += 1
                if cost["fallback"]:
                    fallback_prompts += 1
                cost_totals["totalUsd"] += cost["usd"]
                cost_totals["inputUsd"] += cost["inputUsd"]
                cost_totals["cachedReadUsd"] += cost["cachedReadUsd"]
                cost_totals["cachedWriteUsd"] += cost["cachedWriteUsd"]
                cost_totals["outputUsd"] += cost["outputUsd"]
                if auth in SUBSCRIPTION_PROVIDERS:
                    bm = get_budget_model(auth, pool)
                    key = (auth, bm["pool"])
                    pools_seen.add(key)
                    pool_usd[key] = pool_usd.get(key, 0.0) + cost["usd"]
                    if item["time"] >= bm["windowStart"]:
                        pool_window_usd[key] = pool_window_usd.get(key, 0.0) + cost["usd"]
                    item["weeklyBudgetPercent"] = round(
                        (cost["usd"] / bm["estimatedWeeklyUsd"]) * 100.0, 3
                    )
                elif auth in ("api-key", "gemini-api-key", "mistral-api-key"):
                    api_key_usd += cost["usd"]
            else:
                unpriced_prompts += 1

        # The same model label (especially a missing one) can resolve to
        # different provider defaults in a project. Never blend their rates.
        model = item.get("model") or "Standardmodell"
        model_key = (model, pricing)
        if model_key not in model_buckets:
            rate, rate_model, fallback = pricing or (None, None, False)
            model_buckets[model_key] = dict(
                model=model,
                rateModel=rate_model,
                fallback=fallback,
                usdPerMillion=dict(
                    input=rate.input,
                    cachedRead=rate.cached_read,
                    cachedWrite=rate.cache_write,
                    output=rate.output,
                ) if rate else None,
                prompts=0,
                measured=0,
                priced=0,
                **{f: None for f in FIELDS},
                costUsd=None,
                cost={},
                weeklyBudgetPercent=None,
            )
        mb = model_buckets[model_key]
        _add_bucket_stats(mb, item, cost, item["weeklyBudgetPercent"])
        if cost is not None:
            mb["priced"] += 1
            for field in ("inputUsd", "cachedReadUsd", "cachedWriteUsd", "outputUsd",
                          "uncachedInputTokens", "billableOutputTokens"):
                mb["cost"][field] = round(mb["cost"].get(field, 0) + cost[field], 6)

        pcat = _purpose_category(item)
        pb = purpose_buckets.setdefault(
            pcat,
            dict(
                purpose=pcat,
                label=PURPOSE_CATEGORY_LABELS.get(pcat, pcat),
                prompts=0,
                measured=0,
                totalTokens=None,
                costUsd=None,
                weeklyBudgetPercent=None,
            ),
        )
        _add_bucket_stats(pb, item, cost, item["weeklyBudgetPercent"])

        if chat_id is None:
            bucket = chat_buckets.setdefault(
                cid,
                dict(
                    chatId=cid,
                    name=item.get("chatName") or ("Hauptchat" if cid == "main" else cid),
                    auth=auth,
                    prompts=0,
                    measured=0,
                    totalTokens=None,
                    costUsd=None,
                    weeklyBudgetPercent=None,
                    lastTime=None,
                    _exactPct=0.0,
                    _hasPct=False,
                ),
            )
            bucket["prompts"] += 1
            if bucket["lastTime"] is None or item["time"] > bucket["lastTime"]:
                bucket["lastTime"] = item["time"]
            if item["usage"] is not None:
                bucket["measured"] += 1
                bucket["totalTokens"] = (bucket["totalTokens"] or 0) + item["usage"]["totalTokens"]
            if cost is not None:
                bucket["costUsd"] = round((bucket["costUsd"] or 0.0) + cost["usd"], 6)
                if auth in SUBSCRIPTION_PROVIDERS:
                    bm = get_budget_model(auth, pool)
                    bucket["_exactPct"] += (cost["usd"] / bm["estimatedWeeklyUsd"]) * 100.0
                    bucket["_hasPct"] = True
                    bucket["weeklyBudgetPercent"] = round(bucket["_exactPct"], 2)

    for bucket in chat_buckets.values():
        bucket.pop("_exactPct", None)
        bucket.pop("_hasPct", None)

    # Include subscription provider metadata even if chat has 0 priced prompts yet (in chat scope).
    if chat_id is not None:
        meta = chat_meta.get(chat_id) or {}
        chat_auth = meta.get("auth")
        if chat_auth in SUBSCRIPTION_PROVIDERS and not pools_seen:
            pool = model_quota_pool(
                chat_auth, meta.get("model"), available_pools=available_pools.get(chat_auth)
            )
            bm = get_budget_model(chat_auth, pool)
            pools_seen.add((chat_auth, bm["pool"]))

    provider_order = {"chatgpt": 0, "google": 1, "mistral": 2}
    pool_order = {"default": 0, "gemini": 0, "partner": 1, "spark": 1}
    ordered_keys = sorted(
        pools_seen,
        key=lambda k: (provider_order.get(k[0], 3), pool_order.get(k[1], 2), k[1]),
    )
    provider_pool_counts = {}
    for auth, _ in ordered_keys:
        provider_pool_counts[auth] = provider_pool_counts.get(auth, 0) + 1

    weekly_providers = []
    for auth, pool in ordered_keys:
        bm = dict(get_budget_model(auth, pool))
        if provider_pool_counts.get(auth, 0) > 1 and bm.get("poolLabel"):
            base_short = (
                "Antigravity" if auth == "google"
                else "Mistral Vibe" if auth == "mistral"
                else "ChatGPT"
            )
            bm["label"] = f"{base_short} · {bm['poolLabel']}"
        usd = round(pool_usd.get((auth, pool), 0.0), 6)
        win_usd = round(pool_window_usd.get((auth, pool), 0.0), 6)
        weekly_providers.append(
            dict(
                **bm,
                usd=usd,
                percent=round((usd / bm["estimatedWeeklyUsd"]) * 100.0, 2),
                windowUsd=win_usd,
                windowPercent=round((win_usd / bm["estimatedWeeklyUsd"]) * 100.0, 2),
            )
        )

    cost_summary = dict(
        currency="USD",
        totalUsd=round(cost_totals["totalUsd"], 6) if priced_prompts else None,
        inputUsd=round(cost_totals["inputUsd"], 6) if priced_prompts else None,
        cachedReadUsd=round(cost_totals["cachedReadUsd"], 6) if priced_prompts else None,
        cachedWriteUsd=round(cost_totals["cachedWriteUsd"], 6) if priced_prompts else None,
        outputUsd=round(cost_totals["outputUsd"], 6) if priced_prompts else None,
        pricedPrompts=priced_prompts,
        fallbackPrompts=fallback_prompts,
        unpricedPrompts=unpriced_prompts,
    )

    if priced_prompts and not unpriced_prompts:
        for field in ("uncachedInputTokens", "billableOutputTokens"):
            cost_summary[field] = sum(b["cost"].get(field, 0) for b in model_buckets.values())

    durations = [max(0, (m["end"] or now) - m["start"]) for m in machines.values()]
    by_model = sorted(
        model_buckets.values(),
        key=lambda b: (-(b["costUsd"] or 0.0), -(b["totalTokens"] or 0), b["model"]),
    )
    by_purpose = sorted(
        purpose_buckets.values(),
        key=lambda b: (-(b["costUsd"] or 0.0), -(b["totalTokens"] or 0), b["purpose"]),
    )
    result = dict(
        scope="chat" if chat_id is not None else "project",
        chatId=chat_id,
        totals=totals,
        prompts=prompts,
        measured=sum(p["usage"] is not None for p in prompts),
        byModel=by_model,
        byPurpose=by_purpose,
        cost=cost_summary,
        weeklyBudget=dict(
            providers=weekly_providers,
            apiKeyUsd=round(api_key_usd, 6),
            hasSubscriptionUsage=any(p["usd"] > 0 for p in weekly_providers),
        ),
        vmSeconds=int(sum(durations)),
        vmHours=sum(max(1, math.ceil(d / 3600)) for d in durations),
        vmCount=len(machines),
    )
    if chat_id is None:
        result["chats"] = sorted(
            chat_buckets.values(),
            key=lambda c: (c["lastTime"] is None, -(c["lastTime"] or 0), c["chatId"]),
        )
    else:
        result["windowUsage"] = window_usage
    return result


def report_from_records(
    records,
    machines,
    *,
    now=None,
    chat_id=None,
    chat_meta=None,
    limits=None,
    controller_window_usd=None,
    limit_samples=None,
    spend_series=None,
    window_usage=None,
):
    now = time.time() if now is None else now
    chat_meta = chat_meta or {}
    totals = {field: None for field in FIELDS}
    prompts = []
    for rec in records:
        cid = rec["chatId"]
        meta = chat_meta.get(cid) or {}
        counts = rec.get("usage")
        item = {
            "seq": rec["seq"],
            "chatId": cid,
            "time": rec["time"],
            "usage": counts,
            "model": rec.get("model"),
            "purpose": rec.get("purpose") or "user",
            "toolCalls": rec.get("toolCalls", 0),
            "compacted": bool(rec.get("compacted")),
        }
        rec_auth = rec.get("auth") or meta.get("auth")
        if rec_auth:
            item["auth"] = rec_auth
        if meta.get("name"):
            item["chatName"] = meta["name"]
        if rec.get("stop") is not None:
            item["stop"] = rec["stop"]
        if counts is not None:
            for field, value in counts.items():
                if field in totals and type(value) is int and value >= 0:
                    totals[field] = (totals[field] or 0) + value
        prompts.append(item)
    return _finalize_report(
        prompts,
        machines,
        totals,
        now=now,
        chat_id=chat_id,
        chat_meta=chat_meta,
        limits=limits,
        controller_window_usd=controller_window_usd,
        limit_samples=limit_samples,
        spend_series=spend_series,
        window_usage=window_usage,
    )
