import pytest

from aios.core import whatsapp_guard as g


class _Pipe:
    def __init__(self, redis):
        self.r = redis
        self.ops = []

    def zadd(self, key, mapping):
        self.ops.append(("zadd", key, mapping))
        return self

    def expire(self, key, ttl):
        self.ops.append(("expire", key, ttl))
        return self

    def sadd(self, key, member):
        self.ops.append(("sadd", key, member))
        return self

    def set(self, key, value, ex=None):
        self.ops.append(("set", key, value, ex))
        return self

    async def execute(self):
        for op in self.ops:
            if op[0] == "zadd":
                await self.r.zadd(op[1], op[2])
            elif op[0] == "sadd":
                self.r.sets.setdefault(op[1], set()).add(op[2])
            elif op[0] == "set":
                self.r.kv[op[1]] = op[2]
        self.ops.clear()


class _FakeRedis:
    """Only the surface the shared guard touches."""

    def __init__(self):
        self.z = {}
        self.sets = {}
        self.kv = {}

    async def sismember(self, key, member):
        return member in self.sets.get(key, set())

    async def sadd(self, key, member):
        self.sets.setdefault(key, set()).add(member)

    async def srem(self, key, member):
        self.sets.get(key, set()).discard(member)

    async def get(self, key):
        return self.kv.get(key)

    async def set(self, key, value, ex=None):
        self.kv[key] = value

    async def zadd(self, key, mapping):
        self.z.setdefault(key, {}).update(mapping)

    async def zremrangebyscore(self, key, low, high):
        items = self.z.get(key, {})
        for member, score in list(items.items()):
            if score <= high:
                items.pop(member)

    async def zcount(self, key, low, high):
        return sum(1 for score in self.z.get(key, {}).values() if score >= low)

    async def eval(self, script, numkeys, *args):
        """Mirror of the Lua body in aios/core/whatsapp_guard.py.

        Same check-then-add ordering, so the test exercises the real wiring and
        the production script keeps its single source of truth in Python (limits
        and reason strings are passed as arguments).
        """
        keys, argv = args[:numkeys], args[numkeys:]
        optout, cooldown, send, glob = keys
        contact = argv[0]
        now = float(argv[1])
        min_limit, hour_limit, day_limit = int(argv[2]), int(argv[3]), int(argv[4])
        min_reason, hour_reason, day_reason = argv[5], argv[6], argv[7]
        global_daily = int(argv[8])
        global_reason, member = argv[9], argv[10]

        if contact in self.sets.get(optout, set()):
            return b"opt-out"
        until = self.kv.get(cooldown)
        if until and float(until) > now:
            return b"cooldown"

        def count(key, window):
            items = self.z.get(key, {})
            for m in [m for m, s in items.items() if s < now - 86400]:
                items.pop(m)
            return sum(1 for s in items.values() if s >= now - window)

        if count(send, 60) >= min_limit:
            return min_reason.encode()
        if count(send, 3600) >= hour_limit:
            return hour_reason.encode()
        if count(send, 86400) >= day_limit:
            return day_reason.encode()
        if global_daily > 0 and count(glob, 86400) >= global_daily:
            return global_reason.encode()

        self.z.setdefault(send, {})[member] = now
        if global_daily > 0:
            self.z.setdefault(glob, {})[member] = now
        return b""

    def pipeline(self):
        return _Pipe(self)


@pytest.fixture
def shared():
    fake = _FakeRedis()
    g._shared_pool_override = fake
    g._shared_fail_until = 0.0
    try:
        yield fake
    finally:
        g._shared_pool_override = None
        g._shared_fail_until = 0.0
        g._opt_out.clear()
        g._blocked_until.clear()
        g._contact_queues.clear()
        g._global_daily.clear()
        g._last_text.clear()


async def test_shared_opt_out_is_visible_to_every_replica(shared):
    await g._shared_opt_out("551199", True)
    assert await g.can_send_shared("551199") == (False, "opt-out")
    await g._shared_opt_out("551199", False)
    assert await g.can_send_shared("551199") == (True, "")


async def test_shared_rate_limit_counts_across_records(shared):
    for _ in range(3):
        assert await g.can_send_shared("551188") == (True, "")
        await g.record_shared_send("551188")
    assert await g.can_send_shared("551188") == (False, "rate 3/min")


async def test_shared_instance_daily_cap(shared):
    for i in range(60):
        await g.record_shared_send(f"5511{i:04d}", instance="inst-1")
    assert await g.can_send_shared("551177", provider="evolution", instance="inst-1") == (
        False,
        "global 60/d warmup",
    )
    # Another instance has its own budget.
    assert await g.can_send_shared("551178", provider="evolution", instance="inst-2") == (
        True,
        "",
    )


async def test_shared_cooldown(shared):
    await g.record_ban_signal_shared("551166", 30)
    assert await g.can_send_shared("551166") == (False, "cooldown")


async def test_guard_send_uses_shared_state(shared):
    for i in range(3):
        assert await g.guard_send("551155", f"mensagem {i}") == (True, "")
    # The 4th send is blocked by the shared window even though this process
    # only recorded three.
    assert await g.guard_send("551155", "mensagem 4") == (False, "rate 3/min")


async def test_guard_send_check_and_count_are_one_atomic_step(shared):
    to = "551144"
    assert await g.guard_send(to, "oi") == (True, "")
    # Exactly one entry in Redis and one in memory: the atomic path must not
    # also run the old read-only check plus a separate record.
    assert len(shared.z[g._KEY_SEND + to]) == 1
    assert len(g._contact_queues[to]) == 1


async def test_guard_send_sees_slots_taken_by_another_replica(shared):
    to = "551133"
    # Three sends recorded elsewhere; this process has no local history.
    for _ in range(3):
        await g.try_record_shared_send(to)
    assert await g.guard_send(to, "outra") == (False, "rate 3/min")


async def test_redis_outage_falls_back_without_retrying(monkeypatch):
    from aios.tasks import queue

    calls = {"n": 0}

    async def boom():
        calls["n"] += 1
        raise ConnectionError("down")

    monkeypatch.setattr(queue, "get_redis_pool", boom)
    monkeypatch.setattr(g, "_shared_configured", lambda: True)
    g._shared_pool_override = None
    g._shared_fail_until = 0.0
    try:
        assert await g._shared_pool() is None
        assert await g._shared_pool() is None  # short-circuited by the breaker
        assert calls["n"] == 1
        assert await g.guard_send("551122", "oi") == (True, "")
    finally:
        g._shared_fail_until = 0.0
        g._opt_out.clear()
        g._blocked_until.clear()
        g._contact_queues.clear()
        g._global_daily.clear()
        g._last_text.clear()
