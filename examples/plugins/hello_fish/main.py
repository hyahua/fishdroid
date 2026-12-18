def handle(ctx):
    return {"action": "HANDLED", "reply": ctx["settings"]["greeting"]}
