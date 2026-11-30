// Apply a saved theme, accent colour and still background before first paint
// to avoid a flash of the wrong one.
try {
  var saved = localStorage.getItem("calavera-theme");
  if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
} catch (e) {
  // Storage unavailable: follow the system theme.
}
try {
  // Shades calculated and stored by src/lib/accent.ts, which also recolours
  // the browser-tab icon once the app has loaded.
  var tokens = (JSON.parse(localStorage.getItem("calavera-accent")) || {}).tokens || {};
  for (var name in tokens) {
    if (/^--ac-[a-z0-9-]+$/.test(name) && /^#[0-9a-f]{6}([0-9a-f]{2})?$/.test(tokens[name])) {
      document.documentElement.style.setProperty(name, tokens[name]);
    }
  }
} catch (e) {
  // Storage unavailable or damaged: use the default accent.
}
try {
  // Set by src/lib/backdrop.ts.
  if (localStorage.getItem("calavera-backdrop") === "still") document.documentElement.dataset.backdrop = "still";
} catch (e) {
  // Storage unavailable: the background moves.
}
