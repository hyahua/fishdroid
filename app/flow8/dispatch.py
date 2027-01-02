import asyncio, heapq, itertools, time


class Lane:
    """Order pending sends. Wake the next waiter on cancellation as well."""
    def __init__(self):
        self.waiting = []
        self.serial = itertools.count()
        self.busy = False
        self.change = asyncio.Event()

    async def run(self, priority, ttl, send):
        entry = (priority, next(self.serial))
        heapq.heappush(self.waiting, entry)
        end = time.monotonic() + ttl
        try:
            while self.busy or self.waiting[0] != entry:
                self.change.clear()
                try:
                    await asyncio.wait_for(self.change.wait(), end - time.monotonic())
                except asyncio.TimeoutError:
                    return False
            if time.monotonic() >= end:
                return False
            self.busy = True
            try:
                return await send()
            finally:
                self.busy = False
        finally:
            self.waiting.remove(entry)
            heapq.heapify(self.waiting)
            self.change.set()


def priority_for(reason, text):
    if reason.startswith("reel"):
        return 0
    if reason == "item.discard_confirm":
        return 1
    if reason in ("item.use", "item.retry25", "item.use_confirm", "item.cleanse_confirm", "auto.giant_wave_cleanse"):
        return 2
    if reason.startswith("cast") or text.startswith("抛竿"):
        return 3
    return 4


def expires_after(priority, interval):
    return (max(10, interval + 5), 20, 30, 15, 45)[priority]


def item_timeout(state):
    return max(20, min(45, state.get("reply_seconds", 0) * 3))
