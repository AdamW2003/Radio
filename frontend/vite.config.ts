import { svelte } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";

// `npm run dev` serves the page with hot reload and forwards everything else to a running
// `radio ui`. The server only accepts its own origin, so the proxy has to present it.
const backend = process.env.RADIOKIT_URL ?? "http://127.0.0.1:8073";

export default defineConfig({
  plugins: [svelte()],
  build: {
    outDir: "../src/radiokit/server/static",
    emptyOutDir: true,
    target: "es2022",
  },
  server: {
    proxy: {
      "/api": { target: backend, changeOrigin: true, headers: { origin: backend } },
      "/ws": { target: backend, ws: true, changeOrigin: true, headers: { origin: backend } },
    },
  },
});
