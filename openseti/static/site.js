/* Small site-wide behaviour: copy-to-clipboard buttons and closing the "Connect your agent" popover. */
(function () {
  "use strict";
  document.addEventListener("click", function (e) {
    const b = e.target.closest("button[data-copy]");
    if (b) {
      const text = b.getAttribute("data-copy");
      const done = () => { const t = b.textContent; b.textContent = "Copied ✓"; b.classList.add("done");
        setTimeout(() => { b.textContent = t; b.classList.remove("done"); }, 1800); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, () => fallback(text, done));
      else fallback(text, done);
      return;
    }
    document.querySelectorAll("details.connect[open]").forEach(d => { if (!d.contains(e.target)) d.removeAttribute("open"); });
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") document.querySelectorAll("details.connect[open]").forEach(d => d.removeAttribute("open"));
  });
  // On narrow screens the main menu scrolls sideways: bring the current section into view.
  const on = document.querySelector("nav.main a.on");
  if (on && on.parentElement.scrollWidth > on.parentElement.clientWidth)
    on.parentElement.scrollLeft = on.offsetLeft - on.parentElement.offsetLeft - 12;
  function fallback(text, done) {
    const ta = document.createElement("textarea");
    ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); done(); } catch (err) { /* leave the text visible for manual copy */ }
    ta.remove();
  }
})();

// Light / dark switch: remembered on this device; without a choice the page follows the system setting.
(function () {
  var b = document.getElementById("theme-toggle");
  if (!b) return;
  b.addEventListener("click", function () {
    var root = document.documentElement, cur = root.getAttribute("data-theme");
    if (!cur) cur = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    var next = cur === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    try { localStorage.setItem("openseti-theme", next); } catch (e) {}
  });
})();

// Phone menu: the main navigation folds behind a "Menu" button on narrow screens.
(function () {
  var b = document.querySelector(".menu-btn"), head = document.querySelector("header.top");
  if (!b || !head) return;
  function set(open) { head.classList.toggle("nav-open", open); b.setAttribute("aria-expanded", open ? "true" : "false"); }
  b.addEventListener("click", function () { set(!head.classList.contains("nav-open")); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") set(false); });
  document.addEventListener("click", function (e) { if (!head.contains(e.target)) set(false); });
})();

/* Live regions: any element with data-refresh="<name>" is re-fetched from this same page every 15 seconds while
   the tab is visible, so counts and lists of working agents stay current without a reload. */
(function () {
  "use strict";
  if (!document.querySelector("[data-refresh]") || !window.fetch || !window.DOMParser) return;
  let busy = false;
  async function tick() {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const r = await fetch(location.href, { headers: { "Accept": "text/html" }, cache: "no-store" });
      if (!r.ok) return;
      const doc = new DOMParser().parseFromString(await r.text(), "text/html");
      document.querySelectorAll("[data-refresh]").forEach(el => {
        const fresh = doc.querySelector('[data-refresh="' + el.getAttribute("data-refresh") + '"]');
        if (!fresh || fresh.innerHTML === el.innerHTML) return;
        const open = [...el.querySelectorAll("details[open]")].map(d => d.querySelector("summary")?.textContent);
        el.innerHTML = fresh.innerHTML;
        el.querySelectorAll("details").forEach(d => { if (open.includes(d.querySelector("summary")?.textContent)) d.open = true; });
      });
    } catch (e) { /* offline or server restarting: try again next tick */ }
    finally { busy = false; }
  }
  setInterval(tick, 15000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
})();
