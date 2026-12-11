(function () {
  const q = document.getElementById('ideaq'), count = document.getElementById('ideacount');
  const items = [...document.querySelectorAll('.idea')];
  function run() {
    const t = q.value.trim().toLowerCase();
    let n = 0;
    items.forEach(el => { const ok = !t || el.dataset.text.includes(t); el.hidden = !ok; if (ok) n++; });
    document.querySelectorAll('.idea-decade').forEach(s => { s.hidden = !s.querySelector('.idea:not([hidden])'); });
    count.textContent = t ? n + ' of ' + items.length : items.length + ' ideas';
  }
  q.addEventListener('input', run); run();
})();
