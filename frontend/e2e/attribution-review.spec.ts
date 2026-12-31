import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { expect, test } from "@playwright/test";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));

test("复核失败时只展示拆解结果", async ({ page }) => {
  test.setTimeout(120000);
  execFileSync("uv", ["run", "python", "-m", "simulator", "--if-empty", "--scale", "0.3"], { cwd: ROOT, stdio: "pipe" });
  const response = await page.request.post("/api/auth/demo", { data: { identity_id: "hq" } });
  expect(response.ok()).toBe(true);
  await page.goto("/ask");
  const input = page.getByRole("textbox", { name: "输入问题" });
  await input.fill("复核失败演示：为什么近7天华南空气炸锅的GMV下降了");
  await input.press("Enter");
  const turn = page.getByTestId("turn").last();
  await expect(turn).toHaveAttribute("data-kind", "invalid", { timeout: 15000 });
  await expect(turn).toContainText("复核未通过");
  await expect(turn).toContainText("重试一次后仍未通过");
  await expect(turn).not.toContainText("主因");
  await expect(turn).not.toContainText("缺货");
  await turn.getByRole("button", { name: "表格" }).click();
  await expect(turn.getByRole("table")).toContainText("销量");
  await expect(turn.getByLabel("口径说明")).toContainText("基期");
});
