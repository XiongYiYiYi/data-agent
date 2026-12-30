interface Searchable {
  name: string;
  description: string;
  aliases: string[];
}

// 统一全半角和大小写，去掉空白，与后端召回的写法一致。
const normalize = (text: string) => text.normalize("NFKC").toLowerCase().replace(/\s+/g, "");

/** 按名称、定义和同义词搜索指标。 */
export function searchMetrics<T extends Searchable>(metrics: T[], keyword: string): T[] {
  const k = normalize(keyword);
  if (!k) return metrics;
  return metrics.filter((m) => [m.name, m.description, ...m.aliases].some((s) => normalize(s).includes(k)));
}
