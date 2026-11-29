/* Card filters over prerendered cards (home, sittings, profiles, hubs, claim side column).
   Every [data-cards] block holds <select data-filter="v|t|g|c"> and .card[data-v|t|g|c].
   No fetch: the HTML already has every card, so the page works without this file. */
(() => {
  document.querySelectorAll('[data-cards]').forEach(block => {
    const sels = [...block.querySelectorAll('select[data-filter]')];
    if (!sels.length) return;
    const cards = [...block.querySelectorAll('.card')];
    const n = block.querySelector('[data-n]'), empty = block.querySelector('[data-empty]');
    const apply = () => {
      const want = sels.map(s => [s.dataset.filter, s.value]).filter(([, v]) => v);
      let shown = 0;
      cards.forEach(c => { const ok = want.every(([k, v]) => c.dataset[k] === v); c.hidden = !ok; if (ok) shown++; });
      block.querySelectorAll('[data-group]').forEach(g => { g.hidden = !g.querySelector('.card:not([hidden])'); });
      if (n) n.textContent = shown;
      if (empty) empty.hidden = shown > 0;
    };
    sels.forEach(s => s.addEventListener('change', apply));
    // The verdict bar filters too: click a segment to show only that verdict.
    const bar = block.querySelector('.stack:not(.stack-static)'), vSel = sels.find(s => s.dataset.filter === 'v');
    if (bar && vSel) {
      bar.querySelectorAll('span').forEach(seg => {
        const k = [...vSel.options].find(o => seg.title.startsWith(o.textContent.replace(/ \(\d+\)$/, '') + ':'))?.value;
        if (!k) return;
        seg.style.cursor = 'pointer';
        seg.addEventListener('click', () => { vSel.value = vSel.value === k ? '' : k; apply(); });
      });
    }
  });
  // Sitting rail arrows
  document.querySelectorAll('[data-rail]').forEach(b => b.addEventListener('click', () =>
    document.getElementById('rail')?.scrollBy({ left: +b.dataset.rail * 600, behavior: 'smooth' })));
  // Centre the current sitting in the rail without scrolling the page itself
  const rail = document.getElementById('rail'), cur = rail?.querySelector('[aria-current="page"]');
  if (cur) rail.scrollLeft = cur.offsetLeft - rail.offsetLeft - (rail.clientWidth - cur.offsetWidth) / 2;
})();
