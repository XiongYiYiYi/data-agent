import { expect, test, type Page } from "@playwright/test";

const ROOT = "/prototype/attribution";
const chat = (page: Page) => page.getByRole("region", { name: "对话区" });
const last = (page: Page) => chat(page).getByTestId("turn").last();
const main = (page: Page) => page.getByRole("main");
const mobile = (page: Page) => (page.viewportSize()?.width ?? 0) < 768;

async function demo(page: Page, label: string, kind: string) {
  await chat(page).getByRole("group", { name: "演示状态" }).getByRole("button", { name: label, exact: true }).click();
  await expect(last(page)).toHaveAttribute("data-kind", kind);
  return last(page);
}

async function ask(page: Page, question: string, kind: string) {
  const before = await chat(page).getByTestId("turn").count();
  const input = chat(page).getByRole("textbox", { name: "输入问题" });
  await input.fill(question);
  await input.press("Enter");
  await expect(chat(page).getByTestId("turn")).toHaveCount(before + 1);
  await expect(last(page)).toHaveAttribute("data-kind", kind);
  return last(page);
}

async function switchTo(page: Page, name: string) {
  await page.getByRole("button", { name: /^切换账号/ }).click();
  await page.getByRole("group", { name: "账号菜单" }).getByRole("button", { name: new RegExp(`^${name}`) }).click();
  await expect(page.getByRole("button", { name: `切换账号，当前为${name}` })).toBeVisible();
}

async function noOverflow(page: Page) {
  const extra = await page.evaluate(() => {
    const boxes = [document.documentElement, ...document.querySelectorAll<HTMLElement>("[data-scroll]")];
    return Math.max(...boxes.map((b) => b.scrollWidth - b.clientWidth));
  });
  expect(extra).toBeLessThanOrEqual(0);
}

/** 页面在内部容器里滚动，截图时把视口拉高以容纳全部内容。 */
async function shoot(page: Page, name: string) {
  const size = page.viewportSize()!;
  const extra = await page.evaluate(() => Math.max(0, ...[...document.querySelectorAll<HTMLElement>("[data-scroll]")].map((b) => b.scrollHeight - b.clientHeight)));
  await page.mouse.move(0, 0);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.setViewportSize({ width: size.width, height: size.height + extra });
  await page.screenshot({ path: `e2e-screenshots/attr-${name}.png`, scale: "css" });
  await page.setViewportSize(size);
}

test("归因原型：回答卡片和依据面板", async ({ page }) => {
  await page.goto(ROOT);
  const turn = last(page);
  await expect(turn).toHaveAttribute("data-kind", "ok");
  const basis = turn.getByLabel("口径说明");
  await expect(basis).toContainText("2026-12-23 至 2026-12-29");
  await expect(basis).toContainText("2026-11-25 至 2026-12-22");
  await expect(basis).toContainText("与问数的环比口径不同");
  await expect(basis).toContainText("区域：华东");
  // 口径排在结论之前。
  const top = (await basis.boundingBox())!.y;
  expect(top).toBeLessThan((await turn.getByTestId("conclusion").boundingBox())!.y);
  await expect(turn.getByTestId("cause")).toHaveText("投放削减");

  const bars = turn.getByRole("list", { name: "因子瀑布图" }).getByRole("listitem");
  await expect(bars).toHaveCount(5);
  await expect(bars.nth(1)).toHaveAttribute("data-kind", "down");
  await expect(bars.nth(3)).toHaveAttribute("data-kind", "up");
  await expect(turn.getByRole("list", { name: "假设清单" })).toBeHidden();
  await expect(turn.getByRole("list", { name: "分析过程" })).toBeHidden();
  await noOverflow(page);
  await shoot(page, `card-${mobile(page) ? "mobile" : "desktop"}`);

  await turn.getByRole("button", { name: "表格" }).click();
  await expect(turn.getByRole("table", { name: "因子拆解明细" }).getByRole("row")).toHaveCount(5);
  await turn.getByRole("group", { name: "拆分维度" }).getByRole("button", { name: "商品" }).click();
  const products = turn.getByRole("list", { name: "按商品的贡献" }).getByRole("listitem");
  await expect(products).toHaveCount(4);
  await turn.getByRole("button", { name: "展开其余 2 项" }).click();
  await expect(products).toHaveCount(6);

  await turn.getByText(/^假设清单/).click();
  await expect(turn.getByRole("list", { name: "假设清单" })).toContainText("成立");
  await turn.getByText(/^分析过程/).click();
  await expect(turn.getByRole("list", { name: "分析过程" })).toContainText("取证 1/6：预算");

  await turn.getByRole("button", { name: "查看证据 E1" }).click();
  const panel = mobile(page) ? page.getByRole("dialog", { name: "依据面板" }) : page.getByRole("complementary", { name: "依据面板" });
  await expect(panel).toContainText("LMDI");
  await expect(panel).toContainText("调整后日预算");
  if (mobile(page)) {
    await page.keyboard.press("Escape");
    await expect(panel).toBeHidden();
  }
});

test("归因原型：各类状态", async ({ page }) => {
  await page.goto(ROOT);
  const unknown = await demo(page, "原因未确认", "unknown");
  await expect(unknown.getByTestId("cause")).toHaveText("原因未确认");
  await expect(unknown.getByRole("list", { name: "因子瀑布图" })).toContainText("结构变化");
  await noOverflow(page);
  if (!mobile(page)) await shoot(page, "unknown");

  const short = await demo(page, "数据不足", "insufficient");
  await expect(short.getByRole("note")).toContainText("有效数据不足 2 天");
  await expect(short.getByRole("list", { name: "因子瀑布图" })).toHaveCount(0);

  const failed = await demo(page, "复核失败", "review_failed");
  await expect(failed.getByRole("note")).toContainText("复核未通过");
  await expect(failed.getByRole("list", { name: "因子瀑布图" })).toBeVisible();
  await expect(failed.getByTestId("conclusion")).toHaveCount(0);
  await expect(failed.getByRole("region", { name: "证据" })).toHaveCount(0);
  await failed.getByRole("button", { name: "重新分析" }).click();
  await expect(chat(page).getByTestId("turn")).toHaveCount(2);
  await expect(last(page)).toHaveAttribute("data-kind", "ok");
});

test("归因原型：发起归因和输入限制", async ({ page }) => {
  await page.goto(ROOT);
  await chat(page).getByRole("button", { name: "按条件发起归因" }).click();
  const form = chat(page).getByRole("form", { name: "发起归因" });
  await expect(form.getByLabel("开始日期")).toHaveValue("2026-12-23");
  await form.getByLabel("开始日期").fill("2026-12-01");
  await expect(form.getByRole("alert")).toContainText("最长 14 天");
  await expect(form.getByRole("button", { name: "开始分析" })).toBeDisabled();
  await form.getByRole("button", { name: "近 14 天" }).click();
  await form.getByRole("button", { name: "退款率" }).click();
  await form.getByLabel("区域").selectOption("华北");

  // 冻结计时器，确认分析完成前就已展示口径和基期。
  await page.clock.install();
  await page.clock.pauseAt(Date.now() + 1000);
  await form.getByRole("button", { name: "开始分析" }).click();
  await expect(last(page)).toHaveAttribute("data-kind", "running");
  await expect(last(page).getByLabel("口径说明")).toContainText("2026-12-16 至 2026-12-29");
  for (let i = 0; i < 4; i++) await page.clock.runFor(400);
  await expect(last(page)).toHaveAttribute("data-kind", "ok");
  await expect(last(page).getByTestId("cause")).toHaveText("商品质量问题");
  await page.clock.resume();

  const zero = await ask(page, "华南降噪耳机 GMV 为什么下降", "ok");
  await expect(zero.getByRole("region", { name: "因子拆解" })).toContainText("变化全部记在销量");
  await expect((await ask(page, "近 30 天 GMV 为什么下降", "rejected")).getByRole("note")).toContainText("最长 14 天");
  await expect((await ask(page, "客单价为什么下降", "rejected")).getByRole("note")).toContainText("只支持");

  await switchTo(page, "华东负责人");
  await ask(page, "华南 GMV 为什么下降", "forbidden");
  const own = await ask(page, "GMV 为什么下降", "ok");
  await expect(own.getByLabel("口径说明")).toContainText("区域：华东");
});

test("归因原型：异常列表和详情", async ({ page }) => {
  await page.goto(`${ROOT}/anomalies`);
  const events = main(page).getByTestId("event");
  await expect(events).toHaveCount(4);
  await expect(main(page).getByRole("button", { name: "重新巡检" })).toHaveCount(0);
  await events.first().getByRole("button", { name: "展开华东 GMV 下降" }).click();
  await expect(events.first().getByRole("table", { name: "触发项" }).getByRole("row")).toHaveCount(3);
  if (!mobile(page)) await shoot(page, "anomalies");

  await main(page).getByLabel("按原因筛选").selectOption("活动变化");
  await expect(main(page)).toContainText("没有符合条件的异常");
  await main(page).getByLabel("按原因筛选").selectOption("缺货");
  await events.getByRole("link").click();
  await expect(main(page).getByRole("heading", { level: 1 })).toHaveText("华南 GMV 下降");
  await expect(main(page).getByRole("region", { name: "归因结果" }).getByTestId("cause")).toHaveText("缺货");
  await main(page).getByRole("button", { name: "在工作台分析降噪耳机 GMV" }).click();
  await expect(last(page).getByLabel("口径说明")).toContainText("商品：降噪耳机");

  await page.getByRole("link", { name: "异常" }).click();
  await switchTo(page, "华东负责人");
  await expect(events).toHaveCount(1);
  await page.goto(`${ROOT}/anomalies/south`);
  await expect(main(page).getByRole("alert")).toContainText("无权查看");

  await page.goto(`${ROOT}/anomalies`);
  await switchTo(page, "管理员");
  await main(page).getByRole("button", { name: "重新巡检" }).click();
  await expect(main(page).getByRole("status")).toContainText("管理员手动重跑");
});

test("归因原型：评测报告", async ({ page }) => {
  await page.goto(`${ROOT}/evals`);
  const compare = main(page).getByRole("table", { name: "与基线对比" });
  await expect(compare).toContainText("88%（22/25）");
  await expect(main(page).getByRole("img", { name: "历次评测趋势图" }).locator("path.recharts-line-curve")).toHaveCount(2);
  await expect(main(page).getByRole("list", { name: "按原因统计" }).getByRole("listitem")).toHaveCount(5);
  await expect(main(page).getByRole("region", { name: "逐题明细" })).toHaveCount(0);
  await noOverflow(page);
  if (mobile(page)) await shoot(page, "evals-mobile");

  await main(page).getByLabel("评测轮次").selectOption("attr-1");
  await expect(compare).toContainText("60%（15/25）");
  await main(page).getByLabel("评测轮次").selectOption("attr-5");
  await main(page).getByRole("button", { name: "成本" }).click();
  await expect(main(page).getByRole("list", { name: "历次评测" })).toContainText("¥1.5");

  await switchTo(page, "管理员");
  const details = main(page).getByRole("region", { name: "逐题明细" });
  const rows = details.getByRole("list", { name: "逐题明细列表" }).getByRole("listitem");
  await expect(rows).toHaveCount(25);
  await details.getByLabel("按结果筛选").selectOption("本系统答错");
  await expect(rows).toHaveCount(3);
  await noOverflow(page);
  if (!mobile(page)) {
    await expect(main(page).locator("path.recharts-line-curve")).toHaveCount(2);
    await shoot(page, "evals-desktop");
  }
});
