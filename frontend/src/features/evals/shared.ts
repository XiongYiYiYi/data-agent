import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

export const select = "max-w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm";

export function useRelogin(data: unknown) {
  const client = useQueryClient();
  useEffect(() => {
    // 登录失效时重新读取身份，由外层跳到登录页。
    if (data === null) void client.invalidateQueries({ queryKey: ["me"] });
  }, [client, data]);
}
