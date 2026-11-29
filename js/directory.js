/* MEP directory: search, group and country filters, order. Over the prerendered list. */
(() => {
  const bar = document.querySelector('[data-dir]'), list = document.getElementById('dir');
  if (!bar || !list) return;
  const { norm } = window.FT;
  const q = bar.querySelector('[data-q]'), g = bar.querySelector('[data-filter="g"]'),
    c = bar.querySelector('[data-filter="c"]'), o = bar.querySelector('[data-order]'),
    n = bar.querySelector('[data-n]'), empty = document.querySelector('[data-empty]'),
    top = document.querySelector('.dir-top');
  const items = [...list.children].map(li => { const a = li.firstElementChild; return { li, ...a.dataset, k: +a.dataset.k }; });
  const apply = () => {
    const terms = norm(q.value).split(/\s+/).filter(Boolean);
    const shown = items.filter(i => (!g.value || i.g === g.value) && (!c.value || i.c === c.value) && terms.every(t => i.q.includes(t)));
    const set = new Set(shown);
    items.forEach(i => { i.li.hidden = !set.has(i); });
    shown.sort(o.value === 'k' ? (a, b) => b.k - a.k || a.o.localeCompare(b.o) : (a, b) => a.o.localeCompare(b.o))
      .forEach(i => list.appendChild(i.li));
    n.textContent = shown.length;
    empty.hidden = shown.length > 0;
    top.hidden = !!(terms.length || g.value || c.value);
  };
  [q, g, c, o].forEach(el => el.addEventListener(el === q ? 'input' : 'change', apply));
  const p = new URLSearchParams(location.search);   // ?q= is the WebSite SearchAction target
  if (p.get('q')) q.value = p.get('q');
  if (p.get('country')) c.value = p.get('country');
  apply();
})();
