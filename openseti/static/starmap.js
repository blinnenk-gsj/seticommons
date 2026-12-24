/* The homepage globe: the stars within 10 parsecs at their real positions, with the Sun in the middle.
   A yellow star has work from volunteers and a line to the Sun. The rest are white. Data: /sky.json. */
(() => {
  "use strict";
  const box = document.querySelector("[data-starmap]");
  if (!box) return;
  const canvas = box.querySelector("canvas"), ctx = canvas.getContext("2d"), card = box.querySelector("[data-star-card]");
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const REACH = 32.7, REST = 6500, TURN = Math.PI * 2;
  let stars = [], yaw = .6, tilt = .38, focus = null, over = null, held = false, shown = true, last = 0, since = 0, drag = null, moved = 0;

  let W = 0, R = 1, unit = 1;
  function size() {
    W = canvas.clientWidth;
    const dpr = Math.min(2, devicePixelRatio || 1);
    canvas.width = canvas.height = Math.round(W * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    R = W / 2 - 10;
    unit = R / REACH;
  }
  // Seen from far away, so the edge of the globe is a true circle. Depth runs from 1 (nearest) to -1.
  function place(x, y, z) {
    const c = Math.cos(yaw), s = Math.sin(yaw), u = x * c - y * s, v = x * s + y * c;
    const ct = Math.cos(tilt), st = Math.sin(tilt);
    return [W / 2 + u * unit, W / 2 - (z * ct + v * st) * unit, (z * st - v * ct) / REACH];
  }
  function curve(at) {   // the far side of a line on the globe is fainter than the near side
    for (const near of [false, true]) {
      ctx.beginPath();
      let on = false;
      for (let a = 0; a <= 90; a++) {
        const p = place(...at(a / 90 * TURN));
        if ((p[2] >= 0) !== near) { on = false; continue; }
        on ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]);
        on = true;
      }
      ctx.strokeStyle = near ? "rgba(150,200,204,.15)" : "rgba(150,200,204,.055)";
      ctx.stroke();
    }
  }
  function dot(x, y, r, fill) { ctx.fillStyle = fill; ctx.beginPath(); ctx.arc(x, y, r, 0, TURN); ctx.fill(); }
  function draw() {
    if (!W) return;
    const m = W / 2, small = W < 420 ? .82 : 1;
    ctx.clearRect(0, 0, W, W);
    ctx.lineWidth = 1;
    const ball = ctx.createRadialGradient(m, m, 0, m, m, R);
    ball.addColorStop(0, "rgba(38,66,76,.5)");
    ball.addColorStop(.72, "rgba(20,36,43,.34)");
    ball.addColorStop(1, "rgba(30,54,62,.5)");
    dot(m, m, R, ball);
    for (let i = 0; i < 6; i++) { const a = i * Math.PI / 6; curve(t => [REACH * Math.cos(t) * Math.cos(a), REACH * Math.cos(t) * Math.sin(a), REACH * Math.sin(t)]); }
    for (const b of [-60, -30, 0, 30, 60]) { const h = b * Math.PI / 180; curve(t => [REACH * Math.cos(h) * Math.cos(t), REACH * Math.cos(h) * Math.sin(t), REACH * Math.sin(h)]); }
    ctx.strokeStyle = "rgba(150,200,204,.34)";
    ctx.beginPath(); ctx.arc(m, m, R, 0, TURN); ctx.stroke();

    for (const s of stars) s.p = place(s.x, s.y, s.z);
    stars.sort((a, b) => a.p[2] - b.p[2]);
    const lit = over || focus;
    for (const s of stars) if (s.reports) {
      const strong = s === lit, g = ctx.createLinearGradient(m, m, s.p[0], s.p[1]), top = strong ? 1 : .16 + .17 * (s.p[2] + 1);
      g.addColorStop(0, `rgba(247,228,99,${strong ? .5 : 0})`);
      g.addColorStop(1, `rgba(247,228,99,${top})`);
      ctx.strokeStyle = g;
      ctx.lineWidth = strong ? 1.5 : 1;
      ctx.beginPath(); ctx.moveTo(m, m); ctx.lineTo(s.p[0], s.p[1]); ctx.stroke();
    }
    for (const s of stars) {
      const d = (s.p[2] + 1) / 2;
      if (s.reports) dot(s.p[0], s.p[1], (2 + 1.5 * d) * small, `rgb(${Math.round(150 + 97 * d)},${Math.round(139 + 89 * d)},${Math.round(68 + 31 * d)})`);
      else dot(s.p[0], s.p[1], (1 + 1.1 * d) * small, `rgba(214,228,230,${.26 + .62 * d})`);
    }
    dot(m, m, 9, "rgba(255,255,255,.14)");
    dot(m, m, 4, "#fff");
    ctx.font = '500 13px "IBM Plex Sans", sans-serif';
    if (!lit || Math.hypot(lit.p[0] - m, lit.p[1] - m) > 30) label("Sun", m, m, 12, !!lit && lit.p[0] > m);
    if (lit) {
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(lit.p[0], lit.p[1], 9, 0, TURN); ctx.stroke();
      ctx.font = '600 15px "IBM Plex Sans", sans-serif';
      const wide = ctx.measureText(lit.name).width + 26;
      label(lit.name, lit.p[0], lit.p[1], 17, lit.p[0] < m ? lit.p[0] - wide > 0 : lit.p[0] + wide > W);
    }
  }
  function label(text, x, y, gap, left) {   // a dark edge keeps a name readable over anything behind it
    ctx.textAlign = left ? "right" : "left";
    ctx.lineJoin = "round"; ctx.lineWidth = 5; ctx.strokeStyle = "rgba(10,18,22,.92)";
    ctx.strokeText(text, x + (left ? -gap : gap), y + 5);
    ctx.fillStyle = "#fff";
    ctx.fillText(text, x + (left ? -gap : gap), y + 5);
  }
  function show(s) {
    focus = s; since = 0;
    const link = document.createElement("a");
    link.href = "/stars/" + encodeURIComponent(s.id);
    link.textContent = s.name;
    card.replaceChildren(link, ` is ${s.ly} light-years away. ` + (s.reports ? `Volunteers sent ${s.reports === 1 ? "1 result" : s.reports + " results"}.` : "Nobody has studied it here yet."));
    if (calm) draw();
  }
  // Until someone picks a star, the globe introduces one studied star after another from its near side.
  function next() {
    const near = stars.filter(s => s.reports && s !== focus && s.p[2] > .1 && Math.hypot(s.p[0] - W / 2, s.p[1] - W / 2) > R * .4);
    const named = near.filter(s => /[a-z]{3}/.test(s.name)), from = named.length ? named : near;
    since = 0;
    // The first is always the nearest to us, so the page opens the same way each time.
    if (from.length) show(focus ? from[Math.floor(Math.random() * from.length)] : from.reduce((a, b) => b.ly < a.ly ? b : a));
  }
  function frame(now) {
    const step = Math.min(60, now - last); last = now;
    if (shown && !document.hidden) {
      if (!drag && !over) {
        yaw += step * .00005;
        if (!held && (since += step) > REST) next();
      }
      draw();
    }
    requestAnimationFrame(frame);
  }
  const find = e => {
    const b = canvas.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top;
    let best = null, d = e.pointerType === "touch" ? 24 : 13;
    for (const s of stars) { const n = Math.hypot(s.p[0] - x, s.p[1] - y) - s.p[2] * 2; if (n < d) { d = n; best = s; } }
    return best;
  };
  canvas.addEventListener("pointerdown", e => { drag = {x: e.clientX, y: e.clientY}; moved = 0; canvas.setPointerCapture(e.pointerId); });
  canvas.addEventListener("pointermove", e => {
    if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      moved += Math.abs(dx) + Math.abs(dy);
      if (moved > 5) { over = null; canvas.style.cursor = "grabbing"; }
      yaw += dx / R;
      if (e.pointerType !== "touch") tilt = Math.max(-1.3, Math.min(1.3, tilt + dy / R));
      drag = {x: e.clientX, y: e.clientY};
      if (calm) draw();
      return;
    }
    const s = find(e);
    if (s !== over) { over = s; canvas.style.cursor = s ? "pointer" : "grab"; if (calm) draw(); }
  });
  canvas.addEventListener("pointerup", e => { drag = null; if (moved < 6) { const s = find(e); if (s) { held = true; show(s); } } else canvas.style.cursor = "grab"; });
  canvas.addEventListener("pointercancel", () => { drag = null; canvas.style.cursor = "grab"; });
  canvas.addEventListener("pointerleave", () => { over = null; if (calm) draw(); });

  size(); draw();   // the empty globe, until the stars arrive
  canvas.classList.add("ready");
  if ("ResizeObserver" in window) new ResizeObserver(() => { size(); draw(); }).observe(canvas);
  else addEventListener("resize", () => { size(); draw(); });
  if ("IntersectionObserver" in window) new IntersectionObserver(e => { shown = e[0].isIntersecting; }).observe(canvas);
  fetch(box.dataset.starmap).then(r => { if (!r.ok) throw new Error(); return r.json(); }).then(data => {
    stars = data.stars.map(([id, name, x, y, z, ly, , , reports]) => ({id, name, x, y, z, ly, reports, p: [0, 0, 0]}));
    draw();
    next();
    draw();
    if (document.fonts) document.fonts.ready.then(draw);
    if (!calm) requestAnimationFrame(frame);
  }).catch(() => {});

  // Tabs over the prompt
  const ask = box.querySelector("[data-ask]"), tabs = ask ? [...ask.querySelectorAll("[role=tab]")] : [];
  const choose = tab => {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    }
  };
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => choose(t));
    t.addEventListener("keydown", e => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      const n = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
      choose(n); n.focus();
    });
  });
})();
