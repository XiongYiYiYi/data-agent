import { expect, test, type Page } from "@playwright/test";

import { judge, kindOf, ROOT, stepError, windows } from "../src/features/prototype/actions/rules.ts";

const mobile = (page: Page) => (page.viewportSize()?.width ?? 0) < 768;
const btn = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const nav = (page: Page, name: string) => page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name }).click();
const status = (page: Page) => page.getByRole("main").getByTestId("status").first();
const panel = (page: Page, name: string) => page.getByRole("region", { name, exact: true });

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

async function shoot(page: Page, name: string) {
  await noOverflow(page);
  if (mobile(page)) return;
  const size = page.viewportSize()!;
  const extra = await page.evaluate(() => Math.max(0, ...[...document.querySelectorAll<HTMLElement>("[data-scroll]")].map((b) => b.scrollHeight - b.clientHeight)));
  await page.mouse.move(0, 0);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.setViewportSize({ width: size.width, height: size.height + extra });
  await page.screenshot({ path: `e2e-screenshots/act-${name}.png`, scale: "css" });
  await page.setViewportSize(size);
}

async function advance(page: Page, days: number) {
  await page.getByLabel("推进", { exact: true }).fill(String(days));
  await btn(page, "推进时间").click();
  await btn(page, "确定推进").click();
}

test("行动闭环规则：动作映射、双重差分和时钟上限", () => {
  expect(["缺货", "投放削减", "商品质量问题", "活动变化", "原因未确认"].map(kindOf)).toEqual(["restock", "budget", "quality", undefined, undefined]);
  const g = (pre: number, post: number) => ({ name: "x", pre, post });
  const o = judge("restock", g(20, 80), [g(100, 110)]);
  expect(o.verdict).toBe("有效");
  expect(o.net).toBeCloseTo(2.9);
  expect(judge("restock", g(100, 130), [g(100, 100)]).verdict).toBe("有效");
  expect(judge("restock", g(100, 129), [g(100, 100)]).verdict).toBe("无效");
  expect(judge("restock", g(5, 19), [g(100, 100)]).verdict).toBe("无法判断");
  expect(judge("budget", g(100, 499), [g(100, 100)]).verdict).toBe("无法判断");
  expect(judge("restock", g(20, 80), []).verdict).toBe("无法判断");
  expect(judge("restock", g(0, 80), [g(100, 100)]).verdict).toBe("无法判断");
  const r = (pre: number, post: number, n = 50) => ({ name: "x", pre, post, preOrders: n, postOrders: n });
  expect(judge("quality", r(0.3, 0.18), [r(0.1, 0.08)]).verdict).toBe("有效");
  expect(judge("quality", r(0.3, 0.2), [r(0.1, 0.08)]).verdict).toBe("无效");
  expect(judge("quality", r(0.3, 0.1, 9), [r(0.1, 0.08)]).verdict).toBe("无法判断");
  expect(windows("quality", "2026-12-30")).toEqual({ preFrom: "2026-12-16", preTo: "2026-12-29", postFrom: "2026-12-30", postTo: "2027-01-12", due: "2027-01-13" });
  expect([stepError(0, 0), stepError(15, 0), stepError(5, 56)].every(Boolean)).toBe(true);
  expect(stepError(4, 56)).toBeNull();
});

test("行动闭环原型：创建、确认、推进、验证和存档", async ({ page }) => {
  await page.goto(ROOT);
  await expect(page.getByTestId("task")).toHaveCount(9);
  await shoot(page, "tasks");

  await nav(page, "工作台");
  await btn(page, "创建任务").click();
  await expect(page.getByRole("group", { name: "确认创建任务" })).toContainText("补货");
  await shoot(page, "create");
  await btn(page, "确认创建").click();
  await expect(panel(page, "建议动作")).toContainText("不能重复创建");

  // 异常详情看到同一个任务。
  await nav(page, "异常与任务");
  await page.getByRole("link", { name: /^异常 \d/ }).click();
  await expect(page.getByTestId("event").first()).toContainText("T-109");
  await noOverflow(page);
  await page.getByRole("link", { name: "华南 空气炸锅 GMV 下降" }).click();
  await page.getByRole("link", { name: "查看任务 T-109" }).click();
  await expect(status(page)).toHaveText("待确认");
  await btn(page, "确认执行").click();
  await btn(page, "立即执行").click();
  await expect(status(page)).toHaveText("执行中");
  await expect(page.getByRole("link", { name: "去推进时间" })).toHaveCount(0);

  await nav(page, "推进时间");
  await expect(page.getByText("仅管理员可推进时间")).toBeVisible();
  await switchTo(page, "管理员");
  await page.getByLabel("推进", { exact: true }).fill("15");
  await expect(btn(page, "推进时间")).toBeDisabled();
  await advance(page, 3);
  await expect(panel(page, "等待验证的任务")).toContainText("还差 4 天");
  await advance(page, 4);
  await expect(page.getByTestId("today")).toHaveText("2027-01-06");
  const done = panel(page, "本次推进结果");
  await expect(done).toContainText("3 个任务出结果");
  await expect(done).toContainText("自动巡检");
  await shoot(page, "clock");

  await done.getByRole("link", { name: /T-109/ }).click();
  const result = panel(page, "效果验证");
  await expect(result).toContainText("验证结论：有效");
  await expect(result).toContainText("+290 个百分点");
  await expect(result.getByRole("img", { name: "处理组与对照组走势" }).locator("path.recharts-line-curve")).toHaveCount(2);
  await expect(btn(page, "审核通过并存档")).toBeDisabled();
  await page.getByLabel("审核意见").fill("补货后销量恢复。");
  await shoot(page, "effective");
  await btn(page, "审核通过并存档").click();
  await expect(status(page)).toHaveText("已存档");
  const line = page.getByRole("list", { name: "状态时间线" });
  await expect(line.getByRole("listitem")).toHaveText([/待确认/, /执行中/, /待验证/, /已出结果/, /已存档.*补货后销量恢复/]);
});

test("行动闭环原型：驳回、无动作和重新分析", async ({ page }) => {
  await page.goto(`${ROOT}/anomalies/north-mini`);
  await expect(page.getByTestId("no-action")).toContainText("活动变化");
  await page.goto(`${ROOT}/anomalies/east-shoe`);
  await expect(page.getByTestId("no-action")).toContainText("原因未确认");

  await page.goto(`${ROOT}/anomalies/east-coat`);
  await btn(page, "创建任务").click();
  await expect(page.getByRole("group", { name: "确认创建任务" })).toContainText("排查质量");
  await btn(page, "确认创建").click();
  await page.getByRole("link", { name: "查看任务 T-109" }).click();
  await btn(page, "驳回").click();
  await page.getByLabel("驳回理由（选填）").fill("已线下处理");
  await btn(page, "确定驳回").click();
  await expect(status(page)).toHaveText("已驳回");
  await expect(panel(page, "驳回理由")).toContainText("已线下处理");

  await page.goto(`${ROOT}/tasks/T-103`);
  await expect(panel(page, "效果验证")).toContainText("验证结论：无法判断");
  await expect(panel(page, "效果验证")).toContainText("样本不足");
  await expect(panel(page, "重新分析")).toHaveCount(0);
  await expect(page.getByText("等待管理员审核存档")).toBeVisible();
  await noOverflow(page);

  await page.goto(`${ROOT}/tasks/T-100`);
  await expect(panel(page, "效果验证")).toContainText("前窗口销量为 0");
  await noOverflow(page);

  await page.goto(`${ROOT}/tasks/T-104`);
  await expect(panel(page, "效果验证")).toContainText("验证结论：无效");
  await btn(page, "重新分析").click();
  await expect(btn(page, "重新分析")).toHaveCount(0);
  await expect(panel(page, "重新分析")).toContainText("已用 1/1 次");
  await shoot(page, "ineffective");
  await btn(page, "创建任务").click();
  await btn(page, "确认创建").click();
  await page.getByRole("link", { name: "查看任务 T-109" }).click();
  await expect(panel(page, "任务信息")).toContainText("T-104 的重新分析");
});

test("行动闭环原型：区域权限、时钟上限和评测", async ({ page }) => {
  await page.goto(ROOT);
  await switchTo(page, "华东负责人");
  await expect(page.getByTestId("task")).toHaveCount(3);
  await page.goto(`${ROOT}/tasks/T-108`);
  await expect(page.getByRole("alert")).toContainText("无权查看");
  await page.goto(`${ROOT}/tasks/T-102`);
  await expect(panel(page, "效果验证")).toContainText("退款率净下降");
  await expect(page.getByRole("list", { name: "状态时间线" }).getByRole("listitem")).toHaveText([/2026-12-06/, /2026-12-06/, /2026-12-07/, /2026-12-20/, /2026-12-21/]);
  await noOverflow(page);

  await nav(page, "评测报告");
  await expect(page.getByTestId("metric")).toHaveText([/误判率16\.7%2\/12/, /漏判率6\.3%3\/48/, /无法判断比例6\.7%4\/60/]);
  await expect(page.getByText("问题任务明细仅管理员可见")).toBeVisible();
  await switchTo(page, "管理员");
  await expect(page.getByRole("list", { name: "问题任务列表" }).getByRole("listitem")).toHaveCount(9);
  await shoot(page, "evals");
  await btn(page, "误判").click();
  await expect(page.getByRole("list", { name: "问题任务列表" }).getByRole("listitem")).toHaveCount(2);

  await nav(page, "推进时间");
  for (const d of [14, 14, 14, 14]) await advance(page, d);
  await expect(page.getByRole("alert")).toContainText("还剩 4 天");
  await advance(page, 4);
  await expect(page.getByRole("alert")).toContainText("达到上限");
  await expect(btn(page, "推进时间")).toBeDisabled();
  await nav(page, "异常与任务");
  await page.getByRole("link", { name: "恢复预算 · 西南 App" }).click();
  await expect(panel(page, "处理任务")).toContainText("不能再执行");
  await expect(btn(page, "确认执行")).toBeDisabled();
});
