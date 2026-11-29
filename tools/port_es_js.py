#!/usr/bin/env python3
"""Port facthem.es's page scripts to facthem.eu: English, EU verdicts, groups, URLs.

    python3 tools/port_es_js.py [--es ../fact_them_fr]

Reads js/{ui,home,claim,profile,directory,mist}.js from the facthem.es repo and writes
the EU versions into js/. Every replacement must match exactly once or the script stops,
so a change on facthem.es that breaks the port is noticed instead of shipping Spanish.
js/stats.js is not ported here: it is hand-written for the EU dashboard wording.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

UI = [
    ("const BASE_URL = 'https://facthem.es';", "const BASE_URL = 'https://facthem.eu';"),
    ("new Intl.NumberFormat('es-ES', { useGrouping: 'always', maximumFractionDigits: 2 })",
     "new Intl.NumberFormat('en-GB', { useGrouping: 'always', maximumFractionDigits: 2 })"),
    ("const MES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sept', 'oct', 'nov', 'dic'];",
     "const MES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];"),
    ("x.toLocaleDateString('es-ES', { day: 'numeric', month: 'long', year: 'numeric' })",
     "x.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })"),
    # verdicts: the EU pipeline's keys; IMPRECISE / OUT_OF_CONTEXT are retired (as on facthem.es)
    ("""    { k: 'CONFIRMADO', l: 'Confirmado', long: 'Confirmado', i: '✓', c: 'var(--v-ok)' },
    { k: 'CONFIRMADO_CON_MATIZ', l: 'Con matiz', long: 'Confirmado con matiz', i: '≈', c: 'var(--v-matiz)' },
    { k: 'SOBREESTIMADO', l: 'Sobreestimado', long: 'Sobreestimado', i: '↑', c: 'var(--v-sobre)' },
    { k: 'SUBESTIMADO', l: 'Subestimado', long: 'Subestimado', i: '↓', c: 'var(--v-sub)', hatch: true },
    { k: 'IMPRECISO', l: 'Inexacto', long: 'Inexacto', i: '~', c: 'var(--v-impreciso)' },
    { k: 'DESCONTEXTUALIZADO', l: 'Descontextualizado', long: 'Descontextualizado', i: '⋯', c: 'var(--v-descontext)' },
    { k: 'FALSO', l: 'Falso', long: 'Falso', i: '✕', c: 'var(--v-falso)' },
    { k: 'NO_VERIFICABLE', l: 'No verificable', long: 'No verificable', i: '?', c: 'var(--v-nv)' },""",
     """    { k: 'CONFIRMED', l: 'Confirmed', long: 'Confirmed', i: '✓', c: 'var(--v-ok)' },
    { k: 'CONFIRMED_WITH_NUANCE', l: 'With nuance', long: 'Confirmed with nuance', i: '≈', c: 'var(--v-matiz)' },
    { k: 'OVERESTIMATED', l: 'Overestimated', long: 'Overestimated', i: '↑', c: 'var(--v-sobre)' },
    { k: 'UNDERESTIMATED', l: 'Underestimated', long: 'Underestimated', i: '↓', c: 'var(--v-sub)', hatch: true },
    { k: 'FALSE', l: 'False', long: 'False', i: '✕', c: 'var(--v-falso)' },
    { k: 'UNVERIFIABLE', l: 'Unverifiable', long: 'Unverifiable', i: '?', c: 'var(--v-nv)' },"""),
    ("return VK[k] ? k : 'NO_VERIFICABLE'; };", "return VK[k] ? k : 'UNVERIFIABLE'; };"),
    ("""    CONFIRMADO: 'Los datos respaldan la afirmación.',
    CONFIRMADO_CON_MATIZ: 'Es esencialmente cierta, pero le falta contexto o precisión.',
    SOBREESTIMADO: 'La cifra real es menor que la afirmada.',
    SUBESTIMADO: 'La cifra real es mayor que la afirmada.',
    IMPRECISO: 'La afirmación contiene datos inexactos.',
    DESCONTEXTUALIZADO: 'El dato es real, pero sacado de su contexto cambia de sentido.',
    FALSO: 'Los datos contradicen la afirmación.',
    NO_VERIFICABLE: 'No hay datos públicos suficientes para comprobarla.',""",
     """    CONFIRMED: 'The data supports the claim.',
    CONFIRMED_WITH_NUANCE: 'Essentially true, but it lacks context or precision.',
    OVERESTIMATED: 'The real figure is lower than claimed.',
    UNDERESTIMATED: 'The real figure is higher than claimed.',
    FALSE: 'The data contradicts the claim.',
    UNVERIFIABLE: "There isn't enough public data to check it.","""),
    ("""    agriculture: 'Agricultura', defence: 'Defensa', economy: 'Economía', energy: 'Energía',
    environment: 'Medio ambiente', equality: 'Igualdad', health: 'Salud', housing: 'Vivienda',
    human_rights: 'Derechos humanos', industry_and_labour: 'Industria y empleo',
    internal_affairs: 'Asuntos internos', international_relations: 'Relaciones exteriores',
    justice_and_corruption: 'Justicia y anticorrupción', migration: 'Migración', other: 'Otros',
    social_policy: 'Política social', transport: 'Transporte',""",
     """    agriculture: 'Agriculture', defence: 'Defence', economy: 'Economy', energy: 'Energy',
    environment: 'Environment', equality: 'Equality', health: 'Health', housing: 'Housing',
    human_rights: 'Human rights', industry_and_labour: 'Industry & jobs',
    internal_affairs: 'Home affairs', international_relations: 'Foreign affairs',
    justice_and_corruption: 'Justice & corruption', migration: 'Migration', other: 'Other',
    social_policy: 'Social policy', transport: 'Transport', trade: 'Trade',"""),
    ("""    PSOE: '#d9474f', PP: '#3d8fd1', VOX: '#6fb043', SUMAR: '#d8437a', 'EAJ-PNV': '#3f9a5c', ERC: '#e0a63c',
    BNG: '#79b6de', Podemos: '#8a5fb8', 'EH Bildu': '#3dae9b', 'JxCAT-JUNTS': '#3fb6b0',""",
     """    EPP: '#3d7fd1', 'S&D': '#e0474f', PfE: '#2f4f9a', ECR: '#2aa6d6', Renew: '#f2c230',
    'Greens/EFA': '#58b04a', 'The Left': '#b5283b', ESN: '#6b4a2e', 'Non-attached': '#8b95a3',"""),
    # politician slugs fold more accents on facthem.eu (= build_claims.slugify_politician)
    ("""  function slugifyPolitician(name, partido = '') {
    const s = fold(""",
     """  const FOLD_POL = [['á', 'a'], ['à', 'a'], ['ä', 'a'], ['â', 'a'], ['ã', 'a'], ['å', 'a'], ['é', 'e'], ['è', 'e'],
    ['ë', 'e'], ['ê', 'e'], ['í', 'i'], ['ì', 'i'], ['ï', 'i'], ['î', 'i'], ['ó', 'o'], ['ò', 'o'], ['ö', 'o'], ['ô', 'o'],
    ['õ', 'o'], ['ú', 'u'], ['ù', 'u'], ['ü', 'u'], ['û', 'u'], ['ñ', 'n'], ['ç', 'c']];
  function slugifyPolitician(name, partido = '') {
    const s = FOLD_POL.reduce((a, [x, y]) => a.replaceAll(x, y), """),
    ("""`${name} ${partido}`.trim().toLowerCase()).replace(/[^a-z0-9\\s-]/g, '');
    return words(s).join('-').replace(/-+/g, '-').replace(/^-+|-+$/g, '') || 'desconocido';""",
     """`${name} ${partido}`.trim().toLowerCase()).replace(/[^a-z0-9\\s-]/g, '');
    return words(s).join('-').replace(/-+/g, '-').replace(/^-+|-+$/g, '') || 'unknown';"""),
    ("""  const EMOJI = { CONFIRMADO: '✅', CONFIRMADO_CON_MATIZ: '⚠️', FALSO: '❌', DESCONTEXTUALIZADO: '🟠',
    IMPRECISO: '🔸', NO_VERIFICABLE: '❓', SOBREESTIMADO: '🟠', SUBESTIMADO: '🟠' };""",
     """  const EMOJI = { CONFIRMED: '✅', CONFIRMED_WITH_NUANCE: '⚠️', FALSE: '❌', UNVERIFIABLE: '❓',
    OVERESTIMATED: '🟠', UNDERESTIMATED: '🟠' };"""),
    ("const shareTextOf = (name, party, text, verdict, verb = 'ha afirmado') => {",
     "const shareTextOf = (name, party, text, verdict, verb = 'said') => {"),
    ("return `🔍 ${name || 'Un político'}${party", "return `🔍 ${name || 'An MEP'}${party"),
    ("""    'economía': ['#Economía', '#Datos'], 'sanidad': ['#Sanidad', '#Salud'], 'educación': ['#Educación'],
    'vivienda': ['#Vivienda'], 'inmigración': ['#Inmigración'], 'medio_ambiente': ['#MedioAmbiente', '#Clima'],
    'política_social': ['#PolíticaSocial'], 'justicia_y_corrupción': ['#Justicia'], 'seguridad': ['#Seguridad'],
    'defensa': ['#Defensa'], 'trabajo': ['#Empleo', '#Trabajo'], 'pensiones': ['#Pensiones'],
    'infraestructuras': ['#Infraestructuras'], 'hacienda': ['#Hacienda', '#Impuestos'],
    'industria_y_trabajo': ['#Empleo'], 'igualdad': ['#Igualdad'], 'interior': ['#Seguridad'],
    'relaciones_internacionales': ['#PolíticaExterior'], 'transporte': ['#Transporte'], 'agricultura': ['#Agricultura'],""",
     """    economy: ['#Economy', '#EU'], health: ['#Health'], housing: ['#Housing'], migration: ['#Migration'],
    environment: ['#Climate', '#Environment'], energy: ['#Energy'], defence: ['#Defence'],
    social_policy: ['#SocialPolicy'], justice_and_corruption: ['#RuleOfLaw'], industry_and_labour: ['#Jobs'],
    international_relations: ['#ForeignPolicy'], transport: ['#Transport'], agriculture: ['#Agriculture'],
    equality: ['#Equality'], human_rights: ['#HumanRights'], internal_affairs: ['#HomeAffairs'], trade: ['#Trade'],"""),
    ("const REGION_SKIP = new Set(['', 'no especificado', 'no especificada', 'sin especificar', 'ue', 'unión europea', 'union europea']);",
     "const REGION_SKIP = new Set(['', 'not specified', 'no especificado', 'eu', 'european union', 'europe', 'unión europea']);"),
    ("const REGION_STOP = new Set(['de', 'del', 'la', 'las', 'los', 'y', 'el']);",
     "const REGION_STOP = new Set(['of', 'the', 'and']);"),
    ("const TWEET_BUDGET = 280 - 6 - ' via @facthem_ES'.length;", "const TWEET_BUDGET = 280 - 6 - ' via @facthem_eu'.length;"),
    ("const who = name || 'Un político', pt =", "const who = name || 'An MEP', pt ="),
    ("""[`🔍 ${who}${h}${pt} ha afirmado: "`, `🔍 ${who}${h}${pt}: "`, `🔍 ${who}${h}: "`]""",
     """[`🔍 ${who}${h}${pt} said: "`, `🔍 ${who}${h}${pt}: "`, `🔍 ${who}${h}: "`]"""),
    ("""      `🔍 ${who}${pt} ha afirmado: "`, `🔍 ${who}${pt}: "`];""", """      `🔍 ${who}${pt} said: "`, `🔍 ${who}${pt}: "`];"""),
    ("encodeURIComponent(tweet)}&amp;via=facthem_ES`", "encodeURIComponent(tweet)}&amp;via=facthem_eu`"),
    ("&amp;url=${u}&amp;via=facthem_ES`", "&amp;url=${u}&amp;via=facthem_eu`"),
    ("""aria-expanded="false" aria-label="Compartir" data-url""", """aria-expanded="false" aria-label="Share" data-url"""),
    ("""data-copy="${esc(url)}">Copiar enlace</button>`""", """data-copy="${esc(url)}">Copy link</button>`"""),
    ("window.prompt('Copia el enlace:', copy.dataset.copy)", "window.prompt('Copy the link:', copy.dataset.copy)"),
    ("copy.textContent = 'Enlace copiado ✓';", "copy.textContent = 'Link copied ✓';"),
    ("copy.textContent = 'Copiar enlace'; closeShares();", "copy.textContent = 'Copy link'; closeShares();"),
    ("if (location.hostname !== 'facthem.es') return false;   // R2 CORS allows facthem.es only",
     "return false;   // facthem.eu has no live broadcasts"),
    ("${p.k ? ` · ${p.k} afirmaciones` : ''}", "${p.k ? ` · ${p.k} claim${p.k === 1 ? '' : 's'}` : ''}"),
    ("'<li class=\"none\">Nadie coincide.</li>'", "'<li class=\"none\">No one matches.</li>'"),
    ("const a = `${el.dataset.u || 'contacto'}@${el.dataset.d || 'facthem.es'}`;",
     "const a = `${el.dataset.u || 'contact'}@${el.dataset.d || 'facthem.es'}`;"),
]

CLAIM = [
    ('aria-label="Afirmación anterior">←</a>', 'aria-label="Previous claim">←</a>'),
    ('aria-label="Afirmación siguiente">→</a>', 'aria-label="Next claim">→</a>'),
]

PROFILE = [
    ("b.title = 'Girar otra vez';", "b.title = 'Spin again';"),
]

DIRECTORY = [
    ("const sorters = { az: (a, b) => a.o.localeCompare(b.o, 'es'), k: (a, b) => b.k - a.k || a.o.localeCompare(b.o, 'es'), m: (a, b) => b.m - a.m || a.o.localeCompare(b.o, 'es') };",
     "const sorters = { az: (a, b) => a.o.localeCompare(b.o, 'en'), k: (a, b) => b.k - a.k || a.o.localeCompare(b.o, 'en') };"),
    ("""$('d-n').innerHTML = `<strong>${fmt(shown.length)}</strong> representante${shown.length === 1 ? '' : 's'}`
      + (approx && shown.length ? ' <span class="muted">· parecidos a tu búsqueda</span>' : '');""",
     """$('d-n').innerHTML = `<strong>${fmt(shown.length)}</strong> MEP${shown.length === 1 ? '' : 's'}`
      + (approx && shown.length ? ' <span class="muted">· close to your search</span>' : '');"""),
    # facthem.eu adds a country filter (#d-c) next to the group one (#d-p)
    ("const st = { q: '', p: '', o: 'az' };", "const st = { q: '', p: '', c: '', o: 'az' };"),
    ("$('d-q').value = st.q; $('d-p').value = st.p; $('d-o').value = st.o;",
     "$('d-q').value = st.q; $('d-p').value = st.p; $('d-c').value = st.c; $('d-o').value = st.o;"),
    ("const items = [...list.children].map(li => { const a = li.firstElementChild; return { li, o: a.dataset.o, p: a.dataset.p, k: +a.dataset.k, m: +a.dataset.m, q: a.dataset.q }; });",
     "const items = [...list.children].map(li => { const a = li.firstElementChild; return { li, o: a.dataset.o, p: a.dataset.p, c: a.dataset.c, k: +a.dataset.k, q: a.dataset.q }; });"),
    ("const inParty = i => !st.p || i.p === st.p;", "const inParty = i => (!st.p || i.p === st.p) && (!st.c || i.c === st.c);"),
    ("const browsing = !!(st.q || st.p || st.o !== 'az');", "const browsing = !!(st.q || st.p || st.c || st.o !== 'az');"),
    ("$('d-p').addEventListener('change', e => { st.p = e.target.value; apply(); });",
     "$('d-p').addEventListener('change', e => { st.p = e.target.value; apply(); });\n  $('d-c').addEventListener('change', e => { st.c = e.target.value; apply(); });"),
]

HOME = [
    ("const sittingUrl = id => `${FT.BASE_URL}/sesion/${fileId(id)}.html`;",
     "const sittingUrl = id => `${FT.BASE_URL}/sitting/${fileId(id)}.html`;"),
    ("const cells = ['L', 'M', 'X', 'J', 'V', 'S', 'D'].map(d => `<span class=\"dow\">${d}</span>`);",
     "const cells = ['M', 'T', 'W', 'T', 'F', 'S', 'S'].map(d => `<span class=\"dow\">${d}</span>`);"),
    ("const title = calMonth.toLocaleDateString('es-ES', { month: 'long', year: 'numeric' });",
     "const title = calMonth.toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });"),
    ('aria-label="Mes anterior"', 'aria-label="Previous month"'),
    ('aria-label="Mes siguiente"', 'aria-label="Next month"'),
    ('<span><i></i>Pleno</span><span><i class="deb"></i>Debate</span>', '<span><i></i>Plenary sitting</span>'),
    ("`<strong>${fmt(total)}</strong> afirmaciones` : `<strong>${fmt(visible.length)}</strong> de ${fmt(total)}`",
     "`<strong>${fmt(total)}</strong> claims` : `<strong>${fmt(visible.length)}</strong> of ${fmt(total)}`"),
    ("'<p class=\"empty\">Ninguna afirmación coincide con estos filtros.</p>'", "'<p class=\"empty\">No claims match these filters.</p>'"),
    ("$('#s-eyebrow').textContent = s.tipo === 'PL' ? `Congreso de los Diputados${s.leg ? ` · ${s.leg} Legislatura` : ''}` : 'Debate electoral';",
     "$('#s-eyebrow').textContent = `European Parliament${s.leg ? ` · ${s.leg} term` : ''}`;"),
    ("ss.length > 1 ? `${s.title} · ${ss.length} sesiones` : s.title;", "ss.length > 1 ? `${s.title} · ${ss.length} sittings` : s.title;"),
    (">Diario de sesiones${ss.length > 1", ">Verbatim report${ss.length > 1"),
    ("shareMenu(url, `${s.title}: ${n} afirmaciones verificadas en Facthem`, '<span>Compartir</span>');",
     "shareMenu(url, `${s.title}: ${n} claims fact-checked on Facthem`, '<span>Share</span>');"),
    ("`${s.title} — ${n} afirmaciones verificadas | Facthem`;", "`${s.title}: ${n} claims fact-checked | Facthem`;"),
]

MIST = [  # EU palette: navy and steel fog with a little gold (DESIGN.md)
    ("const COLORS = ['217,112,138', '185,155,160', '215,195,198', '160,110,125', '170,70,100', '140,100,110'];",
     "const COLORS = ['120,150,195', '165,182,210', '205,215,232', '90,118,165', '224,180,58', '110,135,175'];"),
]

FILES = {"ui.js": UI, "claim.js": CLAIM, "profile.js": PROFILE, "directory.js": DIRECTORY, "home.js": HOME, "mist.js": MIST}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--es", default=str(ROOT.parent / "fact_them_fr"))
    es = Path(ap.parse_args().es)
    bad = 0
    for name, reps in FILES.items():
        src = (es / "js" / name).read_text(encoding="utf-8")
        for a, b in reps:
            n = src.count(a)
            if n != 1:
                print(f"  ! {name}: expected 1 match, found {n}: {a[:70]!r}")
                bad += 1
                continue
            src = src.replace(a, b)
        header = (f"/* Ported from facthem.es js/{name} by tools/port_es_js.py: edit there or in the "
                  f"port table, not here. */\n")
        (ROOT / "js" / name).write_text(header + src, encoding="utf-8")
        print(f"  js/{name} ← facthem.es ({len(reps)} replacements)")
    if bad:
        sys.exit(f"{bad} replacement(s) did not match: facthem.es changed, update the port table")


if __name__ == "__main__":
    main()
