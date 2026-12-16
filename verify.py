"""Source verifier: flags quotes, chapter references and author attributions in a reply that
are not backed by the texts the model actually read during THIS turn.

Small local models fabricate citations with confidence ("Séneca, De beneficiis I.12"). A prompt
rule reduces it; this deterministic post-check closes the gap. Pure function, no network.
Enabled with SOURCE_VERIFY=1 (off by default, so existing behaviour is unchanged).
"""
import re
import unicodedata

import config

# Tools whose results count as "source text read in this turn".
SOURCE_TOOLS = {"vault_read", "vault_find", "read_file", "web_fetch"}

_QUOTE_RE = re.compile(r"[«“\"]([^«»“”\"]{25,600})[»”\"]")
# Roman refs only take 1-2 digit sections so technical tokens like X.509 don't match.
_REF_RE = re.compile(
    r"\b(?:cap(?:[ií]tulo|\.)?\s*\d{1,3}|chapter\s+\d{1,3}|[IVXL]{1,6}\.\d{1,2}(?!\d))\b",
    re.IGNORECASE)


def _fold(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


_EDGE_PUNCT = " \t\n,.;:!?¡¿-–—'\"«»“”()[]*_"


def _excerpt(q, limit=80):
    """Quote shown in the note: no leading/trailing punctuation, cut on a word boundary.

    The quote regex can capture from a closing quote to the next opening one (straight `"`),
    yielding things like `, es que la vida`; stripping the edges keeps the note readable.
    """
    s = " ".join(q.split()).strip(_EDGE_PUNCT)
    if len(s) <= limit:
        return s
    cut = s[:limit - 1]
    if " " in cut and not s[limit - 1].isspace():
        cut = cut.rsplit(" ", 1)[0]  # don't leave half a word
    return cut.rstrip(_EDGE_PUNCT) + "…"


def _authors():
    return [a.strip() for a in (config.VERIFY_AUTHORS or "").split(",") if a.strip()]


def check(reply, calls, user_text=""):
    """Return a list of human-readable issues (empty list = nothing to flag).

    Quotes that repeat the user's own message are ignored (echoing the question isn't citing).
    """
    if not reply:
        return []
    asked = _fold(user_text)
    sources = [str(c.get("result") or "") for c in (calls or [])
               if c.get("tool") in SOURCE_TOOLS and not str(c.get("result") or "").startswith("Error")]
    corpus = _fold("\n".join(sources))
    issues = []

    for q in _QUOTE_RE.findall(reply):
        fq = _fold(q)
        if len(fq.split()) < 8:
            continue  # short phrases in quotes are usually emphasis, not citations
        probe = " ".join(fq.split()[:14])
        if asked and probe in asked:
            continue
        if not corpus or probe not in corpus:
            issues.append(f"la cita «{_excerpt(q)}» no aparece en los textos leídos en este turno")

    if not sources:
        refs = set()
        # sentence-level: refs inside questions/proposals ("¿Leemos el cap. 2?") aren't claims,
        # and refs the user already mentioned are just echoed back.
        for sent in re.split(r"(?<=[.!?])\s+(?=[¿¡A-ZÁÉÍÓÚÑ*>#-])|\n+", reply):
            if sent.strip().endswith("?"):
                continue
            for m in _REF_RE.finditer(sent):
                if _fold(m.group(0)) not in asked:
                    refs.add(m.group(0))
        refs = sorted(refs)
        if refs:
            issues.append("menciona " + ", ".join(refs) + " sin haber leído el texto en este turno")

    for author in _authors():
        if re.search(rf"\b{re.escape(author)}\b", reply, re.IGNORECASE) and _fold(author) not in corpus:
            issues.append(f"atribuye algo a «{author}» sin una fuente leída que lo respalde")
    return issues


def note(issues):
    """Markdown note appended to the reply when something could not be verified."""
    if not issues:
        return ""
    lines = "\n".join(f"> - {i}" for i in issues)
    return ("\n\n> ⚠️ **Verificador de fuentes:** tómalo como no verificado.\n" + lines
            + "\n> Pide: «búscalo en el texto» para comprobarlo.")
