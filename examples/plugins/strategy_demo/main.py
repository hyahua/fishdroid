def handle(ctx):
    data = ctx["data"]
    if data["feature"] == "reel":
        # Never delay timeout recovery.
        delay = ctx["settings"]["delay"] if data["provider"] == "timed" and data["reason"] == "auto.bite" else 0
        return dict(action="HANDLED", text="收竿", delay_ms=delay, retry_seconds=5)
    if data["feature"] == "mode":
        return dict(action="HANDLED", mode="custom", command="抛竿", wait_bite=True, cost=15)
    samples = data.get("samples", [])
    if len(samples) >= 3:
        return dict(action="HANDLED", bite_timeout=min(480, max(300, int(max(samples)) + 20)))
