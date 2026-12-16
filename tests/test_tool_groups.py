"""Tests for granular local tool groups and MCP independence from local tools."""
import clients
import config
import tools


class _FakeResp:
    status_code = 200

    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        pass


class _FakeBridge:
    def __init__(self):
        self.tools = {"srv__ping": (None, "ping")}
        self.specs = [{"type": "function", "function": {"name": "srv__ping", "description": "ping", "parameters": {"type": "object", "properties": {}}}}]


def test_specs_for_filters_by_group():
    web_names = {s["function"]["name"] for s in tools.specs_for(["web"])}
    assert web_names == {"web_search", "web_fetch", "get_current_datetime"}
    assert tools.specs_for([]) == []
    assert len(tools.specs_for(None)) == len(tools.SPECS)


def test_mcp_specs_kept_when_local_tools_disabled(monkeypatch):
    payloads = []
    monkeypatch.setattr(config, "LLAMACPP_URL", "")
    monkeypatch.setattr(clients, "_openai_models", {})

    def fake_post(url, json=None, **kw):
        payloads.append(json)
        return _FakeResp({"message": {"role": "assistant", "content": "ok"}})

    monkeypatch.setattr(clients.requests, "post", fake_post)
    clients.chat_with_tools(
        "m",
        [{"role": "user", "content": "hi"}],
        use_tools=False,
        bridge=_FakeBridge(),
    )
    sent_names = [s["function"]["name"] for s in payloads[0].get("tools", [])]
    assert sent_names == ["srv__ping"]

