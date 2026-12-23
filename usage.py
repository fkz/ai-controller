"""Count only final ACP prompt results. Context-window updates are not charges."""

import math
import time

FIELDS = (
    "totalTokens",
    "inputTokens",
    "cachedReadTokens",
    "cachedWriteTokens",
    "outputTokens",
    "thoughtTokens",
)


def report(events, now=None):
    now = time.time() if now is None else now
    totals = {field: None for field in FIELDS}
    prompts, machines = [], {}
    pending = {}
    for row in events:
        cid = row.get("chatId", "main")
        e = row["event"]
        if e.get("forked"):
            continue
        if e.get("vmEvent") == "start":
            machines.setdefault(e["vm"], {"start": e["at"], "end": None})
        if e.get("vmEvent") == "end" and e["vm"] in machines:
            machines[e["vm"]]["end"] = row["time"]
        if e.get("role") == "user":
            prompts.append(
                {
                    "seq": row["seq"],
                    "chatId": cid,
                    "time": row["time"],
                    "usage": None,
                    "model": e.get("model"),
                }
            )
            pending[cid] = prompts[-1]
        if "stopReason" not in e or cid not in pending:
            continue
        item = pending.pop(cid)
        item["stop"] = e["stopReason"]
        counts = e.get("usage")
        quota = (e.get("_meta") or {}).get("quota") or {}
        models = quota.get("model_usage") or []
        if models:
            item["model"] = models[0].get("model")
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
            continue
        item["usage"] = {}
        for field in FIELDS:
            value = counts.get(field)
            if type(value) == int and value >= 0:
                item["usage"][field] = value
                totals[field] = (totals[field] or 0) + value
    durations = [max(0, (m["end"] or now) - m["start"]) for m in machines.values()]
    return dict(
        totals=totals,
        prompts=prompts,
        measured=sum(p["usage"] is not None for p in prompts),
        vmSeconds=int(sum(durations)),
        vmHours=sum(max(1, math.ceil(d / 3600)) for d in durations),
        vmCount=len(machines),
    )
