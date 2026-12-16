"""Markdown -> Telegram HTML: the reply symbols (###, **, tables) must not reach the chat raw."""
import re

import telegram_format as tf

ALLOWED_TAGS = {"b", "i", "s", "u", "code", "pre", "a", "blockquote"}


def _balanced(html_text):
    """Every tag is an allowed Telegram tag and opens/closes in proper nesting."""
    stack = []
    for m in re.finditer(r"<(/?)([a-z]+)[^>]*>", html_text):
        closing, tag = m.group(1), m.group(2)
        assert tag in ALLOWED_TAGS, tag
        if closing:
            assert stack and stack[-1] == tag, (tag, stack)
            stack.pop()
        else:
            stack.append(tag)
    return not stack


def test_headers_bold_italic_strike():
    out = tf.md_to_telegram_html("### Estado\n**Listo** y *casi* ~~no~~")
    assert out == "<b>Estado</b>\n<b>Listo</b> y <i>casi</i> <s>no</s>"


def test_header_con_negrita_adentro_no_duplica():
    assert tf.md_to_telegram_html("## **Resumen**") == "<b>Resumen</b>"


def test_listas_y_tareas():
    out = tf.md_to_telegram_html("- uno\n* dos\n  - sub\n- [ ] pendiente\n- [x] hecho\n1. num")
    assert out.splitlines() == ["• uno", "• dos", "  ◦ sub", "☐ pendiente", "☑ hecho", "1. num"]


def test_escapa_html_y_no_toca_snake_case():
    out = tf.md_to_telegram_html("usa a<b && mi_var_x > 2")
    assert out == "usa a&lt;b &amp;&amp; mi_var_x &gt; 2"


def test_codigo_inline_y_bloque_sin_formatear_adentro():
    md = "Corre `rm -rf **x**`:\n```bash\necho \"<hola>\" **no**\n```\nfin"
    out = tf.md_to_telegram_html(md)
    assert "<code>rm -rf **x**</code>" in out
    assert '<pre><code class="language-bash">echo "&lt;hola&gt;" **no**</code></pre>' in out
    assert _balanced(out)


def test_links():
    out = tf.md_to_telegram_html("ver [docs](https://a.com/x?y=1&z=2)")
    assert out == 'ver <a href="https://a.com/x?y=1&amp;z=2">docs</a>'


def test_tabla_a_lista_legible():
    md = "| Ticket | Estado | Días |\n|---|:---:|---|\n| TKT-1 | open | 126 |\n| TKT-2 | **high** | |"
    out = tf.md_to_telegram_html(md)
    assert out.splitlines() == [
        "• <b>TKT-1</b> — Estado: open · Días: 126",
        "• <b>TKT-2</b> — Estado: <b>high</b>",
    ]


def test_regla_y_cita():
    out = tf.md_to_telegram_html("a\n---\n> nota uno\n> nota dos\nb")
    assert out == "a\n──────────\n<blockquote>nota uno\nnota dos</blockquote>\nb"


def test_respuesta_real_del_modelo_queda_balanceada():
    md = ("Los 3 tickets más viejos:\n\n1. **ABC-101** – \"Migrar login (OAuth+SSO)\" – 40 días, "
          "prioridad **high**.\n2. **ABC-102** – `sync()` falla — API externa\n\n"
          "#### Siguiente paso\n***Revisar*** el *backlog* hoy.")
    out = tf.md_to_telegram_html(md)
    assert "#" not in out and "**" not in out
    assert _balanced(out)
    assert "<b><i>Revisar</i></b>" in out


def test_asteriscos_sueltos_no_rompen():
    out = tf.md_to_telegram_html("2 * 3 = 6 y un ** suelto y _ solo")
    assert _balanced(out)
    assert "2 * 3" in out


def test_split_respeta_limite_y_fences():
    para = ("palabra " * 50).strip()
    code = "```py\n" + "\n".join(f"x{i} = {i}" for i in range(400)) + "\n```"
    md = "\n\n".join([para] * 12 + [code] + [para] * 3)
    chunks = tf.split_markdown(md, limit=1000)
    assert all(len(c) <= 1010 for c in chunks)  # +closing fence on hard cuts
    for c in chunks:
        assert c.count("```") % 2 == 0, c[:80]
        assert _balanced(tf.md_to_telegram_html(c))
    assert "".join(chunks).count("x399 = 399") == 1


def test_split_texto_corto_no_parte():
    assert tf.split_markdown("hola") == ["hola"]


def test_plain_fallback():
    assert tf.html_to_plain("<b>a&amp;b</b> <i>c</i>") == "a&b c"


def _roundtrip(src):
    chunks = tf.html_chunks(src)
    assert all(len(c) <= 4096 for c in chunks)
    return chunks, "".join(tf.html_to_plain(c) for c in chunks)


def test_html_chunks_escape_que_expande_no_pasa_4096():
    chunks, plain = _roundtrip("<" * 3500)  # 3500 md chars -> 14000 html chars
    assert len(chunks) > 1
    assert plain == "<" * 3500


def test_html_chunks_ampersands_y_parrafos_no_pierden_texto():
    chunks, plain = _roundtrip("&" * 9000)
    assert plain == "&" * 9000
    paras = "\n\n".join("&" + str(i) * 300 + "<" for i in range(40))
    chunks, plain = _roundtrip(paras)
    assert plain.replace("\n", "") == paras.replace("\n", "")


def test_html_chunks_codigo_largo_sigue_cerrado():
    chunks, _ = _roundtrip("```\n" + "<>&\n" * 3000 + "```")
    assert all(c.count("<pre>") == c.count("</pre>") for c in chunks)


def test_split_plain_no_trunca():
    text = "\n".join("x" * 100 for _ in range(100))
    parts = tf.split_plain(text, 1000)
    assert all(len(p) <= 1000 for p in parts)
    assert "".join(parts).replace("\n", "") == text.replace("\n", "")
    assert tf.split_plain("a" * 5000, 4096) == ["a" * 4096, "a" * 904]


def test_tabla_no_parte_pipe_dentro_de_codigo():
    out = tf.md_to_telegram_html("| k | v |\n|---|---|\n| x | `a|b` |")
    assert "<code>a|b</code>" in out
    assert "<b>x</b>" in out


def test_tabla_pipe_escapado():
    out = tf.md_to_telegram_html("| k | v |\n|---|---|\n| x | a\\|b |")
    assert "v: a|b" in out
    assert "\\" not in out
