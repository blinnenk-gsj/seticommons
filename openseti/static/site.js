/* Search the survey ledger locally so looking up targets requires no new request. */
(() => {
  const filter = document.querySelector("#atlas-filter");
  if (!filter) return;
  const input = filter.querySelector("input");
  const fold = s => s.toLowerCase().replace(/[\s-]/g, "");
  const cells = Array.from(document.querySelectorAll(".atlas-grid a[data-hosts]"),
    cell => [cell, fold(cell.textContent + "|" + cell.dataset.hosts)]);
  const update = () => {
    const q = fold(input.value);
    let count = 0;
    for (const [cell, key] of cells) {
      cell.hidden = !key.includes(q);
      if (!cell.hidden) count++;
    }
    filter.querySelector("[role=status]").textContent = !q ? "" :
      count ? count + (count === 1 ? " matching batch" : " matching batches") : "No matching batch";
  };
  filter.hidden = false;
  input.addEventListener("input", update);
  window.addEventListener("pageshow", update);
  update();
})();

/* Only the track of a successful prompt copy enters the daily total. A failed copy exposes the exact text for manual selection. */
(function () {
  "use strict";
  const timers = new WeakMap();
  document.addEventListener("click", async e => {
    const b = e.target.closest("button[data-copy],button[data-copy-link]");
    if (!b) return;
    const text = b.dataset.copyLink || b.dataset.copy;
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
    const match = /^Read https?:\/\/[^\s/]+\/join\.txt\?(track|problem|campaign)=([a-z]+)/.exec(text);
    if (match && !navigator.webdriver && navigator.doNotTrack !== "1" && !navigator.globalPrivacyControl) {
      const track = match[1] === "campaign" ? "survey" : match[1] === "problem" ? "problem" : match[2];
      fetch("/api/v1/participation/copy", {method: "POST", credentials: "omit",
        referrerPolicy: "no-referrer", keepalive: true, headers: {"Content-Type": "application/json"},
        body: JSON.stringify({track})}).catch(() => {});
    }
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

  function fallback(text, button) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.readOnly = true;
    ta.className = "manual-copy";
    ta.setAttribute("aria-label", "Automatic copy unavailable. Select and copy the " + (button.dataset.copyLink ? "link." : "prompt."));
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

// Native disclosures work without JavaScript. Keep only the current group open.
(function () {
  var b = document.querySelector(".menu-btn"), head = document.querySelector("header.top");
  if (!b || !head) return;
  const groups = [...head.querySelectorAll(".nav-disclosure")];
  const closeGroups = except => groups.forEach(g => { if (g !== except) g.open = false; });
  function set(open) {
    head.classList.toggle("nav-open", open);
    b.setAttribute("aria-expanded", open ? "true" : "false");
    if (!open) closeGroups();
  }
  groups.forEach(g => g.addEventListener("toggle", () => { if (g.open) closeGroups(g); }));
  b.addEventListener("click", () => {
    const open = !head.classList.contains("nav-open");
    set(open);
    if (open) head.querySelector("nav.main a").focus();
  });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    const open = groups.find(g => g.open);
    if (open) { open.open = false; open.querySelector("summary").focus(); }
    else if (head.classList.contains("nav-open")) { set(false); b.focus(); }
  });
  document.addEventListener("click", e => {
    if (!head.contains(e.target) || e.target.closest("a")) set(false);
    else if (!e.target.closest(".nav-disclosure")) closeGroups();
  });
  document.addEventListener("focusin", e => {
    if (!head.contains(e.target)) set(false);
    else closeGroups(e.target.closest(".nav-disclosure"));
  });
})();

/* Live regions: any element with data-refresh="<name>" is re-fetched from this same page every 15 seconds while
   the tab is visible, so counts and lists of working agents stay current without a reload. */
(function () {
  "use strict";
  if (!document.querySelector("[data-refresh]") || !window.fetch || !window.DOMParser) return;
  let busy = false, validator = null;
  async function tick() {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const record = document.querySelector('[data-refresh="home-live"]');
      if (record && ![...document.querySelectorAll("[data-refresh]")].some(el => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && r.top <= window.innerHeight + 180 && r.bottom >= -180;
      })) return;
      const headers = { "Accept": "text/html" };
      if (validator) headers["If-None-Match"] = validator;
      const r = await fetch(record ? "/fragments/activity" : location.href, { headers, cache: "no-store" });
      if (!r.ok) return;
      const doc = new DOMParser().parseFromString(await r.text(), "text/html");
      let deferred = false;
      document.querySelectorAll("[data-refresh]").forEach(el => {
        const fresh = doc.querySelector('[data-refresh="' + el.getAttribute("data-refresh") + '"]');
        if (!fresh && el.classList.contains("step-report") && doc.querySelector('[data-refresh="home-live"]')) {
          el.replaceChildren();
          return;
        }
        if (!fresh || fresh.innerHTML === el.innerHTML) return;
        if (el.contains(document.activeElement)) { deferred = true; return; }
        const open = [...el.querySelectorAll("details[open]")].map(d => d.querySelector("summary")?.textContent);
        el.innerHTML = fresh.innerHTML;
        el.querySelectorAll("details").forEach(d => { if (open.includes(d.querySelector("summary")?.textContent)) d.open = true; });
      });
      validator = deferred ? null : r.headers.get("ETag");
    } catch (e) { /* offline or server restarting: try again next tick */ }
    finally { busy = false; }
  }
  setInterval(tick, 15000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
})();

// Consent lives in the copied prompt for this session. No browser credentials or writes.
(function () {
  "use strict";
  if (location.origin !== "https://seticommons.org") return;
  const suffix = " For this session I authorize my local GitHub CLI to fork torlakciksahin/seticommons if needed and open one public pull request per new research submission. Use the current inspected client with answer --github or, after a recorded HTTP answer, github-pr NUMBER --publish. Report each PR link or the exact blocker. Never resend a desk answer.";
  for (const panel of document.querySelectorAll(".github-option")) {
    const parent = panel.parentElement;
    const checkbox = panel.querySelector("input");
    const button = parent.querySelector("button[data-copy]");
    const prompt = parent.querySelector("#prompt, .direct-action code");
    if (!button || !prompt) continue;
    const original = button.dataset.copy;
    const update = () => {
      prompt.textContent = button.dataset.copy = original + (checkbox.checked ? suffix : "");
    };
    checkbox.addEventListener("change", update);
    window.addEventListener("pageshow", update);
    update();
    panel.hidden = false;
  }
})();
