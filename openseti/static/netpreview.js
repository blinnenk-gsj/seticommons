(() => {
  "use strict";

  // Small, untitled preview of the published clusters and a sample of citation links.
  // The full interactive network fetches the live paper and relation records.
  const graph = document.getElementById("home-net");
  if (graph) {
    const load = async () => {
      try {
        const response = await fetch(graph.dataset.preview);
        if (!response.ok) throw new Error();
        const data = new DataView(await response.arrayBuffer());
        const n = data.getUint16(0, true);
        const edges = 2 + n * 3;
        if (!n || edges > data.byteLength || (data.byteLength - edges) % 4) throw new Error();
        const canvas = graph.querySelector("canvas");
        const ctx = canvas.getContext("2d");
        function draw() {
          const w = graph.clientWidth, h = graph.clientHeight;
          if (!w || !h) return;
          const dpr = Math.min(2, window.devicePixelRatio || 1);
          canvas.width = Math.round(w * dpr);
          canvas.height = Math.round(h * dpr);
          const scale = Math.min(w, h) / 270;
          ctx.setTransform(dpr * scale, 0, 0, dpr * scale, canvas.width / 2, canvas.height / 2);
          const night = document.documentElement.dataset.theme === "dark";
          const palette = night
            ? ["#ff93aa","#8fc6e4","#dfad84","#7bc9b6","#e3a3d4","#c3c87d","#b0a5ea","#f39077"]
            : ["#981633","#355d7a","#96633e","#426963","#82436b","#777036","#504b77","#b44c37"];
          const x = i => data.getUint8(2 + i * 3) - 127;
          const y = i => data.getUint8(3 + i * 3) - 127;
          ctx.lineWidth = .5;
          ctx.strokeStyle = night ? "#d9def53d" : "#45435536";
          ctx.beginPath();
          for (let p = edges; p < data.byteLength; p += 4) {
            const a = data.getUint16(p, true), b = data.getUint16(p + 2, true);
            ctx.moveTo(x(a), y(a)); ctx.lineTo(x(b), y(b));
          }
          ctx.stroke();
          ctx.globalAlpha = .63;
          for (let i = 0; i < n; i++) {
            const info = data.getUint8(4 + 3 * i);
            ctx.beginPath();
            ctx.fillStyle = palette[info >> 4] || (night ? "#bebec6" : "#63636b");
            ctx.arc(x(i), y(i), .72 + (info & 15) * .45, 0, Math.PI * 2);
            ctx.fill();
          }
        }
        draw();
        new MutationObserver(draw).observe(document.documentElement, {attributeFilter:["data-theme"]});
        if ("ResizeObserver" in window) new ResizeObserver(draw).observe(graph);
        else window.addEventListener("resize", draw);
      } catch (_) { graph.textContent = "Open the literature map →"; }
    };
    if ("IntersectionObserver" in window) {
      const observer = new IntersectionObserver(entries => {
        if (entries[0].isIntersecting) { observer.disconnect(); load(); }
      }, {rootMargin: "200px"});
      observer.observe(graph);
    } else load();
  }
})();
