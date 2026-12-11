// Use the paper edition at first visit, then honour an explicit choice.
(function () {
  var root = document.documentElement, theme = "light";
  root.classList.add("js");
  try { if (localStorage.getItem("seticommons-theme") === "dark") theme = "dark"; } catch (e) {}
  root.setAttribute("data-theme", theme);
  if (theme === "dark") document.querySelector('meta[name="theme-color"]').content = "#18171a";
})();
