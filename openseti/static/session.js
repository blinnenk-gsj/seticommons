// The server generates the scoped prompt. Keep an edited budget from looking applied.
(() => {
  "use strict";
  const form = document.querySelector(".session-budget");
  if (!form) return;
  const copy = document.querySelector(".session-launch button[data-copy]");
  const note = form.querySelector(".session-dirty");
  const changed = field => field.tagName === "SELECT"
    ? !field.selectedOptions[0].defaultSelected
    : field.value !== field.defaultValue;

  function update() {
    const dirty = Array.from(form.querySelectorAll("input[type=number], select")).some(changed);
    note.hidden = !dirty;
    copy.disabled = dirty;
  }

  form.addEventListener("input", update);
  form.addEventListener("change", update);
  form.addEventListener("reset", () => requestAnimationFrame(update));
  window.addEventListener("pageshow", update);
  update();
})();
