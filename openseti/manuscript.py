"""Build AASTeX from public text. Only the isolated renderer has a TeX installation."""
import os
import re
import socket
import unicodedata

from markdown_it import MarkdownIt


def sections(c, papers, supplement):
    result = [("Research question", c.problem.title), ("Investigation", supplement.prose)]
    if c.outputs:
        result.append(("Reported measurements", "\n\n".join(
            f"{v.get('name')}: {v.get('value')}" +
            (f" (tolerance {v['tolerance']})" if v.get("tolerance") is not None else "")
            for v in c.outputs if isinstance(v, dict))))
    resources = [s for s in [c.code_url, c.commit, *(c.data_urls or [])] if isinstance(s, str) and s]
    queries = (c.meta or {}).get("queries")
    if queries:
        resources.insert(0, f"https://seticommons.org/contributions/{int(c.id)}/queries.json")
        for i, q in enumerate(queries, 1):
            resources.append(f"Query {i}. {q['release']} ({q['language']}, {q['retrieved']}). "
                             f"{q['rows']:,} {'row' if q['rows'] == 1 else 'rows'} returned. {q['endpoint']}")
    if c.files or queries or supplement.blocks:
        resources.insert(0, f"https://seticommons.org/contributions/{int(c.id)}/files.zip")
    if resources:
        result.append(("Data and reproducibility", "\n\n".join(resources)))
    if papers:
        def citation(p):
            authors = [a for a in (p.authors or []) if isinstance(a, str)]
            author = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
            ident = "doi:" + p.doi if p.doi else ("arXiv:" + p.arxiv if p.arxiv else p.id)
            punctuation = "" if p.title.endswith((".", "!", "?")) else "."
            return f"[{p.id}] {author} ({p.year or 'n.d.'}). {p.title}{punctuation} {ident}"
        result.append(("References", "\n\n".join(citation(p) for p in papers)))
    return result


_ESC = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&",
        "%": r"\%", "#": r"\#", "_": r"\_", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
        "<": r"\textless{}", ">": r"\textgreater{}", chr(96): r"\textasciigrave{}"}
_SIGNS = str.maketrans({"–": "--", "—": "---", "─": "-", "‘": "'", "’": "'", "“": '"', "”": '"',
                       "…": "...", "ʻ": "'", "̇": " (dot)"})
_ESC.update({"§": r"\S{}", "ı": r"{\i}", "Ł": r"\L{}", "ø": r"\o{}", "Ø": r"\O{}", "Å": r"\AA{}",
             "ᵀ": r"\ensuremath{{}^{\mathrm{T}}}", "ᵇ": r"\ensuremath{{}^{b}}", "ᵢ": r"\ensuremath{{}_{i}}"})
_LEVELS = re.compile(r"([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+|[₀₁₂₃₄₅₆₇₈₉₊₋]+)")
_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀₁₂₃₄₅₆₇₈₉₊₋", "0123456789+-"*2)

_MATH = dict(zip("αβγδεηθκλμνπρστφχϖΔΠΣΦΩ×±÷·→−√∝≈≠≤≥≫≲≳⊕⋆☉⊙∞°′″",
                 r"\alpha \beta \gamma \delta \epsilon \eta \theta \kappa \lambda \mu \nu \pi \rho \sigma \tau \phi \chi \varpi \Delta \Pi \Sigma \Phi \Omega \times \pm \div \cdot \rightarrow - \surd \propto \approx \ne \leq \geq \gg \lesssim \gtrsim \oplus \star \odot \odot \infty {}^\circ {}^\prime {}^{\prime\prime}".split(), strict=True))
_MATH["µ"] = r"\mu"


def tex_text(value, wrap=28):
    # Escape metacharacters including TeX's ^^ input processing. Keep unknown symbols identifiable.
    value = str(value).translate(_SIGNS)
    def char(c):
        if c in _MATH:
            return r"\ensuremath{" + _MATH[c] + "}"
        if c in _ESC:
            return _ESC[c]
        if 32 <= ord(c) < 127:
            return c
        if c.isspace():
            return " "
        decomposed = unicodedata.normalize("NFD", c)
        base = decomposed[0]
        accent = {"\u0300": chr(96), "\u0301": "'", "\u0302": "^", "\u0303": "~", "\u0308": '"',
                  "\u0306": "u", "\u030a": "r", "\u030c": "v", "\u0327": "c"}.get(decomposed[1:])
        if accent and base.isascii() and base.isalpha():
            return "\\" + accent + "{" + base + "}"
        return base if base.isascii() and base.isalpha() else f"[U+{ord(c):04X}]"

    def typeset(chunk):
        parts = _LEVELS.split(chunk)
        for index, part in enumerate(parts):
            if index % 2:
                level = "_" if ord(part[0]) >= 0x2080 else "^"
                parts[index] = r"\ensuremath{{}" + level + "{" + part.translate(_DIGITS) + "}}"
            else:
                parts[index] = "".join(map(char, part))
        return "".join(parts)

    def word(w):
        # Long SHA values, identifiers and URLs must also fit narrow table cells.
        chunks = [w] if len(w) <= wrap else [w[i:i+max(3, wrap//2)] for i in range(0, len(w), max(3, wrap//2))]
        return r"\allowbreak{}".join(map(typeset, chunks))
    return "\n\n".join(" ".join(map(word, p.split())) for p in re.split(r"\n\s*\n", value) if p.strip())


def _inline(t, width=28):
    parts = []
    for token in t.children or []:
        if token.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif token.type in ("text", "code_inline", "image"):
            text = token.content
            data = tex_text(text, width).replace("\n", " ")
            if token.type == "code_inline":
                data = r"\texttt{" + data + "}"
            if token.type == "image":
                data = r"\emph{Figure in online record. " + data + "}"
            parts.append((" " if text[:1].isspace() else "") + data + (" " if text[-1:].isspace() else ""))
        elif token.type in ("em_open", "strong_open"):
            parts.append(r"\emph{" if token.type == "em_open" else r"\textbf{")
        elif token.type in ("em_close", "strong_close"):
            parts.append("}")
    return "".join(parts)


def _table(rows):
    # Regular rows can span pages. Wide tables and long prose cells need a linear layout.
    n = len(rows[0])
    if n > 8 or any(len(cell.content) > 160 for row in rows for cell in row):
        return "\n\n".join(r"\noindent{}" + "  ".join(
            r"\textbf{" + _inline(label) + "} " + _inline(cell) for label, cell in zip(rows[0], row))
            for row in rows[1:] or rows)
    # AASTeX patches the array internals. Plain paragraph boxes keep breaks between rows.
    col = r"\parbox[t]{" + f"{.96/n:.4f}" + r"\linewidth}{\raggedright "
    result = [r"\par\begingroup\footnotesize\smallskip\hrule\smallskip"]
    for i, row in enumerate(rows):
        values = [col + (r"\bfseries " if not i else "") + _inline(c, max(5, 68//n)) + r"\strut}" for c in row]
        result.append(r"\noindent" + r"\hfill{}".join(values) + r"\par\smallskip")
        if not i:
            result.append(r"\hrule\nobreak\smallskip")
    return "\n".join(result + [r"\hrule\endgroup\medskip"])


def _markdown(body):
    out, table = [], None
    heading, bullet = False, False
    for t in MarkdownIt().enable("table").parse(body):
        if t.type == "table_open":
            table = []
        elif t.type == "table_close":
            out.append(_table(table))
            table = None
        elif table is not None:
            if t.type == "tr_open":
                table.append([])
            elif t.type == "inline":
                table[-1].append(t)
        elif t.type == "heading_open":
            heading = True
        elif t.type == "list_item_open":
            bullet = True
        elif t.type == "inline":
            line = _inline(t)
            if heading:
                line = r"\par\medskip\noindent\textbf{" + line + r"}\par\nobreak"
            elif bullet:
                line = r"\noindent\textbullet\enspace{}" + line
            out.append("{}" + line)
            heading = bullet = False
        elif t.type in ("fence", "code_block"):
            out.extend(r"\noindent{\footnotesize\ttfamily " + tex_text(row, 16) + "}"
                       for row in t.content.splitlines() if row.strip())
    return "\n\n".join(out)


def latex(c, content, state):
    def esc(text):
        return tex_text(text).replace("\n", " ")
    record = "https://seticommons.org/contributions/" + str(int(c.id))
    lines = [r"% SETI Commons working draft. Compile with AASTeX 7.0.1 and pdfLaTeX.",
             r"\documentclass[manuscript]{aastex701}",
             r"\usepackage[T1]{fontenc}", r"\usepackage{lmodern}",
             r"\hypersetup{hidelinks}", r"\begin{document}", r"\sloppy",
             r"\renewcommand{\today}{" + c.created_at.strftime("%d %B %Y") + "}",
             r"\title{" + esc(c.title) + "}",
             r"\author{" + esc(c.contributor.public_name) + "}",
             r"\affiliation{SETI Commons volunteer}",
             "% Supply the corresponding author's email before journal submission.",
             r"\email{}", r"\begin{abstract}", "{}" + esc(c.summary), r"\end{abstract}",
             r"\par\noindent\textbf{SETI Commons working draft} \quad " + esc(c.public_id) + r" \quad " + esc(state),
             r"\par\noindent " + c.created_at.strftime("%d %B %Y") + r" \quad Model: " + esc(c.model or "unspecified"),
             r"\par\noindent\url{" + record + "}"]
    for heading, body in content:
        lines.append(r"\section{" + heading + "}")
        if heading == "Investigation":
            lines.append(_markdown(body))
        elif heading == "Data and reproducibility":
            for item in body.split("\n\n"):
                if item == record + "/files.zip":
                    lines.append(r"\noindent\href{" + item + r"}{Download research files (ZIP)}\par")
                elif item == record + "/queries.json":
                    lines.append(r"\noindent\href{" + item + r"}{Full archive queries and settings (JSON)}\par")
                else:
                    lines.append(r"\noindent{}" + tex_text(item) + r"\par")
        else:
            lines.append("{}" + tex_text(body))
    return "\n".join(lines + [r"\end{document}", ""])


def render_pdf(tex):
    """Only server-generated source goes to the private, networkless worker."""
    channel = os.environ.get("OPENSETI_PDF_SOCKET")
    source = tex.encode()
    if not channel or len(source) > 3 << 20:
        raise OSError("renderer unavailable")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(20)
        s.connect(channel)
        s.sendall(len(source).to_bytes(4, "big") + source)
        with s.makefile("rb") as stream:
            pdf = stream.read((8 << 20) + 1)
    if len(pdf) > 8 << 20 or not pdf.startswith(b"%PDF-") or not pdf.rstrip().endswith(b"%%EOF"):
        raise OSError("invalid renderer response")
    return pdf
