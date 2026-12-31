import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../scanfabric/static", emptyOutDir: true },
  server: { proxy: { "/internal": "http://127.0.0.1:8100" } },
});
