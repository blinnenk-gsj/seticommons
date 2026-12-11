// The public calculator compares a proposed survey to the independent baseline.
// The frequency union is over all listed bands, regardless of the table filter.
(() => {
  "use strict";
  const form = document.getElementById("hay-calc");
  const out = document.getElementById("hay-out");
  const button = form.querySelector('button[type="submit"]');
  let current = null;

  function number(value) {
    if (!value) return "0";
    if (value >= 0.001 && value < 1e5) return String(Number(value.toPrecision(3)));
    const [m, exponent] = value.toExponential(2).split("e");
    return m + " × 10" + String(Number(exponent)).replace("-", "⁻")
      .replace(/\d/g, d => "⁰¹²³⁴⁵⁶⁷⁸⁹"[d]);
  }

  function width(hz) {
    const [scale, unit] = hz >= 1e9 ? [1e9, "GHz"] : hz >= 1e6 ? [1e6, "MHz"] :
      hz >= 1e3 ? [1e3, "kHz"] : [1, "Hz"];
    return number(hz / scale) + " " + unit;
  }

  function clear() {
    if (current) current.abort();
    current = null;
    button.disabled = false;
    out.textContent = "";
    out.classList.remove("calc-error");
  }

  function message(text) {
    out.classList.add("calc-error");
    out.textContent = text;
  }

  function render(result) {
    const {fraction, relative_to_total: ratio, reach_pc_for_1e13_w: reach,
           new_band_hz: extra, new_band_share: share} = result;
    if (![fraction, reach, extra, share].every(n => Number.isFinite(n) && n >= 0)
        || (ratio !== null && !(Number.isFinite(ratio) && ratio >= 0))) {
      throw new Error("Incomplete calculation");
    }
    const values = [
      ["Survey fraction", number(fraction)],
      ["Relative to independent sum", ratio === null ? "Unavailable" : number(100 * ratio) + "%"],
      ["Flux-limited reach at 10¹³ W EIRP", number(reach) + " pc"],
      ["Outside all listed bands", width(extra) + " (" + number(100 * share) + "%)"]
    ];
    const list = document.createElement("dl");
    for (const [label, value] of values) {
      const entry = document.createElement("div");
      const name = document.createElement("dt"), amount = document.createElement("dd");
      name.textContent = label;
      amount.textContent = value;
      entry.append(name, amount);
      list.append(entry);
    }
    const note = document.createElement("p");
    note.textContent = "The last percentage uses the part of your band inside the model. " +
      "Existing band overlap alone cannot establish that the same targets and signals were tested." +
      (reach > 10000 ? " The volume calculation caps the distance at 10,000 pc." : "");
    out.replaceChildren(list, note);
  }

  form.addEventListener("input", clear);
  form.addEventListener("reset", clear);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    clear();
    const v = Object.fromEntries(new FormData(form));
    const params = {
      nu_min_hz: v.nu_min_ghz * 1e9, nu_max_hz: v.nu_max_ghz * 1e9,
      channel_width_hz: +v.channel_width_hz, s_min_jy: +v.s_min_jy,
      n_targets: +v.n_targets, dish_diameter_m: +v.dish_diameter_m,
      time_on_target_s: +v.time_on_target_s, polarisation_fraction: +v.polarisation_fraction
    };
    if (!Object.values(params).every(n => Number.isFinite(n) && n > 0)) {
      message("Use a positive number for each input.");
      return;
    }
    if (params.nu_min_hz >= params.nu_max_hz) {
      message("Enter a highest frequency above the lowest frequency.");
      return;
    }
    const request = new AbortController();
    current = request;
    button.disabled = true;
    out.textContent = "Calculating coverage…";
    try {
      const response = await fetch("/api/v1/haystack/fraction", {
        method: "POST", headers: {"Content-Type": "application/json"},
        credentials: "omit", redirect: "error", signal: request.signal, body: JSON.stringify({params})
      });
      const result = await response.json();
      if (current !== request) return;
      if (response.status === 400 && Array.isArray(result.errors)) {
        message(result.errors.slice(0, 3).join(". "));
      } else if (!response.ok || !result.ok) {
        message("The calculator is unavailable. Keep your inputs and try again later.");
      } else {
        render(result);
      }
    } catch {
      if (current === request) message("The calculation could not be completed. Check the connection and try again.");
    } finally {
      if (current === request) {
        current = null;
        button.disabled = false;
      }
    }
  });
})();
