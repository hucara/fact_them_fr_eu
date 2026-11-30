#!/usr/bin/env python3
"""Build facthem.eu (redesign 2026) into _site/.

    python3 build_site.py                 # data from Supabase (SUPABASE_URL / SUPABASE_ANON), as in CI
    python3 build_site.py --db PATH       # data from a local pipeline SQLite (or DEBUG_DB_PATH in .env)
    python3 build_site.py --out DIR       # another output folder

The deploy workflow (.github/workflows/build-claims.yml) runs it and publishes _site/.
Pages: home, sitting/<id>.html, claim/<slug>.html, politician/<slug>.html, meps.html,
countries.html, country/<slug>.html, group/<slug>.html, mep-salary.html, statistics.html,
methodology.html, about/legal/blog, archive*.html, 404.html, sitemaps, robots.txt, llms.txt.

Claim and politician slugs come from build_claims.slugify / slugify_politician, so every
URL of the previous site is still produced. MEP photos and committees are read from
assets/photos and data/mep_roles.json, refreshed by tools/fetch_mep_data.py: the build
needs no EP access. The text of methodology/about/legal/blog lives in content/.
"""
import argparse
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import urlopen

REPO = Path(__file__).resolve().parent
OUT = REPO / "_site"
ROLES_PATH = REPO / "data" / "mep_roles.json"
# PUBLISH_RULE = fact_them_be services/supabase_sync + pipeline/stats.is_published_verification:
# a verification is public only with sources and a confidence above this (the verifier caps
# evidence-floor downgrades to unverifiable at 0.35, and those never reach the site).
PUBLISH_MIN_CONFIDENCE = 0.35
DEFAULT_PHOTO = "/assets/person.svg"

sys.path.insert(0, str(REPO))
import site_chrome as C  # noqa: E402
from site_chrome import esc  # noqa: E402
import build_claims as BC  # noqa: E402  (slugs and ClaimReview stay byte-identical)

TODAY = date.today().isoformat()
MONTHS = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTHS_LONG = ["", "January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]


def dshort(d):
    y, m, dd = d[:10].split("-")
    return f"{int(dd)} {MONTHS[int(m)]} {y}"


def dlong(d):
    y, m, dd = d[:10].split("-")
    return f"{int(dd)} {MONTHS_LONG[int(m)]} {y}"


def plural(n, word, pl=None):
    return f"{n:,} {word if n == 1 else (pl or word + 's')}"


def jl(raw):
    try:
        v = json.loads(raw) if raw else []
    except (TypeError, json.JSONDecodeError):
        v = [raw]
    return [x for x in (v if isinstance(v, list) else [v]) if x]


# ── Data ──────────────────────────────────────────────────────────────────────

def load_sqlite(db_path, n_sittings=0):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    sittings = [dict(r) for r in con.execute("""
        SELECT s.id, s.fecha, s.url_dscd, COUNT(c.id) n FROM session s JOIN claim c ON c.session_id = s.id
        GROUP BY s.id HAVING n > 0 ORDER BY s.fecha DESC LIMIT ?""", (n_sittings or -1,))]
    ids = [s["id"] for s in sittings]
    q = ",".join("?" * len(ids))
    # Latest *published* verification per claim, and only claims that have one (with a
    # politician) in a verified, approved sitting: the same set the backend sync pushes to
    # Supabase, so a --db build shows what the live site shows (PUBLISH_RULE). Without the
    # sitting gate, claims the sync drops got pages (facthem.es: ~500 later 404s in Google).
    pub = f"v.fuentes IS NOT NULL AND v.fuentes != '[]' AND COALESCE(v.confidence_score, 0) > {PUBLISH_MIN_CONFIDENCE}"
    claims = [dict(r) for r in con.execute(f"""
        SELECT c.id, c.session_id, c.texto_normalizado, c.texto_original, c.ambito_tematico, c.ambito_geografico,
               c.politician_id, v.resultado, v.confidence_score, v.afirmacion_correcta, v.omisiones, v.errores,
               v.fuentes, v.created_at AS checked
        FROM claim c JOIN verification v ON v.claim_id = c.id AND {pub}
          AND v.created_at = (SELECT MAX(v2.created_at) FROM verification v2 WHERE v2.claim_id = c.id
                              AND {pub.replace("v.", "v2.")})
        JOIN session s ON s.id = c.session_id AND s.status = 'verified' AND s.publish_ok
        WHERE c.session_id IN ({q}) AND c.politician_id IS NOT NULL""", ids)]
    sittings = [s for s in sittings if any(c["session_id"] == s["id"] for c in claims)]
    pols = {r["id"]: dict(r) for r in con.execute("SELECT * FROM politician")}
    row = con.execute("SELECT stats FROM dashboard_stats ORDER BY updated_at DESC LIMIT 1").fetchone()
    con.close()
    stats = json.loads(row["stats"]) if row and row["stats"] else {}
    return sittings, claims, pols, stats


def load_supabase():
    """Same shape as load_sqlite, from Supabase (the tables the backend sync publishes).
    Uses build_claims' paginated fetch and its download cache (.data-cache, keyed by
    sync_state.data_hash), so a code-only deploy doesn't page through every table again."""
    from supabase import create_client
    if not BC.SUPABASE_URL or not BC.SUPABASE_ANON:
        sys.exit("SUPABASE_URL and SUPABASE_ANON must be set (or pass --db PATH)")
    sb = create_client(BC.SUPABASE_URL, BC.SUPABASE_ANON)
    version = BC.DATA_VERSION or BC.fetch_data_version(sb)
    cached = BC.load_cached_data(f"site-{version}" if version else None)
    if cached:
        print(f"  data unchanged ({version[:12]}): using the cache")
        return cached["sittings"], cached["claims"], cached["pols"], cached["stats"]
    page = lambda t, f, label, **kw: BC._paginate(sb, t, f, "id", label, **kw)  # noqa: E731
    sess = {r["id"]: r for r in page("session", "id, fecha, url_dscd", "sessions")}
    pols = {r["id"]: r for r in page("politician", "id, nombre_completo, apellidos, partido, grupo_parlamentario, "
                                     "circunscripcion, country, ep_id, activo, parliament_code", "politicians")}
    ver = {}
    published = lambda v: bool(v.get("fuentes") and v["fuentes"] != "[]") and (v.get("confidence_score") or 0) > PUBLISH_MIN_CONFIDENCE  # noqa: E731
    for v in page("verification", "id, claim_id, resultado, confidence_score, afirmacion_correcta, omisiones, "
                  "errores, fuentes, created_at", "verifications"):
        if not published(v):
            continue
        if v["claim_id"] not in ver or (v.get("created_at") or "") > (ver[v["claim_id"]].get("created_at") or ""):
            ver[v["claim_id"]] = v
    claims, n = [], Counter()
    for c in page("claim", "id, session_id, politician_id, texto_normalizado, texto_original, ambito_tematico, "
                  "ambito_geografico", "claims", page_size=500):
        v = ver.get(c["id"])
        if not v or not c.get("politician_id"):
            continue
        claims.append({**c, "resultado": v.get("resultado"), "confidence_score": v.get("confidence_score"),
                       "afirmacion_correcta": v.get("afirmacion_correcta"), "omisiones": v.get("omisiones"),
                       "errores": v.get("errores"), "fuentes": v.get("fuentes"), "checked": v.get("created_at")})
        n[c["session_id"]] += 1
    sittings = sorted(({"id": k, "fecha": (sess[k].get("fecha") or "")[:10], "url_dscd": sess[k].get("url_dscd"), "n": n[k]}
                       for k in n if k in sess), key=lambda s: s["fecha"], reverse=True)
    rows = sb.from_("dashboard_stats").select("stats").eq("id", 1).execute().data or []
    stats = rows[0]["stats"] if rows else {}
    stats = json.loads(stats) if isinstance(stats, str) else (stats or {})
    if version:
        BC.save_cached_data(f"site-{version}", {"sittings": sittings, "claims": claims, "pols": pols, "stats": stats})
    return sittings, claims, pols, stats


def guard_claim_count(n, from_supabase):
    """Never publish a gutted site (= facthem.es build_claims.guard_claim_count). Every page
    is generated here, so a Supabase that answers with no claims, or far fewer than before
    (RLS change, half-synced table), would deploy a site without them. Compare with the claim
    pages the live site lists (nothing is committed here to compare with) and stop the build;
    GitHub Pages then keeps serving the last good deploy. FACTHEM_ALLOW_SHRINK=1 overrides."""
    if n == 0:
        sys.exit("ERROR: no claims to publish. Not deploying; check Supabase.")
    if not from_supabase or os.environ.get("FACTHEM_ALLOW_SHRINK") == "1":
        return
    try:
        live = urlopen(f"{C.BASE_URL}/sitemap-claims.xml", timeout=20).read().decode("utf-8").count("/claim/")
    except Exception as exc:  # the live site unreachable must not block a deploy that may fix it
        print(f"  claim-count guard skipped: live sitemap unreadable ({exc})")
        return
    floor = int(live * 0.9)
    if n < floor:
        sys.exit(f"ERROR: {n} claims from Supabase, the live site lists {live} (minimum {floor}). "
                 "Not deploying; check Supabase or set FACTHEM_ALLOW_SHRINK=1.")
    print(f"  claim-count guard: {n} claims, live site {live}")


def stats_last_month(claims, until):
    """'Last month' for the cards the backend computes only over the whole term: claims of
    sittings in the 30 days up to `until` (the latest sitting). = facthem.es
    build_claims.stats_last_month (top by count; the armchair-expert rate needs 10% of the
    leader's claims, a topic rate at least 5 claims). Keys end in '_last_month'."""
    since = (date.fromisoformat(until) - timedelta(days=30)).isoformat()
    rows = [c for c in claims if c["sitting"]["fecha"] >= since]
    if not rows:
        return {}
    grp, pol_n, temas, tema, tema_f = Counter(), Counter(), defaultdict(set), Counter(), Counter()
    info = {}
    for c in rows:
        m = c["mep"]
        if m["group"]:
            grp[m["group"]] += 1
        pol_n[m["id"]] += 1
        info[m["id"]] = {"name": m["name"], "grupo_parlamentario": m["group"] or ("Commission" if m["commission"] else "")}
        if c["tema"]:
            temas[m["id"]].add(c["tema"])
            tema[c["tema"]] += 1
            tema_f[c["tema"]] += c["v"] == "FALSE"
    out = {}
    if grp:
        k, v = grp.most_common(1)[0]
        out["top_partido_claims_last_month"] = {"name": k, "count": v}
    k, v = pol_n.most_common(1)[0]
    out["top_politico_claims_last_month"] = {**info[k], "count": v}
    floor = int(max(pol_n.values()) * 0.10)
    elig = {p: len(ts) for p, ts in temas.items() if pol_n[p] >= floor}
    if elig:
        best = max(elig, key=lambda p: elig[p] / pol_n[p])
        out["top_politico_cunado_last_month"] = {**info[best], "count": elig[best], "total": pol_n[best],
                                                 "rate": round(elig[best] / pol_n[best], 4)}
    if tema:
        k, v = tema.most_common(1)[0]
        out["top_tema_last_month"] = {"name": k, "count": v}
    if +tema_f:
        k, v = (+tema_f).most_common(1)[0]
        out["top_tema_falso_last_month"] = {"name": k, "count": v}
    rated = {t: tema_f[t] / n for t, n in tema.items() if n >= 5}
    if rated and max(rated.values()) > 0:
        best = max(rated, key=rated.get)
        out["top_tema_falso_rate_last_month"] = {"name": best, "rate": round(rated[best], 4)}
    conf = sum(c["v"] == "CONFIRMED" for c in rows)
    out["confirmado_last_month"] = {"count": conf, "total": len(rows), "rate": round(conf / len(rows), 4)}
    return out


def mep_record(p):
    group = BC.normalize_group(p.get("grupo_parlamentario"))
    commission = group in ("Cargo de Gobierno", "EU Commission")
    party = p.get("partido") or ""
    slug = BC.slugify_politician(p["nombre_completo"], party or p.get("grupo_parlamentario") or "")
    ep = p.get("ep_id")
    # Placeholders the pipeline stores for unknown values ('Not determined', 'Government role')
    # are not shown; the slug above still uses the raw values, so URLs don't move.
    if party.strip().lower() in BC.GROUP_UNKNOWN:
        party = ""
    country = p.get("country") or p.get("circunscripcion") or ""
    if country.strip().lower() in ("government role", "cargo de gobierno", "not determined", "no determinado"):
        country = ""
    return {
        "id": p["id"], "name": BC.format_nombre(p["nombre_completo"]), "full": p["nombre_completo"],
        "sort": (p.get("apellidos") or p["nombre_completo"]).lower(),
        "party": party, "group": "" if commission else group, "commission": commission,
        "country": country, "ep_id": ep, "slug": slug,
        "url": f"/politician/{slug}.html", "photo": f"/assets/photos/{ep}.jpg" if ep else "",
        "active": bool(p.get("activo")), "claims": [],
        "is_mep": bool(ep) and not commission,
    }


# ── MEP photos and committees: committed files (tools/fetch_mep_data.py) ─────
ROLE_LABELS = {
    "MEMBER": "Member", "MEMBER_SUBSTITUTE": "Substitute", "CHAIR": "Chair", "VICE_CHAIR": "Vice-Chair",
    "CHAIR_VICE": "Vice-Chair", "PRESIDENT": "President", "VICE_PRESIDENT": "Vice-President",
    "QUAESTOR": "Quaestor", "CO_CHAIR": "Co-Chair", "MEMBER_BUREAU": "Bureau member",
    "TREASURER": "Treasurer", "CHAIR_CO": "Co-Chair", "COORDINATOR": "Coordinator",
}


def attach_mep_data(meps):
    """Photo only when assets/photos/<ep_id>.jpg exists; roles from data/mep_roles.json."""
    roles = json.loads(ROLES_PATH.read_text()) if ROLES_PATH.exists() else {"meps": {}, "orgs": {}}
    have = 0
    for m in meps:
        # No official photo (Commissioners, guests, a missing file): a neutral silhouette.
        # It stays out of og:image, the Person JSON-LD and the EP photo credit.
        m["has_photo"] = bool(m["photo"]) and (REPO / m["photo"].lstrip("/")).exists()
        if m["has_photo"]:
            have += 1
        else:
            m["photo"] = DEFAULT_PHOTO
        rows = []
        for x in ([] if m["commission"] else roles["meps"].get(str(m["ep_id"]), [])):
            o = roles["orgs"].get(x["org"], {"abbr": "", "name": x["org"]})
            if x["cls"] in ("EU_POLITICAL_GROUP", "EU_INSTITUTION") and x["role"] == "MEMBER":
                continue   # group membership is in the header; "Member of the EP" goes without saying
            rows.append({**x, **o, "role_label": ROLE_LABELS.get(x["role"], x["role"].replace("_", " ").capitalize())})
        order = {"COMMITTEE_PARLIAMENTARY_STANDING": 0, "COMMITTEE_PARLIAMENTARY_SPECIAL": 1,
                 "COMMITTEE_PARLIAMENTARY_TEMPORARY": 1, "COMMITTEE_PARLIAMENTARY_SUB": 2}
        rank = {"MEMBER": 1, "MEMBER_SUBSTITUTE": 2}
        rows.sort(key=lambda r: (r["cls"].startswith("DELEGATION"), order.get(r["cls"], 3), rank.get(r["role"], 0), r["name"]))
        m["committees"] = rows
    print(f"  photos: {have}/{len(meps)}  ·  roles as of {roles.get('fetched', '?')}")


# ── Page pieces ───────────────────────────────────────────────────────────────

def card_of(c, with_who=True, i=0):
    m = c["mep"]
    g = C.group_of(m["group"])[0] if m["group"] else ("European Commission" if m["commission"] else "")
    return C.card({"url": c["url"], "text": c["text"], "verdict": c["v"], "name": m["name"], "party": g,
                   "photo": m["photo"], "tema": c["tema"], "geo": c["geo"], "id": c["id"],
                   "group": m["group"], "country": m["country"]}, with_who=with_who, index=i)


def select(id_, label, options):
    opts = "".join(f'<option value="{esc(k)}">{esc(l)} ({n})</option>' for k, l, n in options)
    return (f'<label class="select"><span class="sr">{esc(label)}</span><select data-filter="{id_}">'
            f'<option value="">{esc(label)}</option>{opts}</select></label>')


def filters(claims, *, groups=True, countries=False):
    cv = Counter(c["v"] for c in claims)
    out = [select("v", "Verdict", [(v[0], v[2], cv[v[0]]) for v in C.VERDICTS if cv[v[0]]])]
    ct = Counter(c["tema"] for c in claims if c["tema"])
    out.append(select("t", "Topic", [(k, C.topic_label(k), n) for k, n in ct.most_common()]))
    if groups:
        cg = Counter(c["mep"]["group"] for c in claims if c["mep"]["group"])
        out.append(select("g", "Group", [(k, C.group_of(k)[0], n) for k, n in cg.most_common()]))
    if countries:
        cc = Counter(c["mep"]["country"] for c in claims if c["mep"]["country"])
        out.append(select("c", "Country", [(k, k, n) for k, n in cc.most_common()]))
    return f'<div class="quiet-filters" data-filters>{"".join(out)}</div>'


def claims_block(claims, *, title, with_who=True, countries=False, groups=True, empty="No fact-checked claims yet."):
    if not claims:
        return f'<section class="p-sec p-claims"><h2>{esc(title)}</h2><p class="empty">{esc(empty)}</p></section>'
    cnt = C.counts(c["v"] for c in claims)
    cards = "".join(card_of(c, with_who, i) for i, c in enumerate(claims))
    return (f'<section class="p-sec p-claims" data-cards><div class="p-sec-head"><h2>{esc(title)} '
            f'<span class="muted">· <span data-n>{len(claims)}</span></span></h2>'
            f'{filters(claims, groups=groups, countries=countries)}</div>'
            f'{C.stack(cnt, "stack stack-static")}{C.legend(cnt)}'
            f'<div class="grid">{cards}</div><p class="empty" data-empty hidden>No claims match these filters.</p></section>')


def bad_share(claims):
    if not claims:
        return 0
    return round(100 * sum(c["v"] in C.BAD for c in claims) / len(claims))


def topic_stack(claims):
    ct = Counter(c["tema"] for c in claims if c["tema"]).most_common(6)
    shades = ["#e8c76a", "#c9a64e", "#a88a40", "#8a7236", "#6e5c2e", "#564a28"]
    bar = "".join(f'<span style="--c:{shades[i]};flex:{n}" title="{esc(C.topic_label(k))}: {n}"></span>'
                  for i, (k, n) in enumerate(ct))
    leg = "".join(f'<li style="--c:{shades[i]}"><span class="dot"></span>{esc(C.topic_label(k))} <span class="num">{n}</span></li>'
                  for i, (k, n) in enumerate(ct))
    return f'<div class="stack stack-static" role="img" aria-label="Topics">{bar}</div><ul class="legend">{leg}</ul>'


def write(rel, html_):
    p = OUT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(html_, encoding="utf-8")
    SITEMAP.append(rel)


SITEMAP = []
LASTMOD = {}   # rel → last data change (claim/sitting date)


def doc(rel, **kw):
    canonical = C.BASE_URL + "/" + ("" if rel == "index.html" else rel)
    write(rel, C.page(canonical=canonical, **kw))


# ── Pages ─────────────────────────────────────────────────────────────────────

# ═══ facthem.es renderers, translated (build_claims.py in fact_them_fr) ═══════

def first_name(m):
    return (m["name"].split(" ") or [""])[0]


def group_label(m):
    return C.group_of(m["group"])[0] if m["group"] else ("European Commission" if m["commission"] else "")


def more_list(items):
    """= facthem.es _more_list: compact links with a verdict dot."""
    lis = []
    for c, meta in items:
        color = C.VK[c["v"]][4]
        small = f"<small>{esc(meta)}</small>" if meta else ""
        lis.append(f'<li><a href="{esc(c["url"])}" style="--c:{color}"><span class="dot"></span>'
                   f'<span>{esc(c["text"])}{small}</span></a></li>')
    return f'<ul class="c-more">{"".join(lis)}</ul>'


def claim_ctx(c, by_sitting):
    """= facthem.es build_claim_ctx: 3 more from this person in this sitting, 4 from other
    sittings, 4 from other speakers in this sitting."""
    m, sid = c["mep"], c["sitting"]["id"]
    same = [(x, "") for x in m["claims"] if x["sitting"]["id"] == sid and x is not c][:3]
    other = [(x, dshort(x["sitting"]["fecha"])) for x in m["claims"] if x["sitting"]["id"] != sid][:4]
    others = []
    for x in by_sitting[sid]:
        if x["mep"]["id"] == m["id"]:
            continue
        g = group_label(x["mep"])
        others.append((x, f'{x["mep"]["name"]} · {g}' if g else x["mep"]["name"]))
        if len(others) >= 4:
            break
    return same, other, others


def claim_page(c, by_sitting):
    m, s = c["mep"], c["sitting"]
    k, color = c["v"], C.VK[c["v"]][4]
    gname = group_label(m)
    who = f"{m['name']} ({gname})" if gname else m["name"]
    quote_title = BC._truncate_words(c["text"], 60).rstrip(" .")
    quote_desc = BC._truncate_words(c["text"], 130).rstrip(" .")
    title = f"{who}: «{quote_title}» | Facthem"
    desc = f"{who}: «{quote_desc}». Fact-checked by Facthem."
    abs_url = C.BASE_URL + c["url"]
    s_title = sitting_title(s)
    nav = (f'<nav class="crumbs" aria-label="Breadcrumb"><a href="/">Sittings</a><span>/</span>'
           f'<a class="crumb-session" href="/sitting/{s["id"]}.html">{esc(s_title)}</a><span class="crumb-session">/</span>'
           f'<a href="{m["url"]}">{esc(m["name"])}</a><span class="pager" id="pager"></span></nav>')
    bc = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Sittings", "item": f"{C.BASE_URL}/"},
        {"@type": "ListItem", "position": 2, "name": m["name"], "item": C.BASE_URL + m["url"]},
        {"@type": "ListItem", "position": 3, "name": f"«{BC._truncate_words(c['text'], 60)}»"}]}
    st = C.share_text(m["name"], gname, c["text"], k)
    tweet = C.tweet_text(m["name"], gname, "", c["text"], k, c["tema"], c["geo"], abs_url)
    photo = f'<img class="c-photo" src="{m["photo"]}" alt="{esc(m["name"])}" width="120" height="148" />'
    party_html = "".join(f'<span class="who-party">{esc(b)}</span>' for b in (gname, C.flag(m["country"]) + " " + m["country"] if m["country"] else "") if b)
    date_html = f'<span class="who-party"><time datetime="{s["fecha"]}">{dshort(s["fecha"])}</time></span>'
    tags = " · ".join(esc(t) for t in (C.topic_label(c["tema"]), c["geo"]) if t)
    conf = round((c["conf"] or 0) * 100)
    secs = []
    if c["correct"]:
        secs.append(f'<section class="c-sec c-lead"><h2>What the data says</h2><p>{esc(BC.capitalize(c["correct"]))}</p></section>')
    errs, oms = jl(c["errores"]), jl(c["omisiones"])
    if errs:
        secs.append(f'<section class="c-sec"><h2>Errors <span class="n">· {len(errs)}</span></h2><ul class="c-list" style="--b:var(--v-falso)">'
                    + "".join(f"<li>{esc(BC.capitalize(str(e)))}</li>" for e in errs) + "</ul></section>")
    if oms:
        secs.append(f'<section class="c-sec"><h2>Missing context <span class="n">· {len(oms)}</span></h2><ul class="c-list" style="--b:var(--v-sobre)">'
                    + "".join(f"<li>{esc(BC.capitalize(str(o)))}</li>" for o in oms) + "</ul></section>")
    srcs = sorted((x for x in jl(c["fuentes"]) if isinstance(x, dict)), key=lambda x: BC.FUENTE_TIPO_ORDER.get(x.get("tipo", ""), 9))
    if srcs:
        lis = []
        for x in srcs:
            url = x.get("url") or ""
            name = esc(x.get("nombre") or "Source")
            link = f'<a href="{esc(url)}" target="_blank" rel="noopener">{name}</a>' if url else f'<span class="src-name">{name}</span>'
            prim = x.get("tipo") in ("Primaria", "Primary")
            kind = '<span class="prim">primary source</span>' if prim else esc(BC.FUENTE_TIPO_LABELS.get(x.get("tipo", ""), x.get("tipo", "")).lower())
            host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0] if url else ""
            meta = " · ".join(v for v in (esc(host), kind) if v)
            dato = f'<span class="dato">{esc(x["dato_especifico"])}</span>' if x.get("dato_especifico") else ""
            lis.append(f'<li>{link}{f"<span class=meta>{meta}</span>" if meta else ""}{dato}</li>')
        secs.append(f'<section class="c-sec"><h2>Sources <span class="n">· {len(srcs)}</span></h2><ol class="c-sources">{"".join(lis)}</ol></section>')
    if not secs:
        secs.append(f'<section class="c-sec c-lead"><h2>What the data says</h2><p>{esc(C.VERDICT_WHAT[k])}</p></section>')
    same, other, others = claim_ctx(c, by_sitting)
    fn = first_name(m)
    side = []
    if same:
        side.append(f"<section><h2>More from {esc(fn)} in this sitting</h2>{more_list(same)}</section>")
    if other:
        side.append(f"<section><h2>More from {esc(fn)} in other sittings</h2>{more_list(other)}</section>")
    if others:
        side.append(f"<section><h2>More from this sitting</h2>{more_list(others)}</section>")
    side.append(f'<a class="all" href="{m["url"]}">All their claims · {len(m["claims"])} →</a>')
    body = f"""<main class="claim-page stamp-on-load" id="main" data-session="{esc(s['id'])}" data-id="{esc(c['id'])}">
{nav}
<article>
<header class="c-head" style="--vc:{color}">
<div class="p-pic">{photo}{C.share(abs_url, st, '<span>Share</span>', tweet=tweet)}</div>
<div>
<div class="c-who"><a href="{m['url']}">{esc(m['name'])}</a>{party_html}{date_html}</div>
<h1 class="c-claim" title="{esc(c['orig'])}">{esc(c['text'])}</h1>
<div class="c-verdict" style="--c:{color}">{C.vtag(k, 'vtag-lg stamped')}{f'<span class="c-tags">{tags}</span>' if tags else ''}</div>
</div>
</header>
<div class="c-conf" style="--c:{color};--p:{conf}%" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{conf}" aria-label="Verification confidence"><div class="c-conf-track"><span></span></div><span class="c-conf-lbl">Verification confidence <b>{conf}%</b></span></div>
<div class="c-cols">
<div class="c-main">{''.join(secs)}</div>
<aside class="c-side">{''.join(side)}</aside>
</div>
</article>
</main>"""
    checked = (c["checked"] or TODAY)[:10]
    cr = json.loads(BC.build_claim_review_schema({"texto_normalizado": c["text"], "verification": [{"resultado": k}]},
                                                c["slug"], m["name"], s["fecha"], C.BASE_URL + m["url"]))
    cr["dateModified"] = checked
    cr["itemReviewed"]["appearance"].update({"name": f"European Parliament plenary, {dlong(s['fecha'])}", "url": s["cre"]})
    cr["itemReviewed"]["author"]["jobTitle"] = "Member of the European Parliament" if m["is_mep"] else (gname or "Speaker")
    doc(f"claim/{c['slug']}.html", body=body, active="sittings", scripts=("js/ui.js", "js/claim.js"),
        title=title, description=desc, og_type="article",
        og_image=C.BASE_URL + m["photo"] if m["has_photo"] else C.DEFAULT_OG_IMAGE, jsonld=(cr, bc))


def claims_panel(claims):
    """= facthem.es _claims_panel."""
    if not claims:
        return ('<div class="sum sum-empty"><span class="sum-line"><span class="sum-k">Claims</span>'
                '<span class="sum-dim">No fact-checked claims yet.</span></span></div>')
    cnt = C.counts(c["v"] for c in claims)
    temas = Counter(c["tema"] or "other" for c in claims)
    total, wrong = len(claims), sum(c["v"] in C.BAD for c in claims)
    sessions = len({c["sitting"]["id"] for c in claims})
    top = temas.most_common()
    tlist = top[:5] + ([("__other", sum(n for _, n in top[5:]))] if top[5:] else [])
    tc = ["#e8c76a", "#c9a64e", "#a88a40", "#8a7236", "#6e5c2e", "#564a28"]
    tname = lambda t: "Other topics" if t == "__other" else C.topic_label(t)  # noqa: E731
    pct = round(wrong / total * 100)
    return (
        '<details class="sum"><summary><span class="sum-line"><span class="sum-k">Claims</span>'
        f'<b>{total}</b><span class="sum-unit only-m">claims</span><span class="sum-sep">·</span><b>{pct}%</b>'
        '<span class="sum-dim"><span class="only-d">false or exaggerated</span><span class="only-m">wrong</span></span>'
        f'</span>{C.CHEV}{C.stack(cnt, "stack stack-static sum-bar")}</summary>'
        f'<div class="sum-body"><div class="sum-block">{C.legend(cnt)}'
        f'<p class="side-note">{plural(total, "claim")} in {plural(sessions, "sitting")} · {wrong} false or exaggerated</p></div>'
        '<div class="sum-block"><h3>Topics</h3><div class="stack stack-static" role="img" aria-label="Topics">'
        + "".join(f'<span style="--c:{tc[i]};flex:{n}" title="{esc(tname(t))}: {n}"></span>' for i, (t, n) in enumerate(tlist))
        + '</div><ul class="legend">'
        + "".join(f'<li style="--c:{tc[i]}"><span class="dot"></span>{esc(tname(t))} <span class="num">{n}</span></li>'
                  for i, (t, n) in enumerate(tlist))
        + '</ul></div></div></details>')


def pay_panel(m=None, open_=False):
    """= facthem.es _salary_panel: the two figures spin like a slot machine (js/profile.js);
    the committees and roles go inside it, as the Congreso roles do on facthem.es."""
    P = C.PAY
    tax = P["gross_month"] - P["net_month"]
    rows = [
        ("Salary (gross)", "Same for every MEP: 38.5% of an EU Court of Justice judge's basic salary",
         C.eur(P["gross_month"], 2), C.eur(P["gross_month"] * 12, 2)),
        ("EU tax and insurance", "Deducted at source; national tax may also apply", "−" + C.eur(tax, 2), "−" + C.eur(tax * 12, 2)),
        ("General expenditure allowance", "Office costs, no receipts required · halved if the MEP misses half the sittings",
         C.eur(P["gea_month"], 2), C.eur(P["gea_month"] * 12, 2)),
        ("Daily subsistence allowance", "Per day signed in at Parliament", f"{C.eur(P['daily'])}/day", "—"),
    ]
    body = "".join(f'<tr><th scope="row">{esc(a)}<small>{esc(b)}</small></th><td>{c}</td><td>{d}</td></tr>' for a, b, c, d in rows)
    note = [f"Official {P['year']} figures. Travel is refunded on receipts; a staff budget of up to "
            f"{C.eur(P['staff_month'])} a month pays their assistants, not them.",
            '<a href="/mep-salary.html">How MEP pay works →</a>',
            f'<a href="{P["source"]}" target="_blank" rel="noopener">Official source ↗</a>']
    if m and m.get("ep_id"):
        note.append(f'<a href="https://www.europarl.europa.eu/meps/en/{m["ep_id"]}" target="_blank" rel="noopener">EP profile ↗</a>')
    roles = (m or {}).get("committees") or []
    def role(r):
        abbr = f'{esc(r["abbr"])} · ' if r["abbr"] and r["abbr"] != r["name"] else ""
        since = f' since {dshort(r["from"])}' if r.get("from") else ""
        return f'<li>{esc(r["role_label"])}, {abbr}{esc(r["name"])}{since}</li>'
    roles_html = (f'<div class="sum-block"><h3>Roles · {len(roles)}</h3><ul class="roles">{"".join(map(role, roles))}</ul></div>'
                  if roles else "")
    total_m, total_y = P["net_month"] + P["gea_month"], (P["net_month"] + P["gea_month"]) * 12
    return (f'<details class="sum sum-sal"{" open" if open_ else ""}><summary><span class="sum-line"><span class="sum-k">Salary</span>'
            f'<b>{C.eur(P["gross_month"])}</b><span class="sum-unit">/month</span><span class="sum-sep">·</span>'
            f'<b>{C.eur(P["gross_month"] * 12)}</b><span class="sum-unit">/year</span></span>{C.CHEV}</summary>'
            '<div class="sum-body"><table class="sal-table"><thead><tr><th scope="col">Item</th>'
            '<th scope="col">Monthly</th><th scope="col">Yearly</th></tr></thead>'
            f'<tbody>{body}</tbody><tfoot><tr><th scope="row">Net pay + allowance</th><td>{C.eur(total_m, 2)}</td>'
            f'<td>{C.eur(total_y, 2)}</td></tr></tfoot></table>'
            f'<p class="side-note">{" ".join(note)}</p>{roles_html}</div></details>')


def profile_page(m):
    """= facthem.es _write_politician_page."""
    g = C.group_of(m["group"])
    claims = m["claims"]
    eu_country, known_group = m["country"] in C.COUNTRIES, m["group"] in C.GROUPS
    abs_url = C.BASE_URL + m["url"]
    total = len(claims)
    falsos = sum(c["v"] == "FALSE" for c in claims)
    if m["is_mep"]:
        title = f"{m['name']} — salary and fact-checked claims | Facthem"
        desc = (f"European Parliament salary of {m['name']} ({g[0]}): monthly salary {C.eur(C.PAY['gross_month'], 2)} "
                f"and yearly salary {C.eur(C.PAY['gross_month'] * 12)}. "
                + (f"{plural(total, 'claim')} fact-checked by Facthem." + (f" {falsos} false." if falsos else "")
                   if total else "Committees and roles."))
        role = f"MEP for {m['country']}" if eu_country else "Member of the European Parliament"
    else:
        title = f"{m['name']}: fact-checked claims in the European Parliament | Facthem"
        desc = f"{plural(total, 'fact-checked claim')} by {m['name']} in European Parliament debates."
        role = "European Commission" if m["commission"] else ""
    meta_bits = [f'<a href="/group/{g[3]}.html">{esc(g[0])}</a>' if known_group else esc(group_label(m)),
                 esc(m["party"]),
                 (f'<a href="/country/{C.country_slug(m["country"])}.html">{esc(role)}</a>' if eu_country and m["is_mep"] else esc(role))]
    meta = " · ".join(b for b in meta_bits if b)
    by_s = defaultdict(list)
    for c in claims:
        by_s[c["sitting"]["id"]].append(c)
    sec = []
    for sid in sorted(by_s, key=lambda k: by_s[k][0]["sitting"]["fecha"], reverse=True):
        s = by_s[sid][0]["sitting"]
        cards = "".join(card_of(c, False, i) for i, c in enumerate(by_s[sid]))
        sec.append(f'<section class="r-group" data-session="{esc(sid)}"><h3><a href="/sitting/{sid}.html">{dlong(s["fecha"])}</a>'
                   f'<span>Plenary · <span class="r-n">{len(by_s[sid])}</span></span></h3><div class="grid">{cards}</div></section>')
    filters_html = ""
    if total > 3:
        vc = Counter(c["v"] for c in claims)
        tc = Counter(c["tema"] or "other" for c in claims)
        vopts = "".join(f'<option value="{v[0]}">{esc(v[2])} ({vc[v[0]]})</option>' for v in C.VERDICTS if vc[v[0]])
        topts = "".join(f'<option value="{esc(t)}">{esc(C.topic_label(t))} ({n})</option>' for t, n in tc.most_common())
        filters_html = ('<div class="quiet-filters" id="p-filters">'
                        f'<label class="select"><span class="sr">Verdict</span><select id="r-v"><option value="">Verdict</option>{vopts}</select></label>'
                        f'<label class="select"><span class="sr">Topic</span><select id="r-t"><option value="">Topic</option>{topts}</select></label>'
                        f'<label class="search">{C.ICON_SEARCH}<input id="r-q" type="search" placeholder="Search" aria-label="Search their claims" /></label></div>')
    claims_html = (f'<section class="p-sec p-claims"><div class="p-sec-head"><h2>Claims</h2>{filters_html}</div>'
                   f'<div id="r-list">{"".join(sec)}</div><p class="empty" id="r-empty" hidden>No claim matches.</p></section>'
                   if claims else
                   '<section class="p-sec p-claims"><p class="side-note">We have not fact-checked any of their claims yet. '
                   'They will appear here when they speak in a plenary sitting we check.</p></section>')
    pay = pay_panel(m) if m["is_mep"] else ('<div class="sum sum-empty"><span class="sum-line"><span class="sum-k">Salary</span>'
                                             '<span class="sum-dim">Not an MEP: no MEP salary.</span></span></div>')
    crumb_country = (f'<a href="/country/{C.country_slug(m["country"])}.html">{esc(m["country"])}</a><span>/</span>' if eu_country else "")
    body = f"""<main class="page page-narrow" id="main">
<nav class="crumbs" aria-label="Breadcrumb"><a href="/meps.html">MEPs</a><span>/</span>{crumb_country}<span>{esc(m['name'])}</span></nav>
<header class="p-head">
<div class="p-pic"><img class="p-photo" src="{m['photo']}" alt="{esc(m['name'])}" width="132" height="164" />{C.share(abs_url, f"{m['name']} ({g[0]}) on Facthem" if m['group'] else f"{m['name']} on Facthem", '<span>Share</span>')}</div>
<div class="p-id"><h1>{esc(m['name'])}</h1>{f'<p class="p-meta">{meta}</p>' if meta else ''}</div>
</header>
<div class="sums">{claims_panel(claims)}{pay}</div>
{claims_html}
</main>"""
    person = {"@type": "Person", "@id": abs_url + "#person", "name": m["name"], "url": abs_url, "description": desc,
              **({"jobTitle": "Member of the European Parliament"} if m["is_mep"] else {}),
              "memberOf": [x for x in ({"@type": "Organization", "name": g[1]} if known_group else None,
                                       {"@type": "PoliticalParty", "name": m["party"]} if m["party"] else None) if x],
              **({"nationality": {"@type": "Country", "name": m["country"]}} if eu_country else {}),
              **({"image": C.BASE_URL + m["photo"]} if m["has_photo"] else {}),
              **({"sameAs": [f"https://www.europarl.europa.eu/meps/en/{m['ep_id']}"]} if m["ep_id"] else {})}
    graph = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage", "@id": abs_url + "#webpage", "url": abs_url, "name": title, "description": desc,
         "isPartOf": {"@type": "WebSite", "name": "Facthem EU", "url": C.BASE_URL}, "about": {"@id": abs_url + "#person"}}, person]}
    bc = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "MEPs", "item": f"{C.BASE_URL}/meps.html"},
        *([{"@type": "ListItem", "position": 2, "name": m["country"], "item": f"{C.BASE_URL}/country/{C.country_slug(m['country'])}.html"}] if eu_country else []),
        {"@type": "ListItem", "position": 3 if eu_country else 2, "name": m["name"]}]}
    doc(f"politician/{m['slug']}.html", body=body, active="meps", scripts=("js/ui.js", "js/profile.js"),
        title=title, description=desc, og_image=C.BASE_URL + m["photo"] if m["has_photo"] else C.DEFAULT_OG_IMAGE,
        jsonld=(graph, bc))


# ── Sittings: data files, rail, session block, home (= facthem.es) ───────────
def sitting_title(s):
    return f"Plenary of {dlong(s['fecha'])}"


def record(c):
    """= facthem.es claim_record (the keys js/home.js reads)."""
    m = c["mep"]
    return {"i": c["id"], "u": c["slug"], "t": c["text"], "v": c["v"], "n": m["name"], "p": group_label(m),
            "f": m["photo"], "tm": c["tema"], "g": c["geo"], "x": ""}


def sitting_index(sittings):
    out = []
    for s in sittings:
        d = Counter(c["v"] for c in s["claims"])
        out.append({"id": s["id"], "fecha": s["fecha"], "tipo": "PL", "organo": "", "leg": "10th",
                    "title": sitting_title(s), "pdf": s["cre"], "n": len(s["claims"]), "d": dict(d)})
    return out


def write_sitting_data(sittings):
    d = OUT / "assets" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    for s in sittings:
        (d / f"{s['id']}.json").write_text(json.dumps([record(c) for c in s["claims"]], ensure_ascii=False, separators=(",", ":")))
    (d / "index.json").write_text(json.dumps(sitting_index(sittings), ensure_ascii=False, separators=(",", ":")))


def rail(sittings, current=None):
    lis = []
    for s in sittings:
        cur = ' aria-current="page"' if s["id"] == current else ""
        d = s["fecha"]
        lis.append(f'<li><a href="/sitting/{s["id"]}.html" data-s="{esc(s["id"])}"{cur}><span class="r-type">Plenary · Parliament</span>'
                   f'<span class="r-date"><span class="r-day">{int(d[8:10])}</span><span class="r-mon">{MONTHS[int(d[5:7])]} {d[:4]}</span></span>'
                   f'<span class="r-org">Plenary sitting</span>{C.stack(C.counts(c["v"] for c in s["claims"]), "mini-stack")}'
                   f'<span class="r-n">{plural(len(s["claims"]), "claim")}</span></a></li>')
    return f'<ol class="rail" id="rail">{"".join(lis)}</ol>'


SEL_CHEV = ('<svg viewBox="0 0 24 24" width="12" height="12" aria-hidden="true"><path d="m6 9 6 6 6-6" fill="none" '
            'stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/></svg>')


def session_block(s):
    """= facthem.es render_session_block: js/home.js fills the same ids."""
    cs = s["claims"]
    cnt = C.counts(c["v"] for c in cs)
    url = f"{C.BASE_URL}/sitting/{s['id']}.html"
    title = sitting_title(s)
    stack = "".join(
        f'<button type="button" class="{"hatch" if k in C.HATCH else ""}" style="--c:{col};--w:{cnt.get(k, 0)}" '
        f'data-v="{k}" aria-label="{esc(lg)}" title="{esc(lg)}: {cnt.get(k, 0)}"{"" if cnt.get(k) else " hidden"}></button>'
        for k, _s, lg, _i, col in C.VERDICTS)
    msel = lambda id_, label, aria: (f'<div class="msel" id="{id_}"><button type="button" class="msel-btn" aria-haspopup="true" aria-expanded="false">'  # noqa: E731
                                     f'<span class="msel-label">{label}</span><span class="msel-n" hidden></span>{SEL_CHEV}</button>'
                                     f'<div class="msel-pop" role="group" aria-label="{aria}" hidden></div></div>')
    actions = (f'<a class="btn btn-ghost btn-sm" href="{esc(s["cre"])}" target="_blank" rel="noopener">Verbatim report ↗</a>'
               + C.share(url, f"{title}: {len(cs)} claims fact-checked on Facthem", "<span>Share</span>"))
    cards = "".join(card_of(c, True, i) for i, c in enumerate(cs))
    return f"""<section class="session" id="session" aria-labelledby="session-title" data-ids="{esc(s['id'])}">
<header class="session-head"><div><p class="eyebrow" id="s-eyebrow">European Parliament · 10th term</p>
<h2 id="session-title">{esc(title)}</h2></div>
<div class="session-actions" id="s-actions">{actions}</div></header>
<div class="panel" id="panel">
<div class="panel-toggle-row"><button type="button" class="filters-toggle" id="filters-toggle" aria-expanded="false" aria-controls="panel-controls"><svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><path d="M4 6h16M8 12h12M12 18h8"/></svg>Filters<span class="ft-badge" id="ft-badge" hidden></span><svg class="chev" viewBox="0 0 24 24" width="12" height="12" aria-hidden="true"><path d="m6 9 6 6 6-6" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/></svg></button><span class="ft-count" id="ft-count"><strong>{len(cs)}</strong> claims</span></div>
<div class="panel-controls" id="panel-controls">
{msel("f-res", "Verdict", "Filter by verdict")}
{msel("f-tema", "Topic", "Filter by topic")}
{msel("f-party", "Group", "Filter by political group")}
<label class="search">{C.ICON_SEARCH}<input id="f-q" type="search" placeholder="Search" aria-label="Search this sitting" /></label>
<button type="button" class="link-btn" id="f-clear" hidden>Clear</button>
<p class="panel-count" id="count-line" aria-live="polite"><strong>{len(cs)}</strong> claims</p>
</div>
<div class="stack" id="x-stack" role="img">{stack}</div>
{C.legend(cnt).replace('<ul class="legend">', '<ul class="legend" id="x-legend">', 1)}
</div>
<div class="grid" id="grid">{cards}</div>
</section>"""


def sittings_json(sittings):
    return json.dumps(sitting_index(sittings), ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


CAL_ICON = ('<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2">'
            '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/></svg>')


def home(sittings, meps, n_claims_total):
    """= facthem.es templates/index.html: hero with mist, rail + calendar, latest sitting."""
    latest = sittings[0]
    active = [m for m in meps if m["active"] and m["is_mep"]]
    hero = (
        '<section class="hero" aria-labelledby="hero-title"><div class="hero-art" aria-hidden="true">'
        '<img src="/assets/portada.webp" alt="" fetchpriority="high" /></div><div class="hero-inner">'
        '<p class="eyebrow">Parliamentary fact-checker</p><h1 id="hero-title" class="logo">Facthem EU</h1>'
        '<p class="hero-sub">Fact-checks and salaries of the European Parliament.<br><strong>Truly neutral.</strong></p>'
        '<div class="hero-ctas"><a class="btn btn-primary" href="#session">See the latest sitting <span aria-hidden="true">→</span></a>'
        '<a class="btn btn-ghost" href="/methodology.html">How we check</a></div>'
        f'<dl class="hero-stats"><div><dt>Claims checked</dt><dd data-count="{n_claims_total}">{n_claims_total:,}</dd></div>'
        f'<div><dt>Sittings</dt><dd data-count="{len(sittings)}">{len(sittings)}</dd></div>'
        f'<div><dt>MEPs</dt><dd data-count="{len(active)}">{len(active)}</dd></div></dl></div></section>')
    body = (f'{hero}<main id="main"><section class="rail-wrap" aria-label="Sittings"><div class="rail-head">'
            '<h2 class="section-label">Recent sittings</h2><div class="rail-nav">'
            '<button type="button" class="icon-btn" data-rail="-1" aria-label="Earlier">←</button>'
            '<button type="button" class="icon-btn" data-rail="1" aria-label="Later">→</button>'
            f'<button type="button" class="btn btn-ghost btn-sm cal-btn" id="cal-btn" aria-expanded="false" aria-controls="cal">{CAL_ICON}Calendar</button>'
            '<div class="cal" id="cal" hidden></div></div></div>'
            f'{rail(sittings, latest["id"])}</section>{session_block(latest)}</main>'
            f'<script type="application/json" id="sessions-index">{sittings_json(sittings)}</script>')
    site = {"@context": "https://schema.org", "@type": "WebSite", "name": "Facthem EU", "url": C.BASE_URL,
            "inLanguage": "en", "description": "Fact-checks of what Members of the European Parliament say, and what they earn.",
            "potentialAction": {"@type": "SearchAction", "target": C.BASE_URL + "/meps.html?q={q}", "query-input": "required name=q"},
            "publisher": {"@type": "Organization", "name": "Facthem EU", "url": C.BASE_URL, "logo": C.BASE_URL + "/assets/android-chrome-512x512.png",
                          "sameAs": ["https://x.com/facthem_eu", "https://www.tiktok.com/@facthem_eu", "https://www.youtube.com/@facthem_eu"]}}
    doc("index.html", body=body, active="sittings", body_class="home", scripts=("js/ui.js", "js/home.js", "js/mist.js"),
        extra=f"<script>{C.REDIRECT_JS}</script><link rel=\"preload\" as=\"image\" href=\"/assets/portada.webp\" fetchpriority=\"high\" />",
        title="Facthem EU — salaries and fact-checks of European Parliament politicians",
        description=("Fact-checked claims and public salaries of European Parliament politicians: monthly salary, "
                     "yearly salary and allowances of MEPs."), jsonld=(site,))


def sitting_page(s, sittings):
    """= facthem.es generate_session_pages."""
    i = sittings.index(s)
    newer, older = (sittings[i - 1] if i > 0 else None), (sittings[i + 1] if i + 1 < len(sittings) else None)
    nav = ('<nav class="s-nav" aria-label="Other sittings">'
           + (f'<a class="btn btn-ghost btn-sm" href="/sitting/{older["id"]}.html" rel="prev">← {esc(sitting_title(older))}</a>' if older else "<span></span>")
           + (f'<a class="btn btn-ghost btn-sm" href="/sitting/{newer["id"]}.html" rel="next">{esc(sitting_title(newer))} →</a>' if newer else "<span></span>")
           + "</nav>")
    title_s = sitting_title(s)
    cnt = Counter(c["v"] for c in s["claims"])
    bits = [f"{cnt[v[0]]} {v[2].lower()}" for v in C.VERDICTS if cnt[v[0]]]
    body = (f'<main id="main"><nav class="crumbs" aria-label="Breadcrumb"><a href="/">Sittings</a><span>/</span>'
            f'<span>{esc(title_s)}</span></nav>{session_block(s)}{nav}</main>'
            f'<script type="application/json" id="sessions-index">{sittings_json(sittings)}</script>')
    url = f"{C.BASE_URL}/sitting/{s['id']}.html"
    title = f"European Parliament plenary of {dlong(s['fecha'])}: {plural(len(s['claims']), 'claim')} fact-checked | Facthem"
    desc = f"Fact-check of the {len(s['claims'])} claims made in the European Parliament plenary of {dlong(s['fecha'])}: {', '.join(bits)}. Each with its sources."
    ld = [{"@context": "https://schema.org", "@type": "CollectionPage", "url": url, "name": title, "description": desc,
           "datePublished": s["fecha"], "inLanguage": "en", "isPartOf": {"@type": "WebSite", "name": "Facthem EU", "url": C.BASE_URL},
           "mainEntity": {"@type": "ItemList", "numberOfItems": len(s["claims"]), "itemListElement": [
               {"@type": "ListItem", "position": j + 1, "url": C.BASE_URL + c["url"], "name": BC._truncate_words(c["text"], 110)}
               for j, c in enumerate(s["claims"])]}},
          {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": "Sittings", "item": f"{C.BASE_URL}/"},
              {"@type": "ListItem", "position": 2, "name": title_s}]}]
    doc(f"sitting/{s['id']}.html", body=body, active="sittings", body_class="sesion-page", scripts=("js/ui.js", "js/home.js"),
        title=title, description=desc, jsonld=ld)


def person_li(m, i=0):
    """= facthem.es directory item (+ data-c: the country filter)."""
    g = C.group_of(m["group"])
    k = len(m["claims"])
    q = BC.slugify_politician(f"{m['name']} {m['party']} {g[0]} {m['country']}").replace("-", " ")
    meta = " · ".join(esc(x) for x in (group_label(m), (C.flag(m["country"]) + " " + m["country"]) if m["country"] else "") if x)
    stats = (f'<span class="person-k">{plural(k, "claim")}</span>' if k else "") + \
        (f'<span class="person-sal">{C.eur(C.PAY["gross_month"])}/month</span>' if m["is_mep"] else "")
    return (f'<li><a class="person" href="{m["url"]}" data-o="{esc(m["sort"])}" data-p="{esc(group_label(m) or "Other")}" '
            f'data-c="{esc(m["country"])}" data-k="{k}" data-q="{esc(q)}"><img src="{m["photo"]}" alt="" loading="lazy" width="44" height="44" />'
            f'<span class="person-txt"><span class="person-name">{esc(m["name"])}</span><span class="person-meta"><span class="pdot" '
            f'style="--pc:{g[2]}"></span>{meta}</span></span><span class="person-stats">{stats}</span></a></li>')


def vip(m, i=0):
    g = C.group_of(m["group"])
    lazy = ' loading="lazy"' if i >= 4 else ""
    k = len(m["claims"])
    return (f'<li><a class="vip" href="{m["url"]}"><img src="{m["photo"]}" alt="" width="88" height="88"{lazy} />'
            f'<span class="vip-name">{esc(m["name"])}</span><span class="vip-meta"><span class="pdot" style="--pc:{g[2]}"></span>'
            f'{esc(g[0])} · {C.flag(m["country"])} {esc(m["country"])}</span>'
            f'<span class="vip-stats"><span>{plural(k, "claim")}</span><span>{C.eur(C.PAY["gross_month"])}/month</span></span></a></li>')


def directory(meps):
    """= facthem.es generate_directory: the most-checked MEP of each group up top; the full
    list (prerendered, A–Z) shows when the reader searches, filters or reorders."""
    active = sorted([m for m in meps if m["active"] and m["is_mep"]], key=lambda m: m["sort"])
    tops = []
    for code in C.GROUPS:
        best = max((m for m in active if m["group"] == code), key=lambda m: (len(m["claims"]), m["name"]), default=None)
        if best and best["claims"]:
            tops.append(best)
    tops.sort(key=lambda m: -len(m["claims"]))
    cg = Counter(group_label(m) for m in active)
    cc = Counter(m["country"] for m in active)
    gopts = "".join(f'<option value="{esc(k)}">{esc(k)} ({n})</option>' for k, n in cg.most_common())
    copts = "".join(f'<option value="{esc(k)}">{C.flag(k)} {esc(k)} ({cc[k]})</option>' for k in sorted(cc) if k)
    body = f"""<main class="page" id="main">
<header class="page-head"><h1>MEPs</h1>
<p class="muted">The {len(active)} Members of the European Parliament: their fact-checked claims and their pay.</p></header>
<div class="dir-bar">
<label class="search search-lg">{C.ICON_SEARCH.replace('width="14" height="14"', 'width="16" height="16"')}<span class="sr">Search MEPs</span>
<input id="d-q" type="search" placeholder="Search a name, a party, a group or a country" autocomplete="off" /></label>
<div class="quiet-filters">
<label class="select"><span class="sr">Group</span><select id="d-p"><option value="">Group</option>{gopts}</select></label>
<label class="select"><span class="sr">Country</span><select id="d-c"><option value="">Country</option>{copts}</select></label>
<label class="select"><span class="sr">Order</span><select id="d-o"><option value="az">A–Z</option><option value="k">Most claims</option></select></label>
</div>
<p class="panel-count" id="d-n" aria-live="polite"><strong>{len(active)}</strong> MEPs</p>
</div>
<section class="dir-top" id="dir-top" aria-labelledby="dir-top-h"><h2 id="dir-top-h" class="dir-top-h">The most fact-checked in each group</h2>
<ul class="vips">{''.join(vip(m, i) for i, m in enumerate(tops))}</ul>
<p class="dir-more"><button type="button" class="btn btn-ghost" id="d-more">Search to show more <span class="muted">· {len(active)} MEPs</span></button></p></section>
<ul class="dir" id="dir" hidden>{''.join(person_li(m, i) for i, m in enumerate(active))}</ul>
<noscript><style>#dir[hidden] {{ display: grid !important; }} .dir-more {{ display: none; }}</style></noscript>
<p class="empty" id="d-empty" hidden>No MEP matches the search.</p>
</main>"""
    url = f"{C.BASE_URL}/meps.html"
    title = "All 720 MEPs: fact-checked claims and salaries | Facthem"
    desc = (f"The {len(active)} Members of the European Parliament by country and political group: their fact-checked "
            "claims in plenary and their pay, monthly and yearly.")
    ld = [{"@context": "https://schema.org", "@type": "CollectionPage", "url": url, "name": title, "description": desc,
           "isPartOf": {"@type": "WebSite", "name": "Facthem EU", "url": C.BASE_URL},
           "mainEntity": {"@type": "ItemList", "numberOfItems": len(active), "itemListElement": [
               {"@type": "ListItem", "position": i + 1, "url": C.BASE_URL + m["url"], "name": m["name"]} for i, m in enumerate(active)]}},
          {"@context": "https://schema.org", "@type": "Dataset", "name": "Salaries of Members of the European Parliament",
           "description": "Monthly and yearly salary, allowances and committee roles of the Members of the European Parliament.",
           "url": url, "inLanguage": "en", "keywords": ["MEP salary", "MEP pay", "European Parliament salaries", "MEP allowances"],
           "publisher": {"@type": "Organization", "name": "Facthem EU", "url": C.BASE_URL},
           "variableMeasured": ["monthly salary", "yearly salary", "general expenditure allowance", "daily allowance"]}]
    doc("meps.html", body=body, active="meps", scripts=("js/ui.js", "js/directory.js"), title=title, description=desc, jsonld=ld)


def hub_page(kind, key, meps, sittings):
    """kind: 'country' or 'group'."""
    if kind == "country":
        mm = [m for m in meps if m["country"] == key and m["active"] and not m["commission"]]
        name, slug = key, C.country_slug(key)
        seats = C.COUNTRIES[key][1]
        h1 = f"{C.flag(key)} {key}'s MEPs"
        lede = (f"{key} elects {seats} of the 720 Members of the European Parliament. Here is who they are, which group they sit in, "
                f"what they earn and how their claims in plenary hold up.")
        title = f"{key}'s {seats} MEPs: who they are, what they earn, what they said | Facthem"
        crumb = ("Countries", "/countries.html")
    else:
        g = C.GROUPS[key]
        mm = [m for m in meps if m["group"] == key and m["active"]]
        name, slug = g[0], g[3]
        h1 = f'<span class="pdot pdot-lg" style="--pc:{g[2]}"></span>{esc(g[1])} ({esc(g[0])})'
        lede = (f"The {g[1]} has {len(mm)} MEPs from {len({m['country'] for m in mm})} countries. "
                "Their fact-checked claims in plenary, member by member.")
        title = f"{g[0]} group in the European Parliament: {len(mm)} MEPs and their fact-checked claims | Facthem"
        crumb = ("MEPs", "/meps.html")
    mm.sort(key=lambda m: m["sort"])
    claims = sorted((c for m in mm for c in m["claims"]), key=lambda c: c["sitting"]["fecha"], reverse=True)
    # breakdown: groups within a country, countries within a group
    if kind == "country":
        parts = Counter(m["group"] for m in mm)
        bar = "".join(f'<span style="--c:{C.group_of(k)[2]};flex:{n}" title="{esc(C.group_of(k)[0])}: {n}"></span>' for k, n in parts.most_common())
        def glabel(k):
            g = C.group_of(k)
            return f'<a href="/group/{g[3]}.html">{esc(g[0])}</a>' if k in C.GROUPS else esc(g[0])
        leg = "".join(f'<li style="--c:{C.group_of(k)[2]}"><span class="dot"></span>{glabel(k)} <span class="num">{n}</span></li>'
                      for k, n in parts.most_common())
        split_h = "Seats by political group"
    else:
        parts = Counter(m["country"] for m in mm)
        bar = "".join(f'<span style="--c:#c9a64e;flex:{n}" title="{esc(k)}: {n}"></span>' for k, n in parts.most_common())
        leg = "".join(f'<li><a href="/country/{C.country_slug(k)}.html">{C.flag(k)} {esc(k)}</a> <span class="num">{n}</span></li>' for k, n in parts.most_common())
        split_h = "Members by country"
    nav, bc = C.crumbs(crumb, (name, None))
    stats = (f'<dl class="hub-stats"><div><dt>MEPs</dt><dd>{len(mm)}</dd></div><div><dt>Claims checked</dt><dd>{len(claims)}</dd></div>'
             f'<div><dt>False or exaggerated</dt><dd>{bad_share(claims)}%</dd></div><div><dt>MEP pay</dt><dd>{C.eur(C.PAY["gross_month"])}<small>/month gross</small></dd></div></dl>')
    body = (f'<main class="page" id="main">{nav}<header class="page-head"><h1>{h1 if kind == "group" else esc(h1)}</h1><p class="muted hub-lede">{esc(lede)}</p></header>'
            f'{stats}<section class="p-sec"><h2>{split_h}</h2><div class="stack stack-static hub-split" role="img" aria-label="{split_h}">{bar}</div><ul class="legend">{leg}</ul></section>'
            f'<section class="p-sec"><h2>Members · {len(mm)}</h2><ul class="dir">{"".join(person_li(m, i) for i, m in enumerate(mm))}</ul></section>'
            f'{claims_block(claims[:60], title="Latest fact-checked claims", groups=kind == "country", countries=kind == "group")}</main>')
    il = {"@context": "https://schema.org", "@type": "ItemList", "name": title.split(" | ")[0], "numberOfItems": len(mm),
          "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": C.BASE_URL + m["url"], "name": m["name"]} for i, m in enumerate(mm)]}
    doc(f"{kind}/{slug}.html", body=body, active="countries" if kind == "country" else "meps", scripts=("js/ui.js", "js/filters.js"),
        title=title, description=lede[:300], jsonld=(il, bc))


def countries_page(meps):
    cards = []
    for name, (iso, seats) in sorted(C.COUNTRIES.items()):
        mm = [m for m in meps if m["country"] == name and m["active"] and not m["commission"]]
        claims = [c for m in mm for c in m["claims"]]
        cnt = C.counts(c["v"] for c in claims)
        cards.append(f'<li><a class="ctry" href="/country/{C.country_slug(name)}.html"><span class="ctry-flag" aria-hidden="true">{C.flag(name)}</span>'
                     f'<span class="ctry-name">{esc(name)}</span><span class="ctry-meta">{seats} MEPs · {plural(len(claims), "claim")}</span>'
                     f'{C.stack(cnt, "mini-stack") if claims else "<span class=mini-stack></span>"}</a></li>')
    nav, bc = C.crumbs(("Countries", None))
    body = (f'<main class="page" id="main"><header class="page-head"><h1>MEPs by country</h1>'
            f'<p class="muted">27 member states, 720 seats. Pick a country to see its MEPs, their groups and their fact-checked claims.</p></header>'
            f'<ul class="ctry-grid">{"".join(cards)}</ul></main>')
    doc("countries.html", body=body, active="countries", title="MEPs by country: all 27 EU member states | Facthem",
        description="Who represents each EU country in the European Parliament: MEPs, political groups, pay and fact-checked claims.", jsonld=(bc,))


def salary_page():
    P = C.PAY
    faq = [
        ("How much does an MEP earn in 2026?",
         f"An MEP's salary is {C.eur(P['gross_month'], 2)} a month before tax ({C.eur(P['gross_month'] * 12)} a year). "
         f"After EU tax and insurance it is {C.eur(P['net_month'], 2)} a month. It is the same for every MEP, whatever their country."),
        ("Is the salary the same in every country?",
         "Yes. Since 2009 all MEPs are paid from the EU budget at the same rate: 38.5% of the basic salary of a judge at the EU Court of Justice. "
         "Some member states also levy national income tax on it."),
        ("What allowances do MEPs get?",
         f"A general expenditure allowance of {C.eur(P['gea_month'])} a month for office costs, {C.eur(P['daily'])} for each day they sign in at "
         f"Parliament, travel refunds on receipts, and a staff budget of up to {C.eur(P['staff_month'])} a month that pays their assistants, not them."),
        ("Do MEPs have to justify the general expenditure allowance?",
         "No receipts are required. The allowance is halved for MEPs who, without justification, miss half the plenary sittings in a year."),
        ("Do MEPs get a pension?",
         "Yes, from age 63: 3.5% of the salary for each full year in office, capped at 70%."),
    ]
    faq_html = "".join(f'<details class="faq"><summary>{esc(q)}</summary><p>{esc(a)}</p></details>' for q, a in faq)
    ld = {"@context": "https://schema.org", "@type": "FAQPage",
          "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]}
    nav, bc = C.crumbs(("MEPs", "/meps.html"), ("MEP salary", None))
    body = (f'<main class="page page-narrow" id="main">{nav}<header class="page-head"><h1>How much does an MEP earn in {P["year"]}?</h1>'
            f'<p class="muted hub-lede">{C.eur(P["gross_month"], 2)} a month gross, the same for all 720 MEPs. '
            'Here is the full package, line by line, from the European Parliament\'s own figures.</p></header>'
            f'<div class="sums sums-1">{pay_panel(open_=True)}</div>'
            f'<section class="p-sec"><h2>Questions</h2>{faq_html}</section>'
            '<section class="p-sec"><h2>Compare</h2><p>A Spanish member of the Congreso earns from €3,367 a month in base salary, plus '
            'complements and allowances: <a href="https://facthem.es/representantes.html" hreflang="es">see every Spanish deputy\'s pay on facthem.es</a>.</p></section>'
            f'<p class="side-note">Source: <a href="{P["source"]}" target="_blank" rel="noopener">European Parliament, About rules for Members</a>. Figures for {P["year"]}.</p></main>')
    doc("mep-salary.html", body=body, active="meps", title=f"MEP salary {P['year']}: how much MEPs earn, allowances and pension | Facthem",
        description=f"An MEP earns {C.eur(P['gross_month'], 2)} a month gross ({C.eur(P['net_month'], 2)} net) in {P['year']}, plus a {C.eur(P['gea_month'])} expense allowance. The full package explained.",
        jsonld=(ld, bc))



def doc_page(rel, src_name, cls, h1, title, description, active=""):
    """= facthem.es text pages (metodologia/acerca/aviso/blog): table of contents + article,
    js/doc.js marks the section being read. The text is content/<src_name>, unchanged."""
    src = (REPO / "content" / src_name).read_text(encoding="utf-8")
    body = _inner(src, cls)
    meta = re.search(r'<p class="(?:legal-meta|blog-subtitle)">(.*?)</p>', body, re.S)
    body = re.sub(r'<h1>.*?</h1>|<p class="(?:legal-meta|blog-subtitle)">.*?</p>', "", body, count=2, flags=re.S)
    toc, seen = [], set()
    def h2(m):
        t = re.sub(r"<.*?>", "", m.group(1)).strip()
        slug = re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:60] or "section"
        while slug in seen:
            slug += "-2"
        seen.add(slug)
        toc.append(f'<li><a href="#{slug}">{esc(t)}</a></li>')
        return f'<h2 id="{slug}">{m.group(1)}</h2>'
    body = re.sub(r"<h2>(.*?)</h2>", h2, body, flags=re.S)
    aside = (f'<aside class="doc-toc" aria-label="On this page"><p class="toc-label">On this page</p><ol>{"".join(toc)}</ol></aside>'
             if toc else "")
    html_ = (f'<main class="page doc" id="main">{aside}<article class="doc-body"><h1>{esc(h1)}</h1>'
             f'{f"<p class=doc-meta>{esc(meta.group(1).strip())}</p>" if meta else ""}{body}</article></main>')
    doc(rel, body=html_, active=active, scripts=("js/ui.js", "js/doc.js"), title=title, description=description)


def methodology_page():
    doc_page("methodology.html", "methodology.html", "legal-page", "Methodology",
             "Methodology: how Facthem fact-checks the European Parliament | Facthem",
             "How Facthem EU extracts and verifies MEPs' claims: sources, verdict definitions, confidence scores and limitations.",
             active="methodology")


def statistics_page(claims, meps, dash):
    """= facthem.es generate_stats_page: the dashboard prerendered by js/stats.js under Node
    (the function the browser uses), with the stats JSON embedded for the no-Node case."""
    last = max(c["sitting"]["fecha"] for c in claims)
    people = {m["name"]: m["url"] for m in meps}
    stats = {**dash, **stats_last_month(claims, last)}
    inner = ""
    try:
        inner = subprocess.run(
            ["node", "-e", "const {renderStats}=require(process.argv[1]);let d='';"
             "process.stdin.on('data',c=>d+=c).on('end',()=>{const x=JSON.parse(d);process.stdout.write(renderStats(x.s,x.p))})",
             str(OUT / "js" / "stats.js")],
            input=json.dumps({"s": stats, "p": people}), capture_output=True, text=True, check=True, timeout=60).stdout
    except Exception as e:  # noqa: BLE001
        print(f"  ! statistics not prerendered ({e}); the browser renders them")
    data = json.dumps(stats, ensure_ascii=False).replace("</", "<\\/")
    body = (f'<main class="page" id="main"><div id="stats">{inner}</div></main>'
            f'<script type="application/json" id="stats-data">{data}</script>')
    n = dash.get("total_claims") or len(claims)
    doc("statistics.html", body=body, active="statistics", scripts=("js/ui.js", "js/stats.js"),
        title="Statistics of the European Parliament fact-checks | Facthem",
        description=(f"{n:,} claims fact-checked in {dash.get('total_sessions') or len({c['sitting']['id'] for c in claims})} "
                     "European Parliament sittings: which group and which politician pile up the most falsehoods, "
                     "exaggerations and half-truths, by topic and by sitting."))

def _inner(src, cls):
    """Content of the old page's <div class="{cls}"> up to the footer, minus its chrome."""
    body = src[src.index(f'<div class="{cls}">') + len(f'<div class="{cls}">'):src.index('<footer')]
    body = body[:body.rindex("</div>")]
    body = re.sub(r'<div class="(legal|blog)-divider"></div>', "", body)
    body = body.replace('class="donate-btn"', 'class="btn btn-ghost btn-sm"')   # = facthem.es support buttons
    return body.replace('aria-label="Contact address"></a>', 'data-u="contact" data-d="facthem.es">contact</a>')


def text_pages():
    doc_page("about.html", "about.html", "legal-page", "About", "About | Facthem",
             "Who is behind Facthem EU, why it exists and how it is funded.")
    doc_page("legal.html", "legal.html", "legal-page", "Legal notice and disclaimer", "Legal notice | Facthem",
             "Legal notice, disclaimer and privacy information for Facthem EU.")
    doc_page("blog.html", "blog.html", "blog-page", "Blog", "Blog | Facthem", "Updates and improvements to Facthem EU.")


def archive_pages(claims, meps):
    """= facthem.es generate_archive: plain A–Z link lists (noindex, follow), same file names
    as build_claims.generate_archive (archive.html = first letter)."""
    by_mep = defaultdict(list)
    for c in claims:
        by_mep[c["mep"]["id"]].append(c)
    people = {m["id"]: m for m in meps}
    buckets = defaultdict(list)
    for pid in by_mep:
        buckets[BC._archive_bucket_of(people[pid]["name"])].append(people[pid])
    active = [L for L in BC.ARCHIVE_BUCKETS if L in buckets]
    file_for = {L: ("archive.html" if i == 0 else BC._archive_bucket_file(L)) for i, L in enumerate(active)}
    def nav(L):
        return ('<nav class="archive-nav" aria-label="Alphabetical index">' + "".join(
            (f'<a class="archive-letter{" archive-letter--current" if X == L else ""}" href="/{file_for[X]}">{X}</a>')
            if X in file_for else f'<span class="archive-letter archive-letter--empty">{X}</span>'
            for X in BC.ARCHIVE_BUCKETS) + "</nav>")
    for L in active:
        rows = []
        for m in sorted(buckets[L], key=lambda m: m["name"].casefold()):
            rows.append(f'  <h2><a href="{m["url"]}">{esc(m["name"])}</a></h2>\n  <ul>')
            rows += [f'    <li><a href="{c["url"]}">{esc(c["text"][:120])}</a></li>' for c in by_mep[m["id"]]]
            rows.append("  </ul>")
        n = len(buckets[L])
        caption = f"Speakers whose name starts with “{L}” · {n} {'person' if n == 1 else 'people'}"
        body = (f'<main class="page archive-page" id="main"><header class="page-head"><h1>All claims</h1>'
                f'<p class="muted">{esc(caption)}</p></header>{nav(L)}\n' + "\n".join(rows) + f"\n{nav(L)}</main>")
        write(file_for[L], C.page(body=body, canonical=f"{C.BASE_URL}/{file_for[L]}", robots="noindex, follow",
                                  title=f"All claims — {L} | Facthem", description=f"Archive of claims fact-checked by Facthem. {caption}."))
        SITEMAP.remove(file_for[L])   # noindex: kept out of the sitemap, as on facthem.es


NF_HINT = ("<script>(function(){var m=location.pathname.match(/^\\/politician\\/([a-z0-9-]+)\\.html$/);if(!m)return;"
           "var w=m[1].split('-').filter(function(x){return x.length>2}).slice(0,3).join(' ');var el=document.getElementById('nf-hint');"
           "var a=document.createElement('a');a.href='/meps.html?q='+encodeURIComponent(w);a.textContent='Search “'+w+'” in MEPs';"
           "el.appendChild(a);el.hidden=false})();</script>")


def not_found_page():
    """= facthem.es 404.html (a missing profile URL offers a directory search for the name)."""
    body = ('<main class="page page-narrow nf" id="main"><p class="eyebrow-plain">Error 404</p><h1>This page does not exist</h1>'
            '<p class="muted">The link may be mistyped, or the page may have moved. Claims and profiles always keep their address.</p>'
            '<p class="nf-hint" id="nf-hint" hidden></p><div class="nf-actions">'
            '<a class="btn btn-primary" href="/">See the sittings <span aria-hidden="true">→</span></a>'
            '<a class="btn btn-ghost" href="/meps.html">Find an MEP</a>'
            '<a class="btn btn-ghost" href="/archive.html">All claims</a></div></main>' + NF_HINT)
    (OUT / "404.html").write_text(C.page(body=body, title="Page not found | Facthem", description="Page not found.",
                                         canonical=C.BASE_URL + "/404.html", robots="noindex"), encoding="utf-8")


def placeholder(rel, title, active, text):
    body = (f'<main class="page page-narrow" id="main"><header class="page-head"><h1>{esc(title)}</h1>'
            f'<p class="muted">{esc(text)}</p></header></main>')
    doc(rel, body=body, active=active, title=f"{title} | Facthem", description=text, robots="noindex")


def seo_files():
    """sitemap.xml is an index of the same child sitemaps the previous site published
    (claims, politicians, static) plus one for the new hubs, so Search Console keeps them."""
    def urlset(name, rels):
        urls = "".join(f"<url><loc>{C.BASE_URL}/{'' if r == 'index.html' else r}</loc><lastmod>{LASTMOD.get(r, TODAY)}</lastmod></url>"
                       for r in rels)
        (OUT / name).write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')
        return name
    parts = {"sitemap-claims.xml": [], "sitemap-politicians.xml": [], "sitemap-hubs.xml": [], "sitemap-static.xml": []}
    for r in SITEMAP:
        key = ("sitemap-claims.xml" if r.startswith("claim/") else "sitemap-politicians.xml" if r.startswith("politician/")
               else "sitemap-hubs.xml" if r.startswith(("country/", "group/", "sitting/")) else "sitemap-static.xml")
        parts[key].append(r)
    names = [urlset(k, v) for k, v in parts.items() if v]
    idx = "".join(f"<sitemap><loc>{C.BASE_URL}/{n}</loc><lastmod>{TODAY}</lastmod></sitemap>" for n in names)
    (OUT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                     f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{idx}</sitemapindex>\n')
    (OUT / "robots.txt").write_text("User-agent: *\nAllow: /\n\n# AI crawlers are welcome\nUser-agent: GPTBot\nAllow: /\n"
                                    "User-agent: ClaudeBot\nAllow: /\nUser-agent: PerplexityBot\nAllow: /\nUser-agent: Google-Extended\nAllow: /\n\n"
                                    f"Sitemap: {C.BASE_URL}/sitemap.xml\n")
    (OUT / "llms.txt").write_text(
        "# Facthem EU\n\n> Independent fact-checker of the European Parliament. Every verifiable claim MEPs make in plenary is "
        "checked against official data and sources, with a verdict (Confirmed, Confirmed with nuance, Overestimated, Underestimated, "
        "False, Unverifiable), a confidence score and the sources used. Verifications are produced by an automated AI process.\n\n"
        "## Pages\n- [Latest sitting](https://facthem.eu/): claims from the most recent plenary\n"
        "- [MEPs](https://facthem.eu/meps.html): all 720 MEPs with pay, committees and claims\n"
        "- [Countries](https://facthem.eu/countries.html): MEPs per member state\n"
        "- [MEP salary](https://facthem.eu/mep-salary.html): MEP pay and allowances, official figures\n"
        "- [Methodology](https://facthem.eu/methodology.html)\n- [Full methodology, plain text](https://facthem.eu/llms-full.txt)\n- [Sitemap](https://facthem.eu/sitemap.xml)\n")
    # = facthem.es llms-full.txt: the methodology and the verdict definitions in plain text
    src = _inner((REPO / "content" / "methodology.html").read_text(encoding="utf-8"), "legal-page")
    txt = re.sub(r"<h2>(.*?)</h2>", lambda m: "\n## " + re.sub(r"<.*?>", "", m.group(1)).strip() + "\n", src, flags=re.S)
    txt = re.sub(r"</(p|li|tr|h3)>", "\n", txt)
    txt = html.unescape(re.sub(r"<[^>]+>", " ", txt))
    txt = "\n".join(" ".join(l.split()) for l in txt.splitlines())
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    verdicts = "\n".join(f"- {v[2]}: {C.VERDICT_WHAT[v[0]]}" for v in C.VERDICTS)
    (OUT / "llms-full.txt").write_text(f"# Facthem EU: methodology\n\n## Verdicts\n{verdicts}\n\n{txt}\n", encoding="utf-8")


# ── Assets ────────────────────────────────────────────────────────────────────
# css/site.css, js/ui.js, js/doc.js and assets/fonts are vendored from facthem.es
# (fact_them_fr, redesign 2026; ui.js with its strings in English). css/eu.css is the
# EU skin. Only what the new pages use is published.
ASSETS = ["css/site.css", "css/eu.css", "js/ui.js", "js/filters.js", "js/directory.js", "js/stats.js", "js/doc.js",
          "js/home.js", "js/claim.js", "js/profile.js", "js/mist.js",
          "assets/portada.webp", "assets/favicon.ico", "assets/favicon-16x16.png", "assets/favicon-32x32.png",
          "assets/apple-touch-icon.png", "assets/android-chrome-192x192.png", "assets/android-chrome-512x512.png",
          "assets/site.webmanifest", "assets/person.svg", "CNAME"]


def copy_assets():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for rel in ASSETS:
        (OUT / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, OUT / rel)
    for d in ("assets/fonts", "assets/photos"):
        shutil.copytree(REPO / d, OUT / d)
    C.SITE_ROOT = OUT
    C._hash.cache_clear()


def claim_ids(claims):
    """assets/claim-ids/<xx>.json: {claim id: slug}, sharded by the id's first two characters,
    for the old /?claim=<id> links (REDIRECT_JS). = facthem.es."""
    shards = defaultdict(dict)
    for c in claims:
        shards[c["id"][:2].lower()][c["id"].lower()] = c["slug"]
    d = OUT / "assets" / "claim-ids"
    d.mkdir(parents=True, exist_ok=True)
    for k, v in shards.items():
        (d / f"{k}.json").write_text(json.dumps(v, separators=(",", ":")))


def people_json(meps):
    """The top-bar search reads /assets/people.json (same shape as facthem.es)."""
    rows = [{"n": m["name"], "p": C.group_of(m["group"])[0] if m["group"] else "Commission", "s": m["slug"],
             "f": m["photo"], "c": m["country"], "k": len(m["claims"])}
            for m in sorted(meps, key=lambda m: (-len(m["claims"]), m["name"])) if m["active"] or m["claims"]]
    (OUT / "assets" / "people.json").write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=BC.DEBUG_DB_PATH, help="local pipeline SQLite instead of Supabase")
    ap.add_argument("--sittings", type=int, default=0, help="only the N latest sittings (0 = all; SQLite only)")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    OUT = Path(a.out).resolve()

    if a.db:
        print(f"Reading {a.db}")
        sittings, rows, pols, dash = load_sqlite(a.db, a.sittings)
    else:
        print("Reading Supabase")
        sittings, rows, pols, dash = load_supabase()
    print(f"  {len(sittings)} sittings, {len(rows)} claims, {len(pols)} politicians")
    copy_assets()

    meps = {}
    with_claims = {r["politician_id"] for r in rows}
    for pid, p in sorted(pols.items()):
        # EU MEPs, plus anyone else who spoke in these sittings (Commissioners, rows coded ES):
        # the live site publishes their pages, so their URLs must survive.
        if p.get("parliament_code") in (None, "", "EU") or pid in with_claims:
            meps[pid] = mep_record(p)
    # keep the slugs collision-free (production rule: suffix only the newcomer)
    seen = Counter()
    for m in sorted(meps.values(), key=lambda m: (not m["active"], m["full"])):
        seen[m["slug"]] += 1
        if seen[m["slug"]] > 1:
            m["slug"] += f"-{m['ep_id'] or seen[m['slug']]}"
            m["url"] = f"/politician/{m['slug']}.html"

    by_id = {s["id"]: s for s in sittings}
    for s in sittings:
        s["claims"] = []
        s["topic"] = "Plenary sitting"
        s["cre"] = s.get("url_dscd") or f"https://www.europarl.europa.eu/doceo/document/CRE-10-{s['fecha']}_EN.html"
    claims = []
    # One order whatever the source (SQLite row order and Supabase id paging differ):
    # by sitting, then claim id. Pages that show "the latest N" then pick the same N.
    for r in sorted(rows, key=lambda r: (r["session_id"] or "", r["id"])):
        m = meps.get(r["politician_id"])
        if not m:
            continue
        text = (r["texto_normalizado"] or r["texto_original"] or "").strip()
        geo = (r["ambito_geografico"] or "").strip()
        c = {"id": r["id"], "text": text, "orig": r["texto_original"] or "", "v": C.verdict_key(r["resultado"]),
             "tema": r["ambito_tematico"] or "", "geo": "" if geo.lower() in ("no especificado", "not specified") else geo,
             "conf": r["confidence_score"], "correct": r["afirmacion_correcta"], "omisiones": r["omisiones"],
             "errores": r["errores"], "fuentes": r["fuentes"], "checked": r["checked"], "mep": m,
             "sitting": by_id[r["session_id"]]}
        c["slug"] = BC.slugify(text, r["id"])
        c["url"] = f"/claim/{c['slug']}.html"
        LASTMOD[c["url"][1:]] = c["sitting"]["fecha"]
        claims.append(c)
        m["claims"].append(c)
        c["sitting"]["claims"].append(c)
    for m in meps.values():
        m["claims"].sort(key=lambda c: c["sitting"]["fecha"], reverse=True)
    guard_claim_count(len(claims), from_supabase=not a.db)

    profiles = sorted((m for m in meps.values() if (m["active"] and m["country"]) or m["claims"]), key=lambda m: (m["slug"], m["id"]))
    attach_mep_data(profiles)
    people_json(profiles)
    claim_ids(claims)

    by_sitting = defaultdict(list)
    for c in claims:
        by_sitting[c["sitting"]["id"]].append(c)
    write_sitting_data(sittings)

    home(sittings, profiles, len(claims))
    for s in sittings:
        sitting_page(s, sittings)
    for c in claims:
        claim_page(c, by_sitting)
    for m in profiles:
        profile_page(m)
    directory(profiles)
    countries_page(profiles)
    for name in C.COUNTRIES:
        hub_page("country", name, profiles, sittings)
    for code in C.GROUPS:
        hub_page("group", code, profiles, sittings)
    salary_page()
    statistics_page(claims, profiles, dash)
    methodology_page()
    text_pages()
    archive_pages(claims, profiles)
    not_found_page()
    seo_files()
    print(f"  wrote {len(SITEMAP)} pages → {OUT}")


if __name__ == "__main__":
    main()
