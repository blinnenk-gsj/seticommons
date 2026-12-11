/* Small force-directed graph on a canvas. No dependencies. */
(function () {
  const AREA_COLORS = {
    "radio": "#981633", "optical-ir": "#355d7a", "artifacts": "#96633e", "atmospheric": "#426963",
    "solar-system": "#82436b", "theory": "#777036", "communication": "#504b77", "methods": "#b44c37",
    "post-detection": "#67636a"
  };
  const AREA_NAMES = {
    "radio": "Radio", "optical-ir": "Optical/IR", "artifacts": "Artifacts", "atmospheric": "Planetary",
    "solar-system": "Solar system", "theory": "Theory", "communication": "Communication", "methods": "Methods",
    "post-detection": "Post-detection"
  };

  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

  async function mount(canvas, url, legend, tip) {
    const res = await fetch(url);
    const data = await res.json();
    const KEYS = Object.keys(AREA_COLORS);
    const sector = n => { const ai = KEYS.indexOf((n.areas || [])[0]); return (ai < 0 ? 0 : ai) / KEYS.length * Math.PI * 2; };
    const nodes = data.nodes.map(n => { const a = sector(n); return { ...n, x: Math.cos(a) * 300 + (Math.random() - 0.5) * 80, y: Math.sin(a) * 230 + (Math.random() - 0.5) * 80, vx: 0, vy: 0, deg: 0 }; });
    const byId = Object.fromEntries(nodes.map(n => [n.id, n]));
    const edges = data.edges.filter(e => byId[e.source] && byId[e.target]).map(e => ({ s: byId[e.source], t: byId[e.target], type: e.type }));
    edges.forEach(e => { e.s.deg++; e.t.deg++; });

    if (legend) {
      const present = new Set(nodes.map(n => (n.areas || [])[0]));
      legend.innerHTML = Object.keys(AREA_COLORS).filter(a => present.has(a))
        .map(a => `<span><i style="background:${AREA_COLORS[a]}"></i>${AREA_NAMES[a]}</span>`).join("");
    }

    const ctx = canvas.getContext("2d");
    let W = 0, H = 0, dpr = window.devicePixelRatio || 1;
    let scale = 1, ox = 0, oy = 0;
    function resize() {
      W = canvas.clientWidth; H = canvas.clientHeight;
      canvas.width = W * dpr; canvas.height = H * dpr;
      ox = W / 2; oy = H / 2;
    }
    resize();
    window.addEventListener("resize", () => { resize(); draw(); });

    // Simulation
    let alpha = 1;
    function step() {
      const k = 34;
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          let dx = a.x - b.x, dy = a.y - b.y, d2 = dx * dx + dy * dy + 0.01;
          if (d2 > 160000) continue;
          const f = (k * k) / d2 * alpha;
          dx *= f; dy *= f;
          a.vx += dx; a.vy += dy; b.vx -= dx; b.vy -= dy;
        }
      }
      for (const e of edges) {
        const dx = e.t.x - e.s.x, dy = e.t.y - e.s.y, d = Math.sqrt(dx * dx + dy * dy) + 0.01;
        const f = (d - k) / d * 0.015 * alpha;
        e.s.vx += dx * f; e.s.vy += dy * f; e.t.vx -= dx * f; e.t.vy -= dy * f;
      }
      // pull areas into sectors so clusters are readable
      for (const n of nodes) {
        const ang = sector(n);
        const tx = Math.cos(ang) * 300, ty = Math.sin(ang) * 230;
        n.vx += (tx - n.x) * 0.02 * alpha; n.vy += (ty - n.y) * 0.02 * alpha;
        n.vx *= 0.55; n.vy *= 0.55;
        n.x += Math.max(-20, Math.min(20, n.vx)); n.y += Math.max(-20, Math.min(20, n.vy));
      }
      alpha = Math.max(0.02, alpha * 0.985);
    }

    let hover = null;
    function draw() {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.translate(ox, oy); ctx.scale(scale, scale);
      ctx.lineWidth = 1 / scale;
      ctx.strokeStyle = css("--line") || "#ddd";
      for (const e of edges) {
        const hl = hover && (e.s === hover || e.t === hover);
        ctx.globalAlpha = hl ? 1 : 0.22;
        ctx.strokeStyle = hl ? (css("--accent") || "#981633") : (css("--faint") || "#999");
        ctx.beginPath(); ctx.moveTo(e.s.x, e.s.y); ctx.lineTo(e.t.x, e.t.y); ctx.stroke();
      }
      ctx.globalAlpha = 1;
      for (const n of nodes) {
        const r = 3.5 + Math.sqrt(n.deg) * 1.6;
        ctx.fillStyle = AREA_COLORS[(n.areas || [])[0]] || "#888";
        ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, Math.PI * 2); ctx.fill();
        if (n === hover) { ctx.lineWidth = 2 / scale; ctx.strokeStyle = css("--ink"); ctx.stroke(); }
      }
    }

    function fit() {
      if (!nodes.length) return;
      const xs = nodes.map(n => n.x), ys = nodes.map(n => n.y);
      const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
      scale = Math.min(W / (maxX - minX + 60), H / (maxY - minY + 60));
      ox = W / 2 - scale * (minX + maxX) / 2; oy = H / 2 - scale * (minY + maxY) / 2;
      draw();
    }
    let frames = 0;
    function tick() {
      step(); draw(); frames++;
      if (frames < 400) requestAnimationFrame(tick); else fit();
    }
    tick();

    function toWorld(ev) {
      const r = canvas.getBoundingClientRect();
      return { x: (ev.clientX - r.left - ox) / scale, y: (ev.clientY - r.top - oy) / scale };
    }
    function pick(ev) {
      const p = toWorld(ev);
      let best = null, bd = 1e9;
      for (const n of nodes) {
        const d = (n.x - p.x) ** 2 + (n.y - p.y) ** 2;
        if (d < bd) { bd = d; best = n; }
      }
      return best && bd < (10 / scale) ** 2 * 4 ? best : null;
    }
    let drag = null;
    canvas.addEventListener("pointerdown", ev => { drag = { x: ev.clientX, y: ev.clientY, ox, oy, moved: false }; canvas.setPointerCapture(ev.pointerId); });
    canvas.addEventListener("pointermove", ev => {
      if (drag) {
        const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
        ox = drag.ox + dx; oy = drag.oy + dy; draw(); return;
      }
      const n = pick(ev);
      if (n !== hover) { hover = n; draw(); }
      if (n && tip) {
        tip.style.display = "block";
        tip.style.left = (ev.clientX + 14) + "px"; tip.style.top = (ev.clientY + 14) + "px";
        tip.textContent = `${n.title} (${(n.authors || [""])[0].split(",")[0]} ${n.year || ""})`;
      } else if (tip) tip.style.display = "none";
    });
    canvas.addEventListener("pointerup", ev => {
      const wasDrag = drag && drag.moved; drag = null;
      if (!wasDrag) { const n = pick(ev); if (n) window.location.href = "/papers/" + encodeURIComponent(n.id); }
    });
    canvas.addEventListener("pointerleave", () => { if (tip) tip.style.display = "none"; });
    canvas.addEventListener("wheel", ev => {
      if (!(ev.ctrlKey || ev.metaKey)) return;   // plain wheel scrolls the page
      ev.preventDefault();
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left, my = ev.clientY - r.top;
      const f = Math.exp(-ev.deltaY * 0.0015);
      ox = mx - (mx - ox) * f; oy = my - (my - oy) * f; scale *= f; draw();
    }, { passive: false });
  }
  window.OpenSETIGraph = { mount };
})();
