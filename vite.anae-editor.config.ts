import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { homedir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import { createLocalModelRoutes } from "./services/api/src/local-model-settings.ts";
import { windowsCredentialProtection } from "./services/api/src/windows-model-credentials.ts";

/**
 * The release version is read from the repository `VERSION` file so a page that
 * shows it (the Python SDK documentation) cannot drift from the release again.
 * `scripts/check-version-consistency.py` checks the rest of the version facts.
 */
const releaseVersion = readFileSync(
  fileURLToPath(new URL("./VERSION", import.meta.url)),
  "utf8",
).trim();

export default defineConfig({
  root: fileURLToPath(new URL("./apps/anae-editor", import.meta.url)),
  cacheDir: fileURLToPath(new URL("./node_modules/.vite-editor", import.meta.url)),
  define: {
    __ANAE_VERSION__: JSON.stringify(releaseVersion),
  },
  plugins: [
    vue({
      template: {
        compilerOptions: {
          // The migration demo intentionally uses a literal <canvas-host> element.
          isCustomElement: (tag) => tag === "canvas-host",
        },
      },
    }),
    {
      name: "anae-local-model-settings",
      async configureServer(server) {
        if (server.config.mode !== "local-agent") return;
        const directory = join(process.env.LOCALAPPDATA ?? homedir(), "ANAE");
        const protection = windowsCredentialProtection();
        const routes = await createLocalModelRoutes({
          settingsFile: join(directory, "model-settings-v1.json"),
          ...(protection === undefined ? {} : { protection }),
        });
        server.middlewares.use((req, res, next) => { void routes(req, res, next); });
      },
    },
  ],
  server: {
    port: 5173,
    strictPort: true,
    fs: { allow: [fileURLToPath(new URL(".", import.meta.url))] },
    // `npm run dev` serves the Studio shell only; the API runs separately on
    // 5199 (`services/anae-api/README.md`). Proxy the same-origin API path so the
    // dev page talks to the real FastAPI service without a `?api=` override;
    // point the proxy elsewhere by starting uvicorn on another port and passing
    // `ANAE_DEV_API_ORIGIN=http://127.0.0.1:<port>`.
    proxy: {
      "/api/anae": {
        target: process.env.ANAE_DEV_API_ORIGIN ?? "http://127.0.0.1:5199",
        changeOrigin: false,
      },
    },
  },
  // M2.5-08a/08b: the normal Studio homepage (`index.html`) is the FastAPI/Python
  // app. The old Web Audio editor is retired from the product entry; its source
  // remains as an archive/reference and is no longer built. `migration.html` is
  // kept temporarily as an alias for the earlier 08 browser evidence.
  build: {
    rollupOptions: {
      input: {
        migration: "index.html",
        pythonSdk: "python-sdk.html",
      },
    },
  },
});
