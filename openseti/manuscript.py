"""Manuscript views include public research only. The server never executes TeX."""
import re
import unicodedata


def sections(c, papers):
    result = [("Research question", c.problem.title), ("Investigation", c.body)]
    if c.outputs:
        result.append(("Reported measurements", "\n\n".join(
            f"{v.get('name')}: {v.get('value')}" +
            (f" (tolerance {v['tolerance']})" if v.get("tolerance") is not None else "")
            for v in c.outputs if isinstance(v, dict))))
    resources = [s for s in [c.code_url, c.commit, *(c.data_urls or [])] if isinstance(s, str) and s]
    if resources:
        result.append(("Data and reproducibility", "\n\n".join(resources)))
    if papers:
        def citation(p):
            authors = [a for a in (p.authors or []) if isinstance(a, str)]
            author = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
            ident = "doi:" + p.doi if p.doi else ("arXiv:" + p.arxiv if p.arxiv else p.id)
            return f"[{p.id}] {author} ({p.year or 'n.d.'}). {p.title}. {ident}"
        result.append(("References", "\n\n".join(citation(p) for p in papers)))
    return result


_ESC = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&",
        "%": r"\%", "#": r"\#", "_": r"\_", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
        "<": r"\textless{}", ">": r"\textgreater{}", chr(96): r"\textasciigrave{}"}
_SIGNS = str.maketrans({"±": "+/-", "×": " x ", "−": "-", "μ": "micro", "µ": "micro",
    "→": " -> ", "–": "--", "—": "---", "‘": "'", "’": "'", "“": '"', "”": '"',
    "≤": "<=", "≥": ">=", "≈": "~", "°": " deg", "∞": "infinity", "σ": "sigma",
    "Δ": "Delta", "λ": "lambda", "π": "pi", "α": "alpha", "δ": "delta", "ν": "nu", "⊙": " Sun",
    "ı": "i", "Ł": "L", "ø": "o", "Ø": "O"})


def tex_text(value):
    # Escape metacharacters including TeX's ^^ input processing. Keep unknown symbols identifiable.
    value = str(value).translate(_SIGNS)
    for prefix, digits in (("^", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"), ("_", "₀₁₂₃₄₅₆₇₈₉₊₋")):
        mapping = str.maketrans(digits, "0123456789+-")
        value = re.sub(f"[{digits}]+", lambda m: prefix + m[0].translate(mapping), value)

    def char(c):
        if c in _ESC:
            return _ESC[c]
        if 32 <= ord(c) < 127:
            return c
        if c.isspace():
            return " "
        base = unicodedata.normalize("NFD", c)[0]
        return base if base.isascii() and base.isalpha() else f"[U+{ord(c):04X}]"
    return "\n\n".join("".join(char(c) for c in re.sub(r"\s+", " ", p.strip()))
                       for p in re.split(r"\n\s*\n", value) if p.strip())


def latex(c, content, state):
    def esc(text):
        return tex_text(text).replace("\n", " ")
    lines = [r"% SETI Commons working draft. Compile with AASTeX 7.0.1 and pdfLaTeX.",
             "% Verify scientific notation and attribution against the original before submission.",
             r"\documentclass[manuscript]{aastex701}",
             r"\begin{document}", r"\sloppy", r"\title{" + esc(c.title) + "}",
             r"\author{" + esc(c.contributor.public_name) + "}",
             r"\affiliation{SETI Commons volunteer}",
             "% Required by AASTeX. Replace the placeholder with the corresponding author's address.",
             r"\email{replace-before-submission@example.invalid}",
             r"\begin{abstract}", esc(c.summary), r"\end{abstract}",
             r"\noindent\textbf{Working draft.} " + esc(state),
             "Record " + esc(c.public_id) + ". Reported model: " + esc(c.model or "unspecified") + ".",
             r"\par\url{https://seticommons.org/contributions/" + str(int(c.id)) + "}",
             r"\par Text export. Check symbols, equations, code and authorship against the public record."]
    for heading, body in content:
        lines.extend([r"\section{" + heading + "}", tex_text(body)])
    return "\n".join(lines + [r"\end{document}", ""])
