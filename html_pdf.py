#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
html_pdf.py  –  HTML/CSS-Teilmenge → PDF  (nur reportlab, keine Systembibliotheken)

Damit bestimmen die HTML-Templates das Aussehen der Rechnungs-PDFs wirklich.
Unterstützt wird bewusst nur, was man für Rechnungen braucht (siehe
LIES_MICH.md, Abschnitt "Templates").  Unbekanntes HTML/CSS wird ignoriert.

Schnelltest im Terminal:
    python3 html_pdf.py vorlage.html ausgabe.pdf
"""
import os
import re
import unicodedata
from html import escape
from html.parser import HTMLParser

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, A5, LEGAL, LETTER, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (BaseDocTemplate, Frame, HRFlowable, Image,
                                PageBreak, PageTemplate, Paragraph, Spacer,
                                Table, TableStyle)

__all__ = ["render_html_pdf", "fill_template", "unresolved_tags", "pdf_text"]


# ══════════════════════════════════════════════════════════════════════════════
# 1. Platzhalter  {{tag}}  und Bedingungen  {{#flag}}…{{/flag}}
# ══════════════════════════════════════════════════════════════════════════════
_TAG_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")


def fill_template(tmpl, tags, raw_keys=()):
    """Ersetzt {{tag}}; wertet {{#flag}}…{{/flag}} und {{^flag}}…{{/flag}} aus.

    Text-Werte werden HTML-escaped (Zeilenumbruch → <br>).  Schlüssel in
    ``raw_keys`` enthalten fertiges HTML und werden unverändert eingesetzt.
    """
    out = tmpl
    for key, val in tags.items():
        if not isinstance(val, bool):
            continue
        k = re.escape(key)
        pos = r"\{\{#\s*" + k + r"\s*\}\}(.*?)\{\{/\s*" + k + r"\s*\}\}"
        neg = r"\{\{\^\s*" + k + r"\s*\}\}(.*?)\{\{/\s*" + k + r"\s*\}\}"
        out = re.sub(pos, (lambda m: m.group(1)) if val else "", out, flags=re.S)
        out = re.sub(neg, "" if val else (lambda m: m.group(1)), out, flags=re.S)

    def repl(m):
        key = m.group(1)
        if key not in tags or isinstance(tags[key], bool):
            return m.group(0)
        v = str(tags[key])
        if key not in raw_keys:
            v = escape(v, quote=False).replace("\n", "<br>")
        return v

    return _TAG_RE.sub(repl, out)


def unresolved_tags(html_text):
    """Alle übrig gebliebenen {{…}}-Platzhalter (z. B. Tippfehler im Template)."""
    return sorted(set(re.findall(r"\{\{[^{}]*\}\}", html_text)))


def pdf_text(s):
    """Zeichen, die die PDF-Standardschrift nicht kann, ersetzen/entfernen."""
    out = []
    for ch in s:
        if ord(ch) < 128:
            out.append(ch)
            continue
        try:
            ch.encode("cp1252")
            out.append(ch)
            continue
        except UnicodeEncodeError:
            pass
        base = "".join(c for c in unicodedata.normalize("NFKD", ch)
                       if ord(c) < 128)
        if base:
            out.append(base)
        elif ch == "\u2192":
            out.append("->")
        elif ch == "\u2190":
            out.append("<-")
        elif ch == "\u2248":
            out.append("~")
        elif unicodedata.category(ch).startswith("L"):
            out.append("?")
        # übrige Symbole / Emoji werden weggelassen
    return "".join(out)


# ══════════════════════════════════════════════════════════════════════════════
# 2. HTML → einfacher Baum
# ══════════════════════════════════════════════════════════════════════════════
_VOID = {"br", "hr", "img", "meta", "link", "input", "col", "wbr", "base"}
_SKIP = {"head", "title", "script", "style", "meta", "link", "noscript",
         "template"}
_INLINE = {"span", "b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
           "a", "font", "small", "big", "sub", "sup", "code", "tt", "kbd",
           "samp", "br", "abbr", "cite", "mark", "q", "label", "wbr"}


class _El:
    __slots__ = ("tag", "attrs", "children", "parent", "text", "css")

    def __init__(self, tag, attrs=None, parent=None, text=None):
        self.tag = tag
        self.attrs = {}
        for k, v in (attrs or []):
            self.attrs[k.lower()] = v if v is not None else ""
        self.children = []
        self.parent = parent
        self.text = text
        self.css = None


class _DomBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _El("#root")
        self.cur = self.root
        self.css_chunks = []
        self._in_style = False

    def _close_up_to(self, tags, stop):
        n = self.cur
        while n is not None and n.tag not in stop:
            if n.tag in tags:
                self.cur = n.parent or self.root
                return
            n = n.parent

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "style":
            self._in_style = True
            return
        if tag in ("td", "th"):
            self._close_up_to(("td", "th"), ("tr", "table"))
        elif tag == "tr":
            self._close_up_to(("td", "th", "tr"),
                              ("table", "thead", "tbody", "tfoot"))
        elif tag in ("thead", "tbody", "tfoot"):
            self._close_up_to(("td", "th", "tr", "thead", "tbody", "tfoot"),
                              ("table",))
        elif tag == "p":
            self._close_up_to(("p",), ("div", "td", "th", "table", "body", "li"))
        elif tag == "li":
            self._close_up_to(("li",), ("ul", "ol"))
        el = _El(tag, attrs, self.cur)
        self.cur.children.append(el)
        if tag not in _VOID:
            self.cur = el

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "style":
            self._in_style = False
            return
        if tag in _VOID:
            return
        n = self.cur
        while n is not None and n is not self.root and n.tag != tag:
            n = n.parent
        if n is None or n is self.root:
            return
        self.cur = n.parent or self.root

    def handle_data(self, data):
        if self._in_style:
            self.css_chunks.append(data)
            return
        t = _El("#text", parent=self.cur, text=data)
        self.cur.children.append(t)


def _find(node, tag):
    for ch in node.children:
        if ch.tag == tag:
            return ch
        r = _find(ch, tag)
        if r is not None:
            return r
    return None


# ══════════════════════════════════════════════════════════════════════════════
# 3. CSS
# ══════════════════════════════════════════════════════════════════════════════
_PT = {"pt": 1.0, "px": 0.75, "mm": 72 / 25.4, "cm": 72 / 2.54, "in": 72.0,
       "pc": 12.0}


def _length(val, base=10.0, rel=None):
    """CSS-Länge → Punkt (float) oder None."""
    if val is None:
        return None
    v = str(val).strip().lower()
    m = re.fullmatch(r"(-?\d*\.?\d+)\s*(pt|px|mm|cm|in|pc|em|rem|ex|%)?", v)
    if not m:
        return None
    n, u = float(m.group(1)), m.group(2)
    if u is None:
        return 0.0 if n == 0 else n * 0.75      # reine Zahl (HTML-Attribut) = px
    if u in _PT:
        return n * _PT[u]
    if u in ("em", "rem"):
        return n * base
    if u == "ex":
        return n * base * 0.5
    if u == "%":
        return None if rel is None else n / 100.0 * rel
    return None


def _color(val):
    if not val:
        return None
    v = str(val).strip().lower()
    if v in ("", "transparent", "none", "inherit", "initial", "currentcolor"):
        return None
    m = re.match(r"^rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)", v)
    if m:
        r, g, b = (min(255, int(x)) / 255.0 for x in m.groups())
        return colors.Color(r, g, b)
    try:
        if v.startswith("#"):
            h = v[1:]
            if len(h) in (3, 4):
                h = "".join(c * 2 for c in h[:3])
            if len(h) == 8:
                h = h[:6]
            if len(h) == 6:
                return colors.HexColor("#" + h)
            return None
        return colors.toColor(v)
    except Exception:
        return None


def _hex(c):
    return "#%02x%02x%02x" % (int(round(c.red * 255)),
                              int(round(c.green * 255)),
                              int(round(c.blue * 255)))


def _decls(text):
    out = {}
    for part in re.split(r";(?![^(]*\))", text or ""):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k = k.strip().lower()
        v = re.sub(r"\s*!important\s*$", "", v.strip(), flags=re.I)
        if k and v:
            out[k] = v
    return out


def _box4(v):
    v = re.sub(r"\(([^)]*)\)", lambda m: "(" + m.group(1).replace(" ", "") + ")", v)
    p = v.split()
    if not p:
        return None
    if len(p) == 1:
        return p[0], p[0], p[0], p[0]
    if len(p) == 2:
        return p[0], p[1], p[0], p[1]
    if len(p) == 3:
        return p[0], p[1], p[2], p[1]
    return p[0], p[1], p[2], p[3]


def _expand(d):
    """Kurzschreibweisen (margin, padding, border, background) auflösen."""
    out = {}
    for k, v in d.items():
        if k in ("margin", "padding"):
            b = _box4(v)
            if b:
                for side, val in zip(("top", "right", "bottom", "left"), b):
                    out["%s-%s" % (k, side)] = val
        elif k == "border":
            for side in ("top", "right", "bottom", "left"):
                out["border-" + side] = v
        elif k == "background":
            for tok in re.findall(r"#[0-9a-fA-F]{3,8}|rgba?\([^)]*\)|[a-zA-Z]+", v):
                if _color(tok) is not None:
                    out["background-color"] = tok
                    break
            else:
                if v.strip().lower() in ("none", "transparent"):
                    out["background-color"] = "transparent"
        else:
            out[k] = v
    return out


def _border(raw):
    """'1px solid #ccc' → (breite_pt, farbe|None)  oder None (kein Rahmen)."""
    if not raw:
        return None
    raw = re.sub(r"\(([^)]*)\)", lambda m: "(" + m.group(1).replace(" ", "") + ")", raw)
    width, color = None, None
    for t in raw.split():
        tl = t.lower()
        if tl in ("none", "hidden"):
            return None
        if tl in ("solid", "dashed", "dotted", "double", "groove", "ridge",
                  "inset", "outset"):
            continue
        if tl in ("thin", "medium", "thick"):
            width = {"thin": 0.5, "medium": 1.5, "thick": 3.0}[tl]
            continue
        if re.match(r"^[\d.]", tl):
            w = _length(tl)
            if w is not None:
                width = w
                continue
        c = _color(tl)
        if c is not None:
            color = c
    if width is None:
        width = 0.75
    if width <= 0:
        return None
    return width, color


def _border_val(raw, inh):
    b = _border(raw)
    if not b:
        return None
    return b[0], (b[1] if b[1] is not None else inh["color"])


_SIMPLE = re.compile(r"^([a-zA-Z][\w-]*|\*)?((?:\.[\w-]+)*)(#[\w-]+)?((?:\.[\w-]+)*)$")


def _parse_selector(sel):
    sel = re.sub(r"\s*[>+~]\s*", " ", sel.strip())
    parts = []
    for tok in sel.split():
        m = _SIMPLE.match(tok)
        if not m:
            return None
        tag = (m.group(1) or "").lower() or None
        classes = [c[1:] for c in re.findall(r"\.[\w-]+", tok)]
        id_ = m.group(3)[1:] if m.group(3) else None
        parts.append((tag, classes, id_))
    return parts or None


def _spec(parts):
    ids = sum(1 for p in parts if p[2])
    cls = sum(len(p[1]) for p in parts)
    tags = sum(1 for p in parts if p[0] and p[0] != "*")
    return ids, cls, tags


def _parse_css(text, origin, rules, page):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"@(import|charset)[^;]*;", "", text)
    text = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", text)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
        sels, body = m.group(1).strip(), m.group(2)
        props = _expand(_decls(body))
        if sels.lower().startswith("@page"):
            page.update(props)
            continue
        if sels.startswith("@"):
            continue
        for sel in sels.split(","):
            parts = _parse_selector(sel)
            if parts:
                rules.append((origin, _spec(parts), len(rules), parts, props))


_UA_CSS = """
h1 { font-size: 18pt; font-weight: bold; margin: 12pt 0 8pt 0; }
h2 { font-size: 13pt; font-weight: bold; margin: 10pt 0 5pt 0; }
h3 { font-size: 11pt; font-weight: bold; margin: 8pt 0 4pt 0; }
h4, h5, h6 { font-size: 10pt; font-weight: bold; margin: 6pt 0 3pt 0; }
p { margin: 0 0 6pt 0; }
ul, ol { margin: 0 0 6pt 0; }
th { font-weight: bold; }
td, th { padding: 2pt 4pt; }
b, strong { font-weight: bold; }
i, em, cite { font-style: italic; }
u, ins { text-decoration: underline; }
s, strike, del { text-decoration: line-through; }
small { font-size: 0.85em; }
big { font-size: 1.2em; }
code, tt, kbd, samp, pre { font-family: monospace; }
center { text-align: center; }
hr { margin: 6pt 0 6pt 0; }
"""

_FONT_SIZES = {1: 7.5, 2: 9.75, 3: 12.0, 4: 13.5, 5: 18.0, 6: 24.0, 7: 36.0}


def _match_simple(sel, el):
    tag, classes, id_ = sel
    if tag and tag != "*" and tag != el.tag:
        return False
    if classes:
        have = el.attrs.get("class", "").split()
        if any(c not in have for c in classes):
            return False
    if id_ and el.attrs.get("id") != id_:
        return False
    return True


def _match(parts, el):
    if not _match_simple(parts[-1], el):
        return False
    anc = el.parent
    for sel in reversed(parts[:-1]):
        while anc is not None and not _match_simple(sel, anc):
            anc = anc.parent
        if anc is None:
            return False
        anc = anc.parent
    return True


def _presentational(el):
    """HTML-Attribute (align, bgcolor, <font …>, cellpadding) als CSS."""
    a, d, tag = el.attrs, {}, el.tag
    if tag == "font":
        if a.get("color"):
            d["color"] = a["color"]
        if a.get("face"):
            d["font-family"] = a["face"]
        s = a.get("size", "").strip()
        if s:
            try:
                n = 3 + int(s) if s[0] in "+-" else int(s)
                d["font-size"] = "%.2fpt" % _FONT_SIZES[max(1, min(7, n))]
            except ValueError:
                pass
    if a.get("align") and tag != "table":
        d["text-align"] = a["align"].lower()
    if a.get("bgcolor"):
        d["background-color"] = a["bgcolor"]
    if a.get("valign"):
        d["vertical-align"] = a["valign"].lower()
    if tag in ("td", "th"):
        t = el.parent
        while t is not None and t.tag != "table":
            t = t.parent
        if t is not None and t.attrs.get("cellpadding", "").strip():
            v = t.attrs["cellpadding"].strip()
            v = v if re.search(r"[a-z%]", v) else v + "px"
            for s_ in ("top", "right", "bottom", "left"):
                d["padding-" + s_] = v
    return d


class _Ctx:
    def __init__(self, rules, base_dirs):
        self.rules = rules
        self.base_dirs = [d for d in base_dirs if d]
        self.footer_els = []
        self.rendering_footer = False
        self.warnings = []


def _style_of(el, ctx):
    if el.css is not None:
        return el.css
    d = {}
    for origin, _s, _o, parts, props in ctx.rules:
        if origin == 0 and _match(parts, el):
            d.update(props)
    d.update(_presentational(el))
    for origin, _s, _o, parts, props in ctx.rules:
        if origin >= 1 and _match(parts, el):
            d.update(props)
    st = el.attrs.get("style")
    if st:
        d.update(_expand(_decls(st)))
    el.css = d
    return d


# ── Schrift & Vererbung ───────────────────────────────────────────────────────
_SANS = {"helvetica", "helvetica neue", "arial", "sans-serif", "verdana",
         "tahoma", "calibri", "segoe ui", "system-ui", "-apple-system",
         "lucida grande", "geneva", "trebuchet ms", "open sans", "roboto",
         "inter", "sf pro text", "sf pro display"}
_SERIF = {"times", "times new roman", "serif", "georgia", "palatino",
          "garamond", "book antiqua", "cambria"}
_MONO = {"courier", "courier new", "monospace", "menlo", "monaco",
         "consolas", "sf mono"}
_FONTS = {
    ("Helvetica", False, False): "Helvetica",
    ("Helvetica", True, False): "Helvetica-Bold",
    ("Helvetica", False, True): "Helvetica-Oblique",
    ("Helvetica", True, True): "Helvetica-BoldOblique",
    ("Times", False, False): "Times-Roman",
    ("Times", True, False): "Times-Bold",
    ("Times", False, True): "Times-Italic",
    ("Times", True, True): "Times-BoldItalic",
    ("Courier", False, False): "Courier",
    ("Courier", True, False): "Courier-Bold",
    ("Courier", False, True): "Courier-Oblique",
    ("Courier", True, True): "Courier-BoldOblique",
}
_FS_KW = {"xx-small": 6.5, "x-small": 7.5, "small": 9.0, "medium": 10.0,
          "large": 12.0, "x-large": 14.0, "xx-large": 18.0}
_ALIGNS = {"left": "left", "start": "left", "right": "right", "end": "right",
           "center": "center", "justify": "justify"}
_PALIGN = {"left": TA_LEFT, "right": TA_RIGHT, "center": TA_CENTER,
           "justify": TA_JUSTIFY}


def _family(v):
    for name in v.split(","):
        n = name.strip().strip("'\"").lower()
        if n in _SANS:
            return "Helvetica"
        if n in _SERIF:
            return "Times"
        if n in _MONO:
            return "Courier"
    return None


def _font_size(v, base):
    v = v.strip().lower()
    if v in _FS_KW:
        return _FS_KW[v]
    if v == "smaller":
        return base * 0.85
    if v == "larger":
        return base * 1.2
    n = _length(v, base=base, rel=base)
    return n if n and n > 0 else None


def _is_bold(v):
    v = v.strip().lower()
    return v in ("bold", "bolder") or (v.isdigit() and int(v) >= 600)


def _line_height(v, size):
    v = v.strip().lower()
    if v == "normal":
        return None
    if re.fullmatch(r"\d*\.?\d+", v):
        return ("mul", float(v))
    if v.endswith("%") and re.fullmatch(r"\d*\.?\d+", v[:-1]):
        return ("mul", float(v[:-1]) / 100.0)
    n = _length(v, base=size)
    return ("abs", n) if n else None


def _inherit(css, p):
    h = dict(p)
    v = css.get("font-family")
    if v:
        fam = _family(v)
        if fam:
            h["font-family"] = fam
    v = css.get("font-size")
    if v:
        fs = _font_size(v, p["font-size"])
        if fs:
            h["font-size"] = fs
    v = css.get("font-weight")
    if v:
        h["font-weight"] = _is_bold(v)
    v = css.get("font-style")
    if v:
        h["font-style"] = v.strip().lower() in ("italic", "oblique")
    c = _color(css.get("color"))
    if c is not None:
        h["color"] = c
    v = (css.get("text-align") or "").strip().lower()
    if v in _ALIGNS:
        h["text-align"] = _ALIGNS[v]
    v = css.get("line-height")
    if v:
        h["line-height"] = _line_height(v, h["font-size"])
    v = (css.get("text-decoration") or css.get("text-decoration-line") or "").lower()
    if v:
        h["text-decoration"] = ("underline" if "underline" in v else
                                "line-through" if "line-through" in v else None)
    v = (css.get("text-transform") or "").strip().lower()
    if v:
        h["text-transform"] = None if v == "none" else v
    return h


def _fontname(inh):
    return _FONTS[(inh["font-family"], bool(inh["font-weight"]),
                   bool(inh["font-style"]))]


def _leading(inh):
    size, lh = inh["font-size"], inh.get("line-height")
    if lh is None:
        return size * 1.25
    return lh[1] * size if lh[0] == "mul" else lh[1]


def _pstyle(inh):
    return ParagraphStyle(
        "rp", fontName=_fontname(inh), fontSize=inh["font-size"],
        leading=_leading(inh), textColor=inh["color"],
        alignment=_PALIGN.get(inh["text-align"], TA_LEFT),
        spaceBefore=0, spaceAfter=0, splitLongWords=1)


# ══════════════════════════════════════════════════════════════════════════════
# 4. Absätze (Inline-Markup für reportlab)
# ══════════════════════════════════════════════════════════════════════════════
def _text_markup(text, inh):
    t = pdf_text(re.sub(r"[ \t\r\n\f]+", " ", text))
    tt = inh.get("text-transform")
    if tt == "uppercase":
        t = t.upper()
    elif tt == "lowercase":
        t = t.lower()
    elif tt == "capitalize":
        t = t.title()
    return escape(t, quote=False)


def _el_markup(el, base, ctx):
    tag = el.tag
    if tag == "br":
        return "<br/>"
    if tag in _SKIP:
        return ""
    css = _style_of(el, ctx)
    if (css.get("display") or "").strip().lower() == "none":
        return ""
    inh = _inherit(css, base)
    parts = []
    for c in el.children:
        if c.tag == "#text":
            parts.append(_text_markup(c.text, inh))
        else:
            parts.append(_el_markup(c, inh, ctx))
    inner = "".join(parts)
    if not inner:
        return ""
    attrs = []
    if _hex(inh["color"]) != _hex(base["color"]):
        attrs.append('color="%s"' % _hex(inh["color"]))
    if abs(inh["font-size"] - base["font-size"]) > 0.05:
        attrs.append('size="%.2f"' % inh["font-size"])
    if inh["font-family"] != base["font-family"]:
        attrs.append('name="%s"' % _FONTS[(inh["font-family"], False, False)])
    pre, post = "", ""
    if attrs:
        pre += "<font %s>" % " ".join(attrs)
        post = "</font>" + post
    if inh["font-weight"] and not base["font-weight"]:
        pre += "<b>"
        post = "</b>" + post
    if inh["font-style"] and not base["font-style"]:
        pre += "<i>"
        post = "</i>" + post
    if inh["text-decoration"] != base["text-decoration"]:
        if inh["text-decoration"] == "underline":
            pre += "<u>"
            post = "</u>" + post
        elif inh["text-decoration"] == "line-through":
            pre += "<strike>"
            post = "</strike>" + post
    if tag in ("sub", "sup"):
        pre += "<%s>" % tag
        post = "</%s>" % tag + post
    if tag == "a" and el.attrs.get("href"):
        pre = '<a href="%s">' % escape(el.attrs["href"]) + pre
        post = post + "</a>"
    return pre + inner + post


def _inline_markup(items, inh, ctx):
    parts = []
    for kind, val in items:
        parts.append(_text_markup(val, inh) if kind == "text"
                     else _el_markup(val, inh, ctx))
    s = "".join(parts)
    s = re.sub(r"[ \t\r\n]+", " ", s)
    s = re.sub(r" ?<br/> ?", "<br/>", s)
    s = re.sub(r"^(<br/>)+|(<br/>)+$", "", s.strip())
    return s.strip()


def _paragraph(items, inh, ctx):
    markup = _inline_markup(items, inh, ctx)
    plain = re.sub(r"<[^>]+>", "", markup)
    if not plain.replace("\xa0", " ").strip():
        return None
    if inh.get("text-decoration") == "underline":
        markup = "<u>%s</u>" % markup
    elif inh.get("text-decoration") == "line-through":
        markup = "<strike>%s</strike>" % markup
    style = _pstyle(inh)
    try:
        return Paragraph(markup, style)
    except Exception:
        return Paragraph(plain, style)


# ══════════════════════════════════════════════════════════════════════════════
# 5. Layout-Hilfen
# ══════════════════════════════════════════════════════════════════════════════
class _Margin(Spacer):
    """Abstand, der mit benachbarten Abständen zusammenfällt (Maximum)."""
    def __init__(self, h):
        Spacer.__init__(self, 1, h)
        self.m = h


def _collapse_margins(fl):
    out = []
    for f in fl:
        if isinstance(f, _Margin) and out and isinstance(out[-1], _Margin):
            out[-1] = _Margin(max(out[-1].m, f.m))
        else:
            out.append(f)
    return out


def _strip_margins(fl):
    i, j = 0, len(fl)
    while i < j and isinstance(fl[i], _Margin):
        i += 1
    while j > i and isinstance(fl[j - 1], _Margin):
        j -= 1
    return fl[i:j]


def _clean(fl):
    return _strip_margins(_collapse_margins(fl))


def _cell(fl):
    if not fl:
        return ""
    return fl[0] if len(fl) == 1 else fl


def _zero_pad():
    return TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0),
                       ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                       ("TOPPADDING", (0, 0), (-1, -1), 0),
                       ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                       ("VALIGN", (0, 0), (-1, -1), "TOP")])


def _margins(el, ctx):
    css = _style_of(el, ctx)
    return (max(0.0, _length(css.get("margin-top"), base=10.0) or 0.0),
            max(0.0, _length(css.get("margin-bottom"), base=10.0) or 0.0))


def _is_blank(el):
    if el.tag in ("img", "hr", "table"):
        return False
    for ch in el.children:
        if ch.tag == "#text":
            if ch.text.strip():
                return False
        elif ch.tag in ("img", "hr", "table") or not _is_blank(ch):
            return False
    return True


def _box(content, total_w, bg, borders, pad_in, halign="LEFT"):
    """Hintergrund / Rahmen / Innenabstand: je Inhalt eine Zeile (teilbar)."""
    n = len(content)
    data = [[c] for c in content]
    t, r, b, l = pad_in
    cmds = [("LEFTPADDING", (0, 0), (-1, -1), l),
            ("RIGHTPADDING", (0, 0), (-1, -1), r),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, 0), t),
            ("BOTTOMPADDING", (0, n - 1), (-1, n - 1), b),
            ("VALIGN", (0, 0), (-1, -1), "TOP")]
    if bg is not None:
        cmds.append(("BACKGROUND", (0, 0), (-1, -1), bg))
    bt, br_, bb, bl = borders
    if bt:
        cmds.append(("LINEABOVE", (0, 0), (-1, 0), bt[0], bt[1]))
    if bb:
        cmds.append(("LINEBELOW", (0, n - 1), (-1, n - 1), bb[0], bb[1]))
    if bl:
        cmds.append(("LINEBEFORE", (0, 0), (0, -1), bl[0], bl[1]))
    if br_:
        cmds.append(("LINEAFTER", (-1, 0), (-1, -1), br_[0], br_[1]))
    tbl = Table(data, colWidths=[total_w], hAlign=halign)
    tbl.setStyle(TableStyle(cmds))
    return tbl


def _indent(content, ml, avail):
    t = Table([["", _cell(content)]], colWidths=[ml, max(avail - ml, 20.0)])
    t.setStyle(_zero_pad())
    return t


# ══════════════════════════════════════════════════════════════════════════════
# 6. Block-Elemente
# ══════════════════════════════════════════════════════════════════════════════
def _children_flowables(el, inh, avail, ctx):
    out, buf = [], []

    def flush():
        nonlocal buf
        if buf:
            p = _paragraph(buf, inh, ctx)
            if p is not None:
                out.append(p)
        buf = []

    kids = el.children
    i = 0
    while i < len(kids):
        ch = kids[i]
        if ch.tag == "#text":
            buf.append(("text", ch.text))
        elif ch.tag in _SKIP:
            pass
        elif ch.tag in _INLINE:
            buf.append(("el", ch))
        else:
            flush()
            side = (_style_of(ch, ctx).get("float") or "").strip().lower()
            if side in ("right", "left"):
                i = _float(kids, i, side, inh, avail, ctx, out)
            else:
                out.extend(_block(ch, inh, avail, ctx))
        i += 1
    flush()
    return out


def _float_width(ch, inh, avail, ctx):
    css = _style_of(ch, ctx)
    cinh = _inherit(css, inh)
    fs = cinh["font-size"]
    w = _length(css.get("width") or ch.attrs.get("width"), base=fs, rel=avail)
    if w is None:
        n, _m = _nat_min(ch, inh, ctx)
        pl = _length(css.get("padding-left"), base=fs) or 0.0
        pr = _length(css.get("padding-right"), base=fs) or 0.0
        w = n + pl + pr + 4.0
    return max(40.0, min(w, avail * 0.62))


def _float(kids, i, side, inh, avail, ctx, out):
    """float:left/right → neben das nächste Block-Element stellen."""
    ch = kids[i]
    fw = _float_width(ch, inh, avail, ctx)
    j = i + 1
    while j < len(kids) and ((kids[j].tag == "#text" and not kids[j].text.strip())
                             or kids[j].tag in _SKIP):
        j += 1
    nxt = kids[j] if j < len(kids) else None
    gap = 10.0
    pair = (nxt is not None and nxt.tag != "#text" and nxt.tag not in _INLINE
            and not _is_blank(nxt)
            and not (_style_of(nxt, ctx).get("float") or "").strip()
            and avail - fw - gap > 90)
    mt_f, mb_f = _margins(ch, ctx)
    if pair:
        main_w = avail - fw - gap
        main_fl = _clean(_block(nxt, inh, main_w, ctx))
        flo_fl = _clean(_block(ch, inh, fw, ctx))
        if side == "right":
            row, widths = [_cell(main_fl), "", _cell(flo_fl)], [main_w, gap, fw]
        else:
            row, widths = [_cell(flo_fl), "", _cell(main_fl)], [fw, gap, main_w]
        mt_m, mb_m = _margins(nxt, ctx)
        top, bottom, end = max(mt_f, mt_m), max(mb_f, mb_m), j
        t = Table([row], colWidths=widths)
    else:
        flo_fl = _clean(_block(ch, inh, fw, ctx))
        t = Table([[_cell(flo_fl)]], colWidths=[fw],
                  hAlign="RIGHT" if side == "right" else "LEFT")
        top, bottom, end = mt_f, mb_f, i
    t.setStyle(_zero_pad())
    if top > 0:
        out.append(_Margin(top))
    out.append(t)
    if bottom > 0:
        out.append(_Margin(bottom))
    return end


def _block(el, pinh, avail, ctx):
    tag = el.tag
    if tag in _SKIP or tag == "#text":
        return []
    css = _style_of(el, ctx)
    if (css.get("display") or "").strip().lower() == "none":
        return []
    if tag == "footer" and not ctx.rendering_footer:
        ctx.footer_els.append((el, pinh))
        return []
    inh = _inherit(css, pinh)
    fs = inh["font-size"]

    def L(prop):
        return _length(css.get(prop), base=fs, rel=avail)

    mt = max(0.0, L("margin-top") or 0.0)
    mb = max(0.0, L("margin-bottom") or 0.0)
    mlr = (css.get("margin-left") or "").strip().lower()
    mrr = (css.get("margin-right") or "").strip().lower()
    ml = 0.0 if mlr == "auto" else max(0.0, L("margin-left") or 0.0)
    mr = 0.0 if mrr == "auto" else max(0.0, L("margin-right") or 0.0)
    if mlr == "auto" and mrr == "auto":
        halign = "CENTER"
    elif mlr == "auto":
        halign = "RIGHT"
    else:
        halign = "LEFT"
    pads = tuple(max(0.0, L("padding-" + s) or 0.0)
                 for s in ("top", "right", "bottom", "left"))
    borders = tuple(_border_val(css.get("border-" + s), inh)
                    for s in ("top", "right", "bottom", "left"))
    bg = _color(css.get("background-color"))
    total_w = max(avail - ml - mr, 20.0)
    wspec = L("width")
    narrower = (wspec is not None and 10 < wspec < total_w - 0.5
                and tag not in ("table", "img", "hr"))
    if narrower:
        total_w = wspec
    bw = [(b[0] if b else 0.0) for b in borders]
    pad_in = (pads[0] + bw[0], pads[1] + bw[1], pads[2] + bw[2], pads[3] + bw[3])
    inner_w = max(total_w - pad_in[1] - pad_in[3], 20.0)

    simple_box = True
    if tag == "hr":
        simple_box = False
        h = L("height")
        if borders[0]:
            thick, color = borders[0]
        elif bg is not None and h:
            thick, color = h, bg
        else:
            thick, color = 0.6, colors.HexColor("#999999")
        content = [HRFlowable(width="100%", thickness=thick, color=color,
                              spaceBefore=0, spaceAfter=0)]
    elif tag == "img":
        simple_box = False
        content = _image(el, css, inh, total_w, halign, ctx)
    elif tag == "table":
        simple_box = False
        content = _table(el, inh, total_w, ctx)
    elif tag in ("ul", "ol"):
        content = _list(el, inh, inner_w, ctx)
    else:
        content = _children_flowables(el, inh, inner_w, ctx)

    if (simple_box and content
            and (bg is not None or any(borders) or any(pads) or narrower)):
        content = [_box(content, total_w, bg, borders, pad_in, halign)]
    if ml > 0.5 and content:
        content = [_indent(content, ml, avail)]

    out = []
    if (css.get("page-break-before") or css.get("break-before") or "").strip() in ("always", "page"):
        out.append(PageBreak())
    if mt > 0:
        out.append(_Margin(mt))
    out.extend(content)
    if mb > 0:
        out.append(_Margin(mb))
    if (css.get("page-break-after") or css.get("break-after") or "").strip() in ("always", "page"):
        out.append(PageBreak())
    return out


def _list(el, inh, avail, ctx):
    out = []
    n = 0
    ordered = el.tag == "ol"
    for li in el.children:
        if li.tag != "li":
            continue
        linh = _inherit(_style_of(li, ctx), inh)
        n += 1
        items = [("text", c.text) if c.tag == "#text" else ("el", c)
                 for c in li.children if c.tag not in _SKIP]
        markup = _inline_markup(items, linh, ctx)
        if not markup:
            continue
        st = _pstyle(linh)
        st.leftIndent, st.bulletIndent = 14, 2
        st.bulletFontName, st.bulletFontSize = st.fontName, st.fontSize
        bullet = ("%d." % n) if ordered else "\u2022"
        try:
            p = Paragraph(markup, st, bulletText=bullet)
        except Exception:
            p = Paragraph(re.sub(r"<[^>]+>", "", markup), st, bulletText=bullet)
        out.append(p)
        out.append(_Margin(2))
    return out


def _find_file(src, ctx):
    src = (src or "").strip()
    if src.startswith("file://"):
        src = src[7:]
    if not src or src.startswith(("http:", "https:", "data:")):
        return None
    if os.path.isabs(src):
        return src if os.path.exists(src) else None
    for d in ctx.base_dirs:
        p = os.path.join(d, src)
        if os.path.exists(p):
            return p
    return None


def _image(el, css, inh, avail, halign, ctx):
    src = el.attrs.get("src", "")
    path = _find_file(src, ctx)
    if not path:
        ctx.warnings.append("Bild nicht gefunden: %s" % src)
        return []
    try:
        from reportlab.lib.utils import ImageReader
        iw, ih = ImageReader(path).getSize()
    except Exception as e:
        ctx.warnings.append("Bild nicht lesbar (%s): %s" % (src, e))
        return []
    fs = inh["font-size"]
    w = _length(css.get("width") or el.attrs.get("width"), base=fs, rel=avail)
    h = _length(css.get("height") or el.attrs.get("height"), base=fs)
    if w and not h:
        h = w * ih / float(iw)
    elif h and not w:
        w = h * iw / float(ih)
    elif not w and not h:
        w, h = iw * 0.75, ih * 0.75
    if w > avail:
        h, w = h * avail / w, avail
    img = Image(path, width=w, height=h, mask="auto")
    al = halign if halign != "LEFT" else inh["text-align"].upper()
    img.hAlign = al if al in ("LEFT", "RIGHT", "CENTER") else "LEFT"
    return [img]


# ══════════════════════════════════════════════════════════════════════════════
# 7. Tabellen
# ══════════════════════════════════════════════════════════════════════════════
def _table_model(el, inh, ctx):
    css_t = _style_of(el, ctx)
    tinh = _inherit(css_t, inh)
    rows = []

    def collect(node, section):
        for ch in node.children:
            if ch.tag in ("thead", "tbody", "tfoot"):
                collect(ch, ch.tag)
            elif ch.tag == "tr":
                rows.append((section, ch))

    collect(el, "tbody")
    grid, ncols = [], 0
    for section, tr in rows:
        trcss = _style_of(tr, ctx)
        trinh = _inherit(trcss, tinh)
        cells = []
        for c in tr.children:
            if c.tag not in ("td", "th"):
                continue
            ccss = _style_of(c, ctx)
            try:
                span = max(1, int(c.attrs.get("colspan", "1")))
            except ValueError:
                span = 1
            cells.append({"el": c, "css": ccss,
                          "inh": _inherit(ccss, trinh), "span": span})
        if cells:
            grid.append({"section": section, "css": trcss, "cells": cells})
            ncols = max(ncols, sum(c["span"] for c in cells))
    return {"el": el, "css": css_t, "inh": tinh, "grid": grid, "ncols": ncols}


def _cell_pads(c):
    fs = c["inh"]["font-size"]
    return tuple(max(0.0, _length(c["css"].get("padding-" + s), base=fs) or 0.0)
                 for s in ("top", "right", "bottom", "left"))


def _cell_width_spec(c):
    v = (c["css"].get("width") or c["el"].attrs.get("width") or "").strip()
    if not v:
        return None
    if v.endswith("%"):
        try:
            return ("pct", float(v[:-1]) / 100.0)
        except ValueError:
            return None
    w = _length(v, base=c["inh"]["font-size"])
    return ("abs", w) if w else None


def _nat_min(el, inh, ctx, cell=False):
    """(natürliche Breite, Mindestbreite) des Inhalts eines Elements.
    Berücksichtigt fette/kursive/größere Textstellen (<b>, <span style=…>)."""
    cinh = inh if cell else _inherit(_style_of(el, ctx), inh)
    lines, tables = [[]], []

    def new_line():
        if lines[-1]:
            lines.append([])

    def walk(n, cur):
        for ch in n.children:
            if ch.tag == "#text":
                t = pdf_text(re.sub(r"\s+", " ", ch.text))
                if t:
                    lines[-1].append((t, _fontname(cur), cur["font-size"]))
            elif ch.tag == "br":
                lines.append([])
            elif ch.tag in _SKIP:
                continue
            elif ch.tag == "table":
                new_line()
                tables.append(ch)
            elif ch.tag in _INLINE:
                walk(ch, _inherit(_style_of(ch, ctx), cur))
            else:
                new_line()
                walk(ch, _inherit(_style_of(ch, ctx), cur))
                new_line()

    if el.tag == "table":
        tables.append(el)
    else:
        walk(el, cinh)

    nat = mn = 0.0
    for ln in lines:
        if not "".join(t for t, _f, _s in ln).strip():
            continue
        nat = max(nat, sum(stringWidth(t, f, sz) for t, f, sz in ln))
        for t, f, sz in ln:
            for wd in t.split(" "):
                mn = max(mn, stringWidth(wd, f, sz))
    for t in tables:
        tm = _table_model(t, cinh, ctx)
        if not tm["grid"]:
            continue
        ex, na, mi, _hp = _col_metrics(tm, ctx)
        nat = max(nat, sum((e[1] if e and e[0] == "abs" else na[j])
                           for j, e in enumerate(ex)))
        mn = max(mn, sum((e[1] if e and e[0] == "abs" else mi[j])
                         for j, e in enumerate(ex)))
    nowrap = ((el.css or {}).get("white-space", "") == "nowrap") if cell else False
    nat += 1.5
    return nat, (nat if nowrap else mn)


def _col_metrics(model, ctx):
    ncols = model["ncols"]
    explicit, nat, mn = [None] * ncols, [0.0] * ncols, [0.0] * ncols
    hpad = [0.0] * ncols
    for row in model["grid"]:
        col = 0
        for c in row["cells"]:
            pads = _cell_pads(c)
            hp = pads[1] + pads[3]
            if c["span"] == 1:
                w = _cell_width_spec(c)
                if w is not None and explicit[col] is None:
                    explicit[col] = w
                n, m = _nat_min(c["el"], c["inh"], ctx, cell=True)
                nat[col] = max(nat[col], n + hp)
                mn[col] = max(mn[col], m + hp)
                hpad[col] = max(hpad[col], hp)
            col += c["span"]
    return explicit, nat, mn, hpad


def _col_widths(model, avail, ctx):
    ncols = model["ncols"]
    explicit, nat, mn, hpad = _col_metrics(model, ctx)
    # Extrem lange Wörter dürfen eine Spalte nicht auf Seitenbreite zwingen
    # (reportlab bricht sie in der Zelle selbst um).
    for j in range(ncols):
        mn[j] = min(mn[j], max(avail * 0.45, 40.0))
        mn[j] = max(mn[j], min(nat[j], hpad[j] + 18.0))
    fs = model["inh"]["font-size"]
    tw = _length(model["css"].get("width") or model["el"].attrs.get("width"),
                 base=fs, rel=avail)
    widths = [None] * ncols
    for j, e in enumerate(explicit):
        if e is not None:
            widths[j] = e[1] if e[0] == "abs" else e[1] * (tw if tw else avail)
    fixed = sum(w for w in widths if w is not None)
    free = [j for j in range(ncols) if widths[j] is None]
    target = min(tw, avail) if tw else min(avail, fixed + sum(nat[j] for j in free))
    rem = target - fixed
    if free:
        total_nat = sum(nat[j] for j in free)
        ws = {j: nat[j] for j in free}
        if total_nat <= rem:
            extra = rem - total_nat
            if extra > 0.5 and tw:
                flex = max(free, key=lambda j: nat[j])
                ws[flex] += extra
        else:
            need = total_nat - max(rem, 0.0)
            for _ in range(len(free) * 4):
                if need <= 0.01:
                    break
                j = max(free, key=lambda k: ws[k] - mn[k])
                room = ws[j] - mn[j]
                if room <= 0.01:
                    break
                cut = min(room, need)
                ws[j] -= cut
                need -= cut
            if need > 0.01:
                tot = sum(ws.values())
                f = max(rem, 24.0 * len(free)) / tot
                ws = {j: max(w * f, min(mn[j], 24.0 + hpad[j])) for j, w in ws.items()}
        for j in free:
            widths[j] = ws[j]
    total = sum(widths)
    if total > avail + 0.5:
        widths = [w * avail / total for w in widths]
    elif tw and not free and total < min(tw, avail) - 0.5 and total > 0:
        widths = [w * min(tw, avail) / total for w in widths]
    # harte Untergrenze: Zellenpolsterung + etwas Platz (sonst LayoutError)
    return [max(w, hpad[j] + 6.0) for j, w in enumerate(widths)]


def _table(el, inh, avail, ctx):
    model = _table_model(el, inh, ctx)
    if not model["grid"]:
        return []
    ncols = model["ncols"]
    widths = _col_widths(model, avail, ctx)
    css_t, tinh = model["css"], model["inh"]
    data, cmds, hdr_rows = [], [], 0
    sides = (("top", "LINEABOVE"), ("bottom", "LINEBELOW"),
             ("left", "LINEBEFORE"), ("right", "LINEAFTER"))

    for r, row in enumerate(model["grid"]):
        if row["section"] == "thead" and hdr_rows == r:
            hdr_rows += 1
        out_row = [""] * ncols
        rcss = row["css"]
        rbg = _color(rcss.get("background-color"))
        if rbg is not None:
            cmds.append(("BACKGROUND", (0, r), (-1, r), rbg))
        for side, cmd in sides[:2]:
            b = _border_val(rcss.get("border-" + side), tinh)
            if b:
                cmds.append((cmd, (0, r), (-1, r), b[0], b[1]))
        col = 0
        for c in row["cells"]:
            c1 = min(col + c["span"] - 1, ncols - 1)
            w_cell = sum(widths[col:c1 + 1])
            pt_, pr_, pb_, pl_ = _cell_pads(c)
            inner = max(w_cell - pl_ - pr_, 12.0)
            fl = _clean(_children_flowables(c["el"], c["inh"], inner, ctx))
            out_row[col] = _cell(fl)
            cmds += [("TOPPADDING", (col, r), (c1, r), pt_),
                     ("RIGHTPADDING", (col, r), (c1, r), pr_),
                     ("BOTTOMPADDING", (col, r), (c1, r), pb_),
                     ("LEFTPADDING", (col, r), (c1, r), pl_)]
            va = (c["css"].get("vertical-align") or "top").strip().lower()
            cmds.append(("VALIGN", (col, r), (c1, r),
                         {"middle": "MIDDLE", "bottom": "BOTTOM"}.get(va, "TOP")))
            cbg = _color(c["css"].get("background-color"))
            if cbg is not None:
                cmds.append(("BACKGROUND", (col, r), (c1, r), cbg))
            for side, cmd in sides:
                b = _border_val(c["css"].get("border-" + side), c["inh"])
                if b:
                    if side == "left":
                        cmds.append((cmd, (col, r), (col, r), b[0], b[1]))
                    elif side == "right":
                        cmds.append((cmd, (c1, r), (c1, r), b[0], b[1]))
                    else:
                        cmds.append((cmd, (col, r), (c1, r), b[0], b[1]))
            if c["span"] > 1:
                cmds.append(("SPAN", (col, r), (c1, r)))
            col += c["span"]
        data.append(out_row)

    tbg = _color(css_t.get("background-color"))
    if tbg is not None:
        cmds.insert(0, ("BACKGROUND", (0, 0), (-1, -1), tbg))
    battr = (model["el"].attrs.get("border") or "").strip()
    if battr and battr != "0":
        cmds.append(("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#888888")))
    for side, cmd in sides:
        b = _border_val(css_t.get("border-" + side), tinh)
        if b:
            cmds.append((cmd, (0, 0), (-1, -1), b[0], b[1]))

    al = (model["el"].attrs.get("align") or "").strip().lower()
    mlr = (css_t.get("margin-left") or "").strip().lower()
    mrr = (css_t.get("margin-right") or "").strip().lower()
    if al == "right" or (mlr == "auto" and mrr != "auto"):
        halign = "RIGHT"
    elif al == "center" or (mlr == "auto" and mrr == "auto"):
        halign = "CENTER"
    else:
        halign = "LEFT"
    if hdr_rows >= len(data):
        hdr_rows = 0
    t = Table(data, colWidths=widths, repeatRows=hdr_rows, hAlign=halign)
    t.setStyle(TableStyle(cmds))
    return [t]


# ══════════════════════════════════════════════════════════════════════════════
# 8. Dokument
# ══════════════════════════════════════════════════════════════════════════════
def _page_setup(page, body_css, ctx):
    size = A4
    sz = (page.get("size") or "").lower()
    for key, val in (("a4", A4), ("a5", A5), ("letter", LETTER), ("legal", LEGAL)):
        if key in sz:
            size = val
            break
    if "landscape" in sz:
        size = landscape(size)

    def pm(side):
        return _length(page.get("margin-" + side), base=10.0)

    has_page = any(pm(s) is not None for s in ("top", "right", "bottom", "left"))
    has_pad = any(_length(body_css.get(k + s), base=10.0)
                  for k in ("padding-", "margin-")
                  for s in ("top", "right", "bottom", "left"))
    if has_page:
        base = [pm(s) or 0.0 for s in ("top", "right", "bottom", "left")]
    elif has_pad:
        base = [0.6 * cm] * 4
    else:
        base = [1.8 * cm, 2.0 * cm, 2.0 * cm, 2.0 * cm]
    extra = [sum(max(0.0, _length(body_css.get(k + s), base=10.0) or 0.0)
                 for k in ("padding-", "margin-"))
             for s in ("top", "right", "bottom", "left")]
    top, right, bottom, left = (b + e for b, e in zip(base, extra))
    return size, top, right, bottom, left


def render_html_pdf(html_text, pdf_path, base_dirs=(), title=""):
    """Rendert HTML (Teilmenge) nach ``pdf_path``.  Gibt eine Liste mit
    Warnungen zurück (z. B. fehlende Bilder)."""
    dom = _DomBuilder()
    dom.feed(html_text)
    dom.close()

    rules, page = [], {}
    _parse_css(_UA_CSS, 0, rules, {})
    _parse_css("\n".join(dom.css_chunks), 1, rules, page)
    rules.sort(key=lambda r: (r[0], r[1], r[2]))
    ctx = _Ctx(rules, base_dirs)

    html_el = _find(dom.root, "html")
    body_el = _find(dom.root, "body") or dom.root
    base = {"font-family": "Helvetica", "font-size": 10.0,
            "font-weight": False, "font-style": False, "color": colors.black,
            "text-align": "left", "line-height": None,
            "text-decoration": None, "text-transform": None}
    inh = base
    if html_el is not None:
        inh = _inherit(_style_of(html_el, ctx), inh)
    body_css = _style_of(body_el, ctx) if body_el is not dom.root else {}
    inh = _inherit(body_css, inh)

    size, top, right, bottom, left = _page_setup(page, body_css, ctx)
    W, H = size
    content_w = W - left - right
    body_bg = _color(body_css.get("background-color"))

    story = _clean(_children_flowables(body_el, inh, content_w, ctx))

    # Fußzeile (<footer>) auf jeder Seite unten
    foot = []
    for fel, finh in ctx.footer_els:
        ctx.rendering_footer = True
        foot += _block(fel, finh, content_w, ctx)
    ctx.rendering_footer = False
    foot = _clean(foot)
    foot_y0 = 0.8 * cm
    fh = 0.0
    for f in foot:
        _w, h_ = f.wrap(content_w, H)
        fh += h_
    if foot:
        bottom = max(bottom, foot_y0 + fh + 0.5 * cm)

    def on_page(canvas, _doc):
        canvas.saveState()
        if body_bg is not None and _hex(body_bg) != "#ffffff":
            canvas.setFillColor(body_bg)
            canvas.rect(0, 0, W, H, stroke=0, fill=1)
        y = foot_y0
        for f in reversed(foot):
            _w, h_ = f.wrap(content_w, H)
            f.drawOn(canvas, left, y)
            y += h_
        canvas.restoreState()

    doc = BaseDocTemplate(pdf_path, pagesize=(W, H), title=title or "",
                          author="", creator="Rechnungsprogramm",
                          leftMargin=left, rightMargin=right,
                          topMargin=top, bottomMargin=bottom)
    frame = Frame(left, bottom, content_w, H - top - bottom,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
                  id="f")
    doc.addPageTemplates([PageTemplate(id="p", frames=[frame], onPage=on_page,
                                       pagesize=(W, H))])
    doc.build(story or [Spacer(1, 1)])
    return ctx.warnings


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("Aufruf: python3 html_pdf.py vorlage.html ausgabe.pdf")
        raise SystemExit(1)
    src, dst = sys.argv[1], sys.argv[2]
    with open(src, encoding="utf-8") as fh_:
        txt = fh_.read()
    warn = render_html_pdf(txt, dst,
                           base_dirs=[os.path.dirname(os.path.abspath(src))],
                           title=os.path.basename(src))
    print("OK:", dst)
    for w_ in warn:
        print("Warnung:", w_)
