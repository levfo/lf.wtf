"""Translate lf.wtf's hand-written pages without regenerating them.

The pages are hand-tuned HTML with inline CSS and a little JavaScript. They are **transformed**,
not rebuilt: the markup, the styles, the scripts and the asset paths stay byte for byte as they
are, and only text nodes, a named set of attributes, and named fields inside the JSON-LD are
replaced. That keeps the English pages as the single source of design truth, so a change to the
layout reaches all eleven languages by rerunning this.

Replacement is a **forward scan**, not a global string substitution. Segments are collected in
document order and each is matched at or after the previous one's end, skipping any match that
falls inside a `<script>` or `<style>` block. Global substitution would be a disaster on these
pages: short strings like "Film", "FRMT" and "iPhone" appear in class names, CSS selectors,
JavaScript and URLs as well as in the copy.

    python3 tools/i18n.py extract      # write content/<page>.json, the English segments
    python3 tools/i18n.py build        # write every localised page
    python3 tools/i18n.py check        # verify coverage and reciprocity, write nothing
"""
from __future__ import annotations

import html as htmllib
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "content"

#: Locale code -> (url path segment, hreflang value, og:locale, native name for the switcher)
LOCALES = {
    "en":      ("",         "en",     "en_US", "English"),
    "de":      ("de",       "de",     "de_DE", "Deutsch"),
    "es":      ("es",       "es",     "es_ES", "Español"),
    "es-MX":   ("es-mx",    "es-MX",  "es_MX", "Español (MX)"),
    "fr":      ("fr",       "fr",     "fr_FR", "Français"),
    "it":      ("it",       "it",     "it_IT", "Italiano"),
    "ja":      ("ja",       "ja",     "ja_JP", "日本語"),
    "ko":      ("ko",       "ko",     "ko_KR", "한국어"),
    "nl":      ("nl",       "nl",     "nl_NL", "Nederlands"),
    "pt-BR":   ("pt-br",    "pt-BR",  "pt_BR", "Português (BR)"),
    "zh-Hans": ("zh-hans",  "zh-Hans", "zh_CN", "简体中文"),
}
TRANSLATED = [k for k in LOCALES if k != "en"]

#: The pages that get translated, as source path -> url path under the locale prefix.
PAGES = {
    "index.html": "",
    "frmt/index.html": "frmt/",
    "cyano/index.html": "cyano/",
    "modul8/index.html": "modul8/",
    "frmt/privacy/index.html": "frmt/privacy/",
    "cyano/privacy/index.html": "cyano/privacy/",
    #: Describes 2.0 (September 2026): no advertising; 1.2 and earlier served AdMob ads in the free tier.
    "modul8/privacy/index.html": "modul8/privacy/",
    "harmony/index.html": "harmony/",
    "harmony/privacy/index.html": "harmony/privacy/",
    "dollop/index.html": "dollop/",
    "dollop/privacy/index.html": "dollop/privacy/",
    "kippu/index.html": "kippu/",
    "kippu/privacy/index.html": "kippu/privacy/",
    "grnge/index.html": "grnge/",
    "grnge/privacy/index.html": "grnge/privacy/",
    "thirdbench/index.html": "thirdbench/",
    "thirdbench/privacy/index.html": "thirdbench/privacy/",
    #: Carmeet, the browser car meet. The game itself lives at carmeet.lf.wtf; this is its page.
    "carmeet/index.html": "carmeet/",
    "riposte/index.html": "riposte/",
    #: Hive, the hosted MCP hub for AI agents. The product runs at hive.lf.wtf; this is its page.
    "hive/index.html": "hive/",
    #: Hearthvale, a sub-project: a kingdom builder made by AI agents. The game itself is /hearthvale/play/, English only.
    "hearthvale/index.html": "hearthvale/",
    #: Teleframe, the first paid download sold on lf.wtf (Windows screen recorder). Checkout and
    #: downloads are the lf-store Worker on lf.wtf/api/store/*; see C:/Users/leviq/Projects/lf-store.
    "teleframe/index.html": "teleframe/",
    #: Where Stripe returns buyers. noindex, and left out of the sitemap.
    "teleframe/thanks/index.html": "teleframe/thanks/",
    #: System Memory, a sub-project: an AI short film made with Claude Code and the Krea MCP. The film itself is on YouTube.
    "system-memory/index.html": "system-memory/",
    #: AI Research, the lab write-ups division (element 16 on the home page). Index plus one page per post.
    "research/index.html": "research/",
    "research/circuit-grafts/index.html": "research/circuit-grafts/",
    "research/mortal-models/index.html": "research/mortal-models/",
}

ATTRS = {"content", "alt", "title", "aria-label", "placeholder"}
#: Values that are machine-read or are URLs, and must survive untouched.
SKIP_META = {"og:image", "og:url", "og:type", "og:site_name", "twitter:card", "twitter:creator",
             "viewport", "color-scheme", "author", "og:locale", "og:locale:alternate",
             "theme-color", "charset", "robots"}
SKIP_TAGS = {"script", "style"}
#: JSON-LD keys worth translating. Everything else in the graph is an identifier, a URL or a number.
LD_KEYS = {"name", "description", "alternateName", "featureList", "headline", "abstract",
           "articleBody", "text", "caption", "disambiguatingDescription"}


# ---------------------------------------------------------------- extraction

class _Walk(HTMLParser):
    """Collect translatable strings, and nothing else.

    Two exclusions earn their keep. Anything under `role="img"` or `aria-hidden="true"` is a
    picture made of characters, not language: the home page draws an ASCII portrait out of 184
    `<b>` elements holding runs of `.`, `:`, `#` and `@`. Translating those would have destroyed
    the artwork in ten languages at once. Its `aria-label` is the part that carries meaning, and
    that is captured as an attribute. A text node with no letters in it is skipped for the same
    reason, as a second line of defence.
    """

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.segments = []          # (kind, value)
        self.stack = []
        self.art = 0                # depth inside a decorative subtree

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        key = d.get("property") or d.get("name") or ""
        decorative = d.get("role") == "img" or d.get("aria-hidden") == "true"
        for name, value in attrs:
            if name not in ATTRS or not value or not value.strip():
                continue
            if key in SKIP_META or value.startswith(("http://", "https://", "/", "#")):
                continue
            if re.fullmatch(r"[\d.\s/:,-]+", value):
                continue
            self.segments.append((f"attr:{name}", value))
        self.stack.append(tag)
        if decorative:
            self.art += 1
        self._art_at = getattr(self, "_art_at", [])
        if decorative:
            self._art_at.append(len(self.stack))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if getattr(self, "_art_at", []) and self._art_at[-1] == len(self.stack):
            self._art_at.pop()
            self.art -= 1
        self.stack.pop()

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass
            while getattr(self, "_art_at", []) and self._art_at[-1] > len(self.stack):
                self._art_at.pop()
                self.art -= 1

    def handle_data(self, data):
        if self.art or (self.stack and self.stack[-1] in SKIP_TAGS):
            return
        if data.strip() and re.search(r"[^\W\d_]", data):
            self.segments.append((f"text:{self.stack[-1] if self.stack else ''}", data))


def _ld_strings(node, out):
    """Walk a JSON-LD graph and collect the values worth translating, in a stable order."""
    if isinstance(node, dict):
        for k in sorted(node):
            v = node[k]
            if k in LD_KEYS and isinstance(v, str) and not v.startswith("http"):
                out.append(v)
            elif k in LD_KEYS and isinstance(v, list):
                out += [x for x in v if isinstance(x, str)]
            else:
                _ld_strings(v, out)
    elif isinstance(node, list):
        for v in node:
            _ld_strings(v, out)
    return out


def _ld_blocks(source):
    return list(re.finditer(
        r'(<script[^>]*type="application/ld\+json"[^>]*>)(.*?)(</script>)', source, re.S))


def strip_injected(source):
    """Remove everything a previous run of this script added.

    The English pages are both the input and the output, so without this the language switcher
    starts being extracted as if it were copy: "English", "Deutsch", "Language" and ten og:locale
    codes all turned up as translatable segments on the second pass.
    """
    source = re.sub(r"\n?/\* i18n:start \*/.*?/\* i18n:end \*/\n?", "", source, flags=re.S)
    source = re.sub(r'\n?<nav class="i18n".*?</nav>\n?', "", source, flags=re.S)
    source = re.sub(r'\n?<link rel="alternate" hreflang="[^"]*" href="[^"]*">', "", source)
    source = re.sub(r'\n?<meta property="og:locale:alternate" content="[^"]*">', "", source)
    return source


def occurrences(source):
    """Every translatable string in the page, in document order, **with repeats kept**.

    The dictionary wants each string once. The forward scan wants each *appearance*, because it
    replaces at most one per pair and never backtracks: with a deduplicated list, a string used
    twice on a page is translated in the first place it appears and left in English in the second.
    That is what happened to the word "Free" in the work list, which reads "iPhone / Kostenlos" on
    one card and "iPhone / Free" on the next in all ten languages.
    """
    walk = _Walk()
    walk.feed(strip_injected(source))
    return [v.strip() for _, v in walk.segments if v.strip()]


def extract(source):
    """Every translatable string in the page, in document order, deduplicated."""
    source = strip_injected(source)
    walk = _Walk()
    walk.feed(source)
    seen, out = set(), []
    for kind, value in walk.segments:
        v = value.strip()
        if not v or v in seen:
            continue
        seen.add(v)
        out.append({"kind": kind, "en": v})
    for m in _ld_blocks(source):
        for v in _ld_strings(json.loads(m.group(2)), []):
            if v not in seen:
                seen.add(v)
                out.append({"kind": "ld", "en": v})
    return out


# ---------------------------------------------------------------- rebuilding

def _protected_spans(source):
    spans = [(m.start(), m.end()) for m in
             re.finditer(r"<script\b.*?</script>|<style\b.*?</style>", source, re.S)]
    # JSON-LD is handled separately and on purpose, so it is not protected from that pass.
    return spans


def _inside(spans, i):
    return any(a <= i < b for a, b in spans)


def _inside_value(source, i, n):
    """True when source[i:i+n] lands inside a tag without being a whole attribute value. A short
    segment like "support" otherwise matches inside an href ("harmony-support") and breaks the URL."""
    if source.rfind("<", 0, i) <= source.rfind(">", 0, i):
        return False
    return not (source[i - 1:i] == '"' and source[i + n:i + n + 1] == '"')


def _apply_text(source, pairs):
    """Replace each English string with its translation, scanning forward and never backtracking.

    A segment is looked for twice: as extracted, and with `&` written back as `&amp;`. HTMLParser
    unescapes attribute values whatever `convert_charrefs` says, so a title like "Color Wheel &
    Palette App" comes out of extraction with a bare ampersand while the source still spells it
    `&amp;` and a literal search finds nothing. When the escaped form is the one that matched, the
    translation is escaped the same way so the markup it replaces stays valid.
    """
    spans = _protected_spans(source)
    out, cursor, misses = [], 0, []
    for english, translated in pairs:
        for needle, replacement in ((english, translated),
                                    (english.replace("&", "&amp;"),
                                     translated.replace("&", "&amp;"))):
            i = source.find(needle, cursor)
            while i != -1 and (_inside(spans, i) or _inside_value(source, i, len(needle))):
                i = source.find(needle, i + 1)
            if i != -1:
                break
        if i == -1:
            misses.append(english)
            continue
        out.append(source[cursor:i])
        out.append(replacement)
        cursor = i + len(needle)
    out.append(source[cursor:])
    return "".join(out), misses


#: Nodes that describe something a reader consumes, and so have a language.
LD_LANGUAGE_TYPES = {"WebPage", "ProfilePage", "WebSite", "MobileApplication", "SoftwareApplication",
                     "CollectionPage", "AboutPage", "Article", "FAQPage", "Blog", "BlogPosting"}


def _apply_ld(source, table, hreflang):
    """Translate the graph and stamp `inLanguage`, so an answer engine knows what it is quoting.

    Set on the node rather than by patching the serialised text. A regex over `"@type": "WebPage",`
    silently did nothing, because whether that key is followed by a comma depends on where it lands
    in the object.
    """
    def swap(node):
        if isinstance(node, dict):
            out = {k: ([table.get(x, x) if isinstance(x, str) else swap(x) for x in v]
                       if k in LD_KEYS and isinstance(v, list)
                       else table.get(v, v) if k in LD_KEYS and isinstance(v, str)
                       else swap(v))
                   for k, v in node.items()}
            t = out.get("@type")
            types = t if isinstance(t, list) else [t]
            if any(x in LD_LANGUAGE_TYPES for x in types):
                out["inLanguage"] = hreflang
            return out
        if isinstance(node, list):
            return [swap(v) for v in node]
        return node

    def repl(m):
        data = swap(json.loads(m.group(2)))
        return m.group(1) + "\n" + json.dumps(data, ensure_ascii=False, indent=2) + "\n" + m.group(3)

    return re.sub(r'(<script[^>]*type="application/ld\+json"[^>]*>)(.*?)(</script>)',
                  repl, source, flags=re.S)


def _canonical(locale, page_url):
    prefix = LOCALES[locale][0]
    return "https://lf.wtf/" + (f"{prefix}/" if prefix else "") + page_url


def _alternates(page_url):
    """Reciprocal hreflang for every language, plus x-default pointing at English.

    Every page in the set must list every other, itself included. A one-way annotation is ignored,
    which is the usual way a multilingual site ends up with none of it working.
    """
    lines = []
    for loc, (_, hreflang, _, _) in LOCALES.items():
        lines.append(f'<link rel="alternate" hreflang="{hreflang}" '
                     f'href="{_canonical(loc, page_url)}">')
    lines.append(f'<link rel="alternate" hreflang="x-default" '
                 f'href="{_canonical("en", page_url)}">')
    return "\n".join(lines)


def _switcher(locale, page_url):
    """A visible list of the other languages. Crawlers follow links; they do not guess."""
    items = []
    for loc, (_, _, _, native) in LOCALES.items():
        href = _canonical(loc, page_url).replace("https://lf.wtf", "") or "/"
        if loc == locale:
            items.append(f'<span aria-current="true" lang="{LOCALES[loc][1]}">{native}</span>')
        else:
            items.append(f'<a href="{href}" hreflang="{LOCALES[loc][1]}" '
                         f'lang="{LOCALES[loc][1]}">{native}</a>')
    return ('\n<nav class="i18n" aria-label="Language">\n  ' + "\n  ".join(items) + "\n</nav>\n")


#: Letterspacing is a Latin display convention. The site tracks out its small labels, which looks
#: deliberate in Latin and looks broken in kana, hangul and hanzi: it pulls the characters of a word
#: apart. This was not visible in the markup and only turned up on looking at the rendered Japanese
#: page, where the subtitle read as separated characters rather than as a phrase.
#:
#: `!important` because the rule has to beat whatever specificity the hand-written CSS uses, and it
#: is scoped to the three scripts that need it so no Latin locale is affected.
CJK_CSS = """
html[lang="ja"] *, html[lang="ko"] *, html[lang="zh-Hans"] * { letter-spacing: normal !important; }
"""

#: All-lowercase headings are a styling choice in English, where the source text is already typed
#: that way and the CSS transform only enforces it. In German it is not a style, it is a spelling
#: mistake: it decapitalises every noun, and it turns the polite "Sie" into "sie", which is a
#: different word. Found by looking at the rendered German page, where a heading read "eine
#: bibliothek, die sie nicht bauen mussten".
#:
#: Only German needs this. The other Latin locales capitalise the way English does, so lowercase
#: headings read there as they read here, and CJK has no case for the rule to act on.
GERMAN_CSS = """
html[lang="de"] h1, html[lang="de"] h2, html[lang="de"] .sub { text-transform: none !important; }
"""

SWITCHER_CSS = """
/* i18n:start */
.i18n{max-width:var(--w,initial);margin:0 auto;padding:26px 22px 40px;display:flex;flex-wrap:wrap;
gap:6px 14px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;opacity:.55;
justify-content:center}
.i18n a{color:inherit;text-decoration:none;border-bottom:1px solid transparent}
.i18n a:hover{border-bottom-color:currentColor}
.i18n span[aria-current]{opacity:.5;cursor:default}
/* i18n:end */
"""


class Face:
    """Just enough of the app-side Face to answer 'is this locale Latin'."""

    def __init__(self, locale):
        self.latin = locale not in {"ja", "ko", "zh-Hans"}


def build_page(source, locale, page_url, table):
    """One localised page: translated copy, correct language metadata, reciprocal alternates."""
    _, hreflang, og_locale, _ = LOCALES[locale]
    # One pair per appearance rather than one per distinct string, so a repeated segment is
    # translated everywhere it occurs. Strings that translate to themselves are dropped: they are
    # brand names, and searching for them would move the cursor past copy that still needs work.
    lookup = dict(table)
    pairs = [(v, lookup[v]) for v in occurrences(source) if lookup.get(v, v) != v]
    out, misses = _apply_text(source, pairs)
    out = _apply_ld(out, dict(table), hreflang)

    # Keep the new game's portfolio journey in the language the visitor chose.
    # Only anchors change; the shared VideoGame entity keeps its stable English @id.
    if locale != "en" and page_url in {"", "riposte/"}:
        out = out.replace('href="https://lf.wtf/riposte/"',
                          f'href="{_canonical(locale, "riposte/")}"')
        if page_url == "riposte/":
            out = out.replace('href="https://lf.wtf/"',
                              f'href="{_canonical(locale, "")}"')
    if page_url == "riposte/":
        # An explicit site-language choice travels into the game. Its own picker
        # remains available, and visits to the bare game URL still autodetect.
        out = re.sub(r'href="https://riposte\.lf\.wtf/(?:\?lang=[^"&]+)?"',
                     f'href="https://riposte.lf.wtf/?lang={locale}"', out)

    if locale != "en" and (page_url == "" or page_url.startswith("research/")):
        # Home -> research index -> post and back stay in the visitor's language. Longest URL first.
        for path in ("research/mortal-models/", "research/circuit-grafts/", "research/"):
            out = out.replace(f'href="https://lf.wtf/{path}"', f'href="{_canonical(locale, path)}"')
        if page_url.startswith("research/"):
            out = out.replace('href="https://lf.wtf/"', f'href="{_canonical(locale, "")}"')
            out = out.replace('href="https://lf.wtf/#works"', f'href="{_canonical(locale, "")}#works"')

    if page_url.startswith("teleframe/") and locale != "en":
        # The store pages link to each other with root-relative paths; keep buyers in their language.
        prefix = "/" + LOCALES[locale][0]
        out = out.replace('href="/teleframe/thanks/"', f'href="{prefix}/teleframe/thanks/"')
        out = out.replace('href="/teleframe/"', f'href="{prefix}/teleframe/"')

    if locale != "en":
        # Pictures with words in them. A page keeps those under `assets/l10n/en/`, and each
        # language is served its own from `assets/l10n/<prefix>/`: the FRMT page's app screens are
        # the store slides, which exist in all eleven languages. Every other asset path is left
        # exactly as written.
        out = out.replace("/assets/l10n/en/", f"/assets/l10n/{LOCALES[locale][0]}/")

    out = re.sub(r'<html lang="[^"]*"', f'<html lang="{hreflang}"', out, count=1)
    out = re.sub(r'<link rel="canonical" href="[^"]*">',
                 f'<link rel="canonical" href="{_canonical(locale, page_url)}">', out, count=1)
    out = re.sub(r'<meta property="og:url" content="[^"]*">',
                 f'<meta property="og:url" content="{_canonical(locale, page_url)}">', out, count=1)
    out = re.sub(r'<meta property="og:locale" content="[^"]*">',
                 f'<meta property="og:locale" content="{og_locale}">', out, count=1)

    # Alternates go immediately before the canonical, and any previous set is stripped first so a
    # rebuild is idempotent. The privacy pages have no canonical at all, which silently gave them
    # no alternates either: the anchor simply was not there. They get one written for them.
    out = re.sub(r'\n?<link rel="alternate" hreflang="[^"]*" href="[^"]*">', "", out)
    block = _alternates(page_url)
    if '<link rel="canonical"' in out:
        out = out.replace('<link rel="canonical"', block + '\n<link rel="canonical"', 1)
    else:
        canonical = f'<link rel="canonical" href="{_canonical(locale, page_url)}">'
        out = re.sub(r"(</title>)", r"\1\n" + block.replace("\\", "\\\\") + "\n" + canonical,
                     out, count=1)
    # Same idempotence problem as the switcher: without stripping, every rebuild adds another ten
    # og:locale:alternate tags to the English page, which is then the source for the next rebuild.
    out = re.sub(r'\n?<meta property="og:locale:alternate" content="[^"]*">', "", out)
    others = "".join(f'\n<meta property="og:locale:alternate" content="{LOCALES[l][2]}">'
                     for l in LOCALES if l != locale)
    out = re.sub(r'(<meta property="og:locale" content="[^"]*">)', r"\1" + others, out, count=1)

    # Strip whatever a previous run of this script left behind, then add exactly one of each.
    out = re.sub(r"\n?/\* i18n:start \*/.*?/\* i18n:end \*/\n?", "", out, flags=re.S)
    out = re.sub(r'\n?<nav class="i18n".*?</nav>\n?', "", out, flags=re.S)
    css = (SWITCHER_CSS + (CJK_CSS if not Face(locale).latin else "")
           + (GERMAN_CSS if locale == "de" else ""))
    out = out.replace("</style>", css + "</style>", 1)
    out = out.replace("</body>", _switcher(locale, page_url) + "</body>", 1)
    return out, misses


# ---------------------------------------------------------------- commands

def cmd_extract():
    CONTENT.mkdir(exist_ok=True)
    for src in PAGES:
        segs = extract((ROOT / src).read_text())
        name = src.replace("/index.html", "").replace("index.html", "home").replace("/", "-")
        path = CONTENT / f"{name}.json"
        existing = json.loads(path.read_text()) if path.exists() else {}
        merged = {s["en"]: {"kind": s["kind"], **existing.get(s["en"], {})} for s in segs}
        path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n")
        words = sum(len(s["en"].split()) for s in segs)
        print(f"{name:16} {len(segs):3} segments  ~{words:4} words")


def _table(name, locale):
    data = json.loads((CONTENT / f"{name}.json").read_text())
    missing = [en for en, v in data.items() if locale not in v]
    #: Strings that live only inside the JSON-LD are replaced by `_apply_ld`, never by the text
    #: scan, because the scan deliberately refuses to touch anything inside a <script>. Without
    #: this they are reported as "not found in source" on every page and every locale, which is
    #: forty lines of noise hiding any real miss.
    ld_only = {en for en, v in data.items() if v.get("kind") == "ld"}
    return [(en, v.get(locale, en)) for en, v in data.items()], missing, ld_only


def cmd_build(check_only=False):
    problems, written = [], 0
    for src, page_url in PAGES.items():
        name = src.replace("/index.html", "").replace("index.html", "home").replace("/", "-")
        source = strip_injected((ROOT / src).read_text())

        # The English page is rewritten in place with the same reciprocal alternates and the same
        # switcher. hreflang has to point both ways: a set where only the translations declare
        # their siblings is ignored wholesale, which is the usual way this ends up doing nothing.
        english, _ = build_page(source, "en", page_url, [(s, s) for s in
                                                         json.loads((CONTENT / f"{name}.json")
                                                                    .read_text())])
        if not check_only:
            (ROOT / src).write_text(english)
            written += 1

        for locale in TRANSLATED:
            table, missing, ld_only = _table(name, locale)
            if missing:
                problems.append(f"{name} [{locale}]: {len(missing)} untranslated")
                continue
            out, misses = build_page(source, locale, page_url, table)
            misses = [m for m in misses if m not in ld_only]
            if misses:
                problems.append(f"{name} [{locale}]: {len(misses)} segments not found in source: "
                                + "; ".join(repr(m[:40]) for m in misses[:3]))
            if not check_only:
                dest = ROOT / LOCALES[locale][0] / page_url / "index.html"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(out)
                written += 1
    for p in problems:
        print(p)
    print(f"\n{written} pages written, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    sys.exit(cmd_extract() if cmd == "extract" else cmd_build(cmd == "check"))
