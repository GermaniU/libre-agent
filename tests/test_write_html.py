"""write_html tool — creates static/ on demand and returns usable URLs.

Regression: a fresh checkout/worktree has NO static/ dir (contents are
gitignored, the empty dir was never committed), so open(path, 'w') failed
with Errno 2 and the model fabricated a URL on top of the tool error.
The tool must mkdir on demand and announce the file it actually wrote.
"""
import tools


def test_write_html_crea_static_y_archivo(tmp_path, monkeypatch):
    static = tmp_path / "static"
    monkeypatch.setattr(tools, "STATIC_DIR", str(static))
    out = tools.write_html("Mi Demo 2026!", "<h1>hola</h1>", "Demo")
    f = static / "Mi-Demo-2026.html"
    assert f.exists()
    assert "<h1>hola</h1>" in f.read_text(encoding="utf-8")
    assert "/Mi-Demo-2026.html" in out


def test_write_html_envuelve_contenido_sin_html(tmp_path, monkeypatch):
    static = tmp_path / "static"
    monkeypatch.setattr(tools, "STATIC_DIR", str(static))
    tools.write_html("bare", "solo texto", "Título")
    html = (static / "bare.html").read_text(encoding="utf-8")
    assert "<html" in html.lower()
    assert "solo texto" in html
    assert "Título" in html


def test_write_html_sanitiza_nombre(tmp_path, monkeypatch):
    static = tmp_path / "static"
    monkeypatch.setattr(tools, "STATIC_DIR", str(static))
    out = tools.write_html("../../../etc/passwd", "x")
    # el nombre queda sanitizado a guiones, sin traversal
    assert ".." not in out
    assert (static / "etc-passwd.html").exists()


def test_write_html_reusa_static_existente(tmp_path, monkeypatch):
    static = tmp_path / "static"
    static.mkdir()
    (static / "previa.html").write_text("vieja", encoding="utf-8")
    monkeypatch.setattr(tools, "STATIC_DIR", str(static))
    tools.write_html("nueva", "y")
    assert (static / "previa.html").read_text(encoding="utf-8") == "vieja"
    assert (static / "nueva.html").exists()
