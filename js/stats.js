/* Statistics: the facthem.es card dashboard (fact_them_fr/js/stats.js), with the
   wording of the current facthem.eu dashboard (renderDashboard in js/app.js), card
   for card. Data: dashboard_stats.stats from the backend (same fields as facthem.es).

   renderStats(stats, people) is pure (data in, HTML out). The build runs it under
   Node to prerender statistics.html, so the cards are in the HTML without JS; in the
   browser this file only renders if that did not happen, and animates the cards in.
   `people` maps a display name to a profile URL so card values link to profiles. */
(function (root) {
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#x27;' };
  const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ESC[c]);

  function renderStats(s, people = {}) {
    const TOPICS = {
      agriculture: 'Agriculture', defence: 'Defence', economy: 'Economy', energy: 'Energy', environment: 'Environment',
      equality: 'Equality', health: 'Health', housing: 'Housing', human_rights: 'Human rights',
      industry_and_labour: 'Industry & jobs', internal_affairs: 'Home affairs', international_relations: 'Foreign affairs',
      justice_and_corruption: 'Justice & corruption', migration: 'Migration', other: 'Other',
      social_policy: 'Social policy', transport: 'Transport', trade: 'Trade',
    };
    const GROUPS = { PPE: 'EPP', 'Verts/ALE': 'Greens/EFA', NI: 'Non-attached', 'Cargo de Gobierno': 'Commission', 'EU Commission': 'Commission', 'European Commission': 'Commission' };
    const group = g => g ? (GROUPS[g] ?? g) : '';
    const snakeToLabel = x => String(x || '').replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
    const topic = n => n ? (TOPICS[n] ?? snakeToLabel(n)) : '-';
    const num = n => new Intl.NumberFormat('en-GB').format(n || 0);
    const formatNombre = str => { const p = String(str ?? '').split(','); return p.length === 2 ? `${p[1].trim()} ${p[0].trim()}` : String(str ?? ''); };
    const fdate = f => new Date(`${f}T12:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });

    // A person's label; links to their profile when the build knows it.
    const who = (name, g) => {
      if (!name) return '-';
      const n = formatNombre(name), url = people[n];
      const label = `${n}${g ? ` · ${group(g)}` : ''}`;
      return url ? `<a href="${esc(url)}">${esc(label)}</a>` : esc(label);
    };
    const polObj = o => who(o?.name, o?.grupo_parlamentario || o?.partido);
    const d = f => s[f] || {};
    const pol = f => polObj(d(f));

    // ── Card templates (= facthem.es stats.js; values are pre-escaped HTML) ──
    const desc = t => t ? `<p class="sc-desc">${t}</p>` : '';
    const sub = (t, bad) => `<p class="sc-sub${bad ? ' bad' : ''}">${esc(t)}</p>`;
    const card = (title, value, subtitle, bad = false, description = '', rows = []) =>
      `<article class="sc"><h3 class="sc-title">${title}</h3><p class="sc-value">${value}</p>${sub(subtitle, bad)}`
      + (rows.length ? `<div class="sc-events">${rows.map(r => `<div><span class="sc-k">${esc(r.label)}</span><p class="sc-value sc-sm">${r.value}</p>${sub(r.sub, bad)}</div>`).join('')}</div>` : '')
      + `${desc(description)}</article>`;
    const dual = (title, f, noun, bad, kw, description) => {
      const v = d(f + '_volumen'), t = d(f + '_tasa');
      return `<article class="sc sc-dual"><h3 class="sc-title">${title}</h3><div class="sc-cols">
        <div><span class="sc-k">By volume</span><p class="sc-value">${pol(f + '_volumen')}</p>${sub(`${num(v.count)} ${noun}`, bad)}</div>
        <div><span class="sc-k">By rate</span><p class="sc-value">${pol(f + '_tasa')}</p>${sub(`${Math.round((t.rate || 0) * 100)}% ${kw} · ${num(t.count)} of ${num(t.total)} claims`, bad)}</div>
      </div>${desc(description)}</article>`;
    };
    const groupDual = (title, volF, noun, rateF, bad, description) => {
      const v = d(volF), t = d(rateF);
      if (!t.name) return card(title, esc(group(v.name) || '-'), `${num(v.count)} ${noun}`, bad, description);
      return `<article class="sc sc-dual"><h3 class="sc-title">${title}</h3><div class="sc-cols">
        <div><span class="sc-k">By volume</span><p class="sc-value">${esc(group(v.name) || '-')}</p>${sub(`${num(v.count)} ${noun}`, bad)}</div>
        <div><span class="sc-k">By rate</span><p class="sc-value">${esc(group(t.name))}</p>${sub(`${Math.round((t.rate || 0) * 100)}% of its claims · ${num(t.count)} of ${num(t.total)}`, bad)}</div>
      </div>${desc(description)}</article>`;
    };
    const breakdown = (title, value, subtitle, rows, description) =>
      `<article class="sc"><h3 class="sc-title">${title}</h3><p class="sc-value sc-big">${esc(value)}</p>${sub(subtitle, true)}
        <ul class="sc-rows">${rows.map(r => `<li><span>${esc(r.label)}</span><span class="n">${num(r.count)}</span><span class="p">${r.pct}%</span></li>`).join('')}</ul>${desc(description)}</article>`;
    const list = (title, rows, description) =>
      `<article class="sc sc-list"><h3 class="sc-title">${title}</h3><ul class="sc-table">${rows.map(r => `<li><span>${esc(r.a)}</span><span class="n">${esc(r.b)}</span></li>`).join('')}</ul>${desc(description)}</article>`;
    const topicsList = rows =>
      `<article class="sc sc-list sc-wide"><h3 class="sc-title">Groups by topic</h3><ul class="sc-table sc-table-3">
        <li class="hd"><span></span><span>Dominant</span><span>Most focused</span></li>
        ${rows.map(r => `<li><span>${esc(r.t)}</span><span>${esc(r.dom)}</span><span>${esc(r.foc)}</span></li>`).join('')}</ul>
        ${desc('The main link between the groups and each topic of debate. Dominant: the most claims on that topic. Most focused: the group that gives it the most weight relative to its total activity.')}</article>`;

    // ── Derived figures (= facthem.es renderStats) ──────────────────────────
    const total = s.total_claims || 0;
    const falsos = s.total_falsos || 0, sobre = s.total_sobreestimados || 0, subest = s.total_subestimados || 0;
    const incorrectos = s.total_incorrectos || (falsos + sobre + subest), confirm = s.total_confirmados || 0;
    const pct = (rate, count) => typeof rate === 'number' ? Math.round(rate * 100) : total ? Math.round(count / total * 100) : 0;
    const pick = (...fs) => fs.map(d).find(o => Object.keys(o).length) || {};
    const event = (e, noun) => e?.politico ? { value: who(e.politico, e.grupo_parlamentario || e.partido), sub: `${num(e.count)} ${noun} in the plenary of ${fdate(e.fecha)}` } : { value: '-', sub: '-' };
    const eventRows = (e, noun) => e?.politico ? [{ label: 'Last month', ...event(e, noun) }] : [];
    // 'Last month': computed by the site build (build_site.stats_last_month), like facthem.es
    const m = f => s[f + '_last_month'];
    const monthRow = (o, value, subText) => o ? [{ label: 'Last month', value, sub: subText }] : [];
    const mGroup = m('top_partido_claims'), mPol = m('top_politico_claims'), mTema = m('top_tema'), mTemaF = m('top_tema_falso'),
      mConf = s.confirmado_last_month, mTfr = m('top_tema_falso_rate'), mCun = m('top_politico_cunado');
    const cb = event(s.combo_breaker, 'confirmed'), bc = event(s.bocachancla, 'false claims');
    const tfr = s.top_tema_falso_rate || {}, cun = d('top_politico_cunado');
    const mv = d('top_politico_matraca_volumen'), mt = d('top_politico_matraca_tasa');
    const inexVol = pick('top_politico_inexacto_volumen', 'top_politico_impreciso_volumen');
    const inexTasa = pick('top_politico_inexacto_tasa', 'top_politico_impreciso_tasa');
    const groupInex = pick('top_partido_inexacto', 'top_partido_impreciso');
    const temas = (s.temas_por_volumen || []).map(t => ({ t: topic(t.tema), dom: group(t.partido_dominante) || '—', foc: group(t.partido_especializado) || '—' }));
    const porGrupo = (s.claims_por_partido || []).filter(p => p.count >= 40).map(p => ({ a: group(p.partido), b: num(p.count) }));

    return `
    <header class="page-head">
      <h1>Overall statistics</h1>
      <p class="muted">${num(total)} claims fact-checked in ${num(s.total_sessions)} sittings · 10th parliamentary term</p>
    </header>
    <div class="sgrid">
      ${card('Group with most claims', esc(group(d('top_partido_claims').name) || '-'), `${num(d('top_partido_claims').count)} claims in total`, false, 'The political group that has made the most claims in total.',
        monthRow(mGroup, esc(group(mGroup?.name)), `${num(mGroup?.count)} claims`))}
      ${card('Politician with most claims', pol('top_politico_claims'), `${num(d('top_politico_claims').count)} claims in total`, false, 'The politician who has made the most claims in total.',
        monthRow(mPol, polObj(mPol), `${num(mPol?.count)} claims`))}
      ${card('Most frequent topic', esc(topic(d('top_tema').name)), `${num(d('top_tema').count)} mentions`, false, 'The topic with the most claims made about it.',
        monthRow(mTema, esc(topic(mTema?.name)), `${num(mTema?.count)} mentions`))}
      ${dual('Politician with most false claims', 'top_politico_falso', 'false or misleading', true, 'false', 'The politician with the most claims verified as false or misleading.')}
      ${groupDual('Group with most false claims', 'top_partido_falso', 'false or misleading', 'top_partido_falso_tasa', true, 'The group with the most claims verified as false or misleading.')}
      ${breakdown('Falsehood rate', `${pct(s.incorrecto_rate_global, incorrectos)}%`, `${num(incorrectos)} of ${num(total)} claims wrong`, [
        { label: 'False', count: falsos, pct: pct(s.falso_rate_global, falsos) },
        { label: 'Overestimated', count: sobre, pct: pct(s.sobreestimado_rate_global, sobre) },
        { label: 'Underestimated', count: subest, pct: pct(s.subestimado_rate_global, subest) },
      ], 'Combines false, overestimated and underestimated claims over the total number of claims.')}
      ${card('Most contested topic', esc(topic(d('top_tema_falso').name)), `${num(d('top_tema_falso').count)} false claims`, true, 'The topic where the most false claims have been found.',
        monthRow(mTemaF, esc(topic(mTemaF?.name)), `${num(mTemaF?.count)} false claims`))}
      ${dual('The Master of Evasion', 'top_politico_nv', 'unverifiable claims', false, 'unverifiable', 'The politician who makes the most claims that cannot be checked for lack of concrete data.')}
      ${card('Truth rate', `${pct(s.confirmado_rate_global, confirm)}%`, `${num(confirm)} of ${num(total)} claims`, false, 'Share of claims verified as completely true.',
        monthRow(mConf, `${Math.round((mConf?.rate || 0) * 100)}%`, `${num(mConf?.count)} of ${num(mConf?.total)} claims`))}
      ${groupDual('Most confirmed group', 'top_partido_confirmado', 'confirmed', 'top_partido_confirmado_tasa', false, 'The group with the most claims verified as completely true.')}
      ${groupDual('Most slippery group', 'top_partido_nv', 'unverifiable claims', 'top_partido_nv_tasa', false, 'The group that makes the most claims that cannot be checked.')}
      ${card('The Mother of All Hoaxes', esc(topic(tfr.name)), `${Math.round((tfr.rate || 0) * 100)}% false`, true, 'The topic where politicians lie most brazenly, in proportion.',
        monthRow(mTfr, esc(topic(mTfr?.name)), `${Math.round((mTfr?.rate || 0) * 100)}% false`))}
      ${dual('The Grand Nuancer', 'top_politico_matiz', 'confirmed with nuance', false, 'confirmed with nuance', 'The politician who most often says something true… with an important "but".')}
      ${groupDual('The "yes, but…" group', 'top_partido_matiz', 'confirmed with nuance', 'top_partido_matiz_tasa', false, 'The group that piles up the most half-truths.')}
      ${card('Combo Breaker', cb.value, cb.sub, false, 'The politician who racked up the most confirmed claims in a single plenary.', eventRows(s.combo_breaker_last_month, 'confirmed'))}
      ${card('The Loose Cannon', bc.value, bc.sub, true, 'The politician who strung together the most false claims in a single plenary.', eventRows(s.bocachancla_last_month, 'false claims'))}
      ${dual('The Chief Exaggerator', 'top_politico_sobre', 'overestimated figures', true, 'overestimated', 'The politician who most often inflates real figures to make them sound more dramatic.')}
      ${groupDual('The Inflated Figures Group', 'top_partido_sobre', 'overestimations', 'top_partido_sobre_tasa', true, 'The group that most often overstates figures that are really smaller.')}
      ${groupDual('The Massaged Numbers Group', 'top_partido_subest', 'underestimations', 'top_partido_subest_tasa', true, 'The group that most often plays down real figures.')}
      ${card('The Armchair Expert', pol('top_politico_cunado'), `${num(cun.count)} topics · ${Math.round((cun.rate || 0) * 100)}% of the total`, false, 'The politician with an opinion on absolutely everything, like the know-it-all uncle at Christmas.',
        monthRow(mCun, polObj(mCun), `${num(mCun?.count)} topics · ${Math.round((mCun?.rate || 0) * 100)}% of the total`))}
      ${dual('The Downplayer', 'top_politico_subest', 'underestimated figures', true, 'underestimated', 'The politician who most often shrinks real figures to make them sound less serious.')}
      ${groupInex.name ? card('Group that most exaggerates or downplays', esc(group(groupInex.name)), `${num(groupInex.count)} overestimated or underestimated figures`, false, 'The group with the most overestimated or underestimated claims.') : ''}
      ${(mv.name || mt.name) ? `<article class="sc sc-dual"><h3 class="sc-title">The One-Track Mind</h3><div class="sc-cols">
        <div><span class="sc-k">By volume</span><p class="sc-value">${polObj(mv)}</p>${sub(mv.name ? `${num(mv.count)} claims on ${topic(mv.tema)}` : '-')}</div>
        <div><span class="sc-k">By rate</span><p class="sc-value">${polObj(mt)}</p>${sub(mt.name ? `${Math.round((mt.rate || 0) * 100)}% on ${topic(mt.tema)} · ${num(mt.count)} of ${num(mt.total)} claims` : '-')}</div>
      </div>${desc('The politician most obsessed with a single topic.')}</article>` : ''}
      <article class="sc sc-dual"><h3 class="sc-title">The Master of Empty Words</h3><div class="sc-cols">
        <div><span class="sc-k">By volume</span><p class="sc-value">${polObj(inexVol)}</p>${sub(`${num(inexVol.count)} overestimated or underestimated figures`)}</div>
        <div><span class="sc-k">By rate</span><p class="sc-value">${polObj(inexTasa)}</p>${sub(`${Math.round((inexTasa.rate || 0) * 100)}% over- or underestimated · ${num(inexTasa.count)} of ${num(inexTasa.total)} claims`)}</div>
      </div>${desc('The politician with the most overestimated or underestimated claims: figures that are not the real ones.')}</article>
      ${dual('The Hustler', 'top_politico_descont', 'highly misleading claims', true, 'high potential to mislead', 'The politician with the most claims that, according to the check, have a high potential to mislead (even when the figure is real).')}
      ${topicsList(temas)}
      ${list('Claims by group', porGrupo, 'Total claims recorded for each political group.')}
    </div>`;
  }

  if (typeof module !== 'undefined' && module.exports) { module.exports = { renderStats }; return; }

  const el = root.document.getElementById('stats');
  if (!el) return;
  if (!el.querySelector('.sgrid')) {
    const data = root.document.getElementById('stats-data');
    if (data) el.innerHTML = renderStats(JSON.parse(data.textContent));
  }
  // Cards rise in as they scroll into view (= facthem.es).
  if (!root.matchMedia('(prefers-reduced-motion: reduce)').matches && 'IntersectionObserver' in root) {
    const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); } }), { rootMargin: '0px 0px -40px 0px' });
    el.querySelectorAll('.sc').forEach((c, i) => { c.style.setProperty('--i', i % 3); io.observe(c); });
  } else {
    el.querySelectorAll('.sc').forEach(c => c.classList.add('in'));
  }
})(typeof window !== 'undefined' ? window : globalThis);
