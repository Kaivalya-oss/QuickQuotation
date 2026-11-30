import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the API runs in the qq Docker stack; the dev server proxies /api to it so the browser only
// ever talks to one origin (no CORS, and the API's origin isn't exposed to the page).
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5180,
    strictPort: true,
    proxy: { "/api": { target: "http://127.0.0.1:8100", changeOrigin: false } },
  },
});
