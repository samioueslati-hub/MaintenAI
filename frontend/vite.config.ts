/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The API is proxied so the browser only ever talks to this origin: the refresh cookie
// (Path=/api/v1/auth, SameSite=Strict) and the API's Origin check work without CORS.
// The Host header is kept (no changeOrigin) so the API sees its own origin as this one.
const API_TARGET = process.env.MAINTENAI_API_URL ?? "http://127.0.0.1:8001";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: { "/api": { target: API_TARGET, changeOrigin: false } },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
  },
});
