"""Markdown (as small models write it) -> Telegram HTML.

Telegram's legacy ``parse_mode=Markdown`` understands neither ``### headers``,
``**bold**``, tables nor ``-`` lists, so replies arrived full of raw symbols. Telegram's
HTML mode only accepts a few tags (b, i, u, s, code, pre, a, blockquote) but is far more
forgiving, so we translate:

- ``#``..``######`` headers -> bold line
- ``**x**`` / ``__x__`` -> <b>, ``*x*`` / ``_x_`` -> <i>, ``~~x~~`` -> <s>
- inline code / fenced blocks -> <code> / <pre><code>
- ``[text](url)`` -> <a>
- ``-``/``*``/``+`` bullets -> "•", task boxes -> ☐/☑, ``---`` -> a thin rule
- ``>`` quotes -> <blockquote>
- pipe tables -> one bullet per row ("• <b>first</b> — h2: v2 · h3: v3"), readable on a phone

``split_markdown`` cuts long replies on paragraph boundaries (never inside a code fence)
before converting, so every chunk is valid HTML on its own. ``html_to_plain`` is the
fallback when Telegram still rejects a chunk.
"""
import html
import re

LIMIT = 3500  # Telegram caps a message at 4096 chars; HTML tags add some overhead

_FENCE_RE = re.compile(r"```[ \t]*([\w+#.-]*)[^\n]*\n(.*?)(?:```|\Z)", re.S)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_HEADER_RE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t#]*$")
_RULE_RE = re.compile(r"^[ \t]*([-*_])([ \t]*\1){2,}[ \t]*$")
_BULLET_RE = re.compile(r"^([ \t]*)[-*+][ \t]+(.*)$")
_TASK_RE = re.compile(r"^\[([ xX])\][ \t]+")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_BOLDITAL_RE = re.compile(r"\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*")
_BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__")
_ITALIC_RE = re.compile(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])"
                        r"|(?<![\w_])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w_])")
_STRIKE_RE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_TAG_RE = re.compile(r"<[^>]+>")


def _inline(text, slots):
    """Escape and format one line of prose; code/links are parked in ``slots``."""
    def park(fragment):
        slots.append(fragment)
        return f"\x00{len(slots) - 1}\x00"

    text = _INLINE_CODE_RE.sub(lambda m: park(f"<code>{html.escape(m.group(1), quote=False)}</code>"), text)
    text = _LINK_RE.sub(lambda m: park(
        f'<a href="{html.escape(m.group(2), quote=True)}">{html.escape(m.group(1))}</a>'), text)
    text = html.escape(text, quote=False)
    text = _BOLDITAL_RE.sub(lambda m: f"<b><i>{m.group(1)}</i></b>", text)
    text = _BOLD_RE.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
    text = _STRIKE_RE.sub(lambda m: f"<s>{m.group(1)}</s>", text)
    text = _ITALIC_RE.sub(lambda m: f"<i>{m.group(1) or m.group(2)}</i>", text)
    return text


def _cells(line):
    """Split a table row on unescaped ``|`` that are outside inline code; ``\\|`` -> ``|``."""
    line = line.strip()
    parts, cur, in_code, i = [], [], False, 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and line[i + 1:i + 2] == "|":
            cur.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
        if ch == "|" and not in_code:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    if line.startswith("|"):
        parts = parts[1:]
    if line.endswith("|") and not line.endswith("\\|") and len(parts) > 1:
        parts = parts[:-1]
    return [c.strip() for c in parts]


def _table(rows, slots):
    """Pipe table -> one bullet per data row, labelled with the header names."""
    rows = [r for r in rows if not _TABLE_SEP_RE.match(r)]
    if not rows:
        return []
    header, body = _cells(rows[0]), [_cells(r) for r in rows[1:]]
    if not body:  # a lone header row: show it as a bold line
        return ["<b>" + " · ".join(_inline(c, slots) for c in header) + "</b>"]
    out = []
    for cells in body:
        first = _inline(cells[0], slots) if cells else ""
        rest = []
        for i, c in enumerate(cells[1:], start=1):
            if not c:
                continue
            label = header[i] if i < len(header) and header[i] else ""
            val = _inline(c, slots)
            rest.append(f"{_inline(label, slots)}: {val}" if label else val)
        line = f"• <b>{first}</b>" if first else "•"
        out.append(line + (" — " + " · ".join(rest) if rest else ""))
    return out


def md_to_telegram_html(text):
    """Convert a Markdown reply into Telegram-safe HTML."""
    text = (text or "").replace("\r\n", "\n").replace("\x00", "")
    slots = []

    def fence(m):
        lang, code = m.group(1), m.group(2).rstrip("\n")
        cls = f' class="language-{html.escape(lang, quote=True)}"' if lang else ""
        slots.append(f"<pre><code{cls}>{html.escape(code, quote=False)}</code></pre>")
        return f"\n\x00{len(slots) - 1}\x00\n"

    text = _FENCE_RE.sub(fence, text)

    out, table, quote = [], [], []

    def flush_table():
        if table:
            out.extend(_table(table, slots))
            table.clear()

    def flush_quote():
        if quote:
            out.append("<blockquote>" + "\n".join(quote) + "</blockquote>")
            quote.clear()

    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("|") and stripped.count("|") >= 2:
            flush_quote()
            table.append(stripped)
            continue
        flush_table()
        if stripped.startswith(">"):
            quote.append(_inline(stripped.lstrip(">").strip(), slots))
            continue
        flush_quote()
        if _RULE_RE.match(line):
            out.append("──────────")
            continue
        m = _HEADER_RE.match(line)
        if m:
            inner = re.sub(r"\*\*|__", "", m.group(1))
            out.append(f"<b>{_inline(inner, slots)}</b>")
            continue
        m = _BULLET_RE.match(line)
        if m:
            indent, item = m.group(1).replace("\t", "  "), m.group(2)
            task = _TASK_RE.match(item)
            if task:
                mark = "☑" if task.group(1).lower() == "x" else "☐"
                item = item[task.end():]
            else:
                mark = "•" if len(indent) < 2 else "◦"
            out.append(f"{' ' * len(indent)}{mark} {_inline(item, slots)}")
            continue
        out.append(_inline(line, slots))
    flush_table()
    flush_quote()

    result = "\n".join(out)
    result = re.sub(r"\n{3,}", "\n\n", result).strip()
    # restore parked code/links (a slot can contain another slot's marker: loop)
    for _ in range(3):
        if "\x00" not in result:
            break
        result = re.sub(r"\x00(\d+)\x00", lambda m: slots[int(m.group(1))], result)
    return result


def html_to_plain(text):
    """Fallback for a chunk Telegram rejected: drop tags, unescape entities."""
    return html.unescape(_TAG_RE.sub("", text or ""))


def split_markdown(text, limit=LIMIT):
    """Cut a Markdown reply into chunks <= limit, on blank lines, never inside ``` fences."""
    text = (text or "").replace("\r\n", "\n")
    if len(text) <= limit:
        return [text]
    blocks, cur, in_fence = [], [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        cur.append(line)
        if not in_fence and not line.strip():
            blocks.append("\n".join(cur))
            cur = []
    if cur:
        blocks.append("\n".join(cur))

    chunks, buf = [], ""
    for block in blocks:
        while len(block) > limit:  # one giant block (e.g. a huge code fence): hard cut by lines
            cut = block.rfind("\n", 0, limit)
            cut = cut if cut > 0 else limit
            piece, block = block[:cut], block[cut:].lstrip("\n")
            if piece.count("```") % 2:  # keep each piece a closed fence
                piece += "\n```"
                block = "```\n" + block
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.append(piece)
        if len(buf) + len(block) + 1 > limit and buf:
            chunks.append(buf)
            buf = block
        else:
            buf = f"{buf}\n{block}" if buf else block
    if buf:
        chunks.append(buf)
    return [c.strip("\n") for c in chunks if c.strip()]


HTML_LIMIT = 4096  # Telegram's hard cap on one message, measured on the converted HTML


def html_chunks(text, limit=HTML_LIMIT):
    """Markdown -> list of Telegram HTML bodies, each <= ``limit`` chars.

    ``split_markdown`` measures Markdown, but escaping can grow it (``<`` -> ``&lt;``), so a
    chunk whose HTML is still too long is re-split into smaller Markdown pieces.
    """
    out = []
    for chunk in split_markdown(text or "…"):
        body = md_to_telegram_html(chunk) or "…"
        if len(body) <= limit or len(chunk) < 2:
            out.append(body)
            continue
        pieces = split_markdown(chunk, max(len(chunk) // 2, 1))
        if len(pieces) < 2:  # no progress possible: hard cut
            half = len(chunk) // 2
            pieces = [chunk[:half], chunk[half:]]
        for piece in pieces:
            out.extend(html_chunks(piece, limit))
    return out


def split_plain(text, limit=HTML_LIMIT):
    """Cut plain text into pieces <= limit, preferring line breaks (no silent truncation)."""
    out = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > 0 else limit
        out.append(text[:cut])
        text = text[cut:].lstrip("\n") if cut != limit else text[cut:]
    if text:
        out.append(text)
    return out
