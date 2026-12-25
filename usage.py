"""Count only final ACP prompt results, estimate API cost equivalents, and project weekly budget shares."""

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
)

MODEL_RATES_MAP = dict(MODEL_RATES)

DEFAULT_AUTH_MODEL = {
    "chatgpt": "gpt-6.2-sol",
    "api-key": "gpt-6.2-sol",
    "google": "gemini-4-neon",
    "gemini-api-key": "gemini-4-neon",
}

SUBSCRIPTION_PROVIDERS = {
    "chatgpt": ("chatgpt", "ChatGPT (Codex)"),
    "google": ("antigravity", "Antigravity (Google)"),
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
}

DEFAULT_WEEKLY_BUDGET = {
    "chatgpt": (80.0, "Plus"),
    "google": (90.0, "Google AI Pro"),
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
    if auth in DEFAULT_AUTH_MODEL:
        target = DEFAULT_AUTH_MODEL[auth]
        return MODEL_RATES_MAP[target], target, True
    return None


def prompt_cost(counts, model=None, auth=None):
    """Compute API-equivalent USD cost breakdown for one prompt's usage counts."""
    if not isinstance(counts, dict):
        return None
    total = counts.get("totalTokens")
    if type(total) is not int or total < 0:
        return None
    pricing = lookup_pricing(model, auth=auth)
    if pricing is None:
        return None
    rate, rate_model, fallback = pricing
    if total == 0:
        return dict(
            usd=0.0,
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
    return "wochenfenster" in label or "weekly" in label or "7-tage" in label


def _extract_weekly_info(provider_limits, now):
    """Extract plan and active weekly quota window metadata from a limits snapshot."""
    if not isinstance(provider_limits, dict):
        return None
    if provider_limits.get("state") != "connected":
        return None
    plan = provider_limits.get("plan")
    if not isinstance(plan, str) or not plan.strip():
        plan = None
    else:
        plan = plan.strip()

    weekly_windows = []
    for group in provider_limits.get("groups") or []:
        if not isinstance(group, dict):
            continue
        for win in group.get("windows") or []:
            if _is_weekly_window(win) and not win.get("disabled"):
                weekly_windows.append(win)

    selected = weekly_windows[0] if weekly_windows else None
    used_percent = None
    resets_at = None
    # Only calibrate against global controller spend when there is a single shared weekly bucket.
    calibratable = len(weekly_windows) == 1
    if selected is not None:
        raw_reset = selected.get("resetsAt")
        if isinstance(raw_reset, (int, float)) and not isinstance(raw_reset, bool) and raw_reset > 0:
            resets_at = int(raw_reset)
        expired = resets_at is not None and resets_at <= now
        raw_used = selected.get("usedPercent")
        if (
            not expired
            and isinstance(raw_used, (int, float))
            and not isinstance(raw_used, bool)
            and 0 <= raw_used <= 100
        ):
            used_percent = int(round(raw_used))
        if expired:
            resets_at = None
            calibratable = False

    return dict(
        plan=plan,
        usedPercent=used_percent,
        resetsAt=resets_at,
        calibratable=calibratable and used_percent is not None,
    )


def active_weekly_windows(limits, now=None):
    """Return {auth_provider: window_start_ts} for providers eligible for live calibration."""
    if not isinstance(limits, dict):
        return {}
    now = time.time() if now is None else now
    out = {}
    for auth, (limits_key, _) in SUBSCRIPTION_PROVIDERS.items():
        info = _extract_weekly_info(limits.get(limits_key), now)
        if not info or not info["calibratable"]:
            continue
        if info["usedPercent"] < CALIBRATION_MIN_PERCENT:
            continue
        window_start = (
            info["resetsAt"] - WEEK_SECONDS
            if info["resetsAt"] is not None
            else now - WEEK_SECONDS
        )
        out[auth] = window_start
    return out


def _plan_baseline_usd(auth, plan):
    table = WEEKLY_BUDGET_USD[auth]
    if isinstance(plan, str) and plan.strip():
        norm = re.sub(r"[\s_-]+", " ", plan.strip().lower())
        if norm in table:
            return table[norm], plan.strip(), True
        for key, value in sorted(table.items(), key=lambda kv: len(kv[0]), reverse=True):
            if key in norm:
                return value, plan.strip(), True
    default_usd, default_plan = DEFAULT_WEEKLY_BUDGET[auth]
    return default_usd, (plan.strip() if isinstance(plan, str) and plan.strip() else default_plan), False


def estimate_provider_budget(auth, limits=None, controller_window_usd=None, now=None):
    """Return heuristic weekly budget model for a subscription auth ('chatgpt' or 'google')."""
    if auth not in SUBSCRIPTION_PROVIDERS:
        return None
    now = time.time() if now is None else now
    limits_key, label = SUBSCRIPTION_PROVIDERS[auth]
    info = _extract_weekly_info((limits or {}).get(limits_key), now)
    plan_raw = info["plan"] if info else None
    baseline_usd, plan_label, matched_plan = _plan_baseline_usd(auth, plan_raw)

    resets_at = info["resetsAt"] if info else None
    live_used = info["usedPercent"] if info else None
    window_start = int(resets_at - WEEK_SECONDS) if resets_at is not None else int(now - WEEK_SECONDS)

    estimated_usd = baseline_usd
    source = "plan" if matched_plan else "default"
    ctrl_usd = (
        controller_window_usd.get(auth)
        if isinstance(controller_window_usd, dict)
        else None
    )
    if (
        info
        and info["calibratable"]
        and live_used is not None
        and live_used >= CALIBRATION_MIN_PERCENT
        and isinstance(ctrl_usd, (int, float))
        and ctrl_usd > 0
    ):
        implied = ctrl_usd / (live_used / 100.0)
        if implied >= CALIBRATION_MIN_RATIO * baseline_usd:
            estimated_usd = round(implied, 2)
            source = "calibrated"

    return dict(
        provider=auth,
        label=label,
        plan=plan_label,
        estimatedWeeklyUsd=estimated_usd,
        source=source,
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
            if meta.get("auth"):
                item["auth"] = meta["auth"]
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
    window_usage,
):
    for item in prompts:
        item.pop("_toolIds", None)
        item["reason"] = format_reason(
            item.get("purpose", "user"),
            tool_calls=item.get("toolCalls", 0),
            compacted=bool(item.get("compacted")),
        )

    # Compute API-equivalent costs and weekly budget shares.
    budget_models = {}
    for auth in SUBSCRIPTION_PROVIDERS:
        budget_models[auth] = estimate_provider_budget(
            auth,
            limits=limits,
            controller_window_usd=controller_window_usd,
            now=now,
        )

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
    provider_usd = {auth: 0.0 for auth in SUBSCRIPTION_PROVIDERS}
    provider_window_usd = {auth: 0.0 for auth in SUBSCRIPTION_PROVIDERS}
    provider_seen = set()
    api_key_usd = 0.0
    chat_buckets = {}
    model_buckets = {}
    purpose_buckets = {}

    for item in prompts:
        cid = item["chatId"]
        meta = chat_meta.get(cid) or {}
        auth = item.get("auth") or meta.get("auth")
        cost = prompt_cost(item["usage"], model=item.get("model"), auth=auth) if item["usage"] is not None else None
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
                    provider_seen.add(auth)
                    bm = budget_models[auth]
                    provider_usd[auth] += cost["usd"]
                    if item["time"] >= bm["windowStart"]:
                        provider_window_usd[auth] += cost["usd"]
                    item["weeklyBudgetPercent"] = round(
                        (cost["usd"] / bm["estimatedWeeklyUsd"]) * 100.0, 3
                    )
                elif auth in ("api-key", "gemini-api-key"):
                    api_key_usd += cost["usd"]
            else:
                unpriced_prompts += 1

        model_key = item.get("model") or "Standardmodell"
        mb = model_buckets.setdefault(
            model_key,
            dict(
                model=model_key,
                prompts=0,
                measured=0,
                **{f: None for f in FIELDS},
                costUsd=None,
                weeklyBudgetPercent=None,
            ),
        )
        _add_bucket_stats(mb, item, cost, item["weeklyBudgetPercent"])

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
                    bm = budget_models[auth]
                    bucket["weeklyBudgetPercent"] = round(
                        (bucket["costUsd"] / bm["estimatedWeeklyUsd"]) * 100.0, 2
                    )

    # Include subscription provider metadata even if chat has 0 priced prompts yet (in chat scope).
    if chat_id is not None:
        chat_auth = (chat_meta.get(chat_id) or {}).get("auth")
        if chat_auth in SUBSCRIPTION_PROVIDERS and not provider_seen:
            provider_seen.add(chat_auth)

    weekly_providers = []
    for auth in ("chatgpt", "google"):
        if auth not in provider_seen:
            continue
        bm = budget_models[auth]
        usd = round(provider_usd[auth], 6)
        win_usd = round(provider_window_usd[auth], 6)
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
        window_usage=window_usage,
    )
