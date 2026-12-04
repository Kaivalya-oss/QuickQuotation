/// <reference types="node" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

// The Platform Admin app: its own page, port and build output, talking only to the admin API (8101 in the qq
// Docker stack). It shares components and styles with the showroom app but never its session.
const src = fileURLToPath(new URL("./src", import.meta.url));

export default defineConfig({
  plugins: [react()],
  root: fileURLToPath(new URL("./admin", import.meta.url)),
  // The page's "/src/..." entry and the shared code live beside admin/, not inside it.
  resolve: { alias: [{ find: /^\/src\//, replacement: `${src}/` }] },
  server: {
    host: "127.0.0.1",
    port: 5181,
    strictPort: true,
    fs: { allow: [fileURLToPath(new URL(".", import.meta.url))] },
    proxy: { "/api": { target: "http://127.0.0.1:8101", changeOrigin: false } },
  },
  build: { outDir: fileURLToPath(new URL("./dist-admin", import.meta.url)), emptyOutDir: true },
});
