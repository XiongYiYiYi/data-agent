import { expect, test } from "@playwright/test";

test("未登录可以查看预置案例", async ({ page }, testInfo) => {
  await page.goto("/login");
  const cases = page.getByRole("region", { name: "预置案例" });
  await expect(cases.getByRole("link", { name: "近 7 天 GMV" })).toBeVisible();
  await cases.getByRole("link", { name: "近 7 天 GMV" }).click();
  await expect(page.getByRole("heading", { name: "近 7 天 GMV" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "2,355,543.65元" }).first()).toBeVisible();
  await page.screenshot({
    path: `e2e-screenshots/cases-${testInfo.project.name}.png`,
    fullPage: true,
  });
});
