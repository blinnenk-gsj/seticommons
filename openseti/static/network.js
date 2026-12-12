/* SETI Commons citation network: papers as neurons, citations as connections.
   Positions and clusters are precomputed (scripts/corpus/network_layout.py); this file only draws.
   mount(root): full interactive view. mount(root, {mini: true}): ambient preview (home page). */
(function () {
  "use strict";
  // Cluster identity is stable while the user switches the page theme.
  const PALETTE = ["#981633", "#355d7a", "#96633e", "#426963", "#82436b", "#777036", "#504b77", "#b44c37"];
  const NIGHT = ["#ff93aa", "#8fc6e4", "#dfad84", "#7bc9b6", "#e3a3d4", "#c3c87d", "#b0a5ea", "#f39077"];
  const css = key => getComputedStyle(document.documentElement).getPropertyValue(key).trim();
  const reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function rgba(hex, a) {
    const v = parseInt(hex.slice(1), 16);
    return `rgba(${(v >> 16) & 255},${(v >> 8) & 255},${v & 255},${a})`;
  }
  const fmt = n => Number(n).toLocaleString("en-US");

  function mount(root, opts) {
    opts = opts || {};
    const mini = !!opts.mini;
    const canvas = root.querySelector("canvas");
    const ctx = canvas.getContext("2d");
    const tip = root.querySelector(".net-tip");
    const panel = root.querySelector(".net-panel");
    const search = root.querySelector(".net-search");
    const status = root.querySelector(".net-status");
    const legend = root.querySelector(".net-legend");
    const yearInput = root.querySelector(".net-year");
    const yearLabel = root.querySelector(".net-year-label");
    const playBtn = root.querySelector(".net-play");
    const bgToggle = root.querySelector(".net-context");
    const pulseToggle = root.querySelector(".net-pulses");
    const base = document.createElement("canvas");
    const bctx = base.getContext("2d");

    let G, NET, n = 0, X, Y, CL, IN, OUT, YR, CTX, adjIn, adjOut, clusters = [], clusterColor = [];
    let W = 0, H = 0, dpr = 1, cam = { x: 0, y: 0, s: 1 }, fitS = 1;
    let yearMax = 2026, yearMin = 1959, yearCut = 9999, showContext = true, pulses = false;
    let hover = -1, selected = -1, focusCluster = -1, matches = null, dirty = true, playing = null;
    let grid = null, lastFrame = 0, live = [];
    let CITATION = -1, COMM = -1, LOW = null, relEdges = [], citeEdges = [], relAdj = new Map();
    const adjRel = (s, t) => { (relAdj.get(s) || relAdj.set(s, []).get(s)).push(t); (relAdj.get(t) || relAdj.set(t, []).get(t)).push(s); };

    let BG0, BG1, INK, OTHER, UNWIRED, BRIDGE, ACCENT, OUTGOING;
    function recolour() {
      const night = document.documentElement.dataset.theme === "dark";
      const palette = night ? NIGHT : PALETTE;
      BG0 = css("--bg"); BG1 = css("--surface"); INK = css("--ink");
      ACCENT = css("--accent"); OTHER = css("--muted"); BRIDGE = css("--faint");
      UNWIRED = BRIDGE; OUTGOING = palette[1];
      clusterColor = clusters.map((c, i) => palette[i] || OTHER);
      invalidate();
    }
    new MutationObserver(() => {
      recolour();
      if (legend && n) buildLegend();
      if (panel && selected >= 0) paperPanel(selected);
      else if (panel && focusCluster >= 0) clusterPanel(focusCluster);
    }).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});

    Promise.all([fetch(root.dataset.graph).then(r => r.json()), fetch(root.dataset.net).then(r => r.json())])
      .then(([g, net]) => { G = g; NET = net; prepare(); resize(); fit(); })
      .catch(() => { if (status) status.textContent = "The network could not be loaded."; });

    // A record added since the last layout keeps the same position between visits.
    function jitter(i, salt) {
      let h = salt;
      for (const ch of G.nodes[i][0]) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
      return (h >>> 0) / 4294967296;
    }

    function prepare() {
      n = G.nodes.length;
      X = new Float32Array(n); Y = new Float32Array(n); CL = new Int16Array(n); YR = new Int16Array(n);
      CTX = new Uint8Array(n); IN = new Uint16Array(n); OUT = new Uint16Array(n); LOW = new Uint8Array(n);
      adjIn = Array.from({ length: n }, () => []); adjOut = Array.from({ length: n }, () => []);
      CITATION = (G.types || []).indexOf("cites"); COMM = (G.kinds || []).indexOf("commentary");
      // "related" links (agents' topical placements) position papers but are not citations: kept apart
      relEdges = []; citeEdges = [];
      for (const e of G.edges) {
        const [s, t, ty] = e; if (s === t) continue;
        if (ty !== CITATION) { relEdges.push(e); adjRel(s, t); continue; }
        citeEdges.push(e); adjOut[s].push(t); adjIn[t].push(s); IN[t]++; OUT[s]++;
      }
      clusters = NET.clusters || [];
      recolour();
      const missing = [];
      G.nodes.forEach((nd, i) => {
        const p = NET.pos[nd[0]];
        YR[i] = nd[3] || 0; CTX[i] = nd[8];
        if (p) { X[i] = p[0]; Y[i] = p[1]; CL[i] = p[2]; } else { CL[i] = -1; missing.push(i); }
        if (p && p[2] < 0 && (relAdj.has(i) || adjIn[i].length || adjOut[i].length)) missing.push(i);
      });
      // papers added or linked after the layout: next to their neighbours in the web, else on the outer ring
      for (const i of missing) {
        const nb = adjIn[i].concat(adjOut[i], relAdj.get(i) || []).filter(j => CL[j] >= 0 && NET.pos[G.nodes[j][0]]);
        if (nb.length) {
          let sx = 0, sy = 0; const votes = {};
          for (const j of nb) { sx += X[j]; sy += Y[j]; votes[CL[j]] = (votes[CL[j]] || 0) + 1; }
          X[i] = sx / nb.length + (jitter(i, 31) - 0.5) * 0.03; Y[i] = sy / nb.length + (jitter(i, 79) - 0.5) * 0.03;
          CL[i] = +Object.keys(votes).sort((a, b) => votes[b] - votes[a])[0];
        } else if (!NET.pos[G.nodes[i][0]]) {
          const a = jitter(i, 31) * Math.PI * 2, r = 1.22 + jitter(i, 79) * 0.1;
          X[i] = r * Math.cos(a); Y[i] = r * Math.sin(a); CL[i] = -1;
        }
      }
      // commentary, news and background records that are not linked carry little science: not drawn
      for (let i = 0; i < n; i++) LOW[i] = CL[i] < 0 && (CTX[i] || G.nodes[i][6] === COMM) ? 1 : 0;
      const totals = clusters.map(() => 0);
      for (const group of CL) if (group >= 0 && group < totals.length) totals[group]++;
      clusters.forEach((c, i) => { c.size = totals[i]; });
      const ys = Array.from(YR).filter(y => y > 0);
      yearMax = Math.max(...ys); yearMin = Math.max(1950, Math.min(...ys));
      // spatial grid for hit-testing (world units)
      grid = new Map();
      for (let i = 0; i < n; i++) {
        const k = Math.floor(X[i] / 0.04) + "," + Math.floor(Y[i] / 0.04);
        (grid.get(k) || grid.set(k, []).get(k)).push(i);
      }
      if (yearInput) {
        yearInput.min = 1959; yearInput.max = yearMax; yearInput.value = yearMax;
        yearLabel.textContent = "all years";
      }
      if (legend) buildLegend();
      if (status) {
        const wired = Array.from(CL).filter(c => c >= 0).length, low = LOW.reduce((a, b) => a + b, 0);
        status.textContent = `${fmt(wired)} publications in clusters · ${fmt(citeEdges.length)} citation links` +
          (relEdges.length ? ` · ${fmt(relEdges.length)} other relationships` : "") +
          ` · ${fmt(n - wired - low)} not yet placed`;
      }
    }

    function buildLegend() {
      legend.innerHTML = "";
      clusters.forEach((c, i) => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "chip";
        b.classList.toggle("on", focusCluster === i);
        b.setAttribute("aria-pressed", String(focusCluster === i));
        b.innerHTML = `<span class="sw" style="background:${clusterColor[i]}"></span>${esc(c.name)} <span class="faint">${fmt(c.size)}</span>`;
        b.addEventListener("click", () => setFocus(focusCluster === i ? -1 : i));
        legend.appendChild(b);
      });
    }

    function visible(i) {
      if (LOW[i]) return false;
      if (YR[i] && YR[i] > yearCut) return false;
      if (!showContext && CTX[i]) return false;
      return true;
    }
    const colorOf = i => CL[i] < 0 ? UNWIRED : clusterColor[CL[i]] || OTHER;
    const radius = i => (CL[i] < 0 ? 0.9 : 1.0 + 0.62 * Math.sqrt(IN[i])) * Math.min(3, Math.max(1, Math.sqrt(cam.s / fitS))) * (mini ? 0.8 : 1);
    const sx = x => (x - cam.x) * cam.s + W / 2;
    const sy = y => (y - cam.y) * cam.s + H / 2;

    function resize() {
      dpr = window.devicePixelRatio || 1;
      W = canvas.parentElement.clientWidth;
      H = mini ? canvas.parentElement.clientHeight || 360 : Math.max(460, Math.min(window.innerHeight - 150, 900));
      for (const c of [canvas, base]) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
      canvas.style.height = H + "px";
      invalidate();
    }
    function fit() {
      fitS = Math.min(W, H) / 2 / (mini ? 1.02 : 1.36);
      cam = { x: mini ? 0 : 0, y: 0, s: fitS };
      invalidate();
    }

    // ---------------------------------------------------------------- static layer
    function render() {
      const c = bctx;
      c.setTransform(dpr, 0, 0, dpr, 0, 0);
      const g = c.createRadialGradient(W / 2, H / 2, 0, W / 2, H / 2, Math.max(W, H) * 0.7);
      g.addColorStop(0, BG1); g.addColorStop(1, BG0);
      c.fillStyle = g; c.fillRect(0, 0, W, H);
      const z = cam.s / fitS;
      const dimOthers = focusCluster >= 0;
      // edges, additive, one path per colour
      c.globalCompositeOperation = "lighter";
      c.lineWidth = mini ? 0.5 : 0.6;
      const buckets = new Map();
      for (const [s, t] of citeEdges) {
        if (!visible(s) || !visible(t) || CL[s] < 0 || CL[t] < 0) continue;
        const key = CL[s] === CL[t] ? CL[s] : -2;
        let b = buckets.get(key); if (!b) buckets.set(key, b = []);
        b.push(s, t);
      }
      const ea = Math.min(0.16, (mini ? 0.014 : 0.018) * Math.sqrt(z));
      for (const [key, arr] of buckets) {
        const col = key === -2 ? BRIDGE : clusterColor[key] || OTHER;
        const a = dimOthers ? (key === focusCluster ? ea * 2.2 : ea * 0.25) : (key === -2 ? ea * 0.7 : ea);
        c.strokeStyle = rgba(col, a);
        c.beginPath();
        for (let k = 0; k < arr.length; k += 2) {
          c.moveTo(sx(X[arr[k]]), sy(Y[arr[k]])); c.lineTo(sx(X[arr[k + 1]]), sy(Y[arr[k + 1]]));
        }
        c.stroke();
      }
      // topical links from agents' placements: dashed, so they never read as citations
      if (relEdges.length && !mini) {
        c.setLineDash([3, 4]); c.strokeStyle = rgba(BRIDGE, Math.min(0.35, 0.12 * Math.sqrt(z))); c.beginPath();
        for (const [s, t] of relEdges) {
          if (!visible(s) || !visible(t) || CL[s] < 0 || CL[t] < 0) continue;
          if (dimOthers && CL[s] !== focusCluster) continue;
          c.moveTo(sx(X[s]), sy(Y[s])); c.lineTo(sx(X[t]), sy(Y[t]));
        }
        c.stroke(); c.setLineDash([]);
      }
      // halos for heavily cited papers
      for (let i = 0; i < n; i++) {
        if (IN[i] < (mini ? 60 : 25) || !visible(i)) continue;
        if (dimOthers && CL[i] !== focusCluster) continue;
        const r = radius(i) * 3, x = sx(X[i]), y = sy(Y[i]);
        if (x < -r || y < -r || x > W + r || y > H + r) continue;
        const h = c.createRadialGradient(x, y, 0, x, y, r);
        h.addColorStop(0, rgba(colorOf(i), 0.10)); h.addColorStop(1, rgba(colorOf(i), 0));
        c.fillStyle = h; c.fillRect(x - r, y - r, 2 * r, 2 * r);
      }
      c.globalCompositeOperation = "source-over";
      // nodes, batched by colour and alpha
      const groups = new Map();
      for (let i = 0; i < n; i++) {
        if (!visible(i)) continue;
        const x = sx(X[i]), y = sy(Y[i]);
        if (x < -10 || y < -10 || x > W + 10 || y > H + 10) continue;
        let a = CTX[i] ? 0.3 : 0.62;
        if (CL[i] < 0) a = 0.35;
        if (dimOthers && CL[i] !== focusCluster) a *= 0.2;
        const key = colorOf(i) + "|" + a;
        let gr = groups.get(key); if (!gr) groups.set(key, gr = []);
        gr.push(i);
      }
      for (const [key, arr] of groups) {
        const [col, a] = key.split("|");
        c.fillStyle = rgba(col, +a);
        c.beginPath();
        for (const i of arr) { const x = sx(X[i]), y = sy(Y[i]), r = radius(i); c.moveTo(x + r, y); c.arc(x, y, r, 0, Math.PI * 2); }
        c.fill();
      }
      c.globalCompositeOperation = "source-over";
      // search matches
      if (matches && matches.length) {
        c.strokeStyle = INK; c.lineWidth = 1.4;
        c.beginPath();
        for (const i of matches) { if (!visible(i)) continue; const x = sx(X[i]), y = sy(Y[i]), r = radius(i) + 3; c.moveTo(x + r, y); c.arc(x, y, r, 0, Math.PI * 2); }
        c.stroke();
      }
      if (!mini) labels(c, z);
      dirty = false;
    }

    function labels(c, z) {
      const placed = [];
      const free = (x, y, w, h) => {
        for (const p of placed) if (x < p[0] + p[2] && x + w > p[0] && y < p[1] + p[3] && y + h > p[1]) return false;
        placed.push([x, y, w, h]); return true;
      };
      const text = (s, x, y, font, fill, sub) => {
        c.font = font; const w = c.measureText(s).width + 8;
        // cluster labels may shift up or down to find free space; paper labels stay put
        const shifts = sub ? [0, -22, 22, -44, 44, -66, 66] : [0];
        const dy = shifts.find(d => free(x - w / 2, y + d - 14, w, sub ? 30 : 18));
        if (dy === undefined) return;
        y += dy;
        c.lineJoin = "round"; c.lineWidth = 4; c.strokeStyle = rgba(BG1, .95);
        c.textAlign = "center"; c.strokeText(s, x, y); c.fillStyle = fill; c.fillText(s, x, y);
        if (sub) { c.font = "11px " + getComputedStyle(document.body).fontFamily; c.strokeText(sub, x, y + 14); c.fillStyle = OTHER; c.fillText(sub, x, y + 14); }
      };
      const ff = getComputedStyle(document.body).fontFamily;
      // the selected paper's label wins its place first
      if (selected >= 0) {
        const nd = G.nodes[selected];
        text(`${nd[2] || "?"} ${nd[3] || ""}`, sx(X[selected]), sy(Y[selected]) - radius(selected) - 6, "600 12px " + ff, INK);
      }
      // cluster names fade as you zoom in; paper names appear
      if (z < 3.2) {
        const order = clusters.map((cl, i) => i).sort((a, b) => clusters[b].size - clusters[a].size);
        for (const i of order) {
          const cl = clusters[i];
          if (focusCluster >= 0 && i !== focusCluster) continue;
          const alpha = Math.max(0, Math.min(1, (3.2 - z) / 1.2));
          text(cl.name, sx(cl.x), sy(cl.y), `600 ${z > 1.5 ? 12 : 13}px ` + ff, rgba(INK, alpha),
               `${fmt(cl.size)} papers`);
        }
      }
      if (z > 1.6) {
        const minIn = z > 6 ? 2 : z > 4 ? 5 : z > 2.5 ? 10 : 22;
        const cand = [];
        for (let i = 0; i < n; i++) {
          if (IN[i] < minIn || !visible(i) || CL[i] < 0) continue;
          if (focusCluster >= 0 && CL[i] !== focusCluster) continue;
          const x = sx(X[i]), y = sy(Y[i]);
          if (x < 0 || y < 0 || x > W || y > H) continue;
          cand.push(i);
        }
        cand.sort((a, b) => IN[b] - IN[a]);
        for (const i of cand.slice(0, 160)) {
          const nd = G.nodes[i];
          text(`${nd[2] || "?"} ${nd[3] || ""}`, sx(X[i]), sy(Y[i]) - radius(i) - 4, "11px " + ff, rgba(INK, .92));
        }
      }
      // outer ring caption
      const ringTop = sy(-1.22) - 10;
      if (ringTop > 14 && z < 1.6) {
        c.font = "12px " + ff; c.textAlign = "center"; c.fillStyle = OTHER;
        let unw = 0; for (let i = 0; i < n; i++) if (CL[i] < 0 && visible(i)) unw++;
        c.fillText(`${fmt(unw)} works outside clusters`, W / 2, ringTop);
      }
    }

    // ---------------------------------------------------------------- frame: base + highlight + pulses
    let pending = false, onScreen = true;
    function schedule() {
      if (!pending && G && !document.hidden && onScreen) {
        pending = true;
        requestAnimationFrame(loop);
      }
    }
    function invalidate() { dirty = true; schedule(); }
    function redraw() { loop.needs = true; schedule(); }
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(([entry]) => {
        onScreen = entry.isIntersecting;
        if (onScreen) redraw();
      }).observe(canvas);
    }
    document.addEventListener("visibilitychange", redraw);
    function loop(t) {
      pending = false;
      if (!G || document.hidden || !onScreen) return;
      const animating = pulses && !playing;
      if (animating) schedule();
      if (animating && t - lastFrame < 33 && !dirty && !loop.needs) return;
      lastFrame = t || 0;
      if (dirty) render();
      loop.needs = false;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.drawImage(base, 0, 0);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const focus = selected >= 0 ? selected : hover;
      if (focus >= 0) highlight(focus);
      if (animating) drawPulses(t || 0);
    }


    function highlight(i) {
      ctx.fillStyle = rgba(BG1, .54); ctx.fillRect(0, 0, W, H);
      ctx.globalCompositeOperation = "lighter";
      ctx.lineWidth = 1;
      const draw = (list, col) => {
        ctx.strokeStyle = rgba(col, 0.55);
        ctx.beginPath();
        for (const j of list) { if (!visible(j)) continue; ctx.moveTo(sx(X[i]), sy(Y[i])); ctx.lineTo(sx(X[j]), sy(Y[j])); }
        ctx.stroke();
      };
      draw(adjOut[i], OUTGOING);   // what it cites
      draw(adjIn[i], ACCENT);    // what cites it
      ctx.globalCompositeOperation = "source-over";
      for (const j of adjOut[i].concat(adjIn[i])) {
        if (!visible(j)) continue;
        ctx.fillStyle = colorOf(j); ctx.beginPath(); ctx.arc(sx(X[j]), sy(Y[j]), radius(j) + 0.5, 0, Math.PI * 2); ctx.fill();
      }
      const r = radius(i) + 2;
      ctx.fillStyle = INK; ctx.beginPath(); ctx.arc(sx(X[i]), sy(Y[i]), r, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = colorOf(i); ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(sx(X[i]), sy(Y[i]), r + 2.5, 0, Math.PI * 2); ctx.stroke();
    }

    // signals travel from the citing paper to the paper it cites
    function drawPulses(t) {
      const target = mini ? 30 : 45;
      for (let tries = 0; live.length < target && tries < 400; tries++) {
        const e = citeEdges[(Math.random() * citeEdges.length) | 0];
        if (!e || !visible(e[0]) || !visible(e[1]) || CL[e[0]] < 0 || CL[e[1]] < 0) continue;
        if (focusCluster >= 0 && CL[e[0]] !== focusCluster) continue;
        // stagger start times so pulses do not fire in lockstep
        live.push({ s: e[0], t: e[1], t0: t + Math.random() * 1500, d: 900 + Math.random() * 1600 });
      }
      ctx.globalCompositeOperation = "lighter";
      const keep = [];
      for (const p of live) {
        const f = (t - p.t0) / p.d;
        if (f >= 1) continue;
        keep.push(p);
        if (f < 0) continue;
        const x0 = sx(X[p.s]), y0 = sy(Y[p.s]), x1 = sx(X[p.t]), y1 = sy(Y[p.t]);
        const x = x0 + (x1 - x0) * f, y = y0 + (y1 - y0) * f;
        const fb = Math.max(0, f - 0.12), xb = x0 + (x1 - x0) * fb, yb = y0 + (y1 - y0) * fb;
        const col = colorOf(p.s), a = Math.sin(Math.PI * f);
        ctx.strokeStyle = rgba(col, 0.35 * a); ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(xb, yb); ctx.lineTo(x, y); ctx.stroke();
        ctx.fillStyle = rgba(INK, 0.55 * a);
        ctx.beginPath(); ctx.arc(x, y, 1.3, 0, Math.PI * 2); ctx.fill();
      }
      live = keep;
      ctx.globalCompositeOperation = "source-over";
    }

    // ---------------------------------------------------------------- interaction
    function pick(mx, my) {
      if (!grid) return -1;   // data not loaded yet
      const wx = (mx - W / 2) / cam.s + cam.x, wy = (my - H / 2) / cam.s + cam.y;
      const gx = Math.floor(wx / 0.04), gy = Math.floor(wy / 0.04);
      const rad = Math.max(1, Math.ceil(12 / cam.s / 0.04));
      let best = -1, bd = Infinity;
      for (let a = gx - rad; a <= gx + rad; a++) for (let b = gy - rad; b <= gy + rad; b++) {
        const cell = grid.get(a + "," + b); if (!cell) continue;
        for (const i of cell) {
          if (!visible(i)) continue;
          const dx = sx(X[i]) - mx, dy = sy(Y[i]) - my, d = dx * dx + dy * dy, r = Math.max(7, radius(i) + 3);
          if (d < r * r && d < bd) { bd = d; best = i; }
        }
      }
      return best;
    }

    function clusterName(i) { return CL[i] >= 0 && clusters[CL[i]] ? clusters[CL[i]].name : "Not yet linked by citations"; }
    function tipHtml(i) {
      const nd = G.nodes[i];
      return `<b>${esc(nd[1])}</b><div class="faint">${esc(nd[2] || "?")}${nd[10] > 1 ? " et al." : ""} ${nd[3] || ""}${nd[8] ? " · background science" : ""}</div>` +
        `<div>${esc(clusterName(i))}</div><div class="faint">cited by ${fmt(IN[i])} map papers · cites ${fmt(OUT[i])}</div>`;
    }

    function paperPanel(i) {
      if (!panel) return;
      const nd = G.nodes[i];
      const area = G.areas[nd[4]] ? G.areas[nd[4]][1] : "";
      const li = list => list.filter(visible).sort((a, b) => IN[b] - IN[a]).slice(0, 8)
        .map(j => `<li><a href="#" data-i="${j}">${esc(G.nodes[j][1])}</a> <span class="faint">${esc(G.nodes[j][2] || "")} ${G.nodes[j][3] || ""}</span></li>`).join("");
      panel.innerHTML = `<div class="net-kicker">Paper</div><h3>${esc(nd[1])}</h3>
        <div class="muted">${esc(nd[2] || "?")}${nd[11] ? ", " + esc(nd[11]) : ""}${nd[10] > 2 ? " et al." : ""} · ${nd[3] || "year unknown"}</div>
        <div class="net-facts"><span><b>${fmt(IN[i])}</b> cite it</span><span><b>${fmt(OUT[i])}</b> it cites</span>${nd[7] != null ? `<span><b>${fmt(nd[7])}</b> citations overall</span>` : ""}</div>
        <div class="small">Cluster: <a href="#" data-c="${CL[i]}">${esc(clusterName(i))}</a> · ${esc(area)}${nd[8] ? " · background science" : ""}</div>
        <p><a class="btn" href="/papers/${encodeURIComponent(nd[0])}">Open paper page</a></p>
        ${adjIn[i].length ? `<h4><span class="sw" style="background:var(--accent)"></span>Most-cited papers that cite it</h4><ol class="map-list">${li(adjIn[i])}</ol>` : ""}
        ${adjOut[i].length ? `<h4><span class="sw" style="background:var(--outgoing)"></span>Most-cited papers it cites</h4><ol class="map-list">${li(adjOut[i])}</ol>` : ""}
        ${(relAdj.get(i) || []).length ? `<h4><span class="sw" style="background:var(--faint)"></span>Other relationships</h4><ol class="map-list">${li(relAdj.get(i))}</ol>` : ""}
        ${CL[i] < 0 ? `<p class="small muted">This paper has no cluster assignment in the current layout. The library may have incomplete citation information.</p>` : ""}`;
    }

    function clusterPanel(k) {
      if (!panel) return;
      const c = clusters[k];
      const areaName = a => (G.areas.find(x => x[0] === a) || [a, a])[1];
      const top = (c.top || []).map(id => G.nodes.findIndex(nd => nd[0] === id)).filter(i => i >= 0).slice(0, 8);
      panel.innerHTML = `<div class="net-kicker"><span class="sw" style="background:${clusterColor[k]}"></span>Cluster</div><h3>${esc(c.name)}</h3>
        <p class="muted">${esc(c.desc || "")}</p>
        <div class="net-facts"><span><b>${fmt(c.size)}</b> papers</span>${c.years ? `<span>mostly <b>${c.years[0]}–${c.years[2]}</b></span>` : ""}</div>
        <div class="small">Main areas: ${c.areas.map(([a, m]) => `<a href="/papers?area=${encodeURIComponent(a)}#list">${esc(areaName(a))}</a> (${m})`).join(", ")}</div>
        <h4>Most cited here</h4><ol class="map-list">${top.map(j => `<li><a href="#" data-i="${j}">${esc(G.nodes[j][1])}</a> <span class="faint">${esc(G.nodes[j][2] || "")} ${G.nodes[j][3] || ""}</span></li>`).join("")}</ol>
        <p class="small"><a href="/problems?area=${encodeURIComponent(c.areas[0][0])}">Open problems in ${esc(areaName(c.areas[0][0]))} →</a></p>`;
    }

    function defaultPanel() {
      if (!panel) return;
      panel.innerHTML = panel.dataset.intro || "";
    }

    function select(i, fly) {
      selected = i;
      if (i >= 0) { paperPanel(i); if (fly) flyTo(X[i], Y[i], Math.max(cam.s, fitS * 3.5)); }
      else if (focusCluster >= 0) clusterPanel(focusCluster); else defaultPanel();
      invalidate();
    }
    function setFocus(k) {
      focusCluster = k; selected = -1;
      if (legend) [...legend.children].forEach((b, i) => {
        b.classList.toggle("on", i === k);
        b.setAttribute("aria-pressed", String(i === k));
      });
      if (k >= 0) {
        clusterPanel(k);
        const xs = [], ys = [];
        for (let i = 0; i < n; i++) if (CL[i] === k) { xs.push(X[i]); ys.push(Y[i]); }
        xs.sort((a, b) => a - b); ys.sort((a, b) => a - b);
        const q = (a, f) => a[Math.floor(f * (a.length - 1))];
        const x0 = q(xs, 0.05), x1 = q(xs, 0.95), y0 = q(ys, 0.05), y1 = q(ys, 0.95);
        flyTo((x0 + x1) / 2, (y0 + y1) / 2, Math.min(W / (x1 - x0), H / (y1 - y0)) * 0.8);
      } else { defaultPanel(); flyTo(0, 0, fitS); }
      invalidate();
    }

    function flyTo(x, y, s) {
      const from = { ...cam }, to = { x, y, s: Math.max(fitS * 0.8, Math.min(s, fitS * 40)) };
      if (reduceMotion) { cam = to; invalidate(); return; }
      const t0 = performance.now(), d = 550;
      const step = now => {
        const f = Math.min(1, (now - t0) / d), e = f < 0.5 ? 2 * f * f : 1 - Math.pow(-2 * f + 2, 2) / 2;
        cam = { x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, s: from.s * Math.pow(to.s / from.s, e) };
        invalidate();
        if (f < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    }

    function zoomAt(mx, my, f) {
      const wx = (mx - W / 2) / cam.s + cam.x, wy = (my - H / 2) / cam.s + cam.y;
      const s = Math.max(fitS * 0.8, Math.min(cam.s * f, fitS * 40));
      cam = { s, x: wx - (mx - W / 2) / s, y: wy - (my - H / 2) / s };
      invalidate();
    }

    window.addEventListener("resize", () => { const z = cam.s / fitS; resize(); fitS = Math.min(W, H) / 2 / (mini ? 1.02 : 1.36); cam.s = fitS * z; });

    if (mini) {
      canvas.addEventListener("click", () => { location.href = root.dataset.href || "/network"; });
      return;
    }

    // pointer: drag to pan, pinch to zoom, tap/click to select
    const pts = new Map(); let drag = null, moved = false, pinch = null;
    canvas.addEventListener("pointerdown", e => {
      canvas.setPointerCapture(e.pointerId);
      pts.set(e.pointerId, { x: e.offsetX, y: e.offsetY });
      moved = false;
      if (pts.size === 1) drag = { x: e.offsetX, y: e.offsetY, cx: cam.x, cy: cam.y };
      if (pts.size === 2) { const [a, b] = [...pts.values()]; pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), s: cam.s }; drag = null; }
    });
    canvas.addEventListener("pointermove", e => {
      if (pts.has(e.pointerId)) pts.set(e.pointerId, { x: e.offsetX, y: e.offsetY });
      if (pinch && pts.size === 2) {
        const [a, b] = [...pts.values()], d = Math.hypot(a.x - b.x, a.y - b.y);
        zoomAt((a.x + b.x) / 2, (a.y + b.y) / 2, (pinch.s * d / pinch.d) / cam.s); moved = true; return;
      }
      if (drag) {
        const dx = e.offsetX - drag.x, dy = e.offsetY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
        if (moved) { cam.x = drag.cx - dx / cam.s; cam.y = drag.cy - dy / cam.s; invalidate(); canvas.style.cursor = "grabbing"; tip.style.display = "none"; }
        return;
      }
      const i = pick(e.offsetX, e.offsetY);
      if (i !== hover) { hover = i; redraw(); }
      canvas.style.cursor = i >= 0 ? "pointer" : "grab";
      if (i >= 0) {
        tip.innerHTML = tipHtml(i); tip.style.display = "block";
        const tx = e.offsetX + 16, ty = e.offsetY + 14;
        tip.style.left = Math.min(tx, W - tip.offsetWidth - 6) + "px"; tip.style.top = Math.min(ty, H - tip.offsetHeight - 6) + "px";
      } else tip.style.display = "none";
    });
    const end = e => {
      pts.delete(e.pointerId);
      if (pts.size < 2) pinch = null;
      if (pts.size === 0) {
        if (drag && !moved) { const i = pick(e.offsetX, e.offsetY); select(i, false); }
        drag = null; canvas.style.cursor = "grab";
      }
    };
    canvas.addEventListener("pointerup", end);
    canvas.addEventListener("pointercancel", end);
    canvas.addEventListener("pointerleave", () => { if (hover >= 0) { hover = -1; redraw(); } tip.style.display = "none"; });
    canvas.addEventListener("wheel", e => { e.preventDefault(); zoomAt(e.offsetX, e.offsetY, Math.pow(1.0015, -e.deltaY)); }, { passive: false });
    canvas.addEventListener("dblclick", e => zoomAt(e.offsetX, e.offsetY, 2));
    root.querySelectorAll("[data-zoom]").forEach(b => b.addEventListener("click", () => {
      const z = b.dataset.zoom;
      if (z === "reset") { setFocus(-1); select(-1); } else zoomAt(W / 2, H / 2, z === "in" ? 1.6 : 1 / 1.6);
    }));
    document.addEventListener("keydown", e => {
      if (e.target.matches("input, textarea")) return;
      if (e.key === "Escape") { select(-1); if (focusCluster >= 0) setFocus(-1); }
      if (e.key === "+" || e.key === "=") zoomAt(W / 2, H / 2, 1.4);
      if (e.key === "-") zoomAt(W / 2, H / 2, 1 / 1.4);
    });
    if (panel) {
      panel.dataset.intro = panel.innerHTML;
      panel.addEventListener("click", e => {
        const a = e.target.closest("a[data-i], a[data-c]");
        if (!a) return;
        e.preventDefault();
        if (a.dataset.i) select(+a.dataset.i, true); else if (+a.dataset.c >= 0) setFocus(+a.dataset.c);
      });
    }
    if (search) {
      search.addEventListener("input", () => {
        const q = search.value.trim().toLowerCase();
        if (!G || q.length < 3) { matches = null; invalidate(); status.textContent = status.dataset.base || status.textContent; return; }
        matches = [];
        for (let i = 0; i < n; i++) {
          const nd = G.nodes[i];
          if (!visible(i)) continue;
          if ((nd[1] || "").toLowerCase().includes(q) || (nd[2] || "").toLowerCase().includes(q) || String(nd[3]) === q) matches.push(i);
        }
        matches.sort((a, b) => IN[b] - IN[a]);
        status.dataset.base = status.dataset.base || status.textContent;
        status.textContent = `${fmt(matches.length)} matching papers ringed${matches.length ? " · Enter to jump to the most cited" : ""}`;
        invalidate();
      });
      search.addEventListener("keydown", e => { if (e.key === "Enter" && matches && matches.length) select(matches[0], true); });
    }
    if (yearInput) {
      const setYear = y => {
        yearCut = y >= yearMax ? 9999 : y; yearInput.value = y;
        yearLabel.textContent = y >= yearMax ? "all years" : `up to ${y}`;
        live = []; invalidate();
      };
      yearInput.addEventListener("input", () => setYear(+yearInput.value));
      playBtn.addEventListener("click", () => {
        if (playing) { clearInterval(playing); playing = null; redraw(); playBtn.textContent = "▶ Watch it grow"; return; }
        let y = 1959; setYear(y); playBtn.textContent = "❚❚ Pause";
        playing = setInterval(() => {
          y += 1; setYear(y);
          if (y >= yearMax) { clearInterval(playing); playing = null; playBtn.textContent = "▶ Watch it grow"; }
        }, 160);
      });
    }
    if (bgToggle) bgToggle.addEventListener("change", () => { showContext = bgToggle.checked; live = []; invalidate(); });
    if (pulseToggle) {
      pulseToggle.checked = pulses;
      pulseToggle.addEventListener("change", () => { pulses = pulseToggle.checked; live = []; invalidate(); });
    }
  }

  window.OpenSETINetwork = { mount };
})();
