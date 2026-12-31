import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { expect, test, type Page } from "@playwright/test";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const input = (page: Page) => page.getByRole("textbox", { name: "输入问题" });
const lastTurn = (page: Page) => page.getByTestId("turn").last();

test.beforeAll(() => {
  test.setTimeout(120000);
  execFileSync("uv", ["run", "python", "-m", "simulator", "--if-empty", "--scale", "0.3"], { cwd: ROOT, stdio: "pipe" });
});

test.beforeEach(async ({ page }) => {
  const response = await page.request.post("/api/auth/demo", { data: { identity_id: "hq" } });
  expect(response.ok()).toBe(true);
});

async function send(page: Page, question: string) {
  await input(page).fill(question);
  await input(page).press("Enter");
}

test("归因回答展示基期、结论和拆解", async ({ page }) => {
  await page.goto("/ask");
  await send(page, "为什么近7天华南空气炸锅的GMV下降了");
  const turn = lastTurn(page);
  await expect(turn).toHaveAttribute("data-kind", "answer", { timeout: 15000 });
  await expect(turn.getByTestId("cause")).toHaveText("缺货");
  await expect(turn.getByTestId("conclusion")).toContainText("华南 空气炸锅");
  await expect(turn.getByLabel("口径说明")).toContainText("基期");
  await turn.getByRole("button", { name: "表格" }).click();
  await expect(turn.getByRole("table")).toContainText("销量");

  await send(page, "为什么上周华南的客单价下降了");
  await expect(lastTurn(page)).toHaveAttribute("data-kind", "rejected", { timeout: 15000 });
});

test("计算期间先展示口径和基期", async ({ page }) => {
  // 截住事件流的后半段，直到测试放行。
  await page.addInitScript(() => {
    const original = window.fetch.bind(window);
    let release = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    Object.assign(window, { release });
    window.fetch = async (...args) => {
      const response = await original(...args);
      if (args[0] !== "/api/ask") return response;
      const events = (await response.text()).split("\n\n").filter(Boolean).map((e) => `${e}\n\n`);
      const cut = events.findIndex((e) => e.includes("attribution_basis")) + 1;
      const encode = (s: string) => new TextEncoder().encode(s);
      const body = new ReadableStream({
        async start(controller) {
          controller.enqueue(encode(events.slice(0, cut).join("")));
          await gate;
          controller.enqueue(encode(events.slice(cut).join("")));
          controller.close();
        },
      });
      return new Response(body, { headers: response.headers });
    };
  });
  await page.goto("/ask");
  await send(page, "为什么近7天华南空气炸锅的GMV下降了");
  const turn = lastTurn(page);
  await expect(turn.getByLabel("口径说明")).toContainText("按星期几对齐", { timeout: 15000 });
  await expect(turn).toHaveAttribute("data-kind", "running");
  await expect(turn).toContainText("确定基期并拆解");
  await page.evaluate(() => (window as unknown as { release: () => void }).release());
  await expect(turn).toHaveAttribute("data-kind", "answer");
});
