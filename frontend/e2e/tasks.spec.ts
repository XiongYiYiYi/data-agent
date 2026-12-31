import { randomUUID } from "node:crypto";

import { expect, test, type Locator, type Page, type TestInfo } from "@playwright/test";

import type { AnomalyList, EffectCases, EvalOverview, Task, TaskList } from "../src/api/generated/types.gen.ts";
import { Isolated } from "./isolated.ts";

const main = (page: Page) => page.getByRole("main");
const region = (scope: Page | Locator, name: string) => scope.getByRole("region", { name, exact: true });
const status = (page: Page) => main(page).getByTestId("status").first();
const tabs = (page: Page) => main(page).getByRole("navigation", { name: "异常与任务" });

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await main(page).evaluate((m) => m.parentElement!.scrollWidth - m.parentElement!.clientWidth)).toBeLessThanOrEqual(0);
}

/** 页面在内层容器里滚动，截图时临时拉高视口以拍全。 */
async function shot(page: Page, info: TestInfo, name: string) {
  await noOverflow(page);
  const size = page.viewportSize()!;
  const extra = await main(page).evaluate((m) => m.parentElement!.scrollHeight - m.parentElement!.clientHeight);
  await page.mouse.move(0, 0);
  if (extra > 0) await page.setViewportSize({ width: size.width, height: Math.min(size.height + extra, 4000) });
  await page.screenshot({ path: `e2e-screenshots/a4-${name}-${info.project.name}.png` });
  if (extra > 0) await page.setViewportSize(size);
}

function api(env: Isolated, page: Page) {
  return {
    get: async <T>(path: string): Promise<T> => (await env.get(page, path)).json(),
    post: (path: string, data: object) => page.request.post(`${env.url}${path}`, { data, headers: { "Idempotency-Key": randomUUID() } }),
  };
}

async function events(env: Isolated, page: Page) {
  await expect.poll(async () => (await api(env, page).get<AnomalyList>("/api/anomalies")).last, { timeout: 60000 }).not.toBeNull();
  const { items } = await api(env, page).get<AnomalyList>("/api/anomalies");
  return (cause: string) => items.find((e) => e.cause === cause)!.id;
}

async function createTask(page: Page) {
  const box = region(main(page), "建议动作");
  await box.getByRole("button", { name: "创建任务" }).click();
  await box.getByRole("button", { name: "确认创建" }).click();
  await expect(box.getByTestId("status")).toHaveText("待确认");
  await box.getByRole("link", { name: /查看任务/ }).click();
  await expect(region(main(page), "处理任务")).toBeVisible();
  return new URL(page.url()).pathname;
}

async function confirm(page: Page) {
  await main(page).getByRole("button", { name: "确认执行" }).click();
  await main(page).getByRole("button", { name: "立即执行" }).click();
  await expect(status(page)).toHaveText("执行中");
}

async function advance(page: Page, days: number, to: string) {
  await main(page).getByRole("button", { name: `${days} 天`, exact: true }).click();
  await main(page).getByRole("button", { name: "推进时间" }).click();
  await main(page).getByRole("button", { name: "确定推进" }).click();
  await expect(main(page).getByTestId("today")).toHaveText(to, { timeout: 30000 });
}

test.describe("行动闭环", () => {
  const env = new Isolated();
  let cut = "";
  let stock = "";
  let eventOf: (cause: string) => string;

  test.describe.configure({ mode: "serial" });
  test.beforeAll(async () => {
    test.setTimeout(180000);
    await env.start();
  });
  test.afterAll(async () => {
    await env.stop();
  });

  test("从异常详情和工作台创建任务，确认或驳回", async ({ page }, info) => {
    test.setTimeout(90000);
    await env.login(page);
    eventOf = await events(env, page);
    await env.goto(page, "/anomalies");
    await tabs(page).getByRole("link", { name: /任务/ }).click();
    await expect(main(page)).toContainText("还没有任务");
    await expect(tabs(page).getByRole("link", { name: "推进时间" })).toHaveCount(0);

    await env.goto(page, `/anomalies/${eventOf("unknown")}`);
    await expect(main(page).getByTestId("no-action")).toContainText("不生成任务");
    await expect(main(page).getByRole("button", { name: "创建任务" })).toHaveCount(0);

    await env.goto(page, `/anomalies/${eventOf("ad_cut")}`);
    const box = region(main(page), "建议动作");
    await expect(box).toContainText("恢复预算");
    await box.getByRole("button", { name: "创建任务" }).click();
    await expect(box.getByRole("group", { name: "确认创建任务" })).toContainText("2026-12-30 至 2027-01-05");
    await expect(box).toContainText("净恢复不少于 30 个百分点");
    await shot(page, info, "01-create");
    await box.getByRole("button", { name: "取消" }).click();
    cut = await createTask(page);
    await shot(page, info, "02-pending");
    await confirm(page);
    await expect(region(main(page), "观察进度")).toContainText("时间由管理员推进");
    await shot(page, info, "03-confirmed");

    await env.goto(page, "/anomalies");
    await expect(main(page).getByTestId("event").filter({ hasText: "西南" }).getByTestId("status")).toHaveText("执行中");
    await shot(page, info, "03b-anomalies");
    await env.goto(page, `/anomalies/${eventOf("ad_cut")}`);
    await expect(box).toContainText("不能重复创建");
    await expect(box.getByRole("button", { name: "创建任务" })).toHaveCount(0);

    await env.goto(page, "/ask");
    const chat = page.getByRole("region", { name: "对话区" });
    await chat.getByRole("textbox", { name: "输入问题" }).fill("华南近 7 天 GMV 为什么下降");
    await chat.getByRole("textbox", { name: "输入问题" }).press("Enter");
    const entry = region(chat, "建议动作");
    await expect(entry).toContainText("补货", { timeout: 20000 });
    await expect(chat.locator(".recharts-bar-rectangle").last()).toBeVisible();
    await entry.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `e2e-screenshots/a4-04-workbench-${info.project.name}.png` });
    await entry.getByRole("button", { name: "创建任务" }).click();
    await entry.getByRole("button", { name: "确认创建" }).click();
    await entry.getByRole("link", { name: /查看任务/ }).click();
    await expect(region(main(page), "任务信息")).toContainText("工作台归因");
    stock = new URL(page.url()).pathname;
    await confirm(page);
    await page.getByRole("navigation", { name: "主导航" }).getByRole("link", { name: "工作台" }).click();
    await expect(entry.getByTestId("status")).toHaveText("执行中");

    await env.goto(page, `/anomalies/${eventOf("quality_issue")}`);
    await createTask(page);
    await main(page).getByRole("button", { name: "驳回" }).click();
    await main(page).getByLabel("驳回理由（选填）").fill("供应商已在处理");
    await main(page).getByRole("button", { name: "确定驳回" }).click();
    await expect(status(page)).toHaveText("已驳回");
    await expect(region(main(page), "驳回理由")).toContainText("供应商已在处理");

    await main(page).getByRole("link", { name: "返回任务列表" }).click();
    await expect(main(page).getByTestId("task")).toHaveCount(3);
    await shot(page, info, "05-list");
    await main(page).getByRole("group", { name: "按状态筛选" }).getByRole("button", { name: /已驳回/ }).click();
    await expect(main(page).getByTestId("task")).toHaveCount(1);
    await main(page).getByLabel("按区域筛选").selectOption("西南");
    await expect(main(page)).toContainText("没有符合条件的任务");
  });

  test("管理员推进时间，到期自动出结果", async ({ page }, info) => {
    test.setTimeout(120000);
    await env.login(page, "admin");
    await env.goto(page, cut);
    await main(page).getByRole("link", { name: "去推进时间" }).click();
    await main(page).getByLabel("推进", { exact: true }).fill("15");
    await expect(main(page).getByRole("alert")).toContainText("1–14 天");
    await expect(main(page).getByRole("button", { name: "推进时间" })).toBeDisabled();

    // 服务端已推进但响应丢失时，页面提示核对，不会再推进一次。
    await page.route("**/api/clock/advance", async (route) => {
      await route.fetch();
      await route.abort();
    }, { times: 1 });
    await advance(page, 3, "2027-01-02");
    await expect(main(page).getByRole("alert")).toContainText("请先核对推进记录");
    await expect(main(page).getByRole("button", { name: "确定推进" })).toHaveCount(0);
    const result = region(main(page), "最近一次推进");
    await expect(result).toContainText("2 个任务开始观察");
    await env.goto(page, cut);
    await expect(status(page)).toHaveText("待验证");
    await expect(region(main(page), "观察进度")).toContainText("已观察 3/7 天");
    await expect(main(page).locator(".recharts-line").first()).toBeVisible();
    await expect(region(main(page), "效果验证")).toHaveCount(0);
    await shot(page, info, "06-watching");

    await env.goto(page, "/clock");
    await main(page).getByRole("button", { name: "7 天", exact: true }).click();
    await expect(main(page)).toContainText("2 个任务会出结果");
    await advance(page, 7, "2027-01-09");
    await expect(result).toContainText("2 个任务出结果");
    await expect(result).toContainText(/发现 \d+ 个异常|没有发现异常/, { timeout: 60000 });
    await shot(page, info, "07-clock");

    await result.getByRole("link", { name: /恢复预算/ }).click();
    const effect = region(main(page), "效果验证");
    await expect(effect.getByRole("note")).toContainText("验证结论：有效");
    await expect(effect.getByRole("table", { name: "前后对比" })).toContainText("对照组合计");
    await expect(effect.getByRole("group", { name: "计算说明" })).toContainText("净变化 = 处理组变化 − 对照组变化");
    await expect(effect.locator(".recharts-line")).toHaveCount(2);
    await shot(page, info, "08-effective");

    await env.goto(page, stock);
    await expect(effect.getByRole("note")).toContainText("验证结论：无法判断");
    await expect(effect).toContainText("样本不足");
    await shot(page, info, "09-inconclusive");

    await env.goto(page, "/anomalies");
    await expect(main(page).getByRole("status")).toContainText("推进时间后自动运行");
    await shot(page, info, "10-anomalies-later");
  });

  test("权限和审核存档", async ({ page }, info) => {
    const id = cut.split("/").at(-1)!;
    const { get, post } = api(env, page);
    await env.login(page);
    const task = await get<Task>(`/api/tasks/${id}`);
    expect((await post(`/api/tasks/${id}/archive`, { version: task.version, note: "越权" })).status()).toBe(403);
    expect((await post("/api/clock/advance", { days: 1 })).status()).toBe(403);
    await env.goto(page, cut);
    await expect(main(page)).toContainText("等待管理员审核存档");
    await expect(region(main(page), "审核存档")).toHaveCount(0);
    await env.goto(page, "/clock");
    await expect(main(page).getByRole("note")).toContainText("仅管理员可推进时间");
    await expect(main(page).getByRole("button", { name: "推进时间" })).toHaveCount(0);
    await shot(page, info, "11-clock-denied");

    await env.login(page, "east");
    expect((await get<TaskList>("/api/tasks")).items.map((t) => t.regionId)).toEqual(["east"]);
    await env.goto(page, "/tasks");
    await expect(main(page).getByTestId("task")).toHaveCount(1);
    await expect(main(page).getByLabel("按区域筛选")).toHaveCount(0);
    await env.goto(page, cut);
    await expect(main(page).getByRole("alert")).toContainText("无权查看");
    await shot(page, info, "12-task-denied");

    await env.login(page, "admin");
    await env.goto(page, "/tasks");
    await main(page).getByRole("button", { name: "只看待审核" }).click();
    await expect(main(page).getByTestId("task")).toHaveCount(2);
    await main(page).getByRole("link", { name: /恢复预算/ }).click();
    const review = region(main(page), "审核存档");
    const save = review.getByRole("button", { name: "审核通过并存档" });
    await expect(save).toBeDisabled();
    await review.getByLabel("审核意见").fill("同意结论，恢复预算后访客回升。");
    await shot(page, info, "13-review");
    await save.click();
    await expect(status(page)).toHaveText("已存档");
    await page.reload();
    await expect(region(main(page), "审核意见")).toContainText("同意结论");
    await expect(main(page).getByRole("list", { name: "状态时间线" }).getByRole("listitem")).toHaveCount(5);
    await shot(page, info, "14-archived");
  });

  test("评测报告的效果验证部分", async ({ page }, info) => {
    const { get } = api(env, page);
    await env.login(page, "east");
    const run = (await get<EvalOverview>("/api/evaluations")).effects.at(-1)!;
    const path = `/api/evaluations/${run.id}/effects`;
    expect((await env.get(page, path)).status()).toBe(403);
    const open = async () => {
      await env.goto(page, "/evals");
      await main(page).getByRole("group", { name: "评测类型" }).getByRole("button", { name: "效果验证" }).click();
      await expect(main(page).getByRole("heading", { name: "效果验证评测报告" })).toBeVisible();
    };
    await open();
    await expect(main(page).getByTestId("metric").first()).toContainText(`${run.falsePositive.hits}/${run.falsePositive.cases}`);
    await expect(main(page).getByRole("table", { name: "混淆矩阵" }).getByRole("row")).toHaveCount(run.matrix.length + 1);
    await expect(main(page).getByRole("table", { name: "分项统计" })).toContainText("延迟生效的漏判率");
    await expect(main(page)).toContainText("任务明细仅管理员可见");

    await env.login(page, "admin");
    const { cases } = await get<EffectCases>(path);
    await open();
    const rows = main(page).getByRole("list", { name: "评测任务列表" }).getByRole("listitem");
    await expect(rows).toHaveCount(cases.filter((c) => c.kind !== "correct").length);
    await shot(page, info, "15-evals");
    await main(page).getByRole("button", { name: "全部任务" }).click();
    await expect(rows).toHaveCount(cases.length);
  });
});

test.describe("无效任务", () => {
  const env = new Isolated();
  test.beforeAll(async () => {
    test.setTimeout(180000);
    // 默认数据里没有会被判为无效的任务。
    process.env.E2E_OVERRIDES = JSON.stringify({ ad_cut: { outcome: "ineffective" } });
    try {
      await env.start();
    } finally {
      delete process.env.E2E_OVERRIDES;
    }
  });
  test.afterAll(async () => {
    await env.stop();
  });

  test("版本冲突后刷新，无效后可重新分析一次", async ({ page }, info) => {
    test.setTimeout(90000);
    await env.login(page, "admin");
    const { get, post } = api(env, page);
    const eventOf = await events(env, page);
    await env.goto(page, `/anomalies/${eventOf("ad_cut")}`);
    const path = await createTask(page);
    const id = path.split("/").at(-1)!;

    await main(page).getByRole("button", { name: "确认执行" }).click();
    const keys: string[] = [];
    await page.route("**/confirm", (route) => {
      keys.push(route.request().headers()["idempotency-key"]);
      return keys.length === 1 ? route.abort() : route.continue();
    });
    await main(page).getByRole("button", { name: "立即执行" }).click();
    await expect(main(page).getByRole("alert")).toContainText("操作没有成功");
    expect((await post(`/api/tasks/${id}/confirm`, { version: 1 })).ok()).toBe(true);
    await main(page).getByRole("button", { name: "立即执行" }).click();
    await expect(main(page).getByRole("alert")).toContainText("任务已被更新");
    await expect(status(page)).toHaveText("执行中");
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);

    expect((await post("/api/clock/advance", { days: 7 })).ok()).toBe(true);
    await page.reload();
    await expect(region(main(page), "效果验证").getByRole("note")).toContainText("验证结论：无效");
    const again = region(main(page), "重新分析");
    await expect(again).toContainText("已用 0/1 次");
    await again.getByRole("button", { name: "重新分析" }).click();
    await expect(again).toContainText("已用 1/1 次", { timeout: 30000 });
    await expect(again).toContainText("新的主因");
    await expect(again.getByRole("button", { name: "重新分析" })).toHaveCount(0);
    const done = await get<Task>(`/api/tasks/${id}`);
    expect(done.reanalysis).toBeTruthy();
    expect(done.reanalysis!.cause).not.toBe("ad_cut");
    await shot(page, info, "16-reanalysis");

    // 默认数据的重新分析找不到新原因，改写响应检查后续任务入口。
    const other = eventOf("quality_issue");
    const offered = await get<{ items: object[] }>(`/api/task-candidates?event_id=${other}`);
    const reanalysis = { ...done.reanalysis!, cause: "quality_issue", causeName: "商品质量问题", actionable: true };
    await page.route(`**/api/tasks/${id}`, (route) => route.fulfill({ json: { ...done, reanalysis } }));
    await page.route(`**/api/task-candidates?parent_id=${id}`, (route) => route.fulfill({ json: offered }));
    let sent: Record<string, string> = {};
    await page.route("**/api/tasks", async (route) => {
      if (route.request().method() !== "POST") return route.continue();
      sent = route.request().postDataJSON();
      await route.fulfill({ response: await post("/api/tasks", { eventId: other }) });
    });
    await page.reload();
    const next = region(again, "建议动作");
    await next.getByRole("button", { name: "创建任务" }).click();
    await next.getByRole("button", { name: "确认创建" }).click();
    await expect(next.getByRole("group", { name: "确认创建任务" })).toHaveCount(0);
    expect(sent.parentId).toBe(id);
  });
});
