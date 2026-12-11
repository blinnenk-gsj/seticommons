(function () {
  var el = document.getElementById('home-net');
  if (!el || !window.OpenSETINetwork) return;
  var go = function () { OpenSETINetwork.mount(el, { mini: true }); };
  if ('IntersectionObserver' in window) {
    var io = new IntersectionObserver(function (es) { if (es[0].isIntersecting) { io.disconnect(); go(); } }, { rootMargin: '200px' });
    io.observe(el);
  } else go();
})();

// A catalogue dot can be selected by pointer. The two arrow buttons step
// through every target, including binaries with nearly identical coordinates.
(function () {
  const sky = document.querySelector('[data-sky]');
  if (!sky) return;
  const plate = sky.querySelector('svg'), reticle = sky.querySelector('.sky-target');
  const stars = Array.from(plate.querySelectorAll('[data-id]')).reverse();
  const link = sky.querySelector('.sky-link'), leader = reticle.querySelector('.star-callout');
  const name = reticle.querySelector('.star-name'), info = reticle.querySelector('.star-distance');
  let index = 0;
  function select(i) {
    index = (i + stars.length) % stars.length;
    const star = stars[index], data = star.dataset;
    const x = star.cx.baseVal.value, y = star.cy.baseVal.value;
    const side = x > 320 ? -1 : 1, top = y < 170 ? 1 : -1;
    reticle.setAttribute('transform', 'translate(' + x + ' ' + y + ')');
    leader.setAttribute('transform', 'scale(' + side + ' ' + -top + ')');
    name.textContent = data.name;
    info.textContent = data.dist + ' ly · ' + data.type;
    [name, info].forEach((t, n) => {
      t.setAttribute('x', side * 102);
      t.setAttribute('y', top * 62 - 2 + n * 20);
      t.setAttribute('text-anchor', side < 0 ? 'end' : 'start');
    });
    // Keep long source identifiers inside the projected area at phone widths.
    const room = (side < 0 ? x : 640 - x) - 119;
    for (const t of [name, info]) {
      const full = t.textContent;
      for (let limit = full.length; limit > 4 && t.getComputedTextLength() > room; limit--)
        t.textContent = full.slice(0, limit - 2) + '…';
    }
    const mask = reticle.querySelector('.sky-label');
    const width = Math.ceil(Math.max(name.getComputedTextLength(), info.getComputedTextLength())) + 10;
    mask.setAttribute('width', width);
    mask.setAttribute('x', side > 0 ? 97 : -97 - width);
    mask.setAttribute('y', top * 62 - 20);
    link.href = '/stars/' + data.id;
    link.querySelector('span').textContent = data.name;
    link.setAttribute('aria-label', 'Explore ' + data.name + ', ' + data.dist + ' light years');
    sky.querySelectorAll('[data-beacon]').forEach(b => {
      const star = stars.find(s => s.dataset.id === b.dataset.beacon);
      const dx = (star.cx.baseVal.value - x) * side;
      const dy = star.cy.baseVal.value - y;
      b.classList.toggle('obscured', data.id === b.dataset.beacon ||
        (dx > -30 && dx < 335 && Math.abs(dy - top * 62) < 55));
    });
  }
  sky.querySelectorAll('[data-step]').forEach(b => b.addEventListener('click', () => select(index + Number(b.dataset.step))));
  window.addEventListener('resize', () => select(index));
  if (document.fonts) document.fonts.ready.then(() => select(index));
  else select(index);
  plate.addEventListener('click', e => {
    const m = plate.getScreenCTM();
    if (!m) return;
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse());
    let match = -1, closest = 24;
    stars.forEach((s,i) => {
      const d = Math.hypot(s.cx.baseVal.value - p.x, s.cy.baseVal.value - p.y);
      if (d < closest) { closest = d; match = i; }
    });
    if (match !== -1) select(match);
  });
})();
