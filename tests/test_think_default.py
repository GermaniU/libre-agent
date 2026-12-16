"""think=None must keep the model's default reasoning; only an explicit False disables it.

Disabling on None (the API default) made Qwen run the tool and then return an empty reply.
"""
import clients


def _kwargs(think):
    return clients._openai_payload("m", [{"role": "user", "content": "hi"}], 0.4, {},
                                   think=think).get("chat_template_kwargs")


def test_none_respeta_el_default_del_modelo():
    assert _kwargs(None) is None


def test_true_no_desactiva():
    assert _kwargs(True) is None


def test_false_desactiva_thinking():
    assert _kwargs(False) == {"enable_thinking": False}


def test_think_none_tool_call_then_non_empty_synthesis(monkeypatch):
    """Original symptom: tool runs, then the final reply came back empty. Fake backend, no network."""
    import config
    import tools

    monkeypatch.setattr(config, "LLAMACPP_URL", "")
    monkeypatch.setattr(clients, "_openai_models", {"fake": "http://fake"})
    monkeypatch.setattr(tools, "execute", lambda name, args: "tool-result")

    payloads = []

    class Resp:
        status_code = 200  # clients._check_response lo lee antes de raise_for_status
        ok = True

        def __init__(self, body):
            self._body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self._body

    def fake_post(url, json=None, **kw):
        payloads.append(json)
        if json.get("tools"):
            msg = {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": tools.SPECS[0]["function"]["name"], "arguments": "{}"}}]}
        else:
            msg = {"role": "assistant", "content": "final synthesis"}
        return Resp({"choices": [{"message": msg}], "usage": {"total_tokens": 1}})

    monkeypatch.setattr(clients.requests, "post", fake_post)
    # max_rounds=2: round 1 offers tools (calls one), last round offers none -> must synthesize
    reply, calls, _ = clients.chat_with_tools(
        "fake", [{"role": "user", "content": "hi"}], think=None, max_rounds=2)
    assert len(calls) == 1
    assert reply == "final synthesis"
    assert reply.strip()
