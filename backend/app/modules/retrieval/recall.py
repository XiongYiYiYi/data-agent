"""同义词词典的最长匹配召回。词典来自语义层定义。"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.modules.semantic.catalog import TIME, Catalog, Template

PERIOD_WORDS = {
    "yesterday": ("昨天", "昨日"),
    "last_7_days": ("最近7天", "近7天", "过去7天", "最近七天", "近七天", "最近一周", "近一周"),
    "last_30_days": ("最近30天", "近30天", "过去30天", "最近三十天", "近三十天"),
    "this_week": ("本周", "这周"),
    "last_week": ("上周", "上一周"),
    "this_month": ("本月", "这个月"),
    "last_month": ("上月", "上个月"),
}
MAX_TEMPLATES = 3


def normalize(text: str) -> str:
    """统一全半角和大小写，去掉空白。"""

    return "".join(unicodedata.normalize("NFKC", text).lower().split())


def _bare(text: str) -> str:
    return re.sub(r"[?!。.,]+$", "", normalize(text))


def _ascii_word(ch: str) -> bool:
    return ch.isascii() and ch.isalnum()


class Lexicon:
    """从左到右扫描，每个位置取最长的词。一个词可以对应多个目标。"""

    def __init__(self, entries: Iterable[tuple[str, str]]) -> None:
        self._words: dict[str, list[str]] = {}
        for word, target in entries:
            key = normalize(word)
            if key:
                targets = self._words.setdefault(key, [])
                if target not in targets:
                    targets.append(target)
        self._longest = max(map(len, self._words), default=0)

    def match(self, text: str) -> list[str]:
        # 只保留英文和数字之间的空白作为分隔，避免把相邻的词粘在一起。
        source = unicodedata.normalize("NFKC", text).lower()
        source = re.sub(r"(?<![a-z0-9])\s+|\s+(?![a-z0-9])", "", source)
        found: list[str] = []
        i = 0
        while i < len(source):
            for size in range(min(self._longest, len(source) - i), 0, -1):
                word = source[i : i + size]
                if word in self._words and self._bounded(source, i, word):
                    found += [t for t in self._words[word] if t not in found]
                    i += size
                    break
            else:
                i += 1
        return found

    @staticmethod
    def _bounded(source: str, start: int, word: str) -> bool:
        end = start + len(word)
        if _ascii_word(word[0]) and start and _ascii_word(source[start - 1]):
            return False
        return not (_ascii_word(word[-1]) and end < len(source) and _ascii_word(source[end]))


@dataclass(frozen=True)
class TemplateHit:
    key: str
    args: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Recall:
    metrics: list[str]
    templates: list[str]
    direct: TemplateHit | None = None
    # 命中的增量配置：同义词 → 目标，以及命中关键词的新增模板。
    added_words: dict[str, str] = field(default_factory=dict)
    added_templates: list[TemplateHit] = field(default_factory=list)


class Retriever:
    def __init__(self, catalog: Catalog) -> None:
        self._catalog = catalog
        self._metrics = Lexicon(
            (w, k) for k, m in catalog.metrics.items() for w in (k, m.name, *m.aliases)
        )
        self._dimensions = Lexicon(
            (w, k)
            for k, d in catalog.dimensions.items()
            if k != TIME
            for w in (k, d.name, *d.aliases)
            if len(w) > 1
        )
        self._periods = Lexicon((w, k) for k, words in PERIOD_WORDS.items() for w in words)
        self._keywords = Lexicon(
            (w, k) for k, t in catalog.templates.items() for w in (t.name, *t.keywords)
        )
        self._added_words = Lexicon((w, normalize(w)) for w in catalog.added_words)
        self._word_of = {normalize(w): w for w in catalog.added_words}
        self._added_keys = Lexicon(
            (w, k)
            for k in catalog.added_templates
            for w in (catalog.templates[k].name, *catalog.templates[k].keywords)
        )
        self._examples = {
            _bare(e): TemplateHit(k, self.example_args(k, e))
            for k, t in catalog.templates.items()
            for e in t.examples
        }

    def example_args(self, key: str, example: str) -> dict[str, str]:
        """从触发问法里取出模板参数，取不到的用默认值。"""

        found = {
            "metric": self._metrics.match(example),
            "dimension": self._dimensions.match(example),
            "period": self._periods.match(example),
        }
        return {
            name: found[param.type][0]
            for name, param in self._catalog.templates[key].params.items()
            if found[param.type]
        }

    def _score(self, key: str, template: Template, text: str, hits: list[str], metrics: list[str]):
        score = 3 * hits.count(key)
        grams = {text[i : i + 2] for i in range(len(text) - 1)}
        overlap = max(
            (sum(g in _bare(e) for g in grams) / max(len(grams), 1) for e in template.examples),
            default=0,
        )
        score += 2 * overlap
        fixed = template.query.get("metrics", [])
        if score and any(m in fixed for m in metrics):
            score += 0.5
        return score

    def recall(self, question: str) -> Recall:
        metrics = self._metrics.match(question)
        hits = self._keywords.match(question)
        text = _bare(question)
        scored = [
            (self._score(k, t, text, hits, metrics), k) for k, t in self._catalog.templates.items()
        ]
        scored.sort(key=lambda item: -item[0])
        templates = [k for s, k in scored if s >= 0.5][:MAX_TEMPLATES]
        words = {
            self._word_of[w]: self._catalog.added_words[self._word_of[w]]
            for w in self._added_words.match(question)
        }
        added = [
            TemplateHit(k, self.example_args(k, question)) for k in self._added_keys.match(question)
        ]
        return Recall(metrics, templates, self._examples.get(text), words, added)
