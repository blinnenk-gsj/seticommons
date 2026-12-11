// Fetch the graph only when a reader opens the timeline.
(function () {
  const panel = document.getElementById("map");
  if (!panel) return;
  const start = () => {
    if (!panel.open) return;
    panel.removeEventListener("toggle", start);
    OpenSETIMap.mount(document.getElementById("timeline"));
  };
  panel.addEventListener("toggle", start);
  start();
})();
