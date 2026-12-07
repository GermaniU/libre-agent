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
