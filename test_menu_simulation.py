"""Offline simulation: drive Telegram @AiosTestingBot through every menu option
(1-4) with multi-turn conversations, in pt/en/es, using synthetic getUpdates
payloads. Mirrors tests/test_telegram_channel.py harness patterns. All I/O
mocked — no live Telegram needed."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from aios.channels.base import OutboundMessage
from aios.channels.telegram import TelegramChannel
from aios.core.orchestrator import _menu_choice_role
from tests.test_telegram_channel import _Conn, _http, _poll_client

ROLES = ["sdr", "support", "closer", "cs"]

GREETINGS = {
    "pt": (
        "Oi! Que bom ter você aqui. Sou o assistente virtual da Pixor. "
        "Me conta um pouco sobre o seu negócio — o que você procura ou onde sua empresa mais precisa de ajuda hoje?\n\n"
        "1️⃣ Quero conhecer a solução\n"
        "2️⃣ Já sou cliente e precisa de ajuda (suporte)\n"
        "3️⃣ Quero preços e uma proposta\n"
        "4️⃣ Renovação ou minha conta (pós-venda)\n\n"
        "Responda com o número ou me conte o que você precisa."
    ),
    "en": (
        "Hey! Good to have you here. I'm Pixor's virtual assistant. "
        "Tell me a little about your business — what are you looking for, or where does your company need the most help today?\n\n"
        "1️⃣ I want to explore the solution\n"
        "2️⃣ I'm already a customer and need help (support)\n"
        "3️⃣ I want pricing and a proposal\n"
        "4️⃣ Renewal or my account (post-sale)\n\n"
        "Reply with the number or tell me what you need."
    ),
    "es": (
        "¡Hola! Qué bueno tenerte por aquí. Soy el asistente virtual de Pixor. "
        "Cuéntame un poco sobre tu negocio — ¿qué buscas o en qué necesita más ayuda tu empresa hoy?\n\n"
        "1️⃣ Quiero conocer la solución\n"
        "2️⃣ Ya soy cliente y necesito ayuda (soporte)\n"
        "3️⃣ Quiero precios y una propuesta\n"
        "4️⃣ Renovación o mi cuenta (postventa)\n\n"
        "Responde con el número o dime qué necesitas."
    ),
}

FOLLOWUPS = {
    ("sdr", "pt"): "Qual a principal dor do seu cliente hoje?",
    ("sdr", "en"): "What's the main pain point of your customer today?",
    ("sdr", "es"): "¿Cuál es el principal dolor de tu cliente hoy?",
    ("support", "pt"): "Qual o problema que está enfrentando?",
    ("support", "en"): "What problem are you facing?",
    ("support", "es"): "¿Cuál es el problema que está enfrentando?",
    ("closer", "pt"): "Qual o orçamento disponível?",
    ("closer", "en"): "What's your budget?",
    ("closer", "es"): "¿Cuál es su presupuesto?",
    ("cs", "pt"): "Qual a data de renovação da sua conta?",
    ("cs", "en"): "When is your account renewal date?",
    ("cs", "es"): "¿Cuándo es la fecha de renovación de su cuenta?",
}

expected_labels = {
    "pt": {
        1: "Quero conhecer a solução",
        2: "Já sou cliente e preciso de ajuda (suporte)",
        3: "Quero preços e uma proposta",
        4: "Renovação ou minha conta (pós-venda)",
    },
    "en": {
        1: "I want to explore the solution",
        2: "I'm already a customer and need help (support)",
        3: "I want pricing and a proposal",
        4: "Renewal or my account (post-sale)",
    },
    "es": {
        1: "Quiero conocer la solución",
        2: "Ya soy cliente y necesito ayuda (soporte)",
        3: "Quiero precios y una propuesta",
        4: "Renovación o mi cuenta (postventa)",
    },
}

expected_roles = {1: "sdr", 2: "support", 3: "closer", 4: "cs"}


def _menu_lang_for_text(text: str) -> str:
    low = (text or "").lower()
    for marker, lang in (("responda com o número", "pt"),
                         ("reply with the number", "en"),
                         ("responde con el número", "es")):
        if marker in low:
            return lang
    return "pt"


async def _poll_once(telegram_channel, token, update, stop=False):
    """Run one getUpdates payload through the poll loop; stop when flagged."""
    cm = _poll_client(
        [{"ok": True, "result": [update]}],
        on_call=(lambda: setattr(telegram_channel, "_running", False)) if stop else None,
    )
    pool = MagicMock()
    pool.set = AsyncMock(return_value=True)
    pool.eval = AsyncMock(return_value=1)
    pool.delete = AsyncMock()
    dispatched = []

    async def _fake_dispatch(**kw):
        dispatched.append(kw)

    with patch("httpx.AsyncClient", return_value=cm), patch(
        "aios.core.dispatch.dispatch_inbound", _fake_dispatch
    ), patch("aios.core.owner_notify.ack_notification", AsyncMock()), patch(
        "aios.tasks.queue.get_redis_pool", AsyncMock(return_value=pool)
    ):
        telegram_channel._running = True
        try:
            await asyncio.wait_for(telegram_channel._poll_loop(token), timeout=8)
        except asyncio.TimeoutError:
            telegram_channel._running = False
    return dispatched


async def simulate(language, option, token):
    """Run one full conversation: greeting(sendMessage) → callback(menu:N)
    → follow-up message."""
    print(f"\n=== [{language.upper()}] Menu option {option}: "
          f"{expected_labels[language][option]} ===")
    errors = []

    telegram_channel = TelegramChannel(connection=_Conn(bot_token=token))

    # Step 1: Send greeting message via sendMessage.
    cm_send, post_send, _ = _http({"ok": True, "result": {"message_id": 1}})
    with patch("httpx.AsyncClient", return_value=cm_send):
        await telegram_channel.send(
            OutboundMessage("c1", GREETINGS[language], "conn-1",
                            {"chat_id": "123456789"})
        )

    # Step 2: User taps menu option (callback_query data=menu:N).
    cb_update = {
        "update_id": 100 + option,
        "callback_query": {
            "id": f"cb{option}",
            "data": f"menu:{option}",
            "from": {"id": 42, "username": "testuser", "first_name": "Test"},
            "message": {
                "message_id": 1,
                "chat": {"id": "123456789", "type": "private"},
                "text": GREETINGS[language],
            },
        },
    }
    dispatched = await _poll_once(telegram_channel, token, cb_update, stop=True)

    if not dispatched:
        print("  ❌ no dispatch_inbound after callback tap")
        return False

    disp_text = dispatched[0].get("text", "")
    print(f"  📥 Dispatched text: '{disp_text}'")
    print(f"  🔑 msg_id: {dispatched[0].get('extra_data', {}).get('msg_id')}")

    # Verify callback dispatch matches expected label (label minus first word).
    if disp_text != expected_labels[language][option]:
        errors.append(
            f"callback label mismatch: got '{disp_text}', "
            f"expected '{expected_labels[language][option]}'"
        )

    # Verify role routing.
    role = _menu_choice_role(disp_text, ROLES)
    print(f"  🧭 Routed role: {role}")
    if role != expected_roles[option]:
        errors.append(
            f"role mismatch for option {option}: got '{role}', "
            f"expected '{expected_roles[option]}'"
        )

    # Step 3: Follow-up message in matching language (multi-turn).
    fu = FOLLOWUPS.get((role, language), "")
    if fu:
        msg_update = {
            "update_id": 200 + option,
            "message": {
                "message_id": 2,
                "chat": {"id": "123456789", "type": "private"},
                "from": {"id": 42, "username": "testuser", "first_name": "Test"},
                "text": fu,
            },
        }
        dispatched2 = await _poll_once(telegram_channel, token, msg_update, stop=True)
        if dispatched2:
            disp2_text = dispatched2[0].get("text", "")
            print(f"  📥 Follow-up dispatch text: '{disp2_text}'")
            print(f"  👤 User ID: {dispatched2[0].get('extra_data', {}).get('user_id')}")
            print(f"  💬 Chat ID: {dispatched2[0].get('extra_data', {}).get('chat_id')}")
        else:
            errors.append("no dispatch_inbound after follow-up message")
            print("  ❌ no dispatch_inbound after follow-up")

    if errors:
        print("  ❌ ERRORS:")
        for e in errors:
            print(f"     - {e}")
        return False

    print(f"  ✅ OK: role={role}, label matches expected")
    return True


async def main():
    token = "TEST-TOKEN"
    print(f"🤖 Simulating @AiosTestingBot menu options (token ...{token[-6:]})")

    all_ok = True
    for lang in ["pt", "en", "es"]:
        for opt in range(1, 5):
            ok = await simulate(lang, opt, token)
            if not ok:
                all_ok = False

    print(f"\n{'='*60}")
    print("✅ ALL SIMULATIONS PASSED" if all_ok else "❌ SOME SIMULATIONS FAILED")
    print(f"{'='*60}")


if __name__ == "__main__":
    asyncio.run(main())
