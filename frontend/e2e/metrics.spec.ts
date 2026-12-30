import { expect, test, type Page } from "@playwright/test";

import { searchMetrics } from "../src/features/metrics/search.ts";

// 指标字典只读语义层定义，这些测试不需要业务数据。

const entry = (key: string, name: string, description: string, aliases: string[]) => ({ key, name, description, aliases });

test.describe("搜索指标", () => {
  const all = [entry("a", "广告投产比", "每元广告对应的成交", ["ROI"]), entry("b", "GMV", "实付金额", ["销售额"])];
  const find = (k: string) => searchMetrics(all, k).map((m) => m.key);

  test("空关键词返回全部", () => {
    expect(find("")).toEqual(["a", "b"]);
    expect(find("   ")).toEqual(["a", "b"]);
  });
  test("匹配名称、定义和同义词", () => {
    expect(find("投产")).toEqual(["a"]);
    expect(find("实付")).toEqual(["b"]);
    expect(find("销售额")).toEqual(["b"]);
  });
  test("忽略大小写、全半角和空白", () => {
    expect(find(" roi ")).toEqual(["a"]);
    expect(find("ＲＯＩ")).toEqual(["a"]);
    expect(find("g m v")).toEqual(["b"]);
  });
  test("没有匹配时返回空", () => {
    expect(find("毛利")).toEqual([]);
  });
});

const nav = (page: Page) => page.getByRole("navigation", { name: "主导航" });
const cards = (page: Page) => page.getByRole("main").getByRole("article");
const search = (page: Page) => page.getByRole("textbox", { name: "搜索指标" });

async function signIn(page: Page, id: string) {
  expect((await page.request.post("/api/auth/demo", { data: { identity_id: id } })).ok()).toBe(true);
}

test("未登录访问指标字典跳到登录页", async ({ page }) => {
  await page.goto("/metrics");
  await expect(page).toHaveURL(/\/login$/);
});

test("从导航进入指标字典并搜索", async ({ page }, testInfo) => {
  await signIn(page, "hq");
  await page.goto("/ask");
  await expect(nav(page).getByRole("link", { name: "指标字典" })).toHaveAttribute("href", "/metrics");
  await nav(page).getByRole("link", { name: "指标字典" }).click();
  await expect(page).toHaveURL(/\/metrics$/);
  await expect(nav(page).getByRole("link", { name: "指标字典" })).toHaveAttribute("aria-current", "page");
  await expect(cards(page)).toHaveCount(10);
  await expect(page.getByText("不能按区域拆分")).toHaveCount(0);
  await page.screenshot({ path: `e2e-screenshots/metrics-${testInfo.project.name}.png` });

  await search(page).fill("ROI");
  await expect(cards(page)).toHaveCount(1);
  const card = cards(page).first();
  await expect(card.getByRole("heading")).toHaveText("广告投产比");
  await expect(card).toContainText("每 1 元广告花费对应的 GMV。");
  await expect(card).toContainText("GMV ÷ 广告花费");
  await expect(card.getByRole("list", { name: "可拆维度" }).getByRole("listitem")).toHaveText(["时间", "区域", "渠道"]);

  await search(page).fill("毛利");
  await expect(page.getByText("没有找到相关指标")).toBeVisible();
  await search(page).fill("");
  await expect(cards(page)).toHaveCount(10);
});

test("区域账号看到相同的字典，返回后保留会话", async ({ page }) => {
  await signIn(page, "east");
  await page.goto("/ask");
  const chat = page.getByRole("region", { name: "对话区" });
  await chat.getByRole("textbox", { name: "输入问题" }).fill("全国 GMV");
  await chat.getByRole("button", { name: "发送" }).click();
  await expect(chat.getByTestId("turn")).toHaveAttribute("data-kind", "forbidden");
  const url = page.url();

  await nav(page).getByRole("link", { name: "指标字典" }).click();
  await expect(cards(page)).toHaveCount(10);
  await expect(page.getByText("不能按区域拆分")).toBeVisible();
  await expect(chat).toBeHidden();

  await nav(page).getByRole("link", { name: "工作台" }).click();
  await expect(page).toHaveURL(url);
  await expect(chat.getByTestId("turn")).toHaveCount(1);
});

test("读取失败后可以重试", async ({ page }) => {
  await signIn(page, "hq");
  await page.route("**/api/metrics", (route) => route.fulfill({ status: 500, json: {} }));
  await page.goto("/metrics");
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("读取失败");
  await page.unroute("**/api/metrics");
  await alert.getByRole("button", { name: "重试" }).click();
  await expect(cards(page)).toHaveCount(10);
});

test("登录失效后读取字典会跳到登录页", async ({ page }) => {
  await signIn(page, "hq");
  await page.goto("/ask");
  await expect(nav(page)).toBeVisible();
  await page.request.post("/api/auth/logout");
  await nav(page).getByRole("link", { name: "指标字典" }).click();
  await expect(page).toHaveURL(/\/login$/);
});

test("在指标字典页切换账号后回到新会话", async ({ page }) => {
  await signIn(page, "east");
  await page.goto("/ask");
  const chat = page.getByRole("region", { name: "对话区" });
  await chat.getByRole("textbox", { name: "输入问题" }).fill("全国 GMV");
  await chat.getByRole("button", { name: "发送" }).click();
  await expect(chat.getByTestId("turn")).toHaveAttribute("data-kind", "forbidden");
  await nav(page).getByRole("link", { name: "指标字典" }).click();
  await expect(cards(page)).toHaveCount(10);
  await page.getByRole("button", { name: /切换账号/ }).click();
  await page.getByRole("group", { name: "账号菜单" }).getByRole("button", { name: /总部/ }).click();
  await expect(page).toHaveURL(/\/ask$/);
  await expect(page.getByRole("heading", { name: "今天想了解什么？" })).toBeVisible();
});
