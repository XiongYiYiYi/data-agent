import { expect, test, type Locator, type Page } from "@playwright/test";

const chat = (page: Page) => page.getByRole("region", { name: "对话区" });
const sidebar = (page: Page) => page.getByRole("complementary", { name: "已存库的内容块" });
const input = (page: Page) => chat(page).getByRole("textbox", { name: "验证问题" });
const confirm = (page: Page) => chat(page).getByRole("button", { name: "确认并恢复" });
const evidence = (scope: Locator) => scope.getByTestId("content-block-evidence");
const conclusion = (scope: Locator) => scope.getByTestId("content-block-conclusion");

async function ask(page: Page, question: string) {
  await input(page).fill(question);
  await chat(page).getByRole("button", { name: "发送" }).click();
  await expect(confirm(page)).toBeVisible();
}

async function resume(page: Page, metric: string) {
  await chat(page).getByRole("textbox", { name: "指标名称" }).fill(metric);
  await confirm(page).click();
  await expect(confirm(page)).toBeHidden();
  // 输入框重新可用说明运行已结束。
  await expect(input(page)).toBeEnabled();
}

/** 按页面顺序列出对话区里的用户消息和内容块。 */
async function transcript(page: Page) {
  return chat(page)
    .locator('[data-testid="user-message"], [data-testid^="content-block-"]')
    .evaluateAll((nodes) =>
      nodes.map((node) => ({
        kind: node.getAttribute("data-testid"),
        turn: node.getAttribute("data-turn-id"),
        text: node.textContent ?? "",
      })),
    );
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "总部测试账号" }).click();
  await expect(input(page)).toBeVisible();
});

test("发送、中断恢复、运行结束和刷新后内容块都在对话区", async ({ page }, testInfo) => {
  await ask(page, "验证骨架");
  await expect(evidence(chat(page))).toContainText("假模型已收到：验证骨架");
  await expect(evidence(sidebar(page))).toHaveCount(1);

  await resume(page, "客单价");
  await expect(conclusion(chat(page))).toContainText("确认指标为 客单价");
  await expect(evidence(chat(page))).toHaveCount(1);
  await expect(conclusion(sidebar(page))).toHaveCount(1);
  await expect(chat(page).getByRole("button", { name: /编辑|重新生成/ })).toHaveCount(0);

  await page.screenshot({ path: `e2e-screenshots/${testInfo.project.name}.png`, fullPage: true });

  await page.reload();
  await expect(evidence(chat(page))).toContainText("假模型已收到：验证骨架");
  await expect(conclusion(chat(page))).toContainText("确认指标为 客单价");
  await expect(confirm(page)).toBeHidden();
});

test("中断期间刷新后仍能恢复", async ({ page }) => {
  await ask(page, "刷新前的问题");
  await page.reload();
  await expect(evidence(chat(page))).toHaveCount(1);
  await expect(confirm(page)).toBeVisible();
  await expect(input(page)).toBeDisabled();

  await resume(page, "转化率");
  await expect(conclusion(chat(page))).toContainText("「刷新前的问题」");
  await expect(conclusion(chat(page))).toContainText("确认指标为 转化率");
  await expect(evidence(chat(page))).toHaveCount(1);
});

test("连续两轮提问后内容块归属和顺序正确", async ({ page }) => {
  const rounds = [
    { question: "第一轮问题", metric: "GMV" },
    { question: "第二轮问题", metric: "退款率" },
  ];
  for (const round of rounds) {
    await ask(page, round.question);
    await resume(page, round.metric);
  }

  const check = async () => {
    await expect(conclusion(chat(page))).toHaveCount(2);
    const items = await transcript(page);
    expect(items.map((item) => item.kind)).toEqual(
      rounds.flatMap(() => ["user-message", "content-block-evidence", "content-block-conclusion"]),
    );
    rounds.forEach((round, index) => {
      const [user, first, second] = items.slice(index * 3, index * 3 + 3);
      expect(user.text).toBe(round.question);
      expect(first.turn).toBe(user.turn);
      expect(second.turn).toBe(user.turn);
      expect(first.text).toContain(round.question);
      expect(second.text).toContain(`「${round.question}」`);
      expect(second.text).toContain(`确认指标为 ${round.metric}`);
    });
    expect(items[0].turn).not.toBe(items[3].turn);
  };

  await check();
  await page.reload();
  await check();
});

test("中文输入法拼写中按回车不发送", async ({ page }) => {
  let runs = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/api/agui")) runs += 1;
  });
  const box = input(page);
  await box.fill("本月");
  await box.focus();

  // 通过浏览器的输入法接口进入真实的拼写状态。
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Input.imeSetComposition", { text: "xiaoshou", selectionStart: 8, selectionEnd: 8 });
  await box.evaluate((node) => {
    node.addEventListener(
      "keydown",
      (event) => node.setAttribute("data-composing", String((event as KeyboardEvent).isComposing)),
      { once: true },
    );
  });
  await page.keyboard.press("Enter");
  await expect(box).toHaveAttribute("data-composing", "true");
  await page.waitForTimeout(500);
  expect(runs).toBe(0);
  await expect(chat(page).getByTestId("user-message")).toHaveCount(0);

  // 结束拼写并上屏，之后的回车应正常发送。
  await cdp.send("Input.insertText", { text: "销售" });
  await box.fill("本月销售");
  await expect(box).toHaveValue("本月销售");
  await box.press("Enter");
  await expect(chat(page).getByTestId("user-message")).toHaveText("本月销售");
  await expect(confirm(page)).toBeVisible();
  expect(runs).toBe(1);
});

test("新会话清空对话区，切换身份互不可见", async ({ page }) => {
  await ask(page, "总部的会话");
  await page.getByRole("button", { name: "华东测试账号" }).click();
  await expect(page.getByText("当前身份：华东测试账号")).toBeVisible();
  await expect(input(page)).toBeEnabled();
  await expect(chat(page).getByTestId("user-message")).toHaveCount(0);

  await page.getByRole("button", { name: "总部测试账号" }).click();
  await expect(confirm(page)).toBeVisible();

  await page.getByRole("button", { name: "新会话" }).click();
  await expect(chat(page).getByTestId("user-message")).toHaveCount(0);
  await expect(confirm(page)).toBeHidden();
  await page.reload();
  await expect(input(page)).toBeEnabled();
  await expect(chat(page).getByTestId("user-message")).toHaveCount(0);
});

test("空闲时不轮询会话接口", async ({ page }) => {
  await ask(page, "检查轮询");
  await expect(evidence(sidebar(page))).toHaveCount(1);
  let fetches = 0;
  page.on("request", (request) => {
    if (request.url().includes("/api/threads/")) fetches += 1;
  });
  await page.waitForTimeout(2000);
  expect(fetches).toBe(0);
});
