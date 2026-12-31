import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChartNoAxesCombined, Lock, UserRound } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { fetchIdentities, fetchMe, LoginError, loginAdmin, logout, selectIdentity } from "../../api/client";
import { fetchDemoCases } from "../../api/demo";
import type { IdentityResponse } from "../../api/generated";

export function LoginPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const accounts = useQuery({ queryKey: ["identities"], queryFn: fetchIdentities });
  const me = useQuery({ queryKey: ["me"], queryFn: fetchMe, retry: false });
  const cases = useQuery({ queryKey: ["demo-cases"], queryFn: fetchDemoCases });

  const action = useMutation({
    mutationFn: (run: () => Promise<IdentityResponse | null>) => run(),
    onSuccess: (identity) => {
      // 换账号后丢弃上一个账号的缓存。
      queryClient.removeQueries({ predicate: (q) => !["me", "identities"].includes(String(q.queryKey[0])) });
      queryClient.setQueryData(["me"], identity);
      setPassword("");
      if (identity) void navigate("/ask");
    },
  });

  const current = me.data;
  const error = action.error
    ? action.error instanceof LoginError
      ? action.error.message
      : "操作没有成功，请稍后重试。"
    : accounts.isError || me.isError
      ? "无法连接服务，请稍后重试。"
      : null;

  return (
    <main className="flex min-h-dvh items-center justify-center bg-zinc-50 p-4 text-zinc-900">
      <div className="w-full max-w-md space-y-6 rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm sm:p-8">
        <div>
          <div className="mb-4 inline-flex rounded-xl bg-blue-600 p-2.5 text-white">
            <ChartNoAxesCombined size={22} aria-hidden />
          </div>
          <h1 className="text-xl font-semibold">经营分析 Agent</h1>
          <p className="mt-1 text-sm text-zinc-500">选择一个演示账号进入，所有数据均为模拟生成。</p>
        </div>

        {current && (
          <section aria-label="当前账号" className="space-y-3 rounded-lg bg-blue-50 p-4 text-sm">
            <p>
              已登录：<span className="font-medium">{current.displayName}</span>
            </p>
            <p className="text-zinc-600">数据范围：{current.scopeLabel}</p>
            <div className="flex flex-wrap gap-2">
              <Link to="/ask" className="rounded-lg bg-blue-600 px-3 py-1.5 text-white">
                进入工作台
              </Link>
              <Link to="/" className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5">
                进入验证页
              </Link>
              <button
                type="button"
                disabled={action.isPending}
                onClick={() => action.mutate(async () => (await logout(), null))}
                className="rounded-lg border border-zinc-300 bg-white px-3 py-1.5 disabled:opacity-50"
              >
                退出登录
              </button>
            </div>
          </section>
        )}

        <section aria-label="演示账号" className="space-y-2">
          {(accounts.data ?? []).map((account) => (
            <button
              key={account.id}
              type="button"
              disabled={action.isPending}
              aria-pressed={(current?.demoAccount ?? current?.id) === account.id}
              onClick={() => action.mutate(() => selectIdentity(account.id))}
              className="flex w-full items-center gap-3 rounded-lg border border-zinc-200 px-3 py-2.5 text-left text-sm hover:border-blue-400 hover:bg-blue-50 disabled:opacity-50 aria-pressed:border-blue-500 aria-pressed:bg-blue-50"
            >
              <UserRound size={16} className="shrink-0 text-zinc-400" aria-hidden />
              <span className="font-medium">{account.displayName}</span>
              <span className="ml-auto text-xs text-zinc-500">{account.scopeLabel}</span>
            </button>
          ))}
        </section>

        <form
          aria-label="管理员登录"
          className="space-y-2 border-t border-zinc-100 pt-5"
          onSubmit={(event) => {
            event.preventDefault();
            action.mutate(() => loginAdmin(password));
          }}
        >
          <label htmlFor="admin-password" className="flex items-center gap-1.5 text-sm font-medium">
            <Lock size={14} aria-hidden />
            管理员登录
          </label>
          <div className="flex gap-2">
            <input
              id="admin-password"
              type="password"
              autoComplete="current-password"
              required
              maxLength={256}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="管理员密码"
              className="min-w-0 flex-1 rounded-lg border border-zinc-300 px-3 py-2 text-sm"
            />
            <button
              type="submit"
              disabled={action.isPending}
              className="rounded-lg bg-zinc-900 px-4 text-sm text-white disabled:opacity-50"
            >
              登录
            </button>
          </div>
        </form>

        <section aria-label="预置案例" className="space-y-2 border-t border-zinc-100 pt-5">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-medium">预置案例</h2>
            <Link to="/cases" className="text-xs text-blue-700 underline">
              查看全部
            </Link>
          </div>
          <p className="text-xs text-zinc-500">无需登录即可查看完整问答结果。数字来自模拟数据查询。</p>
          {(cases.data?.items ?? []).slice(0, 3).map((item) => (
            <Link
              key={item.id}
              to={`/cases/${encodeURIComponent(item.id)}`}
              className="block rounded-lg border border-zinc-200 px-3 py-2 text-sm hover:border-blue-400 hover:bg-blue-50"
            >
              {item.title}
            </Link>
          ))}
        </section>

        {error && (
          <p role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-700">
            {error}
          </p>
        )}
      </div>
    </main>
  );
}
