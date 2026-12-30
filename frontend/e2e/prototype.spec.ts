import { expect, test, type Page } from "@playwright/test";

const chat = (page: Page) => page.getByRole("region", { name: "对话区" });
const turns = (page: Page) => chat(page).getByTestId("turn");
const last = (page: Page) => turns(page).last();
const input = (page: Page) => chat(page).getByRole("textbox", { name: "输入问题" });

async function enter(page: Page, name: string) {
  await page.goto("/prototype");
  await page.getByRole("button", { name }).click();
  await expect(last(page)).toHaveAttribute("data-kind", "answer");
}

async function demo(page: Page, label: string, kind: string) {
  const before = await turns(page).count();
  await chat(page).getByRole("button", { name: label, exact: true }).click();
  await expect(turns(page)).toHaveCount(before + 1);
  await expect(last(page)).toHaveAttribute("data-kind", kind);
}

test("原型：回答卡片、追问和依据", async ({ page }, testInfo) => {
  await enter(page, "总部运营");
  await expect(last(page).getByRole("img", { name: "趋势折线图" })).toBeVisible();
  await expect(last(page)).toContainText("数据权限");
  await page.screenshot({ path: `e2e-screenshots/prototype-${testInfo.project.name}.png` });

  await last(page).getByRole("button", { name: "换成客单价" }).click();
  await expect(last(page)).toContainText("近 7 天的客单价");
  await last(page).getByRole("button", { name: "按渠道拆开看" }).click();
  await expect(last(page).getByRole("list", { name: "对比柱状图" })).toBeVisible();
  await expect(last(page)).toContainText("近 7 天的客单价");
  await last(page).getByRole("button", { name: "表格" }).click();
  await expect(last(page).getByRole("row")).toHaveCount(4);

  await last(page).getByRole("button", { name: "有帮助" }).click();
  await expect(last(page)).toContainText("感谢反馈");

  await turns(page).nth(1).getByRole("button", { name: "查看依据" }).click();
  const panel = testInfo.project.name === "mobile"
    ? page.getByRole("dialog", { name: "依据面板" })
    : page.getByRole("complementary", { name: "依据面板" });
  await expect(panel).toContainText("换成客单价");
});

test("原型：各类回答状态", async ({ page }) => {
  await enter(page, "华东负责人");
  await demo(page, "澄清", "clarify");
  await expect(input(page)).toBeDisabled();
  await last(page).getByRole("button", { name: /支付订单数/ }).click();
  await expect(last(page)).toHaveAttribute("data-kind", "answer");
  await expect(last(page)).toContainText("华东近 7 天的支付订单数");

  await demo(page, "无权限", "denied");
  await input(page).fill("对比华东和华南 GMV");
  await input(page).press("Enter");
  await expect(last(page)).toContainText("对比华东和华南 GMV");
  await expect(last(page)).toHaveAttribute("data-kind", "denied");
  await demo(page, "拒答", "rejected");
  await demo(page, "校验失败", "invalid");
  await demo(page, "执行出错", "error");
  await last(page).getByRole("button", { name: "重试" }).click();
  await expect(last(page)).toHaveAttribute("data-kind", "answer");

  // 冻结计时器，保证点击停止时仍在运行。
  await page.clock.install();
  await page.clock.pauseAt(Date.now() + 1000);
  await input(page).fill("近 7 天销量");
  await input(page).press("Enter");
  await chat(page).getByRole("button", { name: "停止" }).click();
  await expect(last(page)).toHaveAttribute("data-kind", "stopped");
  await page.clock.runFor(5000);
  await expect(last(page)).toHaveAttribute("data-kind", "stopped");
});

test("原型：指标字典和执行记录", async ({ page }) => {
  await enter(page, "华东负责人");
  await page.getByRole("link", { name: "指标字典" }).click();
  await page.getByRole("textbox", { name: "搜索指标" }).fill("ROI");
  await expect(page.getByRole("main").getByRole("article")).toHaveCount(1);

  await page.getByRole("link", { name: "执行记录" }).click();
  await expect(page.getByRole("main").getByRole("row")).toHaveCount(3);

  await page.getByRole("button", { name: "切换账号" }).click();
  await page.getByLabel("管理员登录").fill("demo");
  await page.getByRole("button", { name: "登录" }).click();
  await expect(page.getByRole("main")).toContainText("发起人");
});

test("原型：切换页面后保留会话", async ({ page }) => {
  await enter(page, "总部运营");
  await demo(page, "拒答", "rejected");
  await page.getByRole("link", { name: "指标字典" }).click();
  await expect(chat(page)).toBeHidden();
  await page.getByRole("link", { name: "工作台" }).click();
  await expect(turns(page)).toHaveCount(2);
  await expect(last(page)).toHaveAttribute("data-kind", "rejected");
});
