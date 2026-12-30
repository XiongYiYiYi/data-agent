import { spawn, type ChildProcess } from "node:child_process";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";

import { expect, type Page } from "@playwright/test";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));

/** 独立的后端和数据库，带完整模拟数据、自动巡检和临时管理员密码。 */
export class Isolated {
  url = "";
  private child?: ChildProcess;
  private password = randomUUID();

  async start() {
    const child = spawn("uv", ["run", "python", "scripts/e2e_server.py"], {
      cwd: ROOT,
      env: { ...process.env, E2E_ADMIN_PASSWORD: this.password },
      stdio: ["pipe", "pipe", "inherit"],
    });
    this.child = child;
    this.url = await new Promise<string>((resolve, reject) => {
      let out = "";
      child.stdout!.on("data", (chunk) => {
        out += chunk;
        const found = /READY (\S+)\n/.exec(out);
        if (found) resolve(found[1]);
      });
      child.on("exit", (code) => reject(new Error(`独立环境启动失败：${code}`)));
    });
  }

  async stop() {
    const child = this.child;
    if (!child || child.exitCode !== null) return;
    const done = new Promise((resolve) => child.on("exit", resolve));
    child.stdin!.end();
    await done;
  }

  async login(page: Page, id = "hq") {
    const response = id === "admin"
      ? await page.request.post(`${this.url}/api/auth/admin`, { data: { password: this.password } })
      : await page.request.post(`${this.url}/api/auth/demo`, { data: { identity_id: id } });
    expect(response.ok()).toBe(true);
  }

  async get(page: Page, path: string) {
    return page.request.get(`${this.url}${path}`);
  }

  goto(page: Page, path: string) {
    return page.goto(`${this.url}${path}`);
  }
}
