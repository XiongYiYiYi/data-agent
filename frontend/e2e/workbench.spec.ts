import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { expect, test, type Locator, type Page } from "@playwright/test";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));

const chat = (page: Page) => page.getByRole("region", { name: "对话区" });
const input = (page: Page) => chat(page).getByRole("textbox", { name: "输入问题" });
const turns = (page: Page) => chat(page).getByTestId("turn");
const lastTurn = (page: Page) => turns(page).last();
const stopButton = (page: Page) => chat(page).getByRole("button", { name: "停止" });
const narrow = (page: Page) => (page.viewportSize()?.width ?? 1280) < 1280;
const threadOf = (page: Page) => new URL(page.url()).pathname.split("/").pop()!;

async function signIn(page: Page, id = "hq") {
  const response = await page.request.post("/api/auth/demo", { data: { identity_id: id } });
  expect(response.ok()).toBe(true);
  await page.goto("/ask");
  await expect(input(page)).toBeVisible();
}

async function send(page: Page, question: string) {
  const before = await turns(page).count();
  await input(page).fill(question);
  await input(page).press("Enter");
  await expect(turns(page)).toHaveCount(before + 1);
}

async function expectKind(page: Page, kind: string) {
  await expect(lastTurn(page)).toHaveAttribute("data-kind", kind, { timeout: 15000 });
  return lastTurn(page);
}

async function ask(page: Page, question: string, kind = "answer") {
  await send(page, question);
  return expectKind(page, kind);
}

async function evidence(page: Page, turn?: Locator) {
  if (turn) await turn.getByRole("button", { name: "查看依据" }).click();
  else if (narrow(page)) await page.getByRole("button", { name: "打开依据面板" }).click();
  return page.getByRole(narrow(page) ? "dialog" : "complementary", { name: "依据面板" });
}

async function sessions(page: Page) {
  await expect(input(page)).toBeVisible();
  const opener = page.getByRole("button", { name: "打开会话列表" });
  if (await opener.isVisible()) {
    await opener.click();
    return page.getByRole("dialog", { name: "会话列表" });
  }
  return page.getByRole("complementary", { name: "会话列表" });
}

async function serverState(page: Page) {
  return (await page.request.get(`/api/threads/${threadOf(page)}`)).json();
}

test.beforeAll(() => {
  // CI 的数据库是空的，这里自行准备数据；已有数据时不动。
  test.setTimeout(120000);
  execFileSync("uv", ["run", "python", "-m", "simulator", "--if-empty", "--scale", "0.3"], { cwd: ROOT, stdio: "pipe" });
});

test("未登录跳到登录页，登录后进入工作台", async ({ page }) => {
  await page.goto("/ask");
  await expect(page).toHaveURL(/\/login$/);
  await page.getByRole("region", { name: "演示账号" }).getByRole("button", { name: /总部/ }).click();
  await expect(page).toHaveURL(/\/ask$/);
  await expect(page.getByRole("heading", { name: "今天想了解什么？" })).toBeVisible();
  const nav = page.getByRole("navigation", { name: "主导航" });
  await expect(nav.getByText("指标字典")).toHaveAttribute("aria-disabled", "true");
  await expect(nav.getByText("执行记录")).toHaveAttribute("aria-disabled", "true");
});

test("提问、追问、查看依据和反馈", async ({ page }, testInfo) => {
  await signIn(page);
  await chat(page).getByRole("button", { name: "近 7 天 GMV 趋势" }).click();
  const first = await expectKind(page, "answer");
  await expect(first.getByTestId("conclusion")).toContainText("GMV");
  await expect(first.getByRole("img", { name: "趋势折线图" }).locator("path.recharts-line-curve")).toBeVisible();
  await expect(first.getByLabel("口径说明")).toContainText("全部区域");
  await expect(first.getByRole("button", { name: "创建任务" })).toHaveCount(0);

  // 分析过程默认折叠。
  const step = first.getByText("执行查询");
  await expect(step).toBeHidden();
  await first.getByText(/分析过程/).click();
  await expect(step).toBeVisible();
  await first.getByText(/分析过程/).click();

  await first.getByRole("button", { name: "表格" }).click();
  await expect(first.getByRole("table", { name: "查询结果" }).locator("tbody tr")).toHaveCount(7);
  await first.getByRole("button", { name: "图表" }).click();

  await first.getByRole("button", { name: "按渠道拆开看" }).click();
  await expect(turns(page)).toHaveCount(2);
  const second = await expectKind(page, "answer");
  await expect(second.getByRole("img", { name: "对比柱状图" }).locator(".recharts-bar-rectangle").first()).toBeVisible();
  await expect(turns(page).first().getByRole("button", { name: "按渠道拆开看" })).toHaveCount(0);

  const third = await ask(page, "那华东呢");
  await expect(third.getByLabel("口径说明")).toContainText("华东");
  await expect(third.getByRole("heading", { name: "按渠道对比" })).toBeVisible();
  await page.screenshot({ path: `e2e-screenshots/workbench-${testInfo.project.name}.png` });

  let panel = await evidence(page, third);
  await expect(panel.getByTestId("query-spec")).toContainText("channel");
  await expect(panel.getByTestId("query-spec")).toContainText("华东");
  await expect(panel.getByTestId("query-sql")).toContainText("SELECT");
  await page.screenshot({ path: `e2e-screenshots/workbench-evidence-${testInfo.project.name}.png` });
  if (narrow(page)) await panel.getByRole("button", { name: "关闭" }).click();

  panel = await evidence(page, turns(page).first());
  await expect(panel.getByTestId("query-spec")).toContainText('"time"');
  if (narrow(page)) await panel.getByRole("button", { name: "关闭" }).click();

  await third.getByRole("button", { name: "有帮助" }).click();
  await expect(third.getByText("感谢反馈")).toBeVisible();
  await page.reload();
  await expect(turns(page)).toHaveCount(3);
  await expect(lastTurn(page).getByRole("button", { name: "有帮助" })).toHaveAttribute("aria-pressed", "true");
  await lastTurn(page).getByRole("button", { name: "有帮助" }).click();
  await expect(lastTurn(page).getByText("感谢反馈")).toBeHidden();

  // 页面不应出现横向滚动。
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("澄清在刷新后仍可恢复，也可以取消", async ({ page }, testInfo) => {
  await signIn(page);
  await ask(page, "上周表现怎么样", "clarify");
  await expect(input(page)).toBeDisabled();
  await page.screenshot({ path: `e2e-screenshots/workbench-clarify-${testInfo.project.name}.png` });
  await page.reload();
  let turn = await expectKind(page, "clarify");
  await turn.getByRole("button", { name: "支付订单数" }).click();
  turn = await expectKind(page, "answer");
  await expect(turn).toContainText("已选择：支付订单数");
  await expect(turns(page)).toHaveCount(1);
  await expect(input(page)).toBeEnabled();

  turn = await ask(page, "看看情况", "clarify");
  await turn.getByRole("button", { name: "取消提问" }).click();
  await expect(await expectKind(page, "stopped")).toContainText("已取消");
});

test("拒答、无权限和执行出错", async ({ page }) => {
  await signIn(page, "east");
  const rejected = await ask(page, "上个月毛利是多少", "rejected");
  await expect(rejected).toContainText("暂时无法回答");
  await expect(rejected.getByRole("button", { name: "近 7 天 GMV 趋势" })).toBeVisible();

  await expect(await ask(page, "华南的 GMV 是多少", "forbidden")).toContainText("只能查看华东");

  const failed = await ask(page, "故障演示 GMV", "error");
  await expect(failed).toContainText("模型服务暂时不可用");
  await page.reload();
  await expect(await expectKind(page, "error")).toContainText("“理解问题”出错");
  await lastTurn(page).getByRole("button", { name: "重试" }).click();
  await expect(turns(page)).toHaveCount(4);
  await expectKind(page, "error");
});

test("校验失败时隐藏结论并展示表格", async ({ page }) => {
  await signIn(page);
  await ask(page, "近 7 天各渠道 GMV");
  // 演示模型无法让代码生成的结论校验失败，这里改写服务端返回的内容块。
  await page.route(`**/api/threads/${threadOf(page)}`, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    for (const block of body.contentBlocks) {
      if (block.kind === "conclusion") {
        Object.assign(block, { kind: "error", title: "结论未通过校验", body: "数值与对象不符，已隐藏结论。", extra: { code: "check_failed" } });
      }
    }
    await route.fulfill({ response, json: body });
  });
  await page.reload();
  const turn = await expectKind(page, "invalid");
  await expect(turn).toContainText("已隐藏结论");
  await expect(turn.getByRole("table", { name: "查询结果" })).toBeVisible();
  await expect(turn.getByTestId("conclusion")).toHaveCount(0);
});

test("停止会终止后端执行", async ({ page }) => {
  await signIn(page);
  await send(page, "慢速演示 近 7 天 GMV");
  await expect(await expectKind(page, "running")).toContainText("理解问题");
  await stopButton(page).click();
  const turn = await expectKind(page, "stopped");
  await expect(turn).toContainText("已完成：识别指标");
  const state = await serverState(page);
  expect(state.running).toBe(false);
  expect(state.lastRun).toMatchObject({ status: "cancelled", reason: "stopped" });
  await ask(page, "昨天的订单数");
});

test("运行中刷新后继续跟踪到结束", async ({ page }) => {
  await signIn(page);
  await send(page, "慢速演示 昨天 GMV");
  await expect(await expectKind(page, "running")).toContainText("理解问题");
  await page.reload();
  await expectKind(page, "running");
  await expect(stopButton(page)).toBeVisible();

  // 从别处结束这次运行，页面应自行更新。
  const stopped = await page.request.post(`/api/threads/${threadOf(page)}/stop`);
  expect(await stopped.json()).toEqual({ stopped: true });
  await expectKind(page, "stopped");
  await expect(stopButton(page)).toBeHidden();
});

test("请求失败后与服务端同步，提示在下次操作时消失", async ({ page }) => {
  await signIn(page);
  await page.route("**/api/ask", (route) => route.fulfill({ status: 429, json: { detail: "当前运行的会话过多，请稍后再试" } }), { times: 1 });
  await input(page).fill("昨天的 GMV");
  await input(page).press("Enter");
  await expect(chat(page).getByRole("alert")).toContainText("会话过多");
  await expect(turns(page)).toHaveCount(0);
  await expect(input(page)).toHaveValue("昨天的 GMV");
  await input(page).press("Enter");
  await expectKind(page, "answer");
  await expect(chat(page).getByRole("alert")).toBeHidden();

  // 另一个页面先处理了澄清，这里再点会失败，随后显示服务端的结果。
  const turn = await ask(page, "看看情况", "clarify");
  const { interrupt } = await serverState(page);
  await page.request.post("/api/ask", {
    data: { threadId: threadOf(page), runId: `other-${Date.now()}`, messages: [], resume: [{ interruptId: interrupt.interrupts[0].id, status: "cancelled" }] },
  });
  await turn.getByRole("button", { name: "GMV" }).click();
  await expectKind(page, "stopped");
  await expect(chat(page).getByRole("alert")).toContainText("没有待恢复的中断");
  await ask(page, "昨天的销量");
  await expect(chat(page).getByRole("alert")).toBeHidden();
});

test("会话列表分页、切换会话和切换账号", async ({ page }) => {
  await signIn(page);
  const title = `昨天 GMV ${Date.now()}`;
  await ask(page, title);
  const url = page.url();
  await (await sessions(page)).getByRole("button", { name: "新会话" }).click();
  await expect(turns(page)).toHaveCount(0);
  await (await sessions(page)).getByRole("button", { name: title }).click();
  await expect(page).toHaveURL(url);
  await expectKind(page, "answer");

  const denied: string[] = [];
  page.on("response", (r) => {
    if (r.status() === 403) denied.push(r.url());
  });
  await page.getByRole("button", { name: /切换账号/ }).click();
  await page.getByRole("group", { name: "账号菜单" }).getByRole("button", { name: /华东/ }).click();
  await expect(page).toHaveURL(/\/ask$/);
  await expect(chat(page)).toContainText("当前数据范围：仅华东");
  const others = await sessions(page);
  await expect(others.getByRole("listitem").or(others.getByText("还没有会话")).first()).toBeVisible();
  await expect(others.getByRole("button", { name: title })).toHaveCount(0);
  // 切换账号时不能用新身份请求旧会话。
  expect(denied).toEqual([]);
  await page.goto(url);
  await expect(chat(page).getByRole("alert")).toContainText("无权访问该会话");

  // 用固定数据检查翻页。
  const pages: string[] = [];
  await page.route(/\/api\/threads\?/, (route) => {
    const n = Number(new URL(route.request().url()).searchParams.get("page"));
    pages.push(String(n));
    const items = Array.from({ length: n === 1 ? 20 : 3 }, (_, i) => ({ threadId: `t${n}-${i}`, title: `第${n}页会话${i}`, updatedAt: "2026-12-30T00:00:00Z" }));
    return route.fulfill({ json: { items, total: 23, page: n, pageSize: 20 } });
  });
  await page.goto("/ask");
  const list = await sessions(page);
  await list.getByRole("button", { name: "加载更多" }).click();
  await expect(list.getByRole("listitem")).toHaveCount(23);
  await expect(list.getByRole("button", { name: "加载更多" })).toHaveCount(0);
  expect(pages).toContain("2");

  await page.goto("/ask");
  await page.getByRole("button", { name: /切换账号/ }).click();
  await page.getByRole("button", { name: "退出登录" }).click();
  await expect(page).toHaveURL(/\/login$/);
});

test("中文输入法拼写中按回车不发送", async ({ page }) => {
  await signIn(page);
  let runs = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/api/ask")) runs += 1;
  });
  const box = input(page);
  await box.fill("昨天");
  await box.focus();
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Input.imeSetComposition", { text: "xiaoliang", selectionStart: 9, selectionEnd: 9 });
  await box.evaluate((node) => {
    node.addEventListener("keydown", (event) => node.setAttribute("data-composing", String((event as KeyboardEvent).isComposing)), { once: true });
  });
  await page.keyboard.press("Enter");
  await expect(box).toHaveAttribute("data-composing", "true");
  await page.waitForTimeout(500);
  expect(runs).toBe(0);
  await expect(turns(page)).toHaveCount(0);

  await cdp.send("Input.insertText", { text: "销量" });
  await box.fill("昨天销量");
  await box.press("Enter");
  await expect(await expectKind(page, "answer")).toContainText("昨天销量");
  expect(runs).toBe(1);
});

test("连接中断后自动恢复并同步结果", async ({ page }) => {
  await signIn(page);
  await ask(page, "昨天的 GMV");
  const path = `**/api/threads/${threadOf(page)}`;
  // 服务端照常执行，但页面收不到响应，随后一段时间也读不到会话。
  await page.route(path, (route) => route.abort());
  await page.route("**/api/ask", async (route) => {
    await route.fetch();
    await route.abort();
  }, { times: 1 });
  await input(page).fill("昨天的销量");
  await input(page).press("Enter");
  await expect(chat(page).getByRole("alert")).toContainText("正在重新连接", { timeout: 10000 });
  await expect(input(page)).toHaveValue("");
  await page.unroute(path);
  await expect(turns(page)).toHaveCount(2, { timeout: 15000 });
  await expect(await expectKind(page, "answer")).toContainText("昨天的销量");
  await expect(chat(page).getByRole("alert")).toBeHidden();
});

test("多指标概览的数值不溢出，依据列出全部指标", async ({ page }) => {
  await signIn(page);
  const turn = await ask(page, "近30天经营概览");
  const figures = turn.getByTestId("figures");
  await expect(figures.locator("> div")).toHaveCount(5);
  expect(await figures.locator("> div").evaluateAll((tiles) => tiles.every((t) => t.scrollWidth <= t.clientWidth))).toBe(true);
  const panel = await evidence(page, turn);
  await expect(panel.getByRole("table").getByRole("row")).toHaveCount(5);
});
