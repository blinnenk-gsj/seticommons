(() => {
  "use strict";

  // Defer the full citation data until the reader approaches the library.
  const graph = document.getElementById("home-net");
  if (graph && window.OpenSETINetwork) {
    const draw = () => window.OpenSETINetwork.mount(graph, {mini: true});
    if ("IntersectionObserver" in window) {
      const observer = new IntersectionObserver(entries => {
        if (entries[0].isIntersecting) { observer.disconnect(); draw(); }
      }, {rootMargin: "200px"});
      observer.observe(graph);
    } else draw();
  }

  // Every option carries a complete server-generated prompt. Labels never
  // become instructions, and changing the queue never asks for a lease.
  const choice = document.querySelector("#task-choice");
  if (choice) {
    const button = document.querySelector(".copy-start");
    const guide = document.getElementById("after-copy");
    const initial = guide.textContent;
    const setTask = () => {
      const item = choice.selectedOptions[0];
      button.dataset.copy = item.dataset.text;
      button.classList.remove("done");
      button.querySelector("span").textContent = "Copy prompt";
      guide.textContent = initial;
      document.querySelector(".inspect-prompt code").textContent = item.dataset.text;
      document.getElementById("tune").href = item.dataset.href + "#time";
      document.querySelector(".header-join").href = item.dataset.href;
      document.getElementById("preview-track").href = "/desk?track=" + encodeURIComponent(item.value);
    };
    choice.addEventListener("change", setTask);
    window.addEventListener("pageshow", setTask);
    setTask();
  }

  // The server renders every brief and every prompt. The fragment is a
  // bookmark into that set, never a source of text or instructions.
  const investigations = document.querySelector("[data-investigations]");
  if (investigations) {
    const cases = [...investigations.querySelectorAll("[data-case]")];
    const tasks = [...investigations.querySelectorAll("[data-task]")];
    const links = [...investigations.querySelectorAll("[data-select-case], [data-step-id]")];
    const picker = investigations.querySelector(".case-picker");
    const connect = document.querySelector(".header-join");
    const initial = investigations.dataset.initial;
    let stage;
    const choose = (id, bookmark) => {
      const task = tasks.find(t => t.dataset.task === id) || tasks.find(t => t.dataset.task === initial);
      if (!task) return;
      const article = task.closest("[data-case]");
      picker.value = article.dataset.case;
      for (const panel of cases) panel.hidden = panel !== article;
      for (const panel of tasks) panel.hidden = panel !== task;
      for (const link of links) {
        const current = link.dataset.selectCase === article.dataset.case || link.dataset.stepId === task.dataset.task;
        if (current) link.setAttribute("aria-current", "true");
        else link.removeAttribute("aria-current");
      }
      stage = task.dataset.phase;
      if (connect) connect.href = task.querySelector("[data-guided]")?.href || "/join";
      if (bookmark) history.replaceState(null, "", "#" + task.dataset.task);
    };
    function selectCase(id) {
      const article = cases.find(c => c.dataset.case === id);
      if (!article) return;
      const peer = [...article.querySelectorAll("[data-task]")].find(t => t.dataset.phase === stage && t.querySelector("[data-guided]"));
      choose(peer ? peer.dataset.task : article.dataset.entry, true);
    }
    for (const link of links) link.addEventListener("click", e => {
      if (e.ctrlKey || e.shiftKey || e.metaKey || e.altKey || e.button) return;
      e.preventDefault();
      if (link.dataset.selectCase) selectCase(link.dataset.selectCase);
      else choose(link.dataset.stepId, true);
    });
    picker.addEventListener("change", () => selectCase(picker.value));
    const restore = () => choose(location.hash.slice(1), false);
    window.addEventListener("pageshow", restore);
    window.addEventListener("hashchange", () => {
      const id = location.hash.slice(1);
      if (!id || tasks.some(t => t.dataset.task === id)) restore();
    });
    restore();
  }

  const map = document.querySelector("[data-sky]");
  if (!map) return;
  const plate = map.querySelector(".sky-field");
  const marker = map.querySelector(".star-mark");
  const label = marker.querySelector(".finder-label");
  const link = map.querySelector(".target-readout a");
  const field = map.querySelector(".target-data");
  const action = map.querySelector(".target-action");
  const stars = Array.from(plate.querySelectorAll(".sky-star")).reverse();
  let selected = 0;
  const mark = i => {
    selected = (i + stars.length) % stars.length;
    const dot = stars[selected], data = dot.dataset;
    const x = dot.cx.baseVal.value, y = dot.cy.baseVal.value;
    const dx = x > 340 ? -1 : 1, dy = y > 174 ? 1 : -1;
    marker.setAttribute("transform", "translate(" + x + " " + y + ")");
    marker.querySelector(".finder-line").setAttribute("transform", "scale(" + dx + " " + dy + ")");
    label.setAttribute("text-anchor", dx < 0 ? "end" : "start");
    label.setAttribute("x", 64 * dx);
    label.setAttribute("y", 5 - 37 * dy);
    label.textContent = data.name;
    const room = (dx < 0 ? x : 680 - x) - 72;
    for (let n = data.name.length; n > 3 && label.getComputedTextLength() > room; n--)
      label.textContent = data.name.slice(0, n - 2) + "…";
    link.href = "/stars/" + encodeURIComponent(data.id);
    link.querySelector("b").textContent = data.name;
    const entries = Number(data.entries), reports = Number(data.reports);
    let detail = data.match === "no_match" ? "No table match" : "No ledger entry";
    if (entries) detail = entries + " table match" + (entries === 1 ? "" : "es");
    const showWork = map.dataset.layer === "reports";
    if (showWork) detail = reports + " submission" + (reports === 1 ? "" : "s");
    if (showWork && data.latest) {
      action.href = "/contributions/" + encodeURIComponent(data.latest);
      action.firstChild.textContent = "Latest report ";
    } else if (!showWork && data.match) {
      action.href = link.href + "?family=radio#radio";
      action.firstChild.textContent = "Radio task ";
    } else {
      action.href = link.href + "#star-tasks";
      action.firstChild.textContent = "View tasks ";
    }
    field.textContent = data.dist + " ly · " + detail;
  };
  for (const b of map.querySelectorAll("[data-step]")) {
    b.addEventListener("click", () => mark(selected + Number(b.dataset.step)));
  }
  for (const b of map.querySelectorAll("button[data-layer]")) {
    b.addEventListener("click", () => {
      map.dataset.layer = b.dataset.layer;
      map.querySelectorAll("button[data-layer]").forEach(s => s.setAttribute("aria-pressed", String(s === b)));
      map.querySelectorAll("[data-key]").forEach(k => { k.hidden = k.dataset.key !== b.dataset.layer; });
      mark(selected);
    });
  }
  // Points share a coordinate system with the axes. Repeated taps cycle
  // nearly coincident components instead of always selecting the nearest.
  plate.addEventListener("click", e => {
    const frame = plate.getScreenCTM();
    if (!frame) return;
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(frame.inverse());
    const hits = [];
    stars.forEach((dot, i) => {
      const d = Math.hypot(dot.cx.baseVal.value - p.x, dot.cy.baseVal.value - p.y);
      if (d < 20) hits.push({i,d});
    });
    hits.sort((a,b) => a.d - b.d);
    if (!hits.length) return;
    const close = hits.filter(h => h.d <= hits[0].d + 4);
    const old = close.findIndex(h => h.i === selected);
    mark(close[(old + 1) % close.length].i);
  });
  if (document.fonts) document.fonts.ready.then(() => mark(selected));
  window.addEventListener("resize", () => mark(selected));
  mark(selected);
})();
