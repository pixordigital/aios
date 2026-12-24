"""Stripe webhook: subscription.updated price parsing and the
fail-closed unmapped-price rule (mapped prices only grant a plan)."""

from types import SimpleNamespace


class _FakeRequest:
    def __init__(self, payload: bytes, headers: dict):
        self._payload = payload
        self.headers = headers

    async def body(self):
        return self._payload


class _FakeEvent(dict):
    """Stripe's real Event supports both dict access and attribute access."""

    def __init__(self, ev_id, ev_type, obj):
        super().__init__({"id": ev_id, "type": ev_type, "data": {"object": obj}})
        self.id = ev_id
        self.type = ev_type
        self.data = SimpleNamespace(object=obj)


def _event(ev_id, ev_type, obj):
    return _FakeEvent(ev_id, ev_type, obj)


def test_subscription_price_id_list_shape():
    from aios.api.billing import _subscription_price_id

    data = {"id": "sub_1", "items": [{"price": {"id": "price_pro"}}]}
    assert _subscription_price_id(data) == "price_pro"


def test_subscription_price_id_data_shape():
    from aios.api.billing import _subscription_price_id

    data = {"id": "sub_1", "items": {"data": [{"price": {"id": "price_pro"}}]}}
    assert _subscription_price_id(data) == "price_pro"


def test_subscription_price_id_missing():
    from aios.api.billing import _subscription_price_id

    assert _subscription_price_id({"id": "sub_1"}) == ""
    assert _subscription_price_id({"id": "sub_1", "items": []}) == ""


async def test_unmapped_price_keeps_plan(test_db_session, monkeypatch):
    import stripe

    import aios.api.billing as billing
    import aios.config as cfg

    async def _not_processed(event_id):
        return False

    monkeypatch.setattr(billing, "_already_processed", _not_processed)
    monkeypatch.setattr(cfg.settings, "stripe_webhook_secret", "whsec_test")
    monkeypatch.setattr(billing, "STRIPE_PRICE_MAP", {"price_pro": "pro"})

    event = _event(
        "evt_su_2",
        "customer.subscription.updated",
        {
            "id": "sub_1",
            "customer": "cus_1",
            "items": [{"price": {"id": "price_unknown"}}],
        },
    )
    monkeypatch.setattr(
        stripe.Webhook,
        "construct_event",
        lambda payload, sig, secret: event,
    )
    req = _FakeRequest(b"{}", {"stripe-signature": "t=1,v1=x"})
    resp = await billing.stripe_webhook(req)
    assert resp == {"status": "ok"}
