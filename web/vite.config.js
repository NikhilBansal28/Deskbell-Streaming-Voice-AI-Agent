import { defineConfig } from "vite";

// `npm run build` writes the site to web/dist, which server.py serves.
// `npm run dev` gives live reload and forwards API calls to the running server.
export default defineConfig({
  build: { outDir: "dist", emptyOutDir: true },
  server: { proxy: { "/api": "http://localhost:7860", "/dashboard": "http://localhost:7860" } },
});
