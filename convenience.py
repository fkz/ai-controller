"""Model selection for short, isolated controller prompts."""

CODEX_MODEL = "gpt-5.4-mini"
FAST_NAMES = {
    "antigravity": ("hydrogen", "flash"),
    "vibe": ("small", "mini", "nano", "flash"),
}


def fast_model(agent, choices):
    for choice in choices:
        if isinstance(choice, dict):
            value, label = choice.get("value"), choice.get("name") or ""
        else:
            value, label = choice, ""
        if isinstance(value, str) and value:
            name = f"{value} {label}".lower()
            if any(token in name for token in FAST_NAMES[agent]):
                return value
    return None


def low_effort(levels):
    return next((v for v in ("off", "none", "minimal", "low", "medium", "high") if v in levels), None)


def configure_acp(agent, rpc, proc, session, req_id, *, model, fast, strict):
    """Select from the live session. Never send chat data after an unconfirmed switch."""
    options = session.get("configOptions") or []

    def change(key, value):
        nonlocal req_id
        request_id = req_id
        req_id += 1
        return rpc(proc, request_id, "session/set_config_option",
                   {"sessionId": session["sessionId"], "configId": key, "value": value})

    def model_option():
        return next((o for o in options if isinstance(o, dict) and o.get("id") == "model"), {})

    opt = model_option()
    current = opt.get("currentValue")
    target = model.strip() if isinstance(model, str) else None
    if not target and fast:
        target = fast_model(agent, opt.get("options") or []) or fast_model(agent, [current])
    if strict and not target:
        raise RuntimeError("No suitable convenience model")
    if target and target != current:
        try:
            options = change("model", target).get("configOptions") or options
        except RuntimeError:
            if strict:
                raise
        current = model_option().get("currentValue")
        if strict and current != target:
            raise RuntimeError("Convenience model switch not confirmed")

    for opt in options:
        if isinstance(opt, dict) and opt.get("id") in ("thinking", "thought_level", "reasoning_effort"):
            effort = low_effort([item.get("value") for item in opt.get("options") or []
                                 if isinstance(item, dict)])
            if effort and effort != opt.get("currentValue"):
                try:
                    change(opt["id"], effort)
                except RuntimeError:
                    if strict:
                        raise
            break
    return current, req_id
