import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";

import { expect, test, type Page } from "@playwright/test";

import { columnLabel, costText, durationText, eventNote, jsonText, queryFacts, reasonText, shortVersion, timeText } from "../src/features/runs/format.ts";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const nav = (page: Page) => page.getByRole("navigation", { name: "主导航" });
const list = (page: Page) => page.getByRole("table", { name: "执行记录列表" });
const section = (page: Page, name: string) => page.getByRole("region", { name });
// 用不会被识别成指标或数字的字区分各次测试的问题。
const tag = () => Array.from({ length: 8 }, () => "甲乙丙丁戊己庚辛"[Math.floor(Math.random() * 8)]).join("");

async function signIn(page: Page, id: string) {
  const response = await page.request.post("/api/auth/demo", { data: { identity_id: id } });
  expect(response.ok()).toBe(true);
  return response.json();
}

async function ask(page: Page, question: string) {
  const threadId = randomUUID();
  const response = await page.request.post("/api/ask", {
    data: { threadId, runId: randomUUID(), messages: [{ id: "u1", role: "user", content: question }] },
  });
  expect(response.ok()).toBe(true);
  const { items } = await (await page.request.get(`/api/runs?thread_id=${threadId}`)).json();
  return items[0] as { runId: string; threadId: string; status: string; codeVersion: string; promptVersion: string };
}

test.describe("展示格式", () => {
  const name = (k: string) => ({ gmv: "GMV", time: "时间", region: "区域" })[k] ?? k;
  test("耗时、成本、时间和版本", () => {
    expect([durationText(null), durationText(320), durationText(2080)]).toEqual(["—", "320 毫秒", "2.1 秒"]);
    expect([costText("0"), costText("0.004200"), costText("0.000012")]).toEqual(["¥0.0000", "¥0.0042", "¥0.000012"]);
    expect(timeText("2026-12-30T16:05:09Z")).toBe("2026-12-31 00:05:09");
    expect([shortVersion("abcdef123456"), shortVersion("unknown")]).toEqual(["abcdef1", "unknown"]);
    expect([reasonText("timeout"), reasonText("不支持该指标")]).toEqual(["执行超时", "不支持该指标"]);
  });
  test("步骤和查询说明", () => {
    expect(eventNote({ input_tokens: 100, cached_tokens: 20, output_tokens: 8, cost: "0.001", attempts: 2 }, name)).toBe("输入 100（缓存 20） / 输出 8 token · ¥0.0010 · 尝试 2 次");
    expect(eventNote({ code: "x", message: "未知指标" }, name)).toBe("未知指标");
    expect(columnLabel("gmv__previous", name)).toBe("GMV（上期）");
    expect(columnLabel("gmv__change", name, "money")).toBe("GMV（相对变化）");
    expect(columnLabel("gmv__change", name, "ratio")).toBe("GMV（差值）");
    expect(jsonText({ time_grain: null })).not.toContain("time_grain");
    expect(jsonText({ time_grain: null }, true)).toContain('"time_grain": null');
    const facts = queryFacts(
      { metrics: ["gmv"], dimensions: ["time"], time_grain: "week", time_range: { start: "2026-12-01", end: "2026-12-07" }, filters: [{ dimension: "region", value: ["华东"] }] },
      { previous: { start: "2026-11-24", end: "2026-11-30" } },
      name,
    );
    expect(facts).toEqual([["指标", "GMV"], ["拆分维度", "时间（按周）"], ["时间范围", "2026-12-01 至 2026-12-07"], ["对比期", "2026-11-24 至 2026-11-30"], ["区域", "华东"]]);
    const filtered = queryFacts({ filters: [{ dimension: "channel", value: ["web"] }] }, {}, name, (_, v) => (v === "web" ? "网页" : v));
    expect(filtered).toContainEqual(["channel", "网页"]);
  });
});

test.describe("执行记录页", () => {
  test.beforeAll(() => {
    test.setTimeout(120000);
    execFileSync("uv", ["run", "python", "-m", "simulator", "--if-empty", "--scale", "0.3"], { cwd: ROOT, stdio: "pipe" });
  });

  test("未登录跳到登录页", async ({ page }) => {
    await page.goto("/runs");
    await expect(page).toHaveURL(/\/login$/);
  });

  test("从导航进入并查看详情", async ({ page }, testInfo) => {
    await signIn(page, "hq");
    const question = `近 7 天各渠道 GMV ${tag()}`;
    const run = await ask(page, question);
    expect(run.status).toBe("succeeded");

    await page.goto(`/ask/${run.threadId}`);
    const entry = nav(page).getByRole("link", { name: "执行记录" });
    await expect(entry).toHaveAttribute("href", "/runs");
    await entry.click();
    await expect(entry).toHaveAttribute("aria-current", "page");
    await expect(page.getByText("只显示你本人的记录。")).toBeVisible();
    await expect(list(page).getByRole("columnheader", { name: "发起人" })).toHaveCount(0);
    const row = list(page).getByRole("row").filter({ hasText: question });
    await expect(row).toContainText("成功");
    await expect(row).toContainText("¥");
    await expect(row).toContainText(shortVersion(run.codeVersion));
    await page.screenshot({ path: `e2e-screenshots/runs-${testInfo.project.name}.png` });

    await row.getByRole("link").click();
    await expect(page).toHaveURL(new RegExp(`/runs/${run.runId}$`));
    await expect(entry).toHaveAttribute("aria-current", "page");
    await expect(section(page, "概况")).toContainText(run.codeVersion);
    await expect(section(page, "概况")).toContainText(run.promptVersion);
    await expect(section(page, "执行步骤")).toContainText("解析问题");
    await expect(section(page, "执行步骤")).toContainText("校验结论数字");
    await expect(section(page, "查询")).toContainText("渠道");
    await expect(page.getByRole("table", { name: "原始结果" }).locator("tbody tr").first()).toBeVisible();
    await expect(page.getByTestId("run-query-spec")).toContainText("channel");
    await expect(page.getByTestId("run-query-sql")).toContainText("SELECT");
    await page.screenshot({ path: `e2e-screenshots/runs-detail-${testInfo.project.name}.png` });

    await page.getByRole("link", { name: "返回列表" }).click();
    await expect(row).toBeVisible();
    await nav(page).getByRole("link", { name: "工作台" }).click();
    await expect(page).toHaveURL(new RegExp(`/ask/${run.threadId}$`));
    await page.goto(`/runs/${run.runId}`);
    await page.getByRole("link", { name: "打开会话" }).click();
    await expect(page.getByTestId("turn")).toContainText(question);
  });

  test("普通账号看不到他人的记录", async ({ page }) => {
    await signIn(page, "hq");
    const secret = `总部专用问题 GMV ${tag()}`;
    const other = await ask(page, secret);
    await signIn(page, "east");
    const mine = `全国 GMV ${tag()}`;
    await ask(page, mine);

    await page.goto("/runs");
    await page.getByRole("combobox", { name: "按状态筛选" }).selectOption({ label: "无权限" });
    await expect(page).toHaveURL(/status=forbidden/);
    const row = list(page).getByRole("row").filter({ hasText: mine });
    await row.getByRole("link").click();
    await expect(section(page, "概况")).toContainText("原因：");
    await expect(section(page, "执行步骤")).toContainText("权限检查");
    await expect(section(page, "查询")).toContainText("没有产生查询结果");
    await page.getByRole("link", { name: "返回列表" }).click();
    await expect(page).toHaveURL(/status=forbidden/);

    await page.goto("/runs");
    await expect(row).toBeVisible();
    await expect(list(page)).not.toContainText(secret);
    await page.goto(`/runs/${other.runId}`);
    await expect(page.getByRole("alert")).toContainText("无权查看");
    await expect(page.getByText(secret)).toHaveCount(0);
  });

  test("服务端分页和失败原因", async ({ page }) => {
    await signIn(page, "southwest");
    const { total } = await (await page.request.get("/api/runs?flow=ask&page_size=1")).json();
    for (let i = total; i < 21; i++) await ask(page, "全国 GMV");
    const question = `故障演示 GMV ${tag()}`;
    const failed = await ask(page, question);

    await page.goto("/runs");
    const pager = page.getByRole("navigation", { name: "分页" });
    await expect(list(page).locator("tbody tr")).toHaveCount(20);
    await expect(pager.getByRole("button", { name: "上一页" })).toBeDisabled();
    const next = page.waitForRequest((r) => r.url().includes("/api/runs?") && new URL(r.url()).searchParams.get("page") === "2");
    await pager.getByRole("button", { name: "下一页" }).click();
    await next;
    await expect(pager).toContainText("第 2 /");
    await expect(list(page)).not.toContainText(question);
    await list(page).getByRole("link").first().click();
    await page.getByRole("link", { name: "返回列表" }).click();
    await expect(pager).toContainText("第 2 /");

    await page.goto(`/runs/${failed.runId}`);
    await expect(section(page, "概况")).toContainText("模型服务不可用");
  });

  test("展开完整结果", async ({ page }) => {
    await signIn(page, "hq");
    const run = await ask(page, "近 30 天 GMV 趋势");
    await page.goto(`/runs/${run.runId}`);
    const rows = page.getByRole("table", { name: "原始结果" }).locator("tbody tr");
    await expect(rows).toHaveCount(20);
    await page.getByRole("button", { name: "显示全部 30 行" }).click();
    await expect(rows).toHaveCount(30);
  });
});

test("管理员看到发起人，且不能进入他人会话", async ({ page }) => {
  // 端到端环境没有配置管理员密码，这里改写响应检查展示；权限由后端测试覆盖。
  await signIn(page, "hq");
  const run = await ask(page, `毛利 ${tag()}`);
  const detail = await (await page.request.get(`/api/runs/${run.runId}`)).json();
  await page.route("**/api/me", (route) => route.fulfill({ json: { id: "admin", displayName: "管理员", role: "admin", scope: "all", scopeLabel: "全部区域" } }));
  await page.route("**/api/runs?*", (route) => route.fulfill({ json: { items: [detail], total: 1, page: 1, pageSize: 20 } }));
  await page.route(`**/api/runs/${run.runId}`, (route) => route.fulfill({ json: detail }));
  await page.goto("/runs");
  await expect(page.getByText("管理员可只读查看所有人的记录。")).toBeVisible();
  await expect(list(page).getByRole("columnheader", { name: "发起人" })).toBeVisible();
  await expect(list(page).getByRole("cell", { name: /总部/ })).toBeVisible();
  await list(page).getByRole("link").click();
  await expect(section(page, "概况")).toContainText("发起人");
  await expect(page.getByRole("link", { name: "打开会话" })).toHaveCount(0);
});

test("空列表和读取失败", async ({ page }) => {
  await signIn(page, "hq");
  await page.route("**/api/runs?*", (route) => route.fulfill({ status: 500, json: {} }));
  await page.goto("/runs");
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("读取失败");
  await page.unroute("**/api/runs?*");
  await page.route("**/api/runs?*", (route) => route.fulfill({ json: { items: [], total: 0, page: 1, pageSize: 20 } }));
  await alert.getByRole("button", { name: "重试" }).click();
  await expect(page.getByText("还没有执行记录")).toBeVisible();
});
