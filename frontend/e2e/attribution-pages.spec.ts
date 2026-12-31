import { expect, test, type Page } from "@playwright/test";

import { Isolated } from "./isolated.ts";

const env = new Isolated();
const chat = (page: Page) => page.getByRole("region", { name: "对话区" });
const turns = (page: Page) => chat(page).getByTestId("turn");
const last = (page: Page) => turns(page).last();
const main = (page: Page) => page.getByRole("main");
const narrow = (page: Page) => (page.viewportSize()?.width ?? 1280) < 1280;
const panel = (page: Page) => page.getByRole(narrow(page) ? "dialog" : "complementary", { name: "依据面板" });

test.describe.configure({ mode: "serial" });
test.beforeAll(async () => {
  test.setTimeout(180000);
  await env.start();
});
test.afterAll(async () => {
  await env.stop();
});

async function settled(page: Page, status: string) {
  await expect(last(page).locator(`[data-status="${status}"]`)).toBeVisible({ timeout: 20000 });
  return last(page);
}

async function ask(page: Page, question: string, status: string) {
  const before = await turns(page).count();
  const input = chat(page).getByRole("textbox", { name: "输入问题" });
  await input.fill(question);
  await input.press("Enter");
  await expect(turns(page)).toHaveCount(before + 1);
  return settled(page, status);
}

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test("归因卡片：瀑布图、维度贡献、证据和依据", async ({ page }, info) => {
  await env.login(page);
  await env.goto(page, "/ask");
  const turn = await ask(page, "华南近 7 天 GMV 为什么下降", "ok");
  await expect(turn.getByLabel("口径说明")).toContainText("2026-11-25 至 2026-12-22");
  await expect(turn.getByTestId("cause")).toHaveText("缺货");
  await expect(turn.getByTestId("conclusion")).toContainText("空气炸锅");
  const chart = turn.getByRole("img", { name: /因子瀑布图/ });
  await expect(chart.locator(".recharts-bar-rectangle").last()).toBeVisible();
  await expect(chart).toContainText("访客数");
  await noOverflow(page);
  await page.screenshot({ path: `e2e-screenshots/attribution-card-${info.project.name}.png` });

  await turn.getByRole("button", { name: "表格" }).click();
  await expect(turn.getByRole("table", { name: "因子拆解明细" })).toContainText("客单价");
  await turn.getByRole("button", { name: "商品", exact: true }).click();
  const rows = turn.getByRole("list", { name: "按商品的贡献" }).getByRole("listitem");
  await expect(rows).toHaveCount(4);
  await turn.getByRole("button", { name: /展开其余/ }).first().click();
  await expect(rows).toHaveCount(15);

  await expect(turn.getByRole("list", { name: "假设清单" })).toBeHidden();
  await turn.getByText(/假设清单 ·/).click();
  await expect(turn.getByRole("list", { name: "假设清单" })).toContainText("成立");
  await turn.getByText(/分析过程 ·/).click();
  await expect(turn.getByRole("list", { name: "分析过程" })).toContainText("复核推理");

  await turn.getByRole("button", { name: "查看证据 e1" }).click();
  await expect(panel(page)).toContainText("LMDI");
  await expect(panel(page).locator('[data-evidence="e1"]')).toContainText("biz.inventory_daily");
  await expect(panel(page).getByTestId("query-sql")).toContainText("SELECT");
  if (narrow(page)) await panel(page).getByRole("button", { name: "关闭" }).click();

  await turn.getByRole("button", { name: "有帮助" }).click();
  await expect(turn.getByText("感谢反馈")).toBeVisible();
  await page.reload();
  await expect((await settled(page, "ok")).getByTestId("cause")).toHaveText("缺货");
  const next = await ask(page, "那西南 App 呢", "ok");
  await expect(next.getByTestId("cause")).toHaveText("投放削减");
});

test("归因卡片：各类状态", async ({ page }, info) => {
  await env.login(page);
  await env.goto(page, "/ask");
  const refund = await ask(page, "华东羊毛大衣的退款率为什么上升", "ok");
  await expect(refund.getByTestId("cause")).toHaveText("商品质量问题");
  await expect(refund.getByRole("region", { name: "结构与比率拆解" })).toContainText("退款率上升表示变差");

  const unknown = await ask(page, "华北的转化率为什么下降", "unknown");
  await expect(unknown.getByTestId("cause")).toHaveText("原因未确认");
  await expect(unknown.getByTestId("waterfall")).toContainText("结构变化");
  await expect(unknown.getByRole("region", { name: "证据" })).toBeVisible();
  await noOverflow(page);
  await page.screenshot({ path: `e2e-screenshots/attribution-unknown-${info.project.name}.png` });

  const short = await ask(page, "2026-10-05 至 2026-10-11 华南 GMV 为什么变化", "insufficient");
  await expect(short.getByRole("note")).toContainText("数据不足");
  await expect(short.getByRole("list", { name: "基期有效天数" }).getByRole("listitem")).toHaveCount(7);
  await expect(short.getByTestId("waterfall")).toHaveCount(0);

  const failed = await ask(page, "复核失败演示：华南空气炸锅 GMV 为什么下降", "invalid");
  await expect(failed.getByRole("note")).toContainText("复核未通过");
  await expect(failed.getByTestId("waterfall")).toBeVisible();
  await expect(failed.getByTestId("conclusion")).toHaveCount(0);
  await expect(failed.getByRole("region", { name: "证据" })).toHaveCount(0);
  await failed.getByRole("button", { name: "重新分析" }).click();
  await expect(turns(page)).toHaveCount(5);
  await expect((await settled(page, "ok")).getByTestId("cause")).toHaveText("缺货");
});

test("按条件发起归因", async ({ page }) => {
  await env.login(page, "east");
  await env.goto(page, "/ask");
  await chat(page).getByRole("button", { name: "按条件发起归因" }).click();
  const form = chat(page).getByRole("form", { name: "发起归因" });
  await expect(form.getByLabel("开始日期")).toHaveValue("2026-12-23");
  await expect(form.getByLabel("区域")).toBeDisabled();
  await form.getByLabel("开始日期").fill("2026-12-01");
  await expect(form.getByRole("alert")).toContainText("最长 14 天");
  await expect(form.getByRole("button", { name: "开始分析" })).toBeDisabled();
  await form.getByRole("button", { name: "近 7 天" }).click();
  await form.getByRole("button", { name: "转化率" }).click();
  await expect(form.getByLabel("商品")).toBeDisabled();
  await form.getByRole("button", { name: "退款率" }).click();
  await form.getByLabel("商品").selectOption("羊毛大衣");
  await noOverflow(page);
  await form.getByRole("button", { name: "开始分析" }).click();
  const turn = await settled(page, "ok");
  await expect(turn.getByTestId("cause")).toHaveText("商品质量问题");
  await expect(turn.getByLabel("口径说明")).toContainText("区域：华东；商品：羊毛大衣");
  await expect(form).toHaveCount(0);
});

test("异常列表、详情和权限", async ({ page }, info) => {
  test.setTimeout(120000);
  await env.login(page);
  await expect.poll(async () => (await (await env.get(page, "/api/anomalies")).json()).last, { timeout: 60000 }).not.toBeNull();
  await env.goto(page, "/ask");
  await page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name: "异常" }).click();
  const events = main(page).getByTestId("event");
  await expect(events).toHaveCount(4);
  await expect(main(page).getByRole("status")).toContainText("服务启动时自动运行");
  await expect(main(page).getByRole("button", { name: "重新巡检" })).toHaveCount(0);
  await events.getByRole("button", { name: /^展开/ }).first().click();
  await expect(main(page).getByRole("table", { name: "触发项" })).toBeVisible();
  await noOverflow(page);
  await page.screenshot({ path: `e2e-screenshots/anomalies-${info.project.name}.png` });

  await main(page).getByLabel("按原因筛选").selectOption("campaign_change");
  await expect(main(page)).toContainText("没有符合条件的异常");
  await main(page).getByLabel("按原因筛选").selectOption("stockout");
  await events.getByRole("link").click();
  const url = page.url();
  await expect(main(page).getByRole("region", { name: "归因结果" }).getByTestId("cause")).toHaveText("缺货");
  await expect(main(page).getByLabel("口径说明")).toContainText("华南");
  await noOverflow(page);
  await page.screenshot({ path: `e2e-screenshots/anomaly-detail-${info.project.name}.png` });
  await main(page).getByRole("button", { name: "在工作台继续分析" }).click();
  await expect((await settled(page, "ok")).getByTestId("cause")).toHaveText("缺货");
  await expect(turns(page)).toHaveCount(1);

  await env.login(page, "east");
  await env.goto(page, "/anomalies");
  await expect(events).toHaveCount(1);
  await expect(events).toContainText("华东");
  await expect(main(page).getByRole("status")).toContainText("最近巡检：20");
  await page.goto(url);
  await expect(main(page).getByRole("alert")).toContainText("无权查看");

  await env.login(page, "admin");
  await env.goto(page, "/anomalies");
  await main(page).getByRole("button", { name: "重新巡检" }).click();
  await expect(main(page).getByRole("status")).toContainText("管理员手动重跑", { timeout: 60000 });
  await expect(events).toHaveCount(4);
});
