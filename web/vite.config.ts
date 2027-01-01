import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: { target: ["es2020", "safari14", "chrome87", "firefox78"], cssTarget: ["safari14", "chrome87", "firefox78"], outDir: "../dbfabric/static", emptyOutDir: true, rollupOptions: { input: ["index.html", "platform.html"] } },
  server: { proxy: { "/internal": "http://127.0.0.1:8080", "/api": "http://127.0.0.1:8080", "/platform/": "http://127.0.0.1:8080", "/o/": "http://127.0.0.1:8080" } },
});
