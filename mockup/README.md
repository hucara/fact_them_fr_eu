# mockup → build_site.py

The facthem.eu redesign mockup (2026-11-27) has been promoted to the real build:

- `build_site.py` — the site generator (was `mockup/build_mockup.py`)
- `site_chrome.py` — shared markup (was `mockup/chrome.py`)
- `css/eu.css`, `js/filters.js`, `js/directory.js`, `js/stats.js` — EU files
- `css/site.css`, `js/ui.js`, `js/doc.js`, `assets/fonts/` — vendored from facthem.es
- `tools/fetch_mep_data.py` — MEP photos (`assets/photos/`) and committees (`data/mep_roles.json`)

Local preview from the pipeline database:

    python3 build_site.py --db ../fact_them_be/data/eu/parliament_eu.db
    python3 -m http.server 8774 -d _site
