"""vault_read paging, vault_find and the source verifier (verify.py)."""
import config
import tools
import verify

BOOK = "\n\n".join(
    ["## Enquiridión"]
    + [f"{n}. Texto del capítulo {n}. " + ("palabra " * 40) for n in range(1, 60)]
    + ["33. dummy"][:0]
)
BOOK = BOOK.replace("15. Texto del capítulo 15.", "15. Recuerda que en la vida debes comportarte como en un banquete.")
BOOK += "\n\nContinuación del 59 sin número."


def _vault(tmp_path, monkeypatch):
    (tmp_path / "Libros").mkdir()
    (tmp_path / "Libros" / "enq.md").write_text(BOOK, encoding="utf-8")
    monkeypatch.setattr(config, "VAULT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "VAULT_ALLOW", ["Libros"])


def test_vault_read_pages_long_notes(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    first = tools.vault_read("Libros/enq.md")
    assert "continúa con offset=7000" in first
    second = tools.vault_read("Libros/enq.md", offset=7000)
    assert second.startswith(BOOK[7000:7050])
    last = tools.vault_read("Libros/enq.md", offset=len(BOOK) - 100)
    assert "continúa" not in last and last.startswith(BOOK[-100:])


def test_vault_find_chapter_number_and_aliases(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    for q in ("cap 33", "capítulo 33", "Capitulo 33", "33", "cap. 33", "cap 33 hablar",
              "qué dice el capítulo 33 sobre hablar"):
        out = tools.vault_find("Libros/enq.md", q)
        assert "33. Texto del capítulo 33." in out, q
        assert "34. Texto" not in out
    assert "No encontré el capítulo 99" in tools.vault_find("Libros/enq.md", "cap 99")
    # the last chapter keeps its unnumbered continuation paragraph
    assert "Continuación del 59" in tools.vault_find("Libros/enq.md", "59")


def test_vault_find_keywords_accent_insensitive(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    out = tools.vault_find("Libros/enq.md", "BANQUETÉ")
    assert "comportarte como en un banquete" in out
    assert "Sin coincidencias" in tools.vault_find("Libros/enq.md", "zzzqqq")


def test_vault_find_respects_vault_allow(tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    (tmp_path / "Privado.md").write_text("secreto", encoding="utf-8")
    assert "no permitida" in tools.vault_find("Privado.md", "secreto")


def _calls(text, tool="vault_find"):
    return [{"tool": tool, "args": {}, "result": text}]


def test_verify_accepts_real_quote(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "Séneca")
    src = "5. No son las cosas las que atormentan a los hombres sino los principios y las opiniones."
    reply = "El texto dice: «No son las cosas las que atormentan a los hombres sino los principios»."
    assert verify.check(reply, _calls(src)) == []


def test_verify_flags_fabricated_quote_and_author(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "Séneca,Biblia")
    reply = ("No aparece. Es una idea de Séneca en De beneficiis: "
             "«El dinero es la raíz de todos los males y de toda pena»")
    issues = verify.check(reply, [])
    assert any("no aparece en los textos" in i for i in issues)
    assert any("Séneca" in i for i in issues)


def test_verify_flags_chapter_refs_without_reading(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "")
    issues = verify.check("Epicteto lo explica en el Enquiridión I.36 y en el cap. 12.", [])
    assert issues and "I.36" in issues[0] and "cap. 12" in issues[0]
    # same reply is fine once the text was read this turn
    assert verify.check("Lo explica en el cap. 12.", _calls("12. Si quieres ser mejor...")) == []


def test_verify_ignores_technical_tokens_with_roman_like_prefix(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "")
    reply = ("Los certificados X.509 se validan con la CA; según TLS1.2, I.e. la versión "
             "vigente.")
    assert verify.check(reply, []) == []


def test_verify_still_flags_roman_section_refs_in_prose(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "")
    issues = verify.check("Está en Enquiridión I.36 y en II.4.", [])
    assert issues and "I.36" in issues[0] and "II.4" in issues[0]


def test_verify_ignores_proposals_echoes_and_emphasis(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "")
    assert verify.check("Buen punto. ¿Leemos el cap. 1 o prefieres el 5?", []) == []
    assert verify.check("Guardado. Repasa el cap. 10 cuando puedas.", [],
                        "Recuerda que el cap. 10 es el que más me sirve") == []
    assert verify.check("Confundes «lo que determina el resultado final» con tu esfuerzo.", []) == []


def test_verify_ignores_echo_of_user_question(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "")
    q = "¿En qué capítulo dice: 'El dinero es la raíz de toda libertad'?"
    reply = "La frase «El dinero es la raíz de toda libertad» no aparece en el texto."
    assert verify.check(reply, _calls("1. Hay cosas que están bajo nuestro control"), q) == []


def test_verify_errors_are_not_sources(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "")
    reply = "Dice «Hay cosas que están bajo nuestro control y otras que no»."
    assert verify.check(reply, _calls("Error: carpeta no permitida")) != []


def test_verify_excerpt_trims_edges_and_cuts_on_words():
    # captura entre una comilla de cierre y la siguiente de apertura: empieza con ", "
    assert verify._excerpt(', es que la vida no es lo que pasa sino lo que haces.') == \
        "es que la vida no es lo que pasa sino lo que haces"
    long_q = ("No son las cosas las que atormentan a los hombres sino las opiniones que "
              "tienen acerca de ellas y los juicios que forman")
    out = verify._excerpt(long_q)
    assert len(out) <= 80 and out.endswith("…")
    assert long_q.startswith(out[:-1])          # no inventa ni corta a media palabra
    assert long_q[len(out) - 1] == " "          # el corte cae justo antes de un espacio
    assert not out[:-1].endswith((" ", ",", "."))
    assert verify._excerpt("  corta  ") == "corta"


def test_verify_note_quote_is_clean(monkeypatch):
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "")
    # comillas rectas desbalanceadas: la regex captura el tramo entre dos citas
    reply = ('Dijo "hola", es que la vida no es lo que te pasa sino lo que haces con lo '
             'que te pasa cada día de tu vida" y siguió.')
    issues = verify.check(reply, [])
    quoted = [i for i in issues if i.startswith("la cita")]
    assert quoted
    inner = quoted[0].split("«", 1)[1].split("»", 1)[0]
    assert inner[0].isalnum() and len(inner) <= 80


def test_run_turn_appends_note_when_enabled(monkeypatch):
    import agent
    import clients
    monkeypatch.setattr(config, "SOURCE_VERIFY", True)
    monkeypatch.setattr(config, "VERIFY_AUTHORS", "Séneca")

    def fake_stream(model, messages, **kw):
        yield ("token", "Lo dijo Séneca.")
        yield ("done", {"reply": "Lo dijo Séneca.", "calls": [], "usage": {}})
    monkeypatch.setattr(clients, "chat_stream_with_tools", fake_stream)
    monkeypatch.setattr(agent, "finalize", lambda *a, **k: ([], {}))
    evs = list(agent.run_turn("m", [{"role": "user", "content": "hola"}], "hola", "soul",
                              use_memory=False))
    done = [e for e in evs if e["type"] == "done"][0]
    assert "Verificador de fuentes" in done["reply"]
    assert any(e["type"] == "verify" for e in evs)
    assert any(e["type"] == "token" and "Verificador" in e["token"] for e in evs)


def test_run_turn_untouched_when_disabled(monkeypatch):
    import agent
    import clients
    monkeypatch.setattr(config, "SOURCE_VERIFY", False)

    def fake_stream(model, messages, **kw):
        yield ("done", {"reply": "Lo dijo Séneca.", "calls": [], "usage": {}})
    monkeypatch.setattr(clients, "chat_stream_with_tools", fake_stream)
    monkeypatch.setattr(agent, "finalize", lambda *a, **k: ([], {}))
    evs = list(agent.run_turn("m", [{"role": "user", "content": "x"}], "x", "soul", use_memory=False))
    assert [e for e in evs if e["type"] == "done"][0]["reply"] == "Lo dijo Séneca."
