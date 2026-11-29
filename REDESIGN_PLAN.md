# Facthem.eu redesign: port the facthem.es 2026 redesign

Branch `redesign-2026` in **fact_them_fr_eu**. Look and structure come from facthem.es
(`fact_them_fr`, `site_chrome.py`, `css/site.css`, `js/ui.js`), reskinned to the EU navy and gold
palette with the EU Lady Justice hero. Starting point: `mockup/` in this repo, built from real data
by `mockup/build_mockup.py`. Nothing goes to `main` without your go-ahead, because merging to
`main` deploys.

## Build status (2026-11-27)

The mockup is promoted to the real build (see `mockup/README.md`):
- **Generator:** `build_site.py` (with `site_chrome.py`) writes `_site/` from Supabase in CI, or from a local DB with `--db`.
- **Workflow:** `.github/workflows/build-claims.yml` runs `build_site.py` and deploys `_site/` only.
- **MEP data:** photos and committees are committed (`assets/photos/`, `data/mep_roles.json`) and refreshed by
  `tools/fetch_mep_data.py`.
- **Shared files:** `css/site.css`, `js/ui.js`, `js/doc.js` and the fonts are vendored from facthem.es.
- **Statistics:** the facthem.es cards, card for card in English (`js/stats.js`), prerendered with Node, including the
  "Last month" rows (`stats_last_month`).
- **Old links:** `?claim=`, `?politician=`, `?session=` and `?tab=` redirect (`REDIRECT_JS`, plus the `assets/claim-ids/` lookup
  files).

Checked against the local DB:
- 3,366 pages
- every old `claim/` (2,529), `politician/` (565) and `archive*` URL is still produced
- the old sitemap file names are kept (the sitemap index plus claims, politicians, static and hubs)
- JSON-LD parses on every page and there are no broken internal links
- browser check with no console errors

**Supabase loader:** checked by equivalence. A fake client served the pipeline SQLite through the same calls
(`from_/select/order/limit/gt/eq`), and the resulting `_site/` was **byte-identical** to the `--db` build (claim order is
now deterministic: by sitting, then id). Not yet run against the real Supabase: column types there (e.g. `fecha` as a
timestamp, `stats` as jsonb) are handled, but the first real run is in CI or locally with `SUPABASE_URL`/`SUPABASE_ANON`. The old SPA files (`index.html`, `js/app.js`, `css/style.css`, …) are still in
the repo but no longer deployed: remove them once the new build is live.

**Backend follow-ups:**
- `dashboard_stats` counts Commissioners as "MEP with most claims" (Kaja Kallas).
- The EU stats have no `top_partido_inexacto` value, so that card is skipped, as on facthem.es when it's missing.

## Decisions (2026-11-27)

- **Language:** English now, i18n-ready. Every visible string lives in one `STRINGS` table in
  `site_chrome.py` (and its mirror in `js/ui.js`). URLs stay unprefixed for English, so `/es/…` and
  `/de/…` can be added later with `hreflang` alternates and no moved URLs.
- **No live feeds:** there is no `/live`, no "On air" button and no live chip.
- **MEP data beyond claims:** **pay & allowances** (the same for every MEP, from the EP's official
  figures) and **committees & roles** (EP Open Data API). Side jobs/declarations and votes/attendance
  are left for later (see §9).
- **Look:** the facthem.es layout and components with EU tokens (navy `#0b111a` and gold `#e0b43a`).
- **Country and group hubs:** `/country/<slug>.html` (27 pages) and `/group/<slug>.html` (9 pages).

## 0. Ground rules (as on facthem.es)

- **No URL breaks.** Keep `claim/<slug>.html` (2 529), `politician/<slug>.html` (565) and
  `archive*.html`. Slugs come from the same `slugify()` / `slugify_politician()` in `build_claims.py`.
  Port `tools/site_check.py` from fact_them_fr and snapshot the current build before the rebuild.
  Allowed differences are additions only: new MEP profiles, hubs, stats and the directory.
- **Same SEO payload on claim pages:** `ClaimReview` JSON-LD, canonical, OG/Twitter, breadcrumbs
  and related links. Only the markup around them changes.
- **One stylesheet and one font:** copy `css/site.css` from facthem.es and add `css/eu.css`, which
  only overrides tokens and holds the few EU-only components (pay table, committee list, country
  grid). Inter is self-hosted, with no Google Fonts and no esm.sh.
- Content-hash cache busting (`asset()`), and the chrome is server-rendered (`site_chrome.py`).

## 1. Shared foundation

`site_chrome.py` for EU, ported from fact_them_fr:
- `BASE_URL = https://facthem.eu`, `@facthem_eu`, `og:locale en_GB`
- English verdict table keyed on the EU DB values: `CONFIRMED`, `CONFIRMED_WITH_NUANCE`,
  `OVERESTIMATED`, `UNDERESTIMATED`, `FALSE`, `UNVERIFIABLE` (plus `IMPRECISE`/`OUT_OF_CONTEXT`, should
  the EU pipeline start emitting them)
- nav: Sittings · MEPs · Countries · Statistics · Methodology
- footer: X / YouTube / TikTok `@facthem_eu`, Archive, Blog, About, Legal

`js/ui.js` is copied as is, with the strings moved into the shared table. `card()`, `vtag()`,
`stack()`, `legend()` and `share()` stay byte-compatible with JS, and the parity test is ported too.

## 2. Claim pages: `claim/<slug>.html`

The facthem.es claim layout:
- photo and share
- name, group and national party, and the claim
- verdict and the confidence bar
- What the data says / Errors / Missing context / Sources
- side column: "More from X in this sitting", "in other sittings", "All their claims"

It also adds:
- a quotable opening sentence: "{Name} ({group}, {country}) said in the European Parliament
  plenary of {date}: "…". Facthem verdict: {verdict}."
- `BreadcrumbList` JSON-LD
- `dateModified` and a visible "Checked on …" date
- an `appearance` link to the EP verbatim report (CRE) of that sitting

## 3. MEP profiles: `politician/<slug>.html`, now for all 720 sitting MEPs

- **Photo:** `https://www.europarl.europa.eu/mepphoto/<ep_id>.jpg`, downloaded at build time into
  `assets/photos/<ep_id>.jpg` (copyright EU, reuse allowed with attribution). It is shown with
  "Photo: © European Union – EP".
- Two foldable panels:
  - **Claims:** verdict bar and topics.
  - **Pay:** closed it shows €11,255 a month and €135,063 a year gross. Open, it shows the table:
    salary, EU tax and insurance, net, the general expenditure allowance, the daily subsistence
    allowance, the staff budget (not paid to the MEP) and travel; plus a note and the source (EP
    "About rules for Members", 2026 figures).
- **Committees & roles:** from `data.europarl.europa.eu/api/v2/meps/<id>`, current memberships
  only (committee member or substitute, delegations, group or EP bureau roles). Cached in a
  `mep_roles.json` that the backend refreshes weekly (`services/meps.py`).
- Links:
  - official EP profile (`sameAs`)
  - the MEP's country hub and political group hub
- **SEO title:** "{Name} MEP: salary, committees and fact-checked claims | Facthem". This targets
  the "<name> salary" and "<name> MEP" searches.
- JSON-LD: `Person` (`memberOf` the group and the national party, `jobTitle` "Member of the
  European Parliament", `nationality`, `image`, `sameAs` to the EP profile, Wikidata when known) plus
  `BreadcrumbList`.
- MEPs without claims are `index,follow`, and the pay and committees panels are the content.
- **Slug stability:** the 565 existing slugs must stay identical. New MEPs get theirs from the same
  function, and on a collision only the new MEP gets a suffix.

## 4. Directory and hubs

- `meps.html`: all MEPs prerendered (photo, name, group dot, country, claims count), with search,
  country and group filters, and A–Z or most-checked order (JS over the DOM).
- `country/<slug>.html`: "{Country}'s MEPs: who they are, what they earn, what they said". It shows
  the seat count, the MEPs by group, the latest claims by MEPs of that country, and its verdict bar.
  This is the national-traffic entry point.
- `group/<slug>.html`: the same layout per political group.
- **Pay explainer** `mep-salary.html`: "How much does an MEP earn in 2026?" It covers the full pay and
  allowances breakdown with sources, plus a comparison with national MPs (facthem.es already has the
  Spanish figures). It answers a high-volume query, uses `FAQPage` JSON-LD, and is linked from every
  profile's pay panel.

## 5. Home: `index.html` (sittings)

The facthem.es home without live:
- hero: EU Lady Justice, two-line slogan, "See the latest sitting" and "How we check", counters
  on desktop
- the sitting rail and calendar (Strasbourg and Brussels sittings)
- the bar and legend, filters, and the card grid

The latest sitting's cards are prerendered into the HTML. Old `?claim=` / `?politician=` / `?tab=`
links redirect with `REDIRECT_JS`.

`sesion/<id>.html` sitting pages, with `ItemList` JSON-LD and sitemap entries.

## 6. Stats: `statistics.html`

The facthem.es dashboard cards fed by the EU `dashboard_stats`. Added: by country and by group
(share of false or overstated claims). The numbers are written into the HTML at build time.

## 7. Other pages

`methodology.html`, `about.html`, `legal.html`, `blog.html` and the archive pages move to the
text-page template. `404.html` is added.

## 8. SEO / LLM SEO

- `llms.txt` and `llms-full.txt`
- `robots.txt` open, naming GPTBot, ClaudeBot and PerplexityBot
- a sitemap index with claims, politicians, hubs and static pages, and `lastmod` from the data
- Internal links: claim → MEP → country/group → other MEPs, a dense graph with no orphan pages.
- `og:image` per profile is the MEP photo, and the generic image elsewhere.
- Remove the third-party render path (esm.sh supabase client) from every static page. Only the
  home and stats fetch data.
- i18n later: `<link rel="alternate" hreflang>` slots exist in `head()` from day one.

## 8b. Where every figure on the mockup comes from (checked 2026-11-27)

| Shown | Source | Status |
|---|---|---|
| Pay: €11,255.26 gross, €8,772.70 net, €4,950 GEA, €359/day, €32,072 staff; 38.5% rule; pension from 63, 3.5%/yr, cap 70% | europarl.europa.eu/meps/en/about/meps | Verified on the page. Only the per-day amount and the staff budget carry "2026"; the rest say "currently". Re-check each January. |
| Photos | `europarl.europa.eu/mepphoto/<ep_id>.jpg` | 720/720 downloaded. EP legal notice: reuse allowed, commercial included, with the source credited. Keep the "© European Union – EP" credit. |
| Committees, delegations, roles, "since" dates | EP Open Data API v2 `/meps/<id>`, `/corporate-bodies/<id>` | 712/720 have memberships; 8 have none. Rate limit 500 req / 5 min, with backoff in the build. Group roles (e.g. ECR co-chair) currently sit in the committees list: separate them. |
| Country, group, national party | our DB (`politician`, from the EP full-list XML) | The Spain 60/61 and Denmark 16/15 gaps came from a **stale local DB copy** (4 Sep): 8 MEPs left since then and 8 replaced them, Antoni Comín (ES) in and Anders Vistisen (DK) out among them. A real bug was also behind it: `sync_meps` never marked departed MEPs inactive. **Fixed** in fact_them_be `services/meps.py` (`_deactivate_departed`, guarded against truncated lists; tests in `tests/services/test_meps.py`). Run a forced sync before the production build. |
| Seats per country (720) | 2024 apportionment, hard-coded in `COUNTRIES` | Sums to 720. Show it as "elects N", and count members from the data. |
| Flags | Unicode emoji built from the ISO code (no data needed) | Windows renders them as letters ("ES"). Production should use SVG flags (e.g. the MIT `flag-icons` set) or drop them. |
| Claims, verdicts, topics | our DB | 68 of 541 sample claims are missing. Their speakers are linked to `parliament_code='ES'` politician rows (31 Commission members, plus Spanish MEPs coded ES). Fix the linking in the EU pipeline, or include those rows with no `ep_id`. |
| Hero counters | sample of 3 sittings | Placeholder: production counts everything. |
| Sitting venue (Strasbourg/Brussels) | — | **Removed**: it was guessed from the weekday. If wanted, read it from the EP calendar / meeting API. |

## 9. Later (not in this pass)

- **Declarations of financial interests:** side jobs and income per MEP, from
  `api/v2/meps-declarations` (PDFs; needs parsing).
- **Votes and attendance:** HowTheyVote.eu data or EP roll-call votes.
- Translations (/es/ first: the Spanish MEPs already get traffic from facthem.es).

## 10. Verification before shipping

The build against Supabase must have:
- no URL removals
- JSON-LD that parses everywhere
- slug parity between Python and JS

Then a browser pass at 1280 px and 375 px on home, claim, profile (with and without claims),
directory, country, group, pay explainer, stats, text pages and 404, and Lighthouse SEO and
accessibility of at least 95 on a sample. Then a PR from `redesign-2026`, left unmerged.

## Order of work

mockup → 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 10. As on facthem.es, claim and profile pages come
first because they carry the URLs and the search traffic.
