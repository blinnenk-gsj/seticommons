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
