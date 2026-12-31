import { expect, test, type Page } from "@playwright/test";

import { passes, ROOT, valid, validate, type Template } from "../src/features/prototype/improve/rules.ts";

const btn = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const nav = (page: Page, name: string) => page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name, exact: true }).click();
const status = (page: Page) => page.getByTestId("status");
const panel = (page: Page, name: string) => page.getByRole("region", { name, exact: true });

// 管理页只保证桌面端，移动端项目也用桌面宽度运行。
test.use({ viewport: { width: 1280, height: 900 } });

async function shoot(page: Page, name: string) {
  const size = page.viewportSize()!;
  const extra = await page.evaluate(() => { const b = document.querySelector<HTMLElement>("[data-scroll]")!; return Math.max(0, b.scrollHeight - b.clientHeight); });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  if (test.info().project.name !== "desktop") return;
  await page.mouse.move(0, 0);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.setViewportSize({ width: size.width, height: size.height + extra });
  await page.screenshot({ path: `e2e-screenshots/imp-${name}.png`, scale: "css" });
  await page.setViewportSize(size);
}

async function approve(page: Page) {
  await btn(page, "批准").click();
  await btn(page, "确认批准并创建 PR").click();
}

test("质量闭环规则：校验和通过条件", () => {
  const ok = (alias: string, target = "gmv") => valid(validate({ kind: "synonym", target, alias }));
  expect([ok("流水"), ok("销售额"), ok("roi"), ok("流水]"), ok("流水", "profit")]).toEqual([true, false, false, false, false]);
  expect(valid(validate({ kind: "synonym", target: "gmv", alias: "推广费" }, [{ kind: "synonym", target: "ad_spend", alias: "推广费" }]))).toBe(false);
  const t: Template = { kind: "template", key: "abc", name: "x", keywords: ["承接"], examples: ["承接如何"], metrics: ["gmv"], dimensions: ["product"], period: "last_week", compare: false };
  expect(valid(validate(t))).toBe(true);
  for (const bad of [{ metrics: ["visitors"] }, { keywords: ["排行"] }, { key: "overview" }, { metrics: ["profit"] }, { period: "forever" }]) expect(valid(validate({ ...t, ...bad }))).toBe(false);

  const r = (n: number) => ({ fresh: true, leaks: 0, numbers: 0, regressed: Array.from({ length: n }, (_, i): [string, string] => [String(i), "q"]) });
  expect([passes(r(2)), passes(r(3)), passes({ ...r(0), fresh: false }), passes({ ...r(0), leaks: 1 }), passes({ ...r(0), numbers: 1 })]).toEqual([true, false, false, false, false]);

});

test("改进中心原型：标注、审批、回归和回滚", async ({ page }) => {
  await page.goto(ROOT);
  await expect(page.getByTestId("case")).toHaveCount(12);
  await shoot(page, "cases");
  await page.getByRole("group", { name: "按来源筛选" }).getByRole("button", { name: "执行出错" }).click();
  await expect(page.getByTestId("case")).toHaveCount(1);

  // 需要改代码必须写说明。
  await page.getByRole("link", { name: "近 30 天各商品每天的 GMV" }).click();
  await page.getByRole("radio", { name: "需要改代码" }).check();
  await expect(btn(page, "确认并记为待开发")).toBeDisabled();
  await page.getByLabel("待开发说明（必填）").fill("限制明细查询的行数");
  await btn(page, "确认并记为待开发").click();
  await expect(status(page)).toHaveText("待开发");

  await nav(page, "失败案例");
  await page.getByRole("link", { name: "帮我写一首关于双十一的诗" }).click();
  await page.getByRole("radio", { name: "超出支持范围" }).check();
  await btn(page, "确认并关闭").click();
  await expect(status(page)).toHaveText("已关闭");

  // 校验冲突后重新起草。
  await nav(page, "失败案例");
  await page.getByRole("link", { name: "哪些商品最容易被退" }).click();
  await page.getByRole("radio", { name: "缺查询模板" }).check();
  await btn(page, "确认并起草变更").click();
  await panel(page, "变更草稿").getByRole("link").click();
  await expect(panel(page, "代码校验")).toContainText("已被“商品排行”使用");
  await expect(btn(page, "批准")).toHaveCount(0);
  await expect(panel(page, "原案例试跑")).toContainText("校验未通过，没有试跑");
  await btn(page, "重新起草").click();
  await expect(status(page)).toHaveText("待审批");
  await btn(page, "驳回").click();
  await page.getByLabel("驳回理由").fill("再想想");
  await btn(page, "确认驳回").click();
  await expect(status(page)).toHaveText("已驳回");
  await btn(page, "重新标注").click();
  await expect(status(page)).toHaveText("待标注");

  // 首轮回归失败，重试后合并。
  await nav(page, "失败案例");
  await page.getByRole("link", { name: "上周流量承接得怎么样" }).click();
  await page.getByRole("radio", { name: "缺查询模板" }).check();
  await shoot(page, "label");
  await btn(page, "确认并起草变更").click();
  await panel(page, "变更草稿").getByRole("link").click();
  await expect(page.getByRole("group", { name: "变更后" })).toContainText("转化率");
  await approve(page);
  await expect(status(page)).toHaveText("回归中");
  await expect(page.getByRole("status")).toContainText("系统已重新起草", { timeout: 15000 });
  await shoot(page, "regression");
  await page.getByRole("link", { name: /查看新草稿/ }).click();
  await expect(page.getByRole("main")).toContainText("第 2 轮");
  await page.getByText("查看写入仓库的 YAML").click();
  await shoot(page, "draft");
  await approve(page);
  await expect(status(page)).toHaveText("已合并", { timeout: 15000 });

  await page.getByRole("link", { name: "查看发布历史" }).click();
  await expect(page.getByTestId("release").first()).toContainText("流量承接");
  await btn(page, "回滚 9b2d6f0").click();
  await shoot(page, "releases");
  await btn(page, "创建撤销 PR").click();
  await expect(page.getByRole("status")).toContainText("9b2d6f0 已撤销", { timeout: 15000 });
  await page.getByRole("link", { name: "案例 F-102" }).click();
  await expect(status(page)).toHaveText("转人工");
  await nav(page, "发布历史");
  await expect(page.getByTestId("release").filter({ hasText: "PR #7" })).toContainText("已回滚");
  await expect(btn(page, "回滚 9b2d6f0")).toHaveCount(0);
});

test("改进中心原型：连续失败转人工", async ({ page }) => {
  await page.goto(`${ROOT}/drafts/D-22`);
  await approve(page);
  await expect(page.getByRole("status")).toContainText("连续失败 2 次，已转人工处理", { timeout: 15000 });
  await page.getByRole("link", { name: "去处理 F-105" }).click();
  await expect(status(page)).toHaveText("转人工");
  await expect(page.getByRole("radio", { name: "需要改代码" })).toBeVisible();
});

test("改进中心原型：评测和权限", async ({ page }) => {
  await page.goto(`${ROOT}/evals`);
  await expect(page.getByTestId("metric").first()).toContainText("90.0%");
  await expect(page.getByTestId("metric").nth(1)).toContainText("17/20");
  await expect(page.getByTestId("metric").nth(2)).toContainText("7道");
  await expect(page.getByTestId("eval-case")).toHaveCount(20);
  await btn(page, "未一次修复").click();
  await expect(page.getByTestId("eval-case")).toHaveCount(6);
  await shoot(page, "evals");
  await page.getByLabel("切换演示身份").selectOption({ label: "总部运营" });
  await expect(page.getByRole("heading", { name: "改进中心仅管理员可用" })).toBeVisible();
  await expect(page.getByRole("navigation")).toHaveCount(0);
});
