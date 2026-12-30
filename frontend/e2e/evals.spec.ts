import { expect, test, type Page } from "@playwright/test";

import type { EvalCases, EvalOverview, EvalRun } from "../src/api/generated/types.gen.ts";
import { Isolated } from "./isolated.ts";

// 页面读取仓库里的真实评测结果，期望值从接口取，新增轮次不影响测试。

const env = new Isolated();
const main = (page: Page) => page.getByRole("main");
const tab = (page: Page, name: string) => main(page).getByRole("group", { name: "评测类型" }).getByRole("button", { name });
const history = (page: Page) => main(page).getByRole("list", { name: "历次评测" }).getByRole("listitem");
const cases = (page: Page) => main(page).getByRole("list", { name: "逐题明细列表" }).getByRole("listitem");
const of = (runs: EvalRun[], kind: EvalRun["kind"]) => runs.filter((r) => r.kind === kind);

async function overview(page: Page): Promise<EvalOverview> {
  return (await env.get(page, "/api/evaluations")).json();
}

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await main(page).evaluate((m) => m.parentElement!.scrollWidth - m.parentElement!.clientWidth)).toBeLessThanOrEqual(0);
}

test.describe("评测报告页", () => {
  test.describe.configure({ mode: "serial" });
  test.beforeAll(async () => {
    test.setTimeout(90000);
    // 评测报告不需要业务数据，省去灌数。
    process.env.E2E_NO_DATA = "1";
    try {
      await env.start();
    } finally {
      delete process.env.E2E_NO_DATA;
    }
  });
  test.afterAll(async () => {
    await env.stop();
  });

  test("未登录跳到登录页", async ({ page }) => {
    await env.goto(page, "/evals");
    await expect(page).toHaveURL(/\/login$/);
  });

  test("普通用户查看汇总，看不到逐题明细", async ({ page }, info) => {
    await env.login(page, "east");
    const { runs, canViewCases, skipped } = await overview(page);
    expect(canViewCases).toBe(false);
    expect(skipped).toBe(0);
    const attr = of(runs, "attribution").at(-1)!;
    expect((await env.get(page, `/api/evaluations/${attr.id}/cases`)).status()).toBe(403);

    await env.goto(page, "/ask");
    await page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name: "评测" }).click();
    await expect(main(page).getByRole("heading", { name: "归因评测报告" })).toBeVisible();
    await expect(main(page).getByRole("table", { name: "与基线对比" })).toContainText(`${attr.system.score.passed}/${attr.system.score.cases}`);
    await expect(main(page).getByRole("list", { name: "逐题胜负" })).toContainText(`都对 ${attr.paired!.both}`);
    await expect(main(page).getByRole("list", { name: "按原因统计" }).getByRole("listitem")).toHaveCount(5);
    await expect(main(page)).toContainText("逐题明细仅管理员可见。");
    await expect(cases(page)).toHaveCount(0);
    await expect(history(page)).toHaveCount(of(runs, "attribution").length);
    await expect(main(page).locator(".recharts-line-dot").first()).toBeVisible();
    await noOverflow(page);
    await page.screenshot({ path: `e2e-screenshots/final-evals-${info.project.name}.png` });

    await tab(page, "问数对比").click();
    const asked = of(runs, "compare").at(-1)!;
    await expect(main(page).getByRole("heading", { name: "问数对比报告" })).toBeVisible();
    await expect(main(page).getByRole("list", { name: "分类统计" }).getByRole("listitem")).toHaveCount(asked.groups.length);
    await noOverflow(page);

    await tab(page, "问数回归").click();
    const checks = of(runs, "regression");
    expect(checks.length).toBeGreaterThan(1);
    await expect(history(page)).toHaveCount(checks.length);
    await expect(main(page).getByRole("img", { name: `历次评测趋势图，共 ${checks.length} 轮` })).toBeVisible();
    await expect(main(page).locator(".recharts-line-dot")).toHaveCount(checks.length);
    await expect(main(page)).toContainText("较上轮");
    await main(page).getByRole("button", { name: "P95 延迟" }).click();
    await noOverflow(page);
    await page.screenshot({ path: `e2e-screenshots/final-evals-trend-${info.project.name}.png` });
    await history(page).last().getByRole("button").click();
    await expect(main(page).getByLabel("评测轮次")).toHaveValue(checks[0].id);
    await expect(main(page)).toContainText("首轮评测");
  });

  test("管理员查看并筛选逐题明细", async ({ page }, info) => {
    await env.login(page, "admin");
    const { runs } = await overview(page);
    const attr = of(runs, "attribution").at(-1)!;
    const detail: EvalCases = await (await env.get(page, `/api/evaluations/${attr.id}/cases`)).json();
    await env.goto(page, "/evals");
    await expect(cases(page)).toHaveCount(detail.cases.filter((c) => !c.clean).length);
    await noOverflow(page);
    await main(page).getByRole("heading", { name: "逐题明细" }).evaluate((h) => h.scrollIntoView());
    await page.screenshot({ path: `e2e-screenshots/final-evals-cases-${info.project.name}.png` });

    const group = attr.groups[0];
    await main(page).getByLabel("按真实原因筛选").selectOption(group.name);
    await expect(cases(page)).toHaveCount(group.cases);
    await main(page).getByLabel("按结果筛选").selectOption("无异常数据探测");
    await expect(cases(page)).toHaveCount(attr.clean!.probes);

    await tab(page, "问数对比").click();
    const asked = of(runs, "compare").at(-1)!;
    const more: EvalCases = await (await env.get(page, `/api/evaluations/${asked.id}/cases`)).json();
    await expect(cases(page)).toHaveCount(more.cases.length);
    await main(page).getByLabel("按结果筛选").selectOption("都对");
    await expect(cases(page)).toHaveCount(asked.paired!.both);
    await main(page).getByLabel("按结果筛选").selectOption("本系统答错");
    await expect(cases(page)).toHaveCount(more.cases.filter((c) => !c.system.passed).length);
    await noOverflow(page);
    for (const width of [640, 768]) {
      await page.setViewportSize({ width, height: 800 });
      await noOverflow(page);
      const box = (await page.getByRole("button", { name: /切换账号/ }).boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      expect(box.width).toBeGreaterThan(80);
    }
  });

  test("读取失败和空结果", async ({ page }) => {
    await env.login(page);
    await page.route("**/api/evaluations", (route) => route.fulfill({ status: 500, json: {} }));
    await env.goto(page, "/evals");
    const alert = page.getByRole("alert");
    await expect(alert).toContainText("评测结果读取失败");
    await page.unroute("**/api/evaluations");
    await page.route("**/api/evaluations", (route) => route.fulfill({ json: { runs: [], canViewCases: false, skipped: 0 } }));
    await alert.getByRole("button", { name: "重试" }).click();
    await expect(main(page)).toContainText("还没有评测结果");
  });
});
