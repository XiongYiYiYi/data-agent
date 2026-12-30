import { defineConfig, devices } from "@playwright/test";

// 使用独立端口，避免和正在运行的开发服务冲突。
const BACKEND_PORT = 8100;
const FRONTEND_PORT = 4173;

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  forbidOnly: true,
  retries: 0,
  reporter: "list",
  use: {
    baseURL: `http://127.0.0.1:${FRONTEND_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 } } },
    { name: "mobile", use: { ...devices["Pixel 7"] } },
  ],
  webServer: [
    {
      command: `uv run uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port ${BACKEND_PORT}`,
      cwd: "..",
      // 端到端测试固定使用假模型，不受本机配置影响。
      env: { MODEL_PROVIDER: "fake" },
      url: `http://127.0.0.1:${BACKEND_PORT}/api/health`,
      reuseExistingServer: false,
    },
    {
      command: `pnpm exec vite preview --host 127.0.0.1 --port ${FRONTEND_PORT} --strictPort`,
      url: `http://127.0.0.1:${FRONTEND_PORT}`,
      env: { API_PROXY_TARGET: `http://127.0.0.1:${BACKEND_PORT}` },
      reuseExistingServer: false,
    },
  ],
});
