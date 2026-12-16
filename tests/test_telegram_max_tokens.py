"""El bot de Telegram pide un tope de tokens explícito (no el default 2048 del backend)."""
import sys

import clients
import config


def _bot(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER", "1")
    monkeypatch.delitem(sys.modules, "telegram_bot", raising=False)
    import telegram_bot
    return telegram_bot


def test_bot_manda_max_tokens_en_el_payload(monkeypatch):
    bot = _bot(monkeypatch)
    monkeypatch.setattr(config, "TELEGRAM_MAX_TOKENS", 4096)
    captured = {}

    def fake_turn(model, messages, text, soul, **kw):
        captured["options"] = kw.get("options")
        yield {"type": "done", "reply": "ok", "calls": [],
               "usage": {"total": 1, "ctx": 1, "gen": 1},
               "meta": {"gen": 1, "secs": 0, "tps": 1},
               "saved_facts": [], "error": None}

    monkeypatch.setattr(bot.agent, "run_turn", fake_turn)
    monkeypatch.setattr(bot, "typing", lambda chat: None)
    monkeypatch.setattr(bot, "send", lambda *a, **k: None)
    monkeypatch.setattr(bot, "send_media", lambda *a, **k: None)
    monkeypatch.setattr(bot, "_persist", lambda: None)
    bot.handle_chat(1, "hola")
    assert captured["options"] == {"num_predict": 4096}
    payload = clients._openai_payload("m", [], 0.4, captured["options"])
    assert payload["max_tokens"] == 4096
