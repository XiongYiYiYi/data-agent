import { expect, test, type Page } from "@playwright/test";

import type { ChangeDraftList, FailureCaseList, ReleaseList } from "../src/api/generated/types.gen.ts";
import { Isolated } from "./isolated.ts";

const env = new Isolated();
const nav = (page: Page) => page.getByRole("navigation", { name: "主导航" });
const main = (page: Page) => page.getByRole("main");

async function ask(page: Page, question: string) {
  await env.goto(page, "/ask");
  const input = page.getByRole("textbox", { name: "输入问题" });
  await expect(input).toBeVisible();
  const before = await page.getByTestId("turn").count();
  await input.fill(question);
  await input.press("Enter");
  await expect(page.getByTestId("turn")).toHaveCount(before + 1);
  const turn = page.getByTestId("turn").last();
  await expect(turn).not.toHaveAttribute("data-kind", "running", { timeout: 20000 });
  return turn;
}

test.describe("改进中心", () => {
  test.describe.configure({ mode: "serial" });
  test.beforeAll(async () => {
    test.setTimeout(180000);
    await env.start();
  });
  test.afterAll(async () => {
    await env.stop();
  });

  test("普通账号看不到入口，直接访问提示无权限，接口返回 403", async ({ page }) => {
    await env.login(page, "hq");
    await env.goto(page, "/ask");
    await expect(nav(page).getByRole("link", { name: "改进中心" })).toHaveCount(0);
    await env.goto(page, "/improve");
    await expect(page.getByRole("alert")).toContainText("改进中心仅管理员可用");
    expect((await env.get(page, "/api/improve/cases")).status()).toBe(403);
    expect((await env.get(page, "/api/improve/drafts")).status()).toBe(403);
    expect((await env.get(page, "/api/improve/releases")).status()).toBe(403);
  });

  test("管理员标注、审批并发布同义词", async ({ page }, info) => {
    test.setTimeout(180000);
    await env.login(page, "hq");
    const turn = await ask(page, "昨天的流水");
    await expect(turn).toHaveAttribute("data-kind", "rejected");

    await env.login(page, "admin");
    await env.goto(page, "/ask");
    await expect(nav(page).getByRole("link", { name: "改进中心" })).toBeVisible();
    await nav(page).getByRole("link", { name: "改进中心" }).click();
    await expect(main(page).getByRole("heading", { name: "失败案例" })).toBeVisible();
    await expect.poll(async () => {
      const cases = await (await env.get(page, "/api/improve/cases")).json() as FailureCaseList;
      return cases.items.some((c) => c.question === "昨天的流水");
    }).toBe(true);
    const cases = await (await env.get(page, "/api/improve/cases")).json() as FailureCaseList;
    const item = cases.items.find((c) => c.question === "昨天的流水")!;
    await page.getByRole("table", { name: "失败案例" }).getByRole("link", { name: "昨天的流水" }).click();
    await page.getByRole("radio", { name: "缺同义词" }).check();
    await page.getByRole("button", { name: "确认并起草变更" }).click();
    await expect(page.getByRole("region", { name: "变更草稿" })).toBeVisible({ timeout: 30000 });

    const drafts = await (await env.get(page, `/api/improve/drafts?case_id=${item.caseId}`)).json() as ChangeDraftList;
    const draft = drafts.items[0];
    expect(draft.status).toBe("pending");
    await page.getByRole("link", { name: draft.title }).click();
    await expect(main(page).getByRole("heading", { name: draft.title })).toBeVisible();
    await expect(page.getByRole("group", { name: "变更后" })).toContainText("GMV");
    if (info.project.name === "desktop") await page.screenshot({ path: "e2e-screenshots/improve-draft.png", fullPage: true });

    await page.getByRole("button", { name: "批准", exact: true }).click();
    await page.getByRole("button", { name: "确认批准并创建 PR" }).click();
    await expect(page).toHaveURL(/\/improve\/releases\//);
    await expect(page.getByTestId("status")).toHaveText("已合并", { timeout: 120000 });

    await env.login(page, "hq");
    const again = await ask(page, "昨天的流水");
    await expect(again).toHaveAttribute("data-kind", "answer");

    await env.login(page, "admin");
    const releases = await (await env.get(page, "/api/improve/releases")).json() as ReleaseList;
    const live = releases.items.find((r) => r.kind === "change" && r.status === "merged")!;
    await env.goto(page, "/improve/history");
    await page.getByRole("button", { name: `回滚 ${live.commit}` }).click();
    await page.getByRole("button", { name: "创建回滚" }).click();
    await expect(page.getByTestId("status")).toHaveText("已合并", { timeout: 120000 });

    await env.login(page, "hq");
    const after = await ask(page, "昨天的流水");
    await expect(after).toHaveAttribute("data-kind", "rejected");
  });
});
