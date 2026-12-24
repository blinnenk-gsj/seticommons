// Run with Node, playwright-core and Chrome against a populated SETI Commons release.
const { chromium } = require("playwright-core");

(async () => {
  const browser = await chromium.launch({channel: "chrome", headless: true});
  try {
    const tab = await browser.newPage({viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true});
    const paths = ["/", "/explore", "/findings", "/leaderboard", "/about", "/desk", "/projects", "/glossary", "/live", "/grand-problems", "/problems/frontier-lens-sample",
      "/join?problem=frontier-lens-sample&minutes=240", "/surveys", "/surveys/transit-radio", "/surveys/planet-alignments",
      "/problems/atlas-transit-radio-001", "/problems/horizon-thermal-excess", "/join?track=compare", "/join?track=review", "/results/tess-coverage",
      "/contributors/torlakciksahin", ...[1, 2, 39, 49, 50, 55].map(id => "/contributions/" + id)];
    const base = process.env.SETI_TEST_ORIGIN || "https://seticommons.org";
    let checked = 0;
    tab.on("pageerror", err => {console.error(err.message); process.exitCode = 1;});
    for (const path of paths) {
      const response = await tab.goto(base + path, {waitUntil: "load"});
      if (!response.ok()) throw new Error(path + " returned " + response.status());
      await tab.evaluate(() => document.fonts.ready);
      for (const width of [320, 390, 768, 1280]) {
        await tab.setViewportSize({width, height: 844});
        const total = await tab.evaluate(() => document.documentElement.scrollWidth);
        if (total > width + 1) {
          console.error(path, "at", width, "px needs", total, "px");
          process.exitCode = 1;
        }
        checked++;
      }
    }
    console.log("Checked", checked, "page widths");
  } finally { await browser.close(); }
})().catch(err => { console.error(err.message); process.exitCode = 1; });
