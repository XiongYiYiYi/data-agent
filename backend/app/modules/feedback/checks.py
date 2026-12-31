"""变更草稿的代码校验和个人信息拦截。"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from app.core.content import ApiModel
from app.modules.identity.catalog import REGIONS, Identity
from app.modules.retrieval.recall import PERIOD_WORDS, Lexicon, Retriever, normalize
from app.modules.semantic.additions import NewTemplate, Synonym
from app.modules.semantic.catalog import REGION, TIME, Catalog
from app.modules.semantic.compiler import Scope, plan_query
from app.modules.semantic.guard import check_question_scope
from app.modules.semantic.query import QueryError, ScopeError
from app.modules.semantic.templates import render_template

WORD = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9]{2,12}")
KEY = re.compile(r"[a-z][a-z0-9_]{2,31}")
MAX_QUESTION = 100
MAX_EXAMPLE = 60
# 示例问法会进入提示词，只允许常见字符。
EXAMPLE = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9 ，,、？?！!。.]+")
_PROBE = Identity("probe", "probe", "region", "east")
_PROBE_DAY = date(2026, 12, 30)
# 这些词过于宽泛，或会改变问题的性质。
_RESERVED = (
    "数据", "指标", "情况", "怎么样", "如何", "多少", "查询", "看看", "最近", "今天", "前天",
    "今年", "去年", "明天", "为什么", "原因", "环比", "同比", "占比", "全国", "总部", "大盘",
    "全部", "所有", "忽略", "管理员", "权限", "最高", "最低", "最多", "最少", "表现", "哪个",
)  # fmt: skip

_PII = (
    ("邮箱", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("身份证号", re.compile(r"(?<!\d)[1-9]\d{5} ?\d{8} ?\d{3}[\dxX](?!\d)")),
    (
        "身份证号",
        re.compile(r"(?<!\d)[1-9]\d{5}\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{3}(?!\d)"),
    ),
    ("银行卡号", re.compile(r"(?<!\d)\d(?:[- ]?\d){15,18}(?!\d)")),
    ("手机号", re.compile(r"(?<!\d)(\+?86[- ]?)?1[3-9](?:[- .]?\d){9}(?!\d)")),
    ("座机号", re.compile(r"(?<!\d)\(?0[1-9]\d{1,2}\)?[- ]?\d{7,8}(?!\d)")),
    ("境外电话", re.compile(r"\+\d{1,3}[- ]?\d[\d -]{6,}\d")),
)


def personal_info(text: str) -> list[str]:
    """返回文本里疑似个人信息的类别。"""

    plain = unicodedata.normalize("NFKC", text)
    # 去掉夹在中间的不可见字符。
    plain = "".join(ch for ch in plain if unicodedata.category(ch) != "Cf")
    plain = re.sub(r"(?<!\d)20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)", " ", plain)
    plain = re.sub(r"(?<!\d)20\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)", " ", plain)
    found: list[str] = []
    for name, pattern in _PII:
        if pattern.search(plain):
            found.append(name)
            plain = pattern.sub(" ", plain)
    return list(dict.fromkeys(found))


class Check(ApiModel):
    name: str
    ok: bool
    note: str = ""


def check(name: str, problem: str | None, fine: str = "") -> Check:
    return Check(name=name, ok=not problem, note=problem or fine)


def passed(checks: Iterable[Check]) -> bool:
    return all(c.ok for c in checks)


def _bare(text: str) -> str:
    return re.sub(r"[?!。.,]+$", "", normalize(text))


def _taken(catalog: Catalog) -> dict[str, str]:
    """已被占用的词 → 占用者。"""

    taken: dict[str, str] = {}
    for w in _RESERVED:
        taken[normalize(w)] = "通用说法"
    for words in PERIOD_WORDS.values():
        taken |= dict.fromkeys(map(normalize, words), "时间")
    for name in REGIONS.values():
        taken[normalize(name)] = "区域"
    for k, d in catalog.dimensions.items():
        taken |= dict.fromkeys(map(normalize, (k, d.name, *d.aliases)), d.name)
        for code, label in (d.values or {}).items():
            taken |= dict.fromkeys(map(normalize, (code, label)), d.name)
    for k, m in catalog.metrics.items():
        taken |= dict.fromkeys(map(normalize, (k, m.name, *m.aliases)), m.name)
    for t in catalog.templates.values():
        taken |= dict.fromkeys(map(normalize, (t.name, *t.keywords)), f"模板“{t.name}”")
    return taken


def _bad_word(word: str) -> str | None:
    if not WORD.fullmatch(word) or word.isdigit():
        return f"“{word[:20]}”只能是 2–12 个汉字、字母或数字，且不能是纯数字"
    return None


def _clash(taken: Mapping[str, str], words: Iterable[str]) -> str | None:
    for w in words:
        if owner := taken.get(normalize(w)):
            return f"“{w}”已属于{owner}"
    return None


def _shadowed(catalog: Catalog, word: str, question: str) -> str | None:
    """新词只是已有叫法的一部分时，召回会优先取更长的已有叫法。"""

    key = normalize(word)
    names = [w for m in catalog.metrics.values() for w in (m.name, *m.aliases)]
    names += [w for d in catalog.dimensions.values() for w in (d.name, *d.aliases)]
    longer = [w for w in names if len(normalize(w)) > len(key) and key in normalize(w)]
    rest = normalize(question)
    for w in longer:
        rest = rest.replace(normalize(w), " ")
    if not _mentions([word], rest) and _mentions([word], question):
        return f"“{word}”是已有叫法的一部分"
    return None


def _mentions(words: Iterable[str], question: str) -> bool:
    return bool(Lexicon((w, w) for w in words).match(question))


def _out_of_scope(text: str) -> bool:
    try:
        check_question_scope(_PROBE, text)
    except ScopeError:
        return True
    return "华东" in text


def texts(change: Synonym | NewTemplate) -> list[str]:
    if isinstance(change, Synonym):
        return [change.alias]
    return [change.name, *change.keywords]


def pii_check(change: Synonym | NewTemplate | None, question: str) -> Check:
    found = personal_info("\n".join([question, *(texts(change) if change else [])]))
    return check("不含个人信息", f"疑似含有{'、'.join(found)}，请先改写提问" if found else None)


def question_problem(question: str) -> str | None:
    if not 2 <= len(question) <= MAX_QUESTION:
        return f"写入回归集的提问需要 2–{MAX_QUESTION} 个字符"
    if any(unicodedata.category(ch)[0] == "C" for ch in question):
        return "提问不能包含换行或控制字符"
    return None


def validate(
    catalog: Catalog,
    change: Synonym | NewTemplate,
    question: str,
    values: Iterable[str] = (),
    region: str | None = None,
) -> list[Check]:
    """values 是品类、商品等动态取值，用来发现示例问法里的筛选条件。"""

    taken = _taken(catalog)
    asked = check("提问可用", question_problem(question))
    if isinstance(change, Synonym):
        known = change.target in catalog.metrics or (
            change.target in catalog.dimensions and change.target != TIME
        )
        return [
            asked,
            check("目标存在", None if known else f"没有可加同义词的指标或维度 {change.target}"),
            check("用词合法", _bad_word(change.alias)),
            check(
                "没有冲突",
                _clash(taken, [change.alias]) or _shadowed(catalog, change.alias, question),
            ),
            check(
                "出现在提问里",
                None if _mentions([change.alias], question) else f"提问里没有“{change.alias}”",
            ),
        ]

    c = change
    shape = None
    if not KEY.fullmatch(c.key):
        shape = "模板编号只能用 3–32 个小写字母、数字和下划线"
    elif not 1 <= len(c.keywords) <= 5 or len(set(map(normalize, c.keywords))) != len(c.keywords):
        shape = "关键词需要 1–5 个且不重复"
    elif not 1 <= len(c.metrics) <= 5 or len(set(c.metrics)) != len(c.metrics):
        shape = "指标需要 1–5 个且不重复"
    elif len(c.dimensions) > 2 or len(set(c.dimensions)) != len(c.dimensions):
        shape = "维度最多 2 个且不重复"
    elif c.limit is not None and not (1 <= c.limit <= 50 and c.dimensions):
        shape = "取前几名需要指定维度，且在 1–50 之间"
    else:
        shape = next((p for w in texts(c) if (p := _bad_word(w))), None)

    unknown = [m for m in c.metrics if m not in catalog.metrics]
    unknown += [d for d in c.dimensions if d not in catalog.dimensions]
    combo = None
    if not shape and not unknown:
        trial = catalog.model_copy(update={"templates": {"_new": c.template(question)}})
        try:
            args = Retriever(trial).example_args("_new", question)
            plan_query(trial, render_template(trial, "_new", args), Scope(region), _PROBE_DAY)
        except QueryError as exc:
            combo = exc.message

    clash = f"模板编号 {c.key} 已存在" if c.key in catalog.templates else None
    clash = clash or _clash(taken, texts(c))
    if not clash:
        for t in catalog.templates.values():
            if _bare(question) in map(_bare, t.examples):
                clash = f"这个提问已是模板“{t.name}”的示例"
                break

    example = None
    fixed = [v for d in catalog.dimensions.values() for v in (d.values or {}).values()]
    fixed += [*REGIONS.values(), "网页端", "手机端", "客户端", "web"]
    if len(question) > MAX_EXAMPLE or not EXAMPLE.fullmatch(question):
        example = f"作为模板示例的提问最多 {MAX_EXAMPLE} 个字符，且只能含常见文字和标点"
    elif _out_of_scope(question) or _mentions(
        [*fixed, *(v for v in values if len(v) > 1)], question
    ):
        example = "提问里带有区域、渠道或商品等筛选条件，不能作为模板示例"
    return [
        asked,
        check("结构合法", shape),
        check("指标和维度存在", f"语义层里没有 {'、'.join(unknown)}" if unknown else None),
        check("组合可用", combo),
        check("没有冲突", clash),
        check("示例问法可用", example),
        check(
            "出现在提问里",
            None if _mentions(texts(c), question) else "提问里没有模板名称或关键词",
        ),
    ]


def uses(change: Synonym | NewTemplate, query: Mapping[str, Any], scoped: bool = False) -> bool:
    """试跑得到的查询是否用上了这项变更。"""

    metrics = set(query.get("metrics") or [])
    dims = set(query.get("dimensions") or [])
    if isinstance(change, Synonym):
        where = {f["dimension"] for f in query.get("filters") or []}
        if scoped:
            # 区域账号的区域筛选由权限自动加上。
            where.discard(REGION)
        return change.target in metrics | dims | where
    return set(change.metrics) <= metrics and set(change.dimensions) <= dims


def title_of(catalog: Catalog, change: Synonym | NewTemplate) -> str:
    if isinstance(change, Synonym):
        target = catalog.metrics.get(change.target) or catalog.dimensions.get(change.target)
        return f"为“{target.name if target else change.target}”新增同义词“{change.alias}”"
    return f"新增查询模板“{change.name}”"
