/* SETI Commons literature map: a timeline by research area.
 * Each dot is one paper. Columns are years; each lane is an area (the paper's primary area).
 * Within a year, dots stack like a histogram, ordered by type, so lane height shows output per year
 * and empty stretches show eras an area went quiet. Click a dot to see what it cites and what cites it.
 */
(function () {
  "use strict";
  const GROUPS = [
    { key: "research", label: "Research", kinds: ["survey", "theory", "method", "instrument", "dataset", "detection-claim"] },
    { key: "synthesis", label: "Reviews, history & policy", kinds: ["review", "history", "policy"] },
    { key: "commentary", label: "Commentary & news", kinds: ["commentary"] },
    { key: "context", label: "Background science", kinds: [] },
  ];
  const FIRST_YEAR = 1955, GUTTER = 176, AXIS = 30, LANE_PAD = 10, MIN_LANE = 46, MAX_LANE = 320;

  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  function dark() {
    const t = document.documentElement.getAttribute("data-theme");
    return t ? t === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
  }
  function palette() {
    return dark()
      ? ["#ff93aa", "#8fc6e4", "#dfad84", "#79747b"]
      : ["#981633", "#355d7a", "#96633e", "#98949a"];
  }

  function mount(root) {
    const canvas = root.querySelector("canvas.map");
    const tip = root.querySelector(".map-tip");
    const panel = root.querySelector(".map-panel");
    const search = root.querySelector("input.map-search");
    const bg = root.querySelector("input.map-context");
    const legend = root.querySelector(".map-legend");
    const status = root.querySelector(".map-status");
    const ctx = canvas.getContext("2d");
    let D = null, nodes = [], lanes = [], view = [FIRST_YEAR - 1, 2027], layout = null;
    let hover = -1, selected = -1, query = "", showContext = false, hidden = new Set([2]);
    let out = [], inc = [];

    fetch(root.dataset.src).then(r => r.json()).then(data => { D = data; prepare(); draw(); select(-1); })
      .catch(() => { status.textContent = "Could not load the map."; });

    function prepare() {
      const kindGroup = {};
      GROUPS.forEach((g, i) => g.kinds.forEach(k => { kindGroup[k] = i; }));
      const maxYear = Math.max(...D.nodes.map(n => n[3] || 0));
      view = [FIRST_YEAR - 1, maxYear + 1];
      D.full = view.slice();
      nodes = D.nodes.map((n, i) => {
        const kind = n[6] >= 0 ? D.kinds[n[6]] : null;
        const g = n[8] ? 3 : (kind in kindGroup ? kindGroup[kind] : 0);
        const y = n[3] == null ? null : Math.max(n[3], FIRST_YEAR - 1);
        return { i, id: n[0], title: n[1], author: n[2], author2: n[11] || "", year: n[3], col: y, lane: n[4], lane2: n[5], kind,
                 cites: n[7], context: !!n[8], confirmed: !!n[9], nauth: n[10], g, deg: 0, x: 0, y: 0, vis: true };
      });
      out = nodes.map(() => []); inc = nodes.map(() => []);
      const CITES = (D.types || []).indexOf("cites");
      for (const [s, t, ty] of D.edges) { if (ty !== CITES || s === t) continue; out[s].push(t); inc[t].push(s); }
      nodes.forEach(n => { n.deg = inc[n.i].length; n.ideas = []; });
      (D.ideas || []).forEach(([id, name, origin]) => origin.forEach(j => nodes[j].ideas.push({ id, name })));
      lanes = D.areas.map(([key, label], i) => ({ key, label, i }));
      legend.innerHTML = "";
      GROUPS.forEach((g, i) => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "chip"; b.dataset.g = i;
        b.innerHTML = `<span class="sw" style="background:${palette()[i]}"></span>${g.label} <span class="faint" data-count></span>`;
        if (i === 3) b.hidden = true;
        const sync = () => {
          b.setAttribute("aria-pressed", String(!hidden.has(i)));
          b.classList.toggle("off", hidden.has(i));
        };
        sync();
        b.onclick = () => {
          hidden.has(i) ? hidden.delete(i) : hidden.add(i);
          sync(); draw(); select(selected);
        };
        legend.appendChild(b);
      });
    }

    function visible(n) {
      if (n.col == null || hidden.has(n.g)) return false;
      if (n.context && !showContext) return false;
      return true;
    }
    function matches(n) {
      if (!query) return true;
      const q = query.toLowerCase();
      return n.title.toLowerCase().includes(q) || (n.author || "").toLowerCase().includes(q) || (n.author2 || "").toLowerCase().includes(q) || n.id.includes(q)
        || String(n.year) === q;
    }

    function compute() {
      const W = canvas.parentElement.clientWidth;
      const plotW = W - GUTTER - 12;
      const span = view[1] - view[0];
      const yw = plotW / span;
      const cell = yw >= 60 ? 9 : yw >= 30 ? 7 : yw >= 16 ? 5 : 4;
      const perRow = Math.max(1, Math.floor((yw - 1) / cell));
      const buckets = lanes.map(() => new Map());
      for (const n of nodes) {
        n.vis = visible(n);
        if (!n.vis) continue;
        const m = buckets[n.lane];
        if (!m.has(n.col)) m.set(n.col, []);
        m.get(n.col).push(n);
      }
      let top = AXIS;
      const counts = [0, 0, 0, 0];
      for (const L of lanes) {
        let maxRows = 1, total = 0;
        for (const [yr, arr] of buckets[L.i]) {
          total += arr.length;
          if (yr < view[0] || yr >= view[1]) continue;
          maxRows = Math.max(maxRows, Math.ceil(arr.length / perRow));
        }
        L.total = total;
        L.h = Math.max(MIN_LANE, Math.min(MAX_LANE, maxRows * cell + LANE_PAD * 2));
        L.top = top; top += L.h;
        const base = L.top + L.h - LANE_PAD;
        for (const [yr, arr] of buckets[L.i]) {
          arr.sort((a, b) => a.g - b.g || (b.deg - a.deg) || ((b.cites || 0) - (a.cites || 0)));
          const left = GUTTER + (yr - view[0]) * yw;
          const pad = (yw - perRow * cell) / 2;
          arr.forEach((n, k) => {
            const c = k % perRow, r = Math.floor(k / perRow);
            n.x = left + pad + c * cell + cell / 2;
            n.y = base - r * cell - cell / 2;
            n.clipped = n.y < L.top + 2;
            n.r = Math.max(1.4, cell / 2 - 0.8);
            counts[n.g]++;
          });
        }
      }
      legend.querySelectorAll("[data-count]").forEach((s, i) => { s.textContent = counts[i] ? counts[i].toLocaleString() : ""; });
      legend.querySelector('[data-g="3"]').hidden = !showContext;
      layout = { W, H: top + 8, yw, cell, perRow };
    }

    function draw() {
      if (!D) return;
      compute();
      const { W, H, yw } = layout;
      const dpr = window.devicePixelRatio || 1;
      canvas.style.height = H + "px";
      canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      const ink = css("--ink"), muted = css("--muted"), faint = css("--faint"), line = css("--line");
      const pal = palette();
      // decade grid + axis labels
      ctx.font = "12px " + css("--font");
      ctx.textBaseline = "middle";
      const step = yw >= 40 ? 1 : yw >= 14 ? 5 : 10;
      for (let y = Math.ceil(view[0] / step) * step; y < view[1]; y += step) {
        const x = GUTTER + (y - view[0]) * yw;
        const major = y % 10 === 0;
        ctx.strokeStyle = line; ctx.globalAlpha = major ? 1 : 0.5;
        ctx.beginPath(); ctx.moveTo(x + 0.5, AXIS - 4); ctx.lineTo(x + 0.5, H - 8); ctx.stroke();
        ctx.globalAlpha = 1;
        if ((major || step < 10) && y !== FIRST_YEAR - 1) {
          ctx.fillStyle = major ? muted : faint; ctx.textAlign = "left";
          ctx.fillText(String(y), x + 3, AXIS / 2);
        }
      }
      if (view[0] <= FIRST_YEAR - 1) {                         // one column holds everything before FIRST_YEAR
        const x = GUTTER + (FIRST_YEAR - 1 - view[0]) * yw;
        ctx.fillStyle = faint; ctx.textAlign = "left";
        ctx.fillText("earlier", x + 2, AXIS / 2);
        ctx.strokeStyle = line;
        ctx.beginPath(); ctx.moveTo(x + yw + 0.5, AXIS - 4); ctx.lineTo(x + yw + 0.5, H - 8); ctx.stroke();
      }
      // lanes
      for (const L of lanes) {
        ctx.strokeStyle = line; ctx.beginPath(); ctx.moveTo(0, L.top + 0.5); ctx.lineTo(W, L.top + 0.5); ctx.stroke();
        ctx.fillStyle = ink; ctx.textAlign = "left"; ctx.font = "600 13px " + css("--font");
        ctx.fillText(L.label, 4, L.top + 16);
        ctx.fillStyle = faint; ctx.font = "12px " + css("--font");
        ctx.fillText(L.total.toLocaleString() + " papers", 4, L.top + 33);
      }
      // dots
      const dim = query || selected >= 0;
      const linked = new Set(selected >= 0 ? [selected, ...out[selected], ...inc[selected]] : []);
      for (const n of nodes) {
        if (!n.vis || n.clipped || n.x < GUTTER - 2 || n.x > W) continue;
        let a = 1;
        if (query && !matches(n)) a = 0.12;
        if (selected >= 0 && !linked.has(n.i)) a = Math.min(a, 0.15);
        ctx.globalAlpha = a;
        ctx.fillStyle = pal[n.g];
        ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2); ctx.fill();
        if (n.deg >= 25 && a === 1 && layout.cell >= 5) {           // much-cited within the map
          ctx.strokeStyle = ink; ctx.lineWidth = 1;
          ctx.beginPath(); ctx.arc(n.x, n.y, n.r + 1.2, 0, Math.PI * 2); ctx.stroke();
        }
      }
      ctx.globalAlpha = 1;
      // links of the selected paper
      if (selected >= 0) {
        const s = nodes[selected];
        const drawLinks = (arr, color) => {
          ctx.strokeStyle = color; ctx.lineWidth = 1;
          ctx.globalAlpha = Math.max(0.12, Math.min(0.6, 4 / Math.sqrt(arr.length + 1)));
          for (const j of arr) {
            const t = nodes[j];
            if (!t.vis || t.clipped) continue;
            const mx = (s.x + t.x) / 2;
            const my = Math.max(AXIS + 4, Math.min(s.y, t.y) - 24 - Math.abs(s.x - t.x) * 0.06);
            ctx.beginPath(); ctx.moveTo(s.x, s.y); ctx.quadraticCurveTo(mx, my, t.x, t.y); ctx.stroke();
          }
        };
        drawLinks(out[selected], muted);
        drawLinks(inc[selected], ink);
        ctx.globalAlpha = 1;
        ctx.strokeStyle = ink; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(s.x, s.y, s.r + 3, 0, Math.PI * 2); ctx.stroke();
      }
      // names of ideas at the papers that started them, when zoomed in enough to read them
      if (layout.cell >= 7 && !query) {
        ctx.font = "11px " + css("--font"); ctx.textAlign = "left"; ctx.textBaseline = "middle";
        const boxes = [];
        const cand = nodes.filter(n => n.ideas.length && n.vis && !n.clipped && n.x > GUTTER && n.x < W - 40)
          .sort((a, b) => b.deg - a.deg);
        for (const n of cand) {
          const label = n.ideas[0].name.length > 34 ? n.ideas[0].name.slice(0, 33) + "…" : n.ideas[0].name;
          const w = ctx.measureText(label).width + 6, x = n.x + n.r + 3, y = n.y - n.r - 7;
          const box = [x - 2, y - 7, x + w, y + 7];
          if (box[2] > W - 4 || box[1] < AXIS) continue;
          if (boxes.some(b => !(box[2] < b[0] || box[0] > b[2] || box[3] < b[1] || box[1] > b[3]))) continue;
          boxes.push(box);
          ctx.globalAlpha = selected >= 0 && !linked.has(n.i) ? 0.25 : 0.95;
          ctx.fillStyle = css("--surface"); ctx.fillRect(box[0], box[1], box[2] - box[0], box[3] - box[1]);
          ctx.fillStyle = ink; ctx.fillText(label, x + 1, y);
        }
        ctx.globalAlpha = 1; ctx.textBaseline = "middle";
      }
      if (hover >= 0 && hover !== selected) {
        const h = nodes[hover];
        ctx.strokeStyle = ink; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(h.x, h.y, h.r + 2.5, 0, Math.PI * 2); ctx.stroke();
      }
      const shown = nodes.filter(n => n.vis && n.col >= view[0] && n.col < view[1]).length;
      const matched = query ? nodes.filter(n => n.vis && matches(n)).length : null;
      const undated = nodes.filter(n => n.col == null).length;
      status.textContent = `${shown.toLocaleString()} papers in ${Math.round(view[0] + 1)}–${Math.round(view[1] - 1)}`
        + (matched != null ? ` · ${matched.toLocaleString()} match “${query}”` : "")
        + (undated ? ` · ${undated} undated not shown` : "");
    }

    function pick(mx, my) {
      if (!layout || mx < GUTTER) return -1;
      const L = lanes.find(l => my >= l.top && my < l.top + l.h);
      if (!L) return -1;
      let best = -1, bd = 1e9;
      const rr = Math.max(5, layout.cell);
      for (const n of nodes) {
        if (!n.vis || n.clipped || n.lane !== L.i) continue;
        const dx = n.x - mx, dy = n.y - my;
        if (Math.abs(dx) > rr || Math.abs(dy) > rr) continue;
        const d = dx * dx + dy * dy;
        if (d < bd) { bd = d; best = n.i; }
      }
      return best;
    }

    function esc(s) { return String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
    function who(n) { return (n.author || "Anon") + (n.nauth === 2 && n.author2 ? " & " + n.author2 : n.nauth > 1 ? " et al." : ""); }
    function areaNames(n) { return [n.lane, n.lane2].filter(x => x >= 0).map(x => D.areas[x][1]).join(", "); }

    function showTip(n, mx, my) {
      if (n < 0) { tip.style.display = "none"; return; }
      const p = nodes[n];
      tip.innerHTML = `<b>${esc(p.title)}</b><div>${esc(who(p))} · ${p.year || "n.d."}</div>`
        + `<div class="faint">${esc(p.kind || "unclassified")} · ${esc(areaNames(p))}${p.context ? " · background science" : ""}</div>`
        + `<div class="faint">cited by ${p.deg} papers in the map${p.cites != null ? ` · ${p.cites.toLocaleString()} overall` : ""}</div>`
        + (p.ideas.length ? `<div>Started: ${p.ideas.map(x => esc(x.name)).join("; ")}</div>` : "");
      tip.style.display = "block";
      const r = root.getBoundingClientRect(), cr = canvas.getBoundingClientRect();
      let x = cr.left - r.left + mx + 14, y = cr.top - r.top + my + 14;
      if (x + 330 > r.width) x = Math.max(0, x - 350);
      tip.style.left = x + "px"; tip.style.top = y + "px";
    }

    function select(i) {
      selected = i;
      if (i < 0) {
        const inView = nodes.filter(n => n.vis && n.col >= view[0] && n.col < view[1] && !n.context)
          .sort((a, b) => b.deg - a.deg).slice(0, 12);
        panel.innerHTML = `<h3>Most cited in this view</h3><p class="small faint">Counted within the map. Click a dot to trace what a paper builds on and what built on it.</p><ol class="map-list">`
          + inView.map(n => `<li><a href="#" data-i="${n.i}">${esc(n.title)}</a><span class="faint"> ${esc(who(n))} ${n.year || ""} · ${n.deg}</span></li>`).join("")
          + `</ol>`;
      } else {
        const n = nodes[i];
        const list = (arr, label) => {
          const s = arr.map(j => nodes[j]).sort((a, b) => (a.year || 0) - (b.year || 0));
          return `<h3>${label} <span class="faint">(${s.length})</span></h3>` + (s.length ? `<ol class="map-list">`
            + s.slice(0, 60).map(t => `<li><a href="#" data-i="${t.i}">${esc(t.title)}</a><span class="faint"> ${esc(who(t))} ${t.year || ""}</span></li>`).join("")
            + (s.length > 60 ? `<li class="faint">and ${s.length - 60} more on the paper page</li>` : "") + `</ol>` : `<p class="small faint">None in the map.</p>`);
        };
        panel.innerHTML = `<div class="small faint">${esc(n.kind || "unclassified")} · ${esc(areaNames(n))}</div>`
          + `<h3 style="margin-top:4px"><a href="/papers/${encodeURIComponent(n.id)}">${esc(n.title)}</a></h3>`
          + `<div class="small">${esc(who(n))} · ${n.year || "n.d."}${n.cites != null ? ` · cited ${n.cites.toLocaleString()} times overall` : ""}</div>`
          + (n.ideas.length ? `<p class="small">Started ${n.ideas.map(x => `<a href="/ideas#${encodeURIComponent(x.id)}"><b>${esc(x.name)}</b></a>`).join(", ")}</p>` : "")
          + `<p class="small"><a href="/papers/${encodeURIComponent(n.id)}">Open paper page</a> · <a href="#" data-clear>Clear</a></p>`
          + list(inc[i], "Cited by") + list(out[i], "Builds on");
      }
      panel.querySelectorAll("a[data-i]").forEach(a => a.onclick = e => { e.preventDefault(); focusOn(+a.dataset.i); });
      const c = panel.querySelector("a[data-clear]"); if (c) c.onclick = e => { e.preventDefault(); select(-1); draw(); };
    }

    function focusOn(i) {
      const n = nodes[i];
      if (n.col != null && (n.col < view[0] || n.col >= view[1])) {
        const span = view[1] - view[0];
        view = clampView([n.col - span / 2, n.col + span / 2]);
      }
      if (n.context && !showContext) { showContext = true; bg.checked = true; }
      hidden.delete(n.g);
      const button = legend.querySelector('[data-g="' + n.g + '"]');
      if (button) { button.classList.remove("off"); button.setAttribute("aria-pressed", "true"); }
      select(i); draw();
      const y = canvas.getBoundingClientRect().top + window.scrollY + n.y - 120;
      window.scrollTo({ top: Math.max(0, y), behavior: "smooth" });
    }

    function clampView(v) {
      const [lo, hi] = D.full;
      let span = Math.max(6, Math.min(hi - lo, v[1] - v[0]));
      let a = Math.max(lo, Math.min(v[0], hi - span));
      return [a, a + span];
    }

    canvas.addEventListener("mousemove", e => {
      const r = canvas.getBoundingClientRect();
      if (drag) {
        const dyears = (e.clientX - drag.x) / layout.yw;
        view = clampView([drag.v[0] - dyears, drag.v[1] - dyears]);
        draw(); return;
      }
      const i = pick(e.clientX - r.left, e.clientY - r.top);
      if (i !== hover) { hover = i; draw(); }
      canvas.style.cursor = i >= 0 ? "pointer" : "grab";
      showTip(i, e.clientX - r.left, e.clientY - r.top);
    });
    canvas.addEventListener("mouseleave", () => { hover = -1; tip.style.display = "none"; draw(); });
    let drag = null, moved = false;
    canvas.addEventListener("mousedown", e => { drag = { x: e.clientX, v: view.slice() }; moved = false; });
    window.addEventListener("mouseup", e => {
      if (drag && Math.abs(e.clientX - drag.x) < 3) {
        const r = canvas.getBoundingClientRect();
        const i = pick(e.clientX - r.left, e.clientY - r.top);
        if (e.target === canvas) { select(i === selected ? -1 : i); draw(); }
      }
      drag = null;
    });
    canvas.addEventListener("wheel", e => {
      if (!(e.ctrlKey || e.metaKey)) return;                 // plain wheel scrolls the page
      e.preventDefault();
      const r = canvas.getBoundingClientRect();
      const at = view[0] + (e.clientX - r.left - GUTTER) / layout.yw;
      const f = e.deltaY > 0 ? 1.2 : 1 / 1.2;
      view = clampView([at - (at - view[0]) * f, at + (view[1] - at) * f]);
      draw();
    }, { passive: false });
    root.querySelectorAll("[data-range]").forEach(b => b.onclick = () => {
      const [a, z] = b.dataset.range.split("-").map(Number);
      view = clampView([a || D.full[0], z || D.full[1]]); select(selected); draw();
    });
    search.addEventListener("input", () => { query = search.value.trim(); draw(); });
    bg.addEventListener("change", () => { showContext = bg.checked; draw(); });
    document.addEventListener("keydown", e => { if (e.key === "Escape" && selected >= 0) { select(-1); draw(); } });
    let rt; window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(draw, 80); });
    new MutationObserver(() => {
      if (!D) return;
      legend.querySelectorAll(".sw").forEach((sw, i) => { sw.style.background = palette()[i]; });
      draw();
    }).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
  }

  window.OpenSETIMap = { mount };
})();
