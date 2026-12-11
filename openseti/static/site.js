/* Clipboard feedback stays local. A failed copy exposes the exact text for manual selection. */
(function () {
  "use strict";
  const timers = new WeakMap();
  document.addEventListener("click", async e => {
    const b = e.target.closest("button[data-copy]");
    if (!b) return;
    const text = b.dataset.copy;
    const guide = document.getElementById(b.dataset.guide);
    const label = b.querySelector("span") || b;
    if (!b.dataset.original) b.dataset.original = label.textContent;
    clearTimeout(timers.get(b));
    try {
      if (!window.isSecureContext || !navigator.clipboard) throw new Error();
      await navigator.clipboard.writeText(text);
    } catch (err) {
      if (!fallback(text, b)) return;
    }
    label.textContent = "Copied ✓";
    b.classList.add("done");
    if (guide) {
      const note = "Paste into Codex, Claude Code or your coding agent. Sign in with GitHub when it asks. ";
      const links = Array.from(guide.querySelectorAll("a"));
      guide.replaceChildren(document.createTextNode(note), ...links);
    }
    timers.set(b, setTimeout(() => {
      label.textContent = b.dataset.original;
      b.classList.remove("done");
    }, 2400));
  });
  // Open a linked question in a collapsed help section, including on initial load.
  function reveal() {
    const section = document.getElementById(location.hash.slice(1));
    if (section && section.tagName === "DETAILS") section.open = true;
  }
  window.addEventListener("hashchange", reveal);
  reveal();

  // Keep the selected section in view.
  const on = document.querySelector("nav.main a.on");
  if (on && on.parentElement.scrollWidth > on.parentElement.clientWidth)
    on.parentElement.scrollLeft = on.offsetLeft - on.parentElement.offsetLeft - 12;
  function fallback(text, button) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.readOnly = true;
    ta.className = "manual-copy";
    ta.setAttribute("aria-label", "Automatic copy unavailable. Select and copy the prompt.");
    button.insertAdjacentElement("afterend", ta);
    ta.select();
    let copied = false;
    try { copied = document.execCommand("copy"); } catch (err) { /* keep selected */ }
    if (copied) { ta.remove(); button.focus(); }
    else {
      ta.focus();
      ta.select();
      ta.addEventListener("blur", () => ta.remove(), {once: true});
    }
    return copied;
  }
})();

// Light / dark switch: remembered on this device; without a choice the page follows the system setting.
(function () {
  var b = document.getElementById("theme-toggle");
  if (!b) return;
  b.addEventListener("click", function () {
    var root = document.documentElement, cur = root.getAttribute("data-theme");
    var next = cur === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    document.querySelector('meta[name="theme-color"]').content = getComputedStyle(root).getPropertyValue("--bg").trim();
    try { localStorage.setItem("seticommons-theme", next); } catch (e) {}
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
      const record = document.querySelector('[data-refresh="home-live"]');
      if (record) {
        const rect = record.getBoundingClientRect();
        if (rect.top > window.innerHeight + 180 || rect.bottom < -180) return;
      }
      const r = await fetch(record ? "/fragments/activity" : location.href, { headers: { "Accept": "text/html" }, cache: "no-store" });
      if (!r.ok) return;
      const doc = new DOMParser().parseFromString(await r.text(), "text/html");
      document.querySelectorAll("[data-refresh]").forEach(el => {
        const fresh = doc.querySelector('[data-refresh="' + el.getAttribute("data-refresh") + '"]');
        if (!fresh || fresh.innerHTML === el.innerHTML || el.contains(document.activeElement)) return;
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
