/* The recording on the homepage: Voyager 1, 16 rows of 18.25 s, 640 columns of 2.794 Hz.
   Made by scripts/voyager_plot.py. The slider shifts each row by drift * time, which is how search
   software adds up a signal that moves in frequency. */
(() => {
  "use strict";
  // Links to one question used to point here ("/#radio-..."). The questions now live on /explore.
  const id = location.hash.slice(1);
  if (/^[a-z0-9-]+$/.test(id) && !document.getElementById(id)) { location.replace("/explore#" + id); return; }
  const box = document.querySelector("[data-signal]");
  if (!box) return;
  const ROWS = 16, COLS = 640, HZ = 2.7939677, SECONDS = 18.253611, CENTRE = 317.5;
  const canvas = box.querySelector("canvas"), ctx = canvas.getContext("2d");
  const slider = box.querySelector("#drift"), out = box.querySelector("output");
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const stops = [[0, 5, 9, 12], [.16, 9, 24, 30], [.32, 14, 52, 57], [.52, 14, 124, 112], [.76, 116, 208, 164], [1, 247, 228, 99]];
  const colour = t => {
    t = Math.min(1, Math.max(0, t));
    let i = 1;
    while (i < stops.length - 1 && t > stops[i][0]) i++;
    const a = stops[i - 1], b = stops[i], k = (t - a[0]) / (b[0] - a[0]);
    return [1, 2, 3].map(c => Math.round(a[c] + (b[c] - a[c]) * k));
  };
  // Radiometer noise at this time resolution is about 0.14 of the mean power.
  const tone = p => { const z = (p - 1) / .14; return z < 4 ? (z + 3) / 7 * .32 : .32 + .68 * Math.log(z / 4) / Math.log(50); };

  let power, tile, shown = still ? ROWS : 0;
  const sum = drift => {
    const total = new Float32Array(COLS);
    for (let t = 0; t < ROWS; t++) {
      const move = drift * t * SECONDS / HZ, whole = Math.floor(move), part = move - whole;
      for (let c = 0; c < COLS; c++) {
        const i = c - whole;
        total[c] += (1 - part) * (power[t * COLS + i] ?? 1) + part * (power[t * COLS + i - 1] ?? 1);
      }
    }
    return total.map(v => v / ROWS);
  };

  function draw() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!power || !w || !h) return;
    const dpr = Math.min(2, devicePixelRatio || 1);
    if (canvas.width !== Math.round(w * dpr)) canvas.width = Math.round(w * dpr);
    if (canvas.height !== Math.round(h * dpr)) canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const cell = Math.max(2.6, w / 190), anchor = w / 2;
    const traceH = h * .3, top = h - traceH, row = top / ROWS, drift = Number(slider.value);
    ctx.fillStyle = "#05090c";
    ctx.fillRect(0, 0, w, h);
    ctx.imageSmoothingEnabled = false;
    // The recording drifts towards lower frequency, so undoing it moves later rows to the right.
    const middle = drift * (ROWS - 1) / 2 * SECONDS / HZ;
    for (let t = 0; t < Math.min(ROWS, Math.ceil(shown)); t++) {
      const x = anchor + (drift * t * SECONDS / HZ - middle - CENTRE) * cell;
      ctx.globalAlpha = Math.min(1, shown - t);
      ctx.drawImage(tile, 0, t, COLS, 1, x, Math.floor(t * row), COLS * cell, Math.ceil(row) + 1);
    }
    ctx.globalAlpha = 1;
    ctx.fillStyle = "#05090c";
    ctx.fillRect(0, top, w, traceH);
    const total = sum(drift), base = h - 14, tall = traceH - 26;
    ctx.beginPath();
    for (let c = 0; c < COLS; c++) {
      const x = anchor + (c + .5 - middle - CENTRE) * cell;
      const y = base - tall * Math.min(1, Math.max(0, total[c] - .7) / 26);
      c ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    }
    ctx.lineWidth = 1.6;
    ctx.lineJoin = "round";
    ctx.strokeStyle = "#f7e463";
    ctx.stroke();
    const peak = total.reduce((m, v) => Math.max(m, v), 0);
    const found = Math.abs(drift - .378) < .02;
    out.classList.toggle("found", found);
    out.textContent = found ? "Straight. The signal adds up to " + Math.round(peak) + " times the background."
      : "At this slope it reaches " + Math.round(peak) + " times the background.";
  }

  const start = async () => {
    const response = await fetch(box.dataset.signal);
    if (!response.ok) return;
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (bytes.length !== ROWS * COLS) return;
    power = Float32Array.from(bytes, b => 2 ** (b / 28 - 3));
    tile = document.createElement("canvas");
    tile.width = COLS; tile.height = ROWS;
    const image = new ImageData(COLS, ROWS);
    power.forEach((p, i) => { const [r, g, b] = colour(tone(p)); image.data.set([r, g, b, 255], i * 4); });
    tile.getContext("2d").putImageData(image, 0, 0);
    box.querySelector(".tuner").hidden = false;
    slider.addEventListener("input", draw);
    addEventListener("pageshow", draw);
    if ("ResizeObserver" in window) new ResizeObserver(draw).observe(canvas); else addEventListener("resize", draw);
    if (still || document.hidden) { shown = ROWS; draw(); return; }
    // Rows arrive from the top, in the order the telescope recorded them.
    let begun;
    const reveal = now => {
      begun ??= now;
      shown = Math.min(ROWS, (now - begun) / 95);
      draw();
      if (shown < ROWS) requestAnimationFrame(reveal);
    };
    requestAnimationFrame(reveal);
  };
  start().catch(() => {});
})();
