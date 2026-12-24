// The site is dark, like its subject. A reader who switches to light keeps that choice on this device.
(function () {
  var root = document.documentElement, theme = "dark";
  root.classList.add("js");
  try { if (localStorage.getItem("seticommons-theme") === "light") theme = "light"; } catch (e) {}
  root.setAttribute("data-theme", theme);
  var bar = document.querySelector('meta[name="theme-color"]');
  if (bar) bar.content = theme === "dark" ? "#070b0e" : "#f7f8f7";
})();
