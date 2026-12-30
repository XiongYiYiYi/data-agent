import { expect, test } from "@playwright/test";

test("演示账号登录、切换和退出", async ({ page }, testInfo) => {
  await page.goto("/login");
  const accounts = page.getByRole("region", { name: "演示账号" });
  const current = page.getByRole("region", { name: "当前账号" });
  await expect(accounts.getByRole("button")).toHaveCount(5);
  await expect(accounts.getByRole("button", { name: /管理员/ })).toHaveCount(0);
  await page.screenshot({ path: `e2e-screenshots/login-${testInfo.project.name}.png`, fullPage: true });

  await accounts.getByRole("button", { name: /华南/ }).click();
  await expect(page).toHaveURL(/\/ask$/);
  await page.goto("/login");
  await expect(current).toContainText("数据范围：仅华南");
  await accounts.getByRole("button", { name: /总部/ }).click();
  await expect(page).toHaveURL(/\/ask$/);
  await page.goto("/login");
  await expect(current).toContainText("数据范围：全部区域");

  await page.reload();
  await expect(current).toContainText("已登录：总部测试账号");
  expect(await page.evaluate(() => document.cookie)).not.toContain("data_agent_session");

  await current.getByRole("link", { name: "进入验证页" }).click();
  await expect(page.getByText("当前身份：总部测试账号")).toBeVisible();
  await page.getByRole("link", { name: "登录页" }).click();

  await current.getByRole("button", { name: "退出登录" }).click();
  await expect(current).toBeHidden();
  await page.reload();
  await expect(accounts.getByRole("button")).toHaveCount(5);
  await expect(current).toBeHidden();
});

test("管理员密码错误时提示", async ({ page }) => {
  await page.goto("/login");
  const form = page.getByRole("form", { name: "管理员登录" });
  await form.getByLabel("管理员登录").fill("wrong-password");
  await form.getByRole("button", { name: "登录" }).click();
  await expect(page.getByRole("alert")).toContainText("密码不正确");
  await expect(page.getByRole("region", { name: "当前账号" })).toBeHidden();
});
