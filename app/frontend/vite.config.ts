import react from "@vitejs/plugin-react";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { defineConfig, type Plugin } from "vite";

// Every built file but index.html has a name that changes with its content,
// so the server can let browsers cache /assets for good and only index.html
// must be checked for a new version (backend: api.py).
//
// Vite names the app's code, styles and the icons linked from index.html that
// way itself. head/theme.js is the exception it cannot handle: a classic
// script that must block, to apply the theme before first paint, which Vite
// only bundles as a module. This plugin copies it to /assets under a hashed
// name and points index.html at it.
function hashedClassicScript(source: string): Plugin {
  let fileName = "";
  return {
    name: "calavera-hashed-classic-script",
    apply: "build",
    transformIndexHtml: {
      order: "pre",
      handler(html) {
        const code = readFileSync(new URL(source, import.meta.url), "utf8");
        const hash = createHash("sha256").update(code).digest("hex").slice(0, 8);
        fileName = `assets/theme-${hash}.js`;
        return html.replace(`src="${source}"`, `vite-ignore src="/${fileName}"`);
      },
    },
    generateBundle() {
      this.emitFile({ type: "asset", fileName, source: readFileSync(new URL(source, import.meta.url), "utf8") });
    },
  };
}

// `npm run dev` serves the UI on :5173 and forwards API calls to a running
// Calavera backend (set CALAVERA_API to its address).
export default defineConfig({
  plugins: [react(), hashedClassicScript("./head/theme.js")],
  build: {
    // The icons stay files: a data: URL is not a usable home-screen icon.
    assetsInlineLimit: (file) => (file.includes("/head/") ? false : undefined),
  },
  server: {
    proxy: { "/api": process.env.CALAVERA_API ?? "http://127.0.0.1:8080" },
  },
});
