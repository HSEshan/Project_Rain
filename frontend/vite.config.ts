/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// https://vite.dev/config/
// Production builds drop console.log/info/debug. The websocket provider and
// stores log every realtime event and fetched user, which would otherwise sit
// in DevTools on a shared machine. console.warn/error stay for diagnostics.
// `pure` (not `drop: ["console"]`) so only these three calls are removed, and
// only for `vite build`: dev and Vitest keep the logs.
export default defineConfig(({ command }) => ({
  plugins: [react()],
  esbuild:
    command === "build"
      ? { pure: ["console.log", "console.info", "console.debug"] }
      : {},
  // The noise cancellation worklet is a module
  worker: { format: "es" },
  server: {
    host: "0.0.0.0",
    port: 5173,
    watch: {
      usePolling: true,
    },
  },
  // Unit tests (`npm test`, Vitest in jsdom). Only `*.test.ts(x)` under src.
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
  },
}));
