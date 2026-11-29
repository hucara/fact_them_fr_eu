"""Shared markup for facthem.eu (redesign 2026).

Port of fact_them_fr/site_chrome.py: same components and class names, so
css/site.css from facthem.es works unchanged and css/eu.css only reskins.
Differences from facthem.es:
  - English, with every UI string in STRINGS (i18n-ready: one table per language later)
  - verdict keys are the EU pipeline's (CONFIRMED, FALSE, …)
  - no /live, no "On air" chip
  - nav: Sittings · MEPs · Countries · Statistics · Methodology

Used by build_site.py.
"""
import hashlib
import html
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

BASE_URL = "https://facthem.eu"
DEFAULT_OG_IMAGE = f"{BASE_URL}/assets/portada.webp"
LANG = "en"
SITE_ROOT = Path(__file__).parent / "_site"   # output folder; build_site sets it (content hashes)


def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)


# ── UI strings (i18n: add STRINGS["es"], STRINGS["de"] … and pass lang) ──────
STRINGS = {
    "skip": "Skip to content",
    "home_label": "Facthem, home",
    "share": "Share",
    "copy_link": "Copy link",
    "search_label": "Search MEPs",
    "search_ph": "Search an MEP or country",
    "menu": "Menu",
    "nav_main": "Main",
    "nav_foot": "Footer",
    "an_mep": "An MEP",
    "said": "said",
    "footer_note": ("Verifications are produced by an automated AI process and may contain mistakes. "
                    "Each one links to its sources."),
    "support": "♥ Support us:",
}
T = STRINGS

# ── Vocabulary ────────────────────────────────────────────────────────────────
# (key, short label, long label, symbol, colour token). Order = display order.
# The colour tokens are facthem.es's, so the verdict palette is shared.
VERDICTS = [
    ("CONFIRMED",             "Confirmed",      "Confirmed",              "✓", "var(--v-ok)"),
    ("CONFIRMED_WITH_NUANCE", "With nuance",    "Confirmed with nuance",  "≈", "var(--v-matiz)"),
    ("OVERESTIMATED",         "Overestimated",  "Overestimated",             "↑", "var(--v-sobre)"),
    ("UNDERESTIMATED",        "Underestimated", "Underestimated",            "↓", "var(--v-sub)"),
    ("FALSE",                 "False",          "False",                  "✕", "var(--v-falso)"),
    ("UNVERIFIABLE",          "Unverifiable",   "Unverifiable",           "?", "var(--v-nv)"),
]
VK = {v[0]: v for v in VERDICTS}
HATCH = {"UNDERESTIMATED"}
BAD = {"FALSE", "OVERESTIMATED", "UNDERESTIMATED"}
# Retired on facthem.es too (RETIRED_VERDICTS): the pipeline no longer emits them and no EU
# verification uses them. Old values still map to a current verdict instead of disappearing.
RETIRED = {"IMPRECISE": "OVERESTIMATED", "OUT_OF_CONTEXT": "CONFIRMED_WITH_NUANCE"}

VERDICT_WHAT = {
    "CONFIRMED":             "The data supports the claim.",
    "CONFIRMED_WITH_NUANCE": "Essentially true, but it lacks context or precision.",
    "OVERESTIMATED":         "The real figure is lower than claimed.",
    "UNDERESTIMATED":        "The real figure is higher than claimed.",
    "FALSE":                 "The data contradicts the claim.",
    "UNVERIFIABLE":          "There isn't enough public data to check it.",
}

TOPICS = {
    "agriculture": "Agriculture", "defence": "Defence", "economy": "Economy", "energy": "Energy",
    "environment": "Environment", "equality": "Equality", "health": "Health", "housing": "Housing",
    "human_rights": "Human rights", "industry_and_labour": "Industry & jobs",
    "internal_affairs": "Home affairs", "international_relations": "Foreign affairs",
    "justice_and_corruption": "Justice & corruption", "migration": "Migration", "other": "Other",
    "social_policy": "Social policy", "transport": "Transport", "trade": "Trade",
}

# EP political groups (10th term): short label, full name, colour, slug for /group/<slug>.html
GROUPS = {
    "PPE":       ("EPP",       "European People's Party",                         "#3d7fd1", "epp"),
    "S&D":       ("S&D",       "Progressive Alliance of Socialists and Democrats", "#e0474f", "s-and-d"),
    "PfE":       ("PfE",       "Patriots for Europe",                              "#2f4f9a", "patriots"),
    "ECR":       ("ECR",       "European Conservatives and Reformists",            "#2aa6d6", "ecr"),
    "Renew":     ("Renew",     "Renew Europe",                                     "#f2c230", "renew"),
    "Verts/ALE": ("Greens/EFA", "The Greens/European Free Alliance",              "#58b04a", "greens-efa"),
    "The Left":  ("The Left",  "The Left in the European Parliament",              "#b5283b", "the-left"),
    "ESN":       ("ESN",       "Europe of Sovereign Nations",                      "#6b4a2e", "esn"),
    "NI":        ("Non-attached", "Non-attached Members",                          "#8b95a3", "non-attached"),
}


def group_of(code):
    return GROUPS.get(code or "", (code or "—", code or "", "#8b95a3", re.sub(r"[^a-z0-9]+", "-", (code or "other").lower())))


COUNTRIES = {  # name → (ISO code, seats in the 10th term)
    "Austria": ("AT", 20), "Belgium": ("BE", 22), "Bulgaria": ("BG", 17), "Croatia": ("HR", 12),
    "Cyprus": ("CY", 6), "Czechia": ("CZ", 21), "Denmark": ("DK", 15), "Estonia": ("EE", 7),
    "Finland": ("FI", 15), "France": ("FR", 81), "Germany": ("DE", 96), "Greece": ("GR", 21),
    "Hungary": ("HU", 21), "Ireland": ("IE", 14), "Italy": ("IT", 76), "Latvia": ("LV", 9),
    "Lithuania": ("LT", 11), "Luxembourg": ("LU", 6), "Malta": ("MT", 6), "Netherlands": ("NL", 31),
    "Poland": ("PL", 53), "Portugal": ("PT", 21), "Romania": ("RO", 33), "Slovakia": ("SK", 15),
    "Slovenia": ("SI", 9), "Spain": ("ES", 61), "Sweden": ("SE", 21),
}


def country_slug(name):
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def flag(country):
    iso = COUNTRIES.get(country, ("",))[0]
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in iso) if iso else ""


# ── MEP pay, 2026 (official: europarl.europa.eu/meps/en/about/meps) ──────────
PAY = {
    "year": 2026,
    "gross_month": 11255.26,
    "net_month": 8772.70,
    "gea_month": 4950.00,      # general expenditure allowance
    "daily": 359.00,           # subsistence allowance per day of attendance
    "staff_month": 32072.00,   # staff budget, paid to assistants, not to the MEP
    "source": "https://www.europarl.europa.eu/meps/en/about/meps",
}


def eur(x, dec=0):
    s = f"{x:,.{dec}f}"
    return f"€{s}"


def verdict_key(resultado):
    k = str(resultado or "").strip().upper().replace(" ", "_")
    k = RETIRED.get(k, k)
    return k if k in VK else "UNVERIFIABLE"


def topic_label(t):
    if not t:
        return ""
    return TOPICS.get(t) or str(t).replace("_", " ").strip().capitalize()


VERDICT_EMOJI = {"CONFIRMED": "✅", "CONFIRMED_WITH_NUANCE": "⚠️", "FALSE": "❌", "UNVERIFIABLE": "❓",
                 "OVERESTIMATED": "🟠", "UNDERESTIMATED": "🟠"}


def share_text(name, party, text, verdict, verb=T["said"]):
    k = verdict_key(verdict)
    text = str(text or "").strip()
    t = text[:200] + ("…" if len(text) > 200 else "")
    who = (name or T["an_mep"]) + (f" ({party})" if party else "")
    return f'🔍 {who} {verb}: "{t}"\n{VERDICT_EMOJI.get(k, "🔍")} {VK[k][2]}'


# ── X (Twitter) share = facthem.es site_chrome.tweet_text (the session thread's rules),
# mirrored by tweetTextOf in js/ui.js: who, @handle, group as a hashtag, the claim in
# quotes, verdict line, topic/region hashtags, link. When it doesn't fit 280, drop
# "said", then the group, then the handle, then the hashtags; cut the claim last.
TOPIC_HASHTAGS = {
    "economy": ["#Economy", "#EU"], "health": ["#Health"], "housing": ["#Housing"], "migration": ["#Migration"],
    "environment": ["#Climate", "#Environment"], "energy": ["#Energy"], "defence": ["#Defence"],
    "social_policy": ["#SocialPolicy"], "justice_and_corruption": ["#RuleOfLaw"], "industry_and_labour": ["#Jobs"],
    "international_relations": ["#ForeignPolicy"], "transport": ["#Transport"], "agriculture": ["#Agriculture"],
    "equality": ["#Equality"], "human_rights": ["#HumanRights"], "internal_affairs": ["#HomeAffairs"], "trade": ["#Trade"],
}
_HASHTAG_DROP = re.compile(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ_]")
_REGION_SKIP = {"", "not specified", "no especificado", "eu", "european union", "europe", "unión europea"}
_REGION_STOP = {"of", "the", "and"}
TWEET_BUDGET = 280 - 6 - len(" via @facthem_eu")


def _hashtag(s):
    t = _HASHTAG_DROP.sub("", s or "")
    return f"#{t}" if t else ""


def region_hashtag(geo):
    raw = re.sub(r"\(.*?\)", "", geo or "").strip()
    if raw.lower() in _REGION_SKIP:
        return ""
    words = [w for w in raw.split() if w.lower() not in _REGION_STOP]
    return _hashtag("".join(w[:1].upper() + w[1:] for w in words))


def x_len(s):
    s = re.sub(r"https?://\S+", "u" * 23, s)
    return sum(2 if ord(ch) > 0xFFFF else 1 for ch in s)


def tweet_text(name, party, handle, text, verdict, tema, geo, url):
    k = verdict_key(verdict)
    emoji, label = VERDICT_EMOJI.get(k, "🔍"), VK[k][2]
    tags = " ".join(t for t in [*TOPIC_HASHTAGS.get(str(tema or "").lower(), []), region_hashtag(geo)] if t)
    footers = [f'"\n{emoji} {label}\n' + (f"{tags}\n" if tags else "") + url]
    if tags:
        footers.append(f'"\n{emoji} {label}\n' + url)
    who = name or T["an_mep"]
    pt = f" ({_hashtag(party) or party})" if party else ""
    h = f" (@{handle})" if handle else ""
    text = str(text or "").strip()
    heads = ([f'🔍 {who}{h}{pt} said: "', f'🔍 {who}{h}{pt}: "', f'🔍 {who}{h}: "'] if handle else []) \
        + [f'🔍 {who}{pt} said: "', f'🔍 {who}{pt}: "']
    for footer in footers:
        for head in heads:
            if x_len(head + text + footer) <= TWEET_BUDGET:
                return head + text + footer
    head, footer = heads[1 if handle else -1], footers[-1]
    room = TWEET_BUDGET - x_len(head) - x_len(footer) - 1
    return head + text[:max(0, room)].rstrip() + "…" + footer


# ── Assets ────────────────────────────────────────────────────────────────────
@lru_cache(maxsize=None)
def _hash(rel):
    p = SITE_ROOT / rel.lstrip("/")
    return hashlib.sha1(p.read_bytes()).hexdigest()[:10] if p.exists() else "0"


def asset(rel):
    rel = "/" + rel.lstrip("/")
    return f"{rel}?v={_hash(rel)}"


ICON_SHARE = ('<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true" fill="none" '
              'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
              '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/>'
              '<path d="m8.6 13.5 6.8 4M15.4 6.5l-6.8 4"/></svg>')
ICON_SEARCH = ('<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><circle cx="11" cy="11" r="7" '
               'fill="none" stroke="currentColor" stroke-width="2"/><path d="m20 20-3.5-3.5" stroke="currentColor" '
               'stroke-width="2" stroke-linecap="round"/></svg>')
CHEV = ('<svg class="chev" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="m6 9 6 6 6-6" '
        'fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/></svg>')


# ── Components (class names = facthem.es, mirrored in js/ui.js) ──────────────
def vtag(key, cls=""):
    k, short, long_, icon, color = VK[verdict_key(key)]
    c = f"vtag {cls}".strip()
    return (f'<span class="{c}" style="--c:{color}"><span class="vi" aria-hidden="true">{icon}</span>'
            f'{esc(long_)}</span>')


def share(url, text, label="", tweet=None):
    """`tweet` (already holding the link) is the X text; WhatsApp and Telegram get `text`
    and the link (= facthem.es share())."""
    u, t = quote(url, safe="!'()*"), quote(text, safe="!'()*")
    x_href = (f"https://twitter.com/intent/tweet?text={quote(tweet, safe=chr(33)+chr(39)+'()*')}&amp;via=facthem_eu" if tweet
              else f"https://twitter.com/intent/tweet?text={t}&amp;url={u}&amp;via=facthem_eu")
    has = " has-label" if label else ""
    return (f'<div class="share"><button type="button" class="share-btn{has}" aria-haspopup="true" '
            f'aria-expanded="false" aria-label="{T["share"]}" data-url="{esc(url)}" data-text="{esc(text)}">'
            f'{ICON_SHARE}{label}</button>'
            f'<div class="share-pop" role="menu" hidden>'
            f'<button type="button" role="menuitem" data-copy="{esc(url)}">{T["copy_link"]}</button>'
            f'<a role="menuitem" href="{x_href}" target="_blank" rel="noopener">X</a>'
            f'<a role="menuitem" href="https://api.whatsapp.com/send?text={t}%0A{u}" target="_blank" rel="noopener">WhatsApp</a>'
            f'<a role="menuitem" href="https://t.me/share/url?url={u}&amp;text={t}" target="_blank" rel="noopener">Telegram</a>'
            f'</div></div>')


def counts(verdicts):
    out = {}
    for v in verdicts:
        k = verdict_key(v)
        out[k] = out.get(k, 0) + 1
    return out


def stack(cnt, cls="stack"):
    total = sum(cnt.get(v[0], 0) for v in VERDICTS) or 1
    label = ", ".join(f"{v[2]}: {cnt[v[0]]}" for v in VERDICTS if cnt.get(v[0]))
    parts = "".join(
        f'<span class="{"hatch" if v[0] in HATCH else ""}" style="--c:{v[4]};flex:{cnt[v[0]] / total:.4f}" '
        f'title="{esc(v[2])}: {cnt[v[0]]}"></span>'
        for v in VERDICTS if cnt.get(v[0]))
    return f'<div class="{cls}" role="img" aria-label="{esc(label)}">{parts}</div>'


def legend(cnt):
    items = "".join(f'<li style="--c:{v[4]}"><span class="dot"></span>{esc(v[1])} <span class="num">{cnt[v[0]]}</span></li>'
                    for v in VERDICTS if cnt.get(v[0]))
    return f'<ul class="legend">{items}</ul>'


def card(c, *, with_who=True, index=0):
    """Claim card. `c` keys: url, text, verdict, name, party, photo, tema, geo, id."""
    k = verdict_key(c.get("verdict"))
    color = VK[k][4]
    name, party = c.get("name") or "", c.get("party") or ""
    st = share_text(name, party, c.get("text"), c.get("verdict"))
    meta = esc(topic_label(c.get("tema"))) + (f" · {esc(c['geo'])}" if c.get("geo") else "")
    url = c["url"]
    abs_url = url if url.startswith("http") else BASE_URL + url
    tweet = tweet_text(name, party, c.get("handle"), c.get("text"), c.get("verdict"), c.get("tema"), c.get("geo"), abs_url)
    head = (f'<article class="card in" style="--c:{color};--i:{min(index, 18)}" data-id="{esc(c.get("id", ""))}" '
            f'data-v="{k}" data-t="{esc(c.get("tema") or "")}" data-g="{esc(c.get("group") or "")}" '
            f'data-c="{esc(c.get("country") or "")}">{vtag(k)}'
            f'<p class="claim-q"><a class="card-link" href="{esc(url)}">{esc(c.get("text", ""))}</a></p>')
    if with_who:
        photo = (f'<img class="avatar" src="{esc(c["photo"])}" alt="" loading="lazy" width="28" height="28" />'
                 if c.get("photo") else '<span class="avatar" aria-hidden="true"></span>')
        return (f'{head}<div class="who">{photo}<span class="who-name">{esc(name)}</span>'
                f'<span class="who-party">{esc(party)}</span>{share(abs_url, st, tweet=tweet)}</div>'
                f'<div class="card-meta">{meta}</div></article>')
    return (f'{head}<div class="who"><span class="card-meta-inline">{meta}</span>'
            f'{share(abs_url, st, tweet=tweet)}</div></article>')


def crumbs(*items):
    """items: (label, href|None) …  Returns the visible trail and its BreadcrumbList JSON-LD."""
    parts, ld = [], []
    for i, (label, href) in enumerate(items):
        if i:
            parts.append("<span>/</span>")
        parts.append(f'<a href="{esc(href)}">{esc(label)}</a>' if href else f"<span>{esc(label)}</span>")
        ld.append({"@type": "ListItem", "position": i + 1, "name": label,
                   **({"item": BASE_URL + href} if href else {})})
    nav = f'<nav class="crumbs" aria-label="Breadcrumb">{"".join(parts)}</nav>'
    return nav, {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": ld}


# ── Chrome ────────────────────────────────────────────────────────────────────
NAV = [
    ("/",                "Sittings",    "sittings"),
    ("/meps.html",       "MEPs",        "meps"),
    ("/countries.html",  "Countries",   "countries"),
    ("/statistics.html", "Statistics",  "statistics"),
    ("/methodology.html", "Methodology", "methodology"),
]


def _psearch(cls):
    return (f'<div class="psearch {cls}" role="search">'
            f'<label class="psearch-box">{ICON_SEARCH}<span class="sr">{T["search_label"]}</span>'
            f'<input type="search" class="psearch-input" placeholder="{T["search_ph"]}" '
            f'autocomplete="off" spellcheck="false" role="combobox" aria-expanded="false" '
            f'aria-autocomplete="list" /><kbd aria-hidden="true">/</kbd></label>'
            f'<ul class="psearch-list" role="listbox" hidden></ul></div>')


def topbar(active=""):
    on = ' class="is-active" aria-current="page"'
    cur = ' aria-current="page"'
    links = "".join(f'<a href="{h}"{on if k == active else ""}>{l}</a>' for h, l, k in NAV)
    mlinks = "".join(f'<a href="{h}"{cur if k == active else ""}>{l}</a>' for h, l, k in NAV)
    return (
        f'<a class="skip" href="#main">{T["skip"]}</a>'
        '<header class="topbar" id="topbar">'
        f'<a class="wordmark" href="/" aria-label="{T["home_label"]}">Facthem EU</a>'
        f'<nav class="nav" aria-label="{T["nav_main"]}">{links}<span class="nav-ink" aria-hidden="true"></span></nav>'
        f'<div class="topbar-right">{_psearch("psearch-top")}'
        f'<button type="button" class="menu-btn" aria-expanded="false" aria-controls="mnav" aria-label="{T["menu"]}">'
        '<span></span><span></span><span></span></button>'
        '</div></header>'
        f'<nav class="mnav" id="mnav" aria-label="{T["menu"]}" hidden>{mlinks}</nav>')


def footer():
    return (
        '<footer class="footer"><div class="footer-inner">'
        '<span class="wordmark">Facthem EU</span>'
        f'<nav aria-label="{T["nav_foot"]}">'
        '<a href="/methodology.html">Methodology</a><a href="/mep-salary.html">MEP salary</a>'
        '<a href="/archive.html">Archive</a><a href="/blog.html">Blog</a>'
        '<a href="/about.html">About</a><a href="/legal.html">Legal notice</a>'
        '<a href="https://facthem.es" hreflang="es">facthem.es 🇪🇸</a></nav>'
        '<div class="footer-social">'
        '<a href="https://x.com/facthem_eu" target="_blank" rel="noopener">X</a>'
        '<a href="https://www.youtube.com/@facthem_eu" target="_blank" rel="noopener">YouTube</a>'
        '<a href="https://www.tiktok.com/@facthem_eu" target="_blank" rel="noopener">TikTok</a>'
        '<a class="footer-email" href="#" data-u="contact" data-d="facthem.es">Contact</a>'
        f'<span class="footer-support">{T["support"]} '
        '<a href="https://paypal.me/hcasero" target="_blank" rel="noopener">PayPal</a> · '
        '<a href="https://ko-fi.com/hugocasero" target="_blank" rel="noopener">Ko-fi</a></span></div>'
        f'<p class="footer-note">{T["footer_note"]}</p>'
        '<p class="footer-note">MEP photos © European Union – EP.</p>'
        '</div></footer>')


FONTS = '<link rel="preload" href="/assets/fonts/inter-latin.woff2" as="font" type="font/woff2" crossorigin />'


def head(*, title, description, canonical, og_type="website", og_image=DEFAULT_OG_IMAGE, robots=None,
         jsonld=(), extra="", alternates=None):
    """`alternates`: {lang: url} for hreflang once translations exist (empty today)."""
    ld = "".join(f'<script type="application/ld+json">{json.dumps(d, ensure_ascii=False)}</script>' for d in jsonld)
    rob = f'<meta name="robots" content="{esc(robots)}" />' if robots else ""
    alt = "".join(f'<link rel="alternate" hreflang="{l}" href="{esc(u)}" />' for l, u in (alternates or {}).items())
    return (
        '<meta charset="UTF-8" />'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0" />'
        f'<title>{esc(title)}</title>'
        f'<meta name="description" content="{esc(description)}" />{rob}'
        f'<link rel="canonical" href="{esc(canonical)}" />{alt}'
        f'<meta property="og:type" content="{og_type}" />'
        f'<meta property="og:url" content="{esc(canonical)}" />'
        f'<meta property="og:title" content="{esc(title)}" />'
        f'<meta property="og:description" content="{esc(description)}" />'
        f'<meta property="og:image" content="{esc(og_image)}" />'
        '<meta property="og:locale" content="en_GB" /><meta property="og:site_name" content="Facthem EU" />'
        '<meta name="twitter:card" content="summary_large_image" /><meta name="twitter:site" content="@facthem_eu" />'
        f'<meta name="twitter:title" content="{esc(title)}" />'
        f'<meta name="twitter:description" content="{esc(description)}" />'
        f'<meta name="twitter:image" content="{esc(og_image)}" />'
        '<link rel="icon" href="/assets/favicon.ico" sizes="any" />'
        '<link rel="icon" type="image/png" sizes="32x32" href="/assets/favicon-32x32.png" />'
        '<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png" />'
        '<link rel="manifest" href="/assets/site.webmanifest" />'
        '<meta name="theme-color" content="#0b111a" />'
        f'{FONTS}<link rel="stylesheet" href="{asset("css/site.css")}" />'
        f'<link rel="stylesheet" href="{asset("css/eu.css")}" />{ld}{extra}')


def page(*, body, active="", body_class="", scripts=("js/ui.js",), **head_kw):
    js = "".join(f'<script src="{asset(s)}" defer></script>' for s in scripts)
    cls = f' class="{body_class}"' if body_class else ""
    return (f'<!DOCTYPE html>\n<html lang="{LANG}">\n<head>{head(**head_kw)}</head>\n'
            f'<body{cls}>{topbar(active)}\n{body}\n{footer()}{js}</body>\n</html>\n')


# ── Old single-page-app URLs → the pages that replaced them ──────────────────
# In the home page's <head>, before anything paints (= facthem.es REDIRECT_JS).
# location.replace keeps the old URL out of history; search engines follow it.
#   /?claim=<id>             → /claim/<slug>.html   (via /assets/claim-ids/<xx>.json)
#   /?politician=<slug>      → /politician/<slug>.html
#   /?session=<id>           → /sitting/<id>.html
#   /?tab=meps               → /meps.html            /?tab=statistics → /statistics.html
#   /?tab=sessions           stays on the home page
REDIRECT_JS = (
    "(function(){var q=new URLSearchParams(location.search),t=(q.get('tab')||'').toLowerCase(),"
    "p=q.get('politician'),c=(q.get('claim')||'').trim().toLowerCase(),s=q.get('session'),h=location.hash,"
    "go=function(u){location.replace(u)},e=encodeURIComponent;"
    "if(c){var d=document.documentElement;d.style.visibility='hidden';"
    "var stay=function(){q.delete('claim');d.style.visibility='';"
    "history.replaceState(null,'',location.pathname+(q.toString()?'?'+q:'')+h)};"
    "fetch('/assets/claim-ids/'+e(c.slice(0,2))+'.json').then(function(r){return r.ok?r.json():{}})"
    ".then(function(m){m[c]?go('/claim/'+m[c]+'.html'+h):stay()}).catch(stay);return}"
    "if(p)return go('/politician/'+e(p)+'.html');"
    "if(s)return go('/sitting/'+e(s)+'.html');"
    "if(t==='meps'||t==='search')return go('/meps.html');"
    "if(t==='statistics'||t==='stats')return go('/statistics.html');"
    "})();")
