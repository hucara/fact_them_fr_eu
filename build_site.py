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
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent
OUT = REPO / "_site"
ROLES_PATH = REPO / "data" / "mep_roles.json"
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
    # latest verification per claim
    claims = [dict(r) for r in con.execute(f"""
        SELECT c.id, c.session_id, c.texto_normalizado, c.texto_original, c.ambito_tematico, c.ambito_geografico,
               c.politician_id, v.resultado, v.confidence_score, v.afirmacion_correcta, v.omisiones, v.errores,
               v.fuentes, v.created_at AS checked
        FROM claim c LEFT JOIN verification v ON v.claim_id = c.id
          AND v.created_at = (SELECT MAX(created_at) FROM verification WHERE claim_id = c.id)
        WHERE c.session_id IN ({q})""", ids)]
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
    for v in page("verification", "id, claim_id, resultado, confidence_score, afirmacion_correcta, omisiones, "
                  "errores, fuentes, created_at", "verifications"):
        if v["claim_id"] not in ver or (v.get("created_at") or "") > (ver[v["claim_id"]].get("created_at") or ""):
            ver[v["claim_id"]] = v
    claims, n = [], Counter()
    for c in page("claim", "id, session_id, politician_id, texto_normalizado, texto_original, ambito_tematico, "
                  "ambito_geografico", "claims", page_size=500):
        v = ver.get(c["id"], {})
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


def pay_panel(open_=False):
    P = C.PAY
    tax = P["gross_month"] - P["net_month"]
    rows = [
        ("Salary (gross)", "Same for every MEP: 38.5% of an EU Court of Justice judge's basic salary",
         C.eur(P["gross_month"], 2), C.eur(P["gross_month"] * 12, 2)),
        ("EU tax and insurance", "Deducted at source; national tax may also apply",
         "−" + C.eur(tax, 2), "−" + C.eur(tax * 12, 2)),
        ("Net salary", "", C.eur(P["net_month"], 2), C.eur(P["net_month"] * 12, 2)),
        ("General expenditure allowance", "Office costs; no receipts required. Halved if the MEP misses half the sittings",
         C.eur(P["gea_month"], 2), C.eur(P["gea_month"] * 12, 2)),
        ("Daily subsistence allowance", "Per day signed in at Parliament", f"{C.eur(P['daily'])}/day", "—"),
        ("Staff budget", "Paid to assistants, not to the MEP", C.eur(P["staff_month"]), C.eur(P["staff_month"] * 12)),
    ]
    body = "".join(f'<tr><th scope="row">{esc(a)}{f"<small>{esc(b)}</small>" if b else ""}</th><td>{c}</td><td>{d}</td></tr>'
                   for a, b, c, d in rows)
    return (f'<details class="sum sum-sal"{" open" if open_ else ""}><summary><span class="sum-line"><span class="sum-k">Pay</span>'
            f'<b>{C.eur(P["gross_month"])}</b><span class="sum-unit">/month</span><span class="sum-sep">·</span>'
            f'<b>{C.eur(P["gross_month"] * 12)}</b><span class="sum-unit">/year gross</span></span>{C.CHEV}</summary>'
            f'<div class="sum-body"><table class="sal-table"><thead><tr><th scope="col">Item</th><th scope="col">Monthly</th>'
            f'<th scope="col">Yearly</th></tr></thead><tbody>{body}</tbody></table>'
            f'<p class="side-note">Official {P["year"]} figures. Travel costs are refunded on receipts. '
            f'<a href="/mep-salary.html">How MEP pay works →</a> '
            f'<a href="{P["source"]}" target="_blank" rel="noopener">Official source ↗</a></p></div></details>')


def committees_html(m):
    rows = m.get("committees") or []
    if not rows:
        return ""
    def li(r):
        abbr = f'<abbr title="{esc(r["name"])}">{esc(r["abbr"])}</abbr> · ' if r["abbr"] and r["abbr"] != r["name"] else ""
        since = f' <span class="muted">since {dshort(r["from"])}</span>' if r.get("from") else ""
        return f'<li><span class="role-k">{esc(r["role_label"])}</span><span>{abbr}{esc(r["name"])}{since}</span></li>'
    com = [r for r in rows if not r["cls"].startswith("DELEGATION")]
    dele = [r for r in rows if r["cls"].startswith("DELEGATION")]
    out = '<section class="p-sec p-roles"><h2>Committees and roles</h2><div class="roles-cols">'
    if com:
        out += f'<div><h3>Committees · {len(com)}</h3><ul class="roles">{"".join(map(li, com))}</ul></div>'
    if dele:
        out += f'<div><h3>Delegations · {len(dele)}</h3><ul class="roles">{"".join(map(li, dele))}</ul></div>'
    return out + '<p class="side-note">Source: European Parliament Open Data Portal.</p></div></section>'


def person_li(m, i=0):
    g = C.group_of(m["group"])
    k = len(m["claims"])
    q = BC.slugify_politician(f"{m['name']} {m['party']} {g[0]} {m['country']}").replace("-", " ")
    img = (f'<img src="{m["photo"]}" alt="" loading="lazy" width="44" height="44" />' if m["photo"]
           else f'<span class="person-ph">{esc(m["name"][:1])}</span>')
    return (f'<li><a class="person" href="{m["url"]}" data-o="{esc(m["sort"])}" data-g="{esc(m["group"])}" '
            f'data-c="{esc(m["country"])}" data-k="{k}" data-q="{esc(q)}">{img}<span class="person-txt">'
            f'<span class="person-name">{esc(m["name"])}</span><span class="person-meta"><span class="pdot" '
            f'style="--pc:{g[2]}"></span>{esc(g[0])} · {C.flag(m["country"])} {esc(m["country"])}</span></span>'
            f'<span class="person-stats"><span class="person-k">{plural(k, "claim") if k else "—"}</span></span></a></li>')


def vip(m):
    g = C.group_of(m["group"])
    img = f'<img src="{m["photo"]}" alt="" loading="lazy" width="88" height="88" />' if m["photo"] else '<span class="person-ph"></span>'
    return (f'<li><a class="vip" href="{m["url"]}">{img}<span class="vip-name">{esc(m["name"])}</span>'
            f'<span class="vip-meta"><span class="pdot" style="--pc:{g[2]}"></span>{esc(g[0])} · {C.flag(m["country"])} {esc(m["country"])}</span>'
            f'<span class="vip-stats"><span>{plural(len(m["claims"]), "claim")}</span><span>{bad_share(m["claims"])}% false or overstated</span></span></a></li>')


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

def claim_page(c, sitting, by_sitting_mep):
    m = c["mep"]
    g = C.group_of(m["group"])
    gname = g[0] if m["group"] else ("European Commission" if m["commission"] else "")
    k = c["v"]
    color = C.VK[k][4]
    nav, bc = C.crumbs(("Sittings", "/"), (f"Plenary · {dshort(sitting['fecha'])}", f"/sitting/{sitting['id']}.html"),
                       (m["name"], m["url"]), ("Claim", None))
    lead = (f'{m["name"]} ({", ".join(x for x in (gname, m["country"]) if x)}) said in the European Parliament plenary '
            f'of {dlong(sitting["fecha"])}: “{c["text"]}” Facthem verdict: {C.VK[k][2]}.')
    st = C.share_text(m["name"], gname, c["text"], k)
    abs_url = C.BASE_URL + c["url"]
    photo = (f'<img class="c-photo" src="{m["photo"]}" alt="{esc(m["name"])}" width="120" height="148" />' if m["photo"]
             else '<span class="c-photo c-photo-none" aria-hidden="true"></span>')
    secs = []
    if c["correct"]:
        secs.append(f'<section class="c-sec c-lead"><h2>What the data says</h2><p>{esc(c["correct"])}</p></section>')
    errs, oms = jl(c["errores"]), jl(c["omisiones"])
    if errs:
        secs.append(f'<section class="c-sec"><h2>Errors <span class="n">· {len(errs)}</span></h2><ul class="c-list" style="--b:var(--v-falso)">'
                    + "".join(f"<li>{esc(BC.capitalize(str(e)))}</li>" for e in errs) + "</ul></section>")
    if oms:
        secs.append(f'<section class="c-sec"><h2>Missing context <span class="n">· {len(oms)}</span></h2><ul class="c-list" style="--b:var(--v-sobre)">'
                    + "".join(f"<li>{esc(BC.capitalize(str(o)))}</li>" for o in oms) + "</ul></section>")
    srcs = [s for s in jl(c["fuentes"]) if isinstance(s, dict)]
    srcs.sort(key=lambda s: BC.FUENTE_TIPO_ORDER.get(s.get("tipo", ""), 9))
    if srcs:
        def src(s):
            url = s.get("url") or ""
            dom = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
            tipo = BC.FUENTE_TIPO_LABELS.get(s.get("tipo", ""), s.get("tipo", "")).lower()
            name = esc(s.get("nombre") or "Source")
            a = f'<a href="{esc(url)}" target="_blank" rel="noopener">{name}</a>' if url else f"<span>{name}</span>"
            dato = f'<span class="dato">{esc(s["dato_especifico"])}</span>' if s.get("dato_especifico") else ""
            return f'<li>{a}<span class="meta">{esc(" · ".join(x for x in (dom, tipo) if x))}</span>{dato}</li>'
        secs.append(f'<section class="c-sec"><h2>Sources <span class="n">· {len(srcs)}</span></h2><ol class="c-sources">'
                    + "".join(map(src, srcs)) + "</ol></section>")
    same = [x for x in by_sitting_mep[(sitting["id"], m["id"])] if x is not c][:6]
    other = [x for x in m["claims"] if x["sitting"]["id"] != sitting["id"]][:4]
    side = ""
    if same:
        side += f'<h2>More from {esc(m["name"])} in this sitting</h2><div class="feed">' + "".join(card_of(x, False, i) for i, x in enumerate(same)) + "</div>"
    if other:
        side += f'<h2>In other sittings</h2><div class="feed">' + "".join(card_of(x, False, i) for i, x in enumerate(other)) + "</div>"
    side += f'<p class="c-more"><a class="btn btn-ghost btn-sm" href="{m["url"]}">All claims by {esc(m["name"])} <span aria-hidden="true">→</span></a></p>'
    conf = round((c["conf"] or 0) * 100)
    cre = sitting.get("cre")
    checked = (c["checked"] or TODAY)[:10]
    body = (
        f'<main class="claim-page stamp-on-load" id="main">{nav}<article>'
        f'<header class="c-head" style="--vc:{color}"><div class="p-pic">{photo}{C.share(abs_url, st, "<span>Share</span>")}</div><div>'
        f'<div class="c-who"><a href="{m["url"]}">{esc(m["name"])}</a><span class="who-party">{esc(gname)}</span>'
        f'<span class="who-party">{C.flag(m["country"])} {esc(m["country"])}</span>'
        f'<span class="who-party"><time datetime="{sitting["fecha"]}">{dshort(sitting["fecha"])}</time></span></div>'
        f'<h1 class="c-claim" title="{esc(c["orig"])}">{esc(c["text"])}</h1>'
        f'<div class="c-verdict" style="--c:{color}">{C.vtag(k, "vtag-lg stamped")}<span class="c-tags">'
        f'{esc(" · ".join(x for x in (C.topic_label(c["tema"]), c["geo"]) if x))}</span></div>'
        f'<p class="c-what muted">{esc(C.VERDICT_WHAT[k])}</p></div></header>'
        f'<div class="c-conf" style="--c:{color};--p:{conf}%" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{conf}" '
        f'aria-label="Verification confidence"><div class="c-conf-track"><span></span></div><span class="c-conf-lbl">Verification confidence <b>{conf}%</b></span></div>'
        f'<div class="c-cols"><div class="c-main"><p class="c-quote">{esc(lead)}</p>{"".join(secs)}'
        f'<p class="side-note">Checked on <time datetime="{checked}">{dshort(checked)}</time>.'
        + (f' <a href="{esc(cre)}" target="_blank" rel="noopener">Verbatim report of the sitting ↗</a>' if cre else "")
        + f' <a href="/methodology.html">How we check</a></p></div>'
        f'<aside class="c-side">{side}</aside></div></article></main>')
    claim_dict = {"texto_normalizado": c["text"], "verification": [{"resultado": k}]}
    cr = json.loads(BC.build_claim_review_schema(claim_dict, c["slug"], m["name"], sitting["fecha"], C.BASE_URL + m["url"]))
    cr["dateModified"] = checked
    cr["itemReviewed"]["appearance"]["name"] = f"European Parliament plenary, {dlong(sitting['fecha'])}"
    if cre:
        cr["itemReviewed"]["appearance"]["url"] = cre
    cr["itemReviewed"]["author"]["jobTitle"] = "Member of the European Parliament" if not m["commission"] else "European Commission"
    doc(f"claim/{c['slug']}.html", body=body, active="sittings", scripts=("js/ui.js", "js/filters.js"),
        title=f"Fact check: {m['name']} — “{c['text'][:70]}{'…' if len(c['text']) > 70 else ''}” | Facthem",
        description=lead[:300], og_type="article", og_image=C.BASE_URL + m["photo"] if m["has_photo"] else C.DEFAULT_OG_IMAGE,
        jsonld=(cr, bc))


def profile_page(m):
    g = C.group_of(m["group"])
    claims = m["claims"]
    cnt = C.counts(c["v"] for c in claims)
    eu_country = m["country"] in C.COUNTRIES
    known_group = m["group"] in C.GROUPS
    nav, bc = C.crumbs(("MEPs", "/meps.html"), (m["country"], f"/country/{C.country_slug(m['country'])}.html"), (m["name"], None)) \
        if eu_country else C.crumbs(("MEPs", "/meps.html"), (m["name"], None))
    role = "Member of the European Parliament" if m["is_mep"] else ("European Commission" if m["commission"] else "Speaker in the European Parliament")
    meta = " · ".join(x for x in ((f'<a href="/group/{g[3]}.html">{esc(g[0])}</a>' if known_group else esc(m["group"])), esc(m["party"]),
                                   (f'<a href="/country/{C.country_slug(m["country"])}.html">{C.flag(m["country"])} {esc(m["country"])}</a>' if eu_country
                                    else esc(m["country"]))) if x)
    abs_url = C.BASE_URL + m["url"]
    photo = (f'<img class="p-photo" src="{m["photo"]}" alt="{esc(m["name"])}" width="132" height="164" />' if m["photo"]
             else '<span class="p-photo" aria-hidden="true"></span>')
    ep_url = f"https://www.europarl.europa.eu/meps/en/{m['ep_id']}" if m["ep_id"] else ""
    n_sit = len({c["sitting"]["id"] for c in claims})
    if claims:
        sum_claims = (f'<details class="sum"><summary><span class="sum-line"><span class="sum-k">Claims</span><b>{len(claims)}</b>'
                      f'<span class="sum-sep">·</span><b>{bad_share(claims)}%</b><span class="sum-dim">false or overstated</span></span>{C.CHEV}'
                      f'{C.stack(cnt, "stack stack-static sum-bar")}</summary><div class="sum-body"><div class="sum-block">{C.legend(cnt)}'
                      f'<p class="side-note">{plural(len(claims), "claim")} in {plural(n_sit, "sitting")}</p></div>'
                      f'<div class="sum-block"><h3>Topics</h3>{topic_stack(claims)}</div></div></details>')
    else:
        sum_claims = ('<div class="sum sum-empty"><span class="sum-line"><span class="sum-k">Claims</span>'
                      '<span class="sum-dim">No fact-checked claims yet</span></span></div>')
    pay = pay_panel(open_=not claims) if m["is_mep"] else ""
    # claims grouped by sitting, newest first
    by_s = defaultdict(list)
    for c in claims:
        by_s[c["sitting"]["id"]].append(c)
    groups_html = ""
    for sid, cs in sorted(by_s.items(), key=lambda kv: kv[1][0]["sitting"]["fecha"], reverse=True):
        s = cs[0]["sitting"]
        groups_html += (f'<div class="s-group" data-group><h3 class="s-group-h"><a href="/sitting/{sid}.html">Plenary · {dshort(s["fecha"])}</a></h3>'
                        f'<div class="grid">{"".join(card_of(c, False, i) for i, c in enumerate(cs))}</div></div>')
    claims_sec = (f'<section class="p-sec p-claims" data-cards><div class="p-sec-head"><h2>Claims <span class="muted">· <span data-n>{len(claims)}</span></span></h2>'
                  f'{filters(claims, groups=False)}</div>{groups_html}<p class="empty" data-empty hidden>No claims match these filters.</p></section>'
                  if claims else "")
    links = [f'<a href="{ep_url}" target="_blank" rel="noopener">Official EP profile ↗</a>'] if ep_url else []
    if eu_country:
        links.append(f'<a href="/country/{C.country_slug(m["country"])}.html">All MEPs from {esc(m["country"])}</a>')
    if known_group:
        links.append(f'<a href="/group/{g[3]}.html">All {esc(g[0])} MEPs</a>')
    share_line = f"{m['name']} ({g[0]}) on Facthem"
    body = (f'<main class="page page-narrow" id="main">{nav}<header class="p-head"><div class="p-pic">{photo}'
            f'{C.share(abs_url, share_line, "<span>Share</span>")}</div>'
            f'<div class="p-id"><h1>{esc(m["name"])}</h1><p class="p-meta">{meta}</p>'
            f'<p class="p-role muted">{role}</p></div></header>'
            f'<div class="sums">{sum_claims}{pay}</div>{committees_html(m)}{claims_sec}'
            f'<p class="p-links">{" · ".join(links)}</p>'
            f'{"<p class=caption>Photo: © European Union – EP</p>" if m["has_photo"] else ""}</main>')
    person = {"@context": "https://schema.org", "@type": "Person", "@id": abs_url + "#person", "name": m["name"], "url": abs_url,
              "jobTitle": role,
              "memberOf": [x for x in ({"@type": "Organization", "name": g[1]} if m["group"] else None,
                                       {"@type": "PoliticalParty", "name": m["party"]} if m["party"] else None) if x],
              **({"nationality": {"@type": "Country", "name": m["country"]}} if m["country"] else {}),
              **({"image": C.BASE_URL + m["photo"]} if m["has_photo"] else {}),
              **({"sameAs": [ep_url]} if ep_url else {})}
    if not m["is_mep"]:
        title = f"{m['name']}: fact-checked claims in the European Parliament | Facthem"
        desc = f"{plural(len(claims), 'fact-checked claim')} by {m['name']} ({role}) in European Parliament debates."
    else:
        title = f"{m['name']} MEP: salary, committees and fact-checked claims | Facthem"
        desc = (f"{m['name']} ({g[0]}, {m['country']}), Member of the European Parliament. Pay: {C.eur(C.PAY['gross_month'])} a month gross. "
                + (f"{plural(len(claims), 'claim')} fact-checked, {bad_share(claims)}% false or overstated."
                   if claims else "Committees, roles and every fact-checked claim."))
    doc(f"politician/{m['slug']}.html", body=body, active="meps", scripts=("js/ui.js", "js/filters.js"),
        title=title, description=desc, og_image=C.BASE_URL + m["photo"] if m["has_photo"] else C.DEFAULT_OG_IMAGE,
        jsonld=(person, bc))


def rail(sittings, current=None):
    items = []
    for s in sittings:
        cur = ' aria-current="page"' if s["id"] == current else ""
        d = s["fecha"]
        items.append(f'<li><a href="/sitting/{s["id"]}.html"{cur}><span class="r-type">Plenary</span>'
                     f'<span class="r-date"><span class="r-day">{int(d[8:10])}</span><span class="r-mon">{MONTHS[int(d[5:7])]} {d[:4]}</span></span>'
                     f'<span class="r-org">{esc(s["topic"])}</span>{C.stack(C.counts(c["v"] for c in s["claims"]), "mini-stack")}'
                     f'<span class="r-n">{plural(len(s["claims"]), "claim")}</span></a></li>')
    return f'<ol class="rail" id="rail">{"".join(items)}</ol>'


def sitting_section(s, h="h2"):
    cs = s["claims"]
    cnt = C.counts(c["v"] for c in cs)
    url = f"{C.BASE_URL}/sitting/{s['id']}.html"
    title = f"European Parliament plenary · {dlong(s['fecha'])}"
    cards = "".join(card_of(c, True, i) for i, c in enumerate(cs))
    return (f'<section class="session" id="session" data-cards><header class="session-head"><div><p class="eyebrow">Plenary sitting</p>'
            f'<{h} id="session-title">{esc(title)}</{h}></div><div class="session-actions">'
            f'{C.share(url, f"{title}: {len(cs)} claims fact-checked on Facthem", "<span>Share</span>")}</div></header>'
            f'<div class="panel"><div class="panel-controls">{filters(cs, countries=True)}'
            f'<p class="panel-count"><strong data-n>{len(cs)}</strong> claims</p></div>'
            f'{C.stack(cnt)}{C.legend(cnt)}</div><div class="grid" id="grid">{cards}</div>'
            f'<p class="empty" data-empty hidden>No claims match these filters.</p></section>')


def home(sittings, meps, n_claims_total):
    latest = sittings[0]
    active = [m for m in meps if m["active"] and not m["commission"]]
    hero = (
        '<section class="hero" aria-labelledby="hero-title"><div class="hero-art" aria-hidden="true">'
        '<img src="/assets/portada.webp" alt="" fetchpriority="high" /></div><div class="hero-inner">'
        '<p class="eyebrow">European Parliament fact-checker</p><h1 id="hero-title" class="logo">Facthem EU</h1>'
        '<p class="hero-sub">What MEPs say, checked against the data.<br><strong>What they earn, in the open.</strong></p>'
        '<div class="hero-ctas"><a class="btn btn-primary" href="#session">See the latest sitting <span aria-hidden="true">→</span></a>'
        '<a class="btn btn-ghost" href="/meps.html">Find your MEP</a>'
        '<a class="btn btn-ghost" href="/methodology.html">How we check</a></div>'
        f'<dl class="hero-stats"><div><dt>Claims checked</dt><dd>{n_claims_total:,}</dd></div>'
        f'<div><dt>MEPs</dt><dd>{len(active)}</dd></div><div><dt>Countries</dt><dd>27</dd></div></dl></div></section>')
    body = (f'{hero}<main id="main"><section class="rail-wrap" aria-label="Sittings"><div class="rail-head">'
            '<h2 class="section-label">Recent sittings</h2><div class="rail-nav">'
            '<button type="button" class="icon-btn" data-rail="-1" aria-label="Earlier">←</button>'
            '<button type="button" class="icon-btn" data-rail="1" aria-label="Later">→</button></div></div>'
            f'{rail(sittings, latest["id"])}</section>{sitting_section(latest)}</main>')
    site = {"@context": "https://schema.org", "@type": "WebSite", "name": "Facthem EU", "url": C.BASE_URL,
            "inLanguage": "en", "description": "Fact-checks of what Members of the European Parliament say, and what they earn.",
            "potentialAction": {"@type": "SearchAction", "target": C.BASE_URL + "/meps.html?q={q}", "query-input": "required name=q"},
            "publisher": {"@type": "Organization", "name": "Facthem EU", "url": C.BASE_URL, "logo": C.BASE_URL + "/assets/android-chrome-512x512.png",
                          "sameAs": ["https://x.com/facthem_eu", "https://www.tiktok.com/@facthem_eu", "https://www.youtube.com/@facthem_eu"]}}
    doc("index.html", body=body, active="sittings", body_class="home", scripts=("js/ui.js", "js/filters.js"),
        extra=f"<script>{C.REDIRECT_JS}</script>",
        title="Facthem EU — What MEPs say, fact-checked | European Parliament",
        description=("We fact-check what Members of the European Parliament say in plenary, claim by claim, with sources. "
                     "Plus every MEP's pay, committees and record."), jsonld=(site,))


def sitting_page(s, sittings):
    nav, bc = C.crumbs(("Sittings", "/"), (f"Plenary · {dshort(s['fecha'])}", None))
    il = {"@context": "https://schema.org", "@type": "ItemList", "name": f"Fact-checked claims, EP plenary {dlong(s['fecha'])}",
          "numberOfItems": len(s["claims"]),
          "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": C.BASE_URL + c["url"]} for i, c in enumerate(s["claims"])]}
    body = (f'<main class="page sesion-page" id="main">{nav}<section class="rail-wrap" aria-label="Sittings">{rail(sittings, s["id"])}</section>'
            f'{sitting_section(s, "h1")}</main>')
    cnt = C.counts(c["v"] for c in s["claims"])
    doc(f"sitting/{s['id']}.html", body=body, active="sittings", scripts=("js/ui.js", "js/filters.js"),
        title=f"European Parliament plenary {dlong(s['fecha'])}: {len(s['claims'])} claims fact-checked | Facthem",
        description=(f"Every verifiable claim made in the European Parliament plenary of {dlong(s['fecha'])}, checked: "
                     f"{cnt.get('CONFIRMED', 0)} confirmed, {cnt.get('FALSE', 0)} false, {cnt.get('OVERESTIMATED', 0)} overstated."),
        jsonld=(il, bc))


def directory(meps):
    active = sorted([m for m in meps if m["active"] and not m["commission"]], key=lambda m: m["sort"])
    tops = []
    for code in C.GROUPS:
        best = max((m for m in active if m["group"] == code), key=lambda m: len(m["claims"]), default=None)
        if best and best["claims"]:
            tops.append(best)
    cg = Counter(m["group"] for m in active)
    cc = Counter(m["country"] for m in active)
    gsel = select("g", "Group", [(k, C.group_of(k)[0], cg[k]) for k in C.GROUPS if cg[k]])
    csel = select("c", "Country", [(k, f"{C.flag(k)} {k}", cc[k]) for k in sorted(cc) if k])
    osel = ('<label class="select"><span class="sr">Order</span><select data-order><option value="az">A–Z</option>'
            '<option value="k">Most claims</option></select></label>')
    body = (f'<main class="page" id="main"><header class="page-head"><h1>Members of the European Parliament</h1>'
            f'<p class="muted">All {len(active)} MEPs: what they said in plenary, fact-checked, and what they earn.</p></header>'
            f'<div class="dir-bar" data-dir><label class="search search-lg">{C.ICON_SEARCH}<span class="sr">Search MEPs</span>'
            f'<input data-q type="search" placeholder="Search a name, party, group or country" autocomplete="off" /></label>'
            f'<div class="quiet-filters">{gsel}{csel}{osel}</div><p class="panel-count"><strong data-n>{len(active)}</strong> MEPs</p></div>'
            f'<section class="dir-top" aria-labelledby="dir-top-h"><h2 id="dir-top-h" class="dir-top-h">Most fact-checked in each group</h2>'
            f'<ul class="vips">{"".join(map(vip, tops))}</ul></section>'
            f'<ul class="dir" id="dir">{"".join(person_li(m, i) for i, m in enumerate(active))}</ul>'
            f'<p class="empty" data-empty hidden>No MEP matches.</p></main>')
    il = {"@context": "https://schema.org", "@type": "ItemList", "name": "Members of the European Parliament", "numberOfItems": len(active),
          "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": C.BASE_URL + m["url"], "name": m["name"]} for i, m in enumerate(active)]}
    doc("meps.html", body=body, active="meps", scripts=("js/ui.js", "js/directory.js"),
        title="All 720 MEPs: salary, committees and fact-checked claims | Facthem",
        description="Directory of every Member of the European Parliament by country and political group, with their pay, committees and fact-checked claims.",
        jsonld=(il,))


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
             f'<div><dt>False or overstated</dt><dd>{bad_share(claims)}%</dd></div><div><dt>MEP pay</dt><dd>{C.eur(C.PAY["gross_month"])}<small>/month gross</small></dd></div></dl>')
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



def methodology_page():
    """content/methodology.html (the previous page) on the facthem.es text-page template."""
    src = (REPO / "content" / "methodology.html").read_text(encoding="utf-8")
    body = src[src.index('<div class="legal-page">') + len('<div class="legal-page">'):src.index('<footer')]
    body = body[:body.rindex("</div>")]
    meta = re.search(r'<p class="legal-meta">(.*?)</p>', body, re.S)
    body = re.sub(r'<h1>.*?</h1>|<p class="legal-meta">.*?</p>|<div class="legal-divider"></div>', "", body, flags=re.S)
    toc = []
    def h2(m):
        t = re.sub(r"<.*?>", "", m.group(1)).strip()
        slug = re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:60]
        toc.append(f'<li><a href="#{slug}">{esc(t)}</a></li>')
        return f'<h2 id="{slug}">{m.group(1)}</h2>'
    body = re.sub(r"<h2>(.*?)</h2>", h2, body, flags=re.S)
    body = body.replace('aria-label="Contact address"></a>', 'data-u="contact" data-d="facthem.eu">contact</a>')
    verdicts = "".join(f'<li>{C.vtag(v[0])} {esc(C.VERDICT_WHAT[v[0]])}</li>' for v in C.VERDICTS)
    html_ = (f'<main class="page doc" id="main"><aside class="doc-toc" aria-label="On this page"><p class="toc-label">On this page</p>'
             f'<ol>{"".join(toc)}</ol></aside><article class="doc-body"><h1>Methodology</h1>'
             f'<p class="doc-meta">{esc(meta.group(1).strip()) if meta else ""}</p>'
             f'<ul class="verdict-key">{verdicts}</ul>{body}</article></main>')
    doc("methodology.html", body=html_, active="methodology", scripts=("js/ui.js", "js/doc.js"),
        title="Methodology: how Facthem fact-checks the European Parliament | Facthem",
        description="How Facthem EU extracts and verifies MEPs' claims: sources, verdict definitions, confidence scores and limitations.")


def statistics_page(claims, meps, dash):
    last = max(c['sitting']['fecha'] for c in claims)
    cnt = C.counts(c["v"] for c in claims)
    n = len(claims)
    def table(rows, head, link):
        trs = "".join(f'<tr><th scope="row">{link(k)}</th><td>{len(cs)}</td><td>{bad_share(cs)}%</td>'
                      f'<td class="st-bar">{C.stack(C.counts(c["v"] for c in cs), "mini-stack")}</td></tr>' for k, cs in rows)
        return (f'<table class="sal-table st-table"><thead><tr><th scope="col">{head}</th><th scope="col">Claims</th>'
                f'<th scope="col">False or overstated</th><th scope="col"><span class="sr">Verdicts</span></th></tr></thead><tbody>{trs}</tbody></table>')
    def grouped(key):
        d = defaultdict(list)
        for c in claims:
            k = key(c)
            if k:
                d[k].append(c)
        return sorted(d.items(), key=lambda kv: -len(kv[1]))
    by_group = grouped(lambda c: c["mep"]["group"] or ("Commission" if c["mep"]["commission"] else ""))
    by_country = grouped(lambda c: c["mep"]["country"])
    by_topic = grouped(lambda c: c["tema"])
    top = sorted((m for m in meps if len(m["claims"]) >= 5), key=lambda m: (-bad_share(m["claims"]), -len(m["claims"]), m["name"]))[:10]
    glink = lambda k: (f'<a href="/group/{C.group_of(k)[3]}.html">{esc(C.group_of(k)[0])}</a>' if k in C.GROUPS else esc(k))
    clink = lambda k: f'<a href="/country/{C.country_slug(k)}.html">{C.flag(k)} {esc(k)}</a>' if k in C.COUNTRIES else esc(k)
    tlink = lambda k: esc(C.topic_label(k))
    mrows = "".join(f'<tr><th scope="row"><a href="{m["url"]}">{esc(m["name"])}</a><small>{esc(C.group_of(m["group"])[0])} · {esc(m["country"])}</small></th>'
                    f'<td>{len(m["claims"])}</td><td>{bad_share(m["claims"])}%</td><td class="st-bar">{C.stack(C.counts(c["v"] for c in m["claims"]), "mini-stack")}</td></tr>'
                    for m in top)
    first, last = min(c["sitting"]["fecha"] for c in claims), max(c["sitting"]["fecha"] for c in claims)
    people = {m["name"]: m["url"] for m in meps}
    try:
        cards = subprocess.run(
            ["node", "-e", "const {renderStats}=require(process.argv[1]);let d='';"
             "process.stdin.on('data',c=>d+=c).on('end',()=>{const x=JSON.parse(d);process.stdout.write(renderStats(x.s,x.p))})",
             str(OUT / "js" / "stats.js")],
            input=json.dumps({"s": {**dash, **stats_last_month(claims, last)}, "p": people}), capture_output=True, text=True, check=True, timeout=60).stdout
    except Exception as e:  # noqa: BLE001  the page still works: stats.js renders from #stats-data
        print(f"  ! stats prerender failed ({e}); cards render client-side")
        cards = ""
    data = json.dumps(dash, ensure_ascii=False).replace("</", "<\\/")
    body = (f'<main class="page" id="main"><div id="stats">{cards}</div>'
            f'<script type="application/json" id="stats-data">{data}</script>'
            f'<div class="page-narrow st-more"><h2 class="st-more-h">Breakdowns</h2>'
            f'<p class="muted">{n:,} claims made in {len({c["sitting"]["id"] for c in claims})} European Parliament plenary sittings '
            f'between {dlong(first)} and {dlong(last)}.</p>'
            f'<dl class="hub-stats"><div><dt>Claims checked</dt><dd>{n:,}</dd></div>'
            f'<div><dt>Confirmed</dt><dd>{round(100 * (cnt.get("CONFIRMED", 0) + cnt.get("CONFIRMED_WITH_NUANCE", 0)) / n)}%</dd></div>'
            f'<div><dt>False or overstated</dt><dd>{bad_share(claims)}%</dd></div>'
            f'<div><dt>Speakers checked</dt><dd>{len({c["mep"]["id"] for c in claims})}</dd></div></dl>'
            f'<section class="p-sec"><h2>All verdicts</h2>{C.stack(cnt, "stack stack-static")}{C.legend(cnt)}</section>'
            f'<section class="p-sec"><h2>By political group</h2>{table(by_group, "Group", glink)}</section>'
            f'<section class="p-sec"><h2>Most often false or overstated <span class="muted">· MEPs with 5+ claims</span></h2>'
            f'<table class="sal-table st-table"><thead><tr><th scope="col">MEP</th><th scope="col">Claims</th><th scope="col">False or overstated</th>'
            f'<th scope="col"><span class="sr">Verdicts</span></th></tr></thead><tbody>{mrows}</tbody></table></section>'
            f'<section class="p-sec"><h2>By country</h2>{table(by_country, "Country", clink)}</section>'
            f'<section class="p-sec"><h2>By topic</h2>{table(by_topic, "Topic", tlink)}</section></div></main>')
    ds = {"@context": "https://schema.org", "@type": "Dataset", "name": "Facthem EU: fact-checked claims by MEPs",
          "description": f"{n} claims by Members of the European Parliament, with verdicts, by group, country and topic.",
          "url": C.BASE_URL + "/statistics.html", "creator": {"@type": "Organization", "name": "Facthem EU", "url": C.BASE_URL},
          "temporalCoverage": f"{first}/{last}", "license": "https://creativecommons.org/licenses/by/4.0/"}
    doc("statistics.html", body=body, active="statistics", scripts=("js/ui.js", "js/stats.js"), title="European Parliament fact-check statistics: which groups and MEPs get it wrong | Facthem",
        description=f"{n:,} MEP claims fact-checked: {bad_share(claims)}% false or overstated. Breakdown by political group, country, topic and MEP.",
        jsonld=(ds,))


def _inner(src, cls):
    """Content of the old page's <div class="{cls}"> up to the footer, minus its chrome."""
    body = src[src.index(f'<div class="{cls}">') + len(f'<div class="{cls}">'):src.index('<footer')]
    body = body[:body.rindex("</div>")]
    body = re.sub(r'<div class="(legal|blog)-divider"></div>', "", body)
    return body.replace('aria-label="Contact address"></a>', 'data-u="contact" data-d="facthem.eu">contact</a>')


def text_pages():
    """about / legal / blog: same text and URLs, on the text-page template."""
    for rel, cls, title, desc in [
        ("about.html", "legal-page", "About Facthem EU", "Who is behind Facthem EU, why it exists and how it is funded."),
        ("legal.html", "legal-page", "Legal notice and disclaimer", "Legal notice, disclaimer and privacy information for Facthem EU."),
        ("blog.html", "blog-page", "Blog", "Updates and improvements to Facthem EU."),
    ]:
        body = _inner((REPO / "content" / rel).read_text(encoding="utf-8"), cls)
        body = re.sub(r'<p class="(legal-meta|blog-subtitle)">', '<p class="doc-meta">', body)
        doc(rel, body=f'<main class="page page-narrow text-page" id="main"><article class="doc-body">{body}</article></main>',
            title=f"{title} | Facthem", description=desc)


def archive_pages(claims, meps):
    """A–Z claim archive: same file names as build_claims.generate_archive (archive.html = first letter)."""
    by_mep = defaultdict(list)
    for c in claims:
        by_mep[c["mep"]["id"]].append(c)
    buckets = defaultdict(list)
    people = {m["id"]: m for m in meps}
    for pid in by_mep:
        buckets[BC._archive_bucket_of(people[pid]["name"])].append(people[pid])
    active = [L for L in BC.ARCHIVE_BUCKETS if L in buckets]
    file_for = {L: ("archive.html" if i == 0 else BC._archive_bucket_file(L)) for i, L in enumerate(active)}
    for L in active:
        nav = "".join(
            (f'<a class="archive-letter{" archive-letter--current" if X == L else ""}" href="/{file_for[X]}"'
             f'{" aria-current=page" if X == L else ""}>{X}</a>') if X in file_for
            else f'<span class="archive-letter archive-letter--empty">{X}</span>' for X in BC.ARCHIVE_BUCKETS)
        ms = sorted(buckets[L], key=lambda m: m["name"])
        lists = "".join(
            f'<section class="arch-mep"><h2><a href="{m["url"]}">{esc(m["name"])}</a> <span class="muted">· {len(by_mep[m["id"]])}</span></h2><ul>'
            + "".join(f'<li>{C.vtag(c["v"])} <a href="{c["url"]}">{esc(c["text"])}</a></li>' for c in by_mep[m["id"]])
            + "</ul></section>" for m in ms)
        body = (f'<main class="page page-narrow archive-page" id="main"><header class="page-head"><h1>All claims</h1>'
                f'<p class="muted">Speakers whose name starts with “{L}” · {len(ms)} people</p></header>'
                f'<nav class="archive-nav" aria-label="Alphabetical index">{nav}</nav>{lists}</main>')
        doc(file_for[L], body=body, title=f"All fact-checked claims: MEPs starting with {L} | Facthem",
            description=f"Every fact-checked European Parliament claim by speakers whose name starts with {L}.")


def not_found_page():
    body = ('<main class="page page-narrow nf" id="main"><header class="page-head"><h1>Page not found</h1>'
            '<p class="muted">That page doesn’t exist, or it moved. Find an MEP, or start from the latest sitting.</p></header>'
            '<div class="nf-actions"><a class="btn btn-primary" href="/">Latest sitting <span aria-hidden="true">→</span></a>'
            '<a class="btn btn-ghost" href="/meps.html">All MEPs</a><a class="btn btn-ghost" href="/countries.html">Countries</a></div></main>')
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
        "checked against official data and sources, with a verdict (Confirmed, Confirmed with nuance, Overstated, Understated, "
        "False, Unverifiable), a confidence score and the sources used. Verifications are produced by an automated AI process.\n\n"
        "## Pages\n- [Latest sitting](https://facthem.eu/): claims from the most recent plenary\n"
        "- [MEPs](https://facthem.eu/meps.html): all 720 MEPs with pay, committees and claims\n"
        "- [Countries](https://facthem.eu/countries.html): MEPs per member state\n"
        "- [MEP salary](https://facthem.eu/mep-salary.html): MEP pay and allowances, official figures\n"
        "- [Methodology](https://facthem.eu/methodology.html)\n- [Sitemap](https://facthem.eu/sitemap.xml)\n")


# ── Assets ────────────────────────────────────────────────────────────────────
# css/site.css, js/ui.js, js/doc.js and assets/fonts are vendored from facthem.es
# (fact_them_fr, redesign 2026; ui.js with its strings in English). css/eu.css is the
# EU skin. Only what the new pages use is published.
ASSETS = ["css/site.css", "css/eu.css", "js/ui.js", "js/filters.js", "js/directory.js", "js/stats.js", "js/doc.js",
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

    profiles = sorted((m for m in meps.values() if (m["active"] and m["country"]) or m["claims"]), key=lambda m: (m["slug"], m["id"]))
    attach_mep_data(profiles)
    people_json(profiles)
    claim_ids(claims)

    by_sm = defaultdict(list)
    for c in claims:
        by_sm[(c["sitting"]["id"], c["mep"]["id"])].append(c)

    home(sittings, profiles, len(claims))
    for s in sittings:
        sitting_page(s, sittings)
    for c in claims:
        claim_page(c, c["sitting"], by_sm)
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
