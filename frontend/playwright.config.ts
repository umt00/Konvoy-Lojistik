import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/browser",
  use: { baseURL: "http://127.0.0.1:5191", locale: "tr-TR", timezoneId: "Europe/Istanbul" },
  webServer: {
    command: "npm run build && vite preview --host 127.0.0.1 --port 5191 --strictPort",
    url: "http://127.0.0.1:5191",
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
});
