"""识别模型文字里自带的数字。"""

import re
import unicodedata
from collections.abc import Iterable

_CN = "零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟"
_UNITS = "个成倍元块单件人次名位天日周月年号点项条家款种类笔折季%"
_CN_NUMBER = re.compile(
    "|".join(
        [
            f"[{_CN}]{{2,}}",
            f"[{_CN}]+(?:多|余|几|来)?[{_UNITS}]",
            f"第[{_CN}]",
            f"[{_CN}]*[十百千万亿]",
            f"(?:为|是|达|约|近|超|共|仅|占)[{_CN}]",
            "百分之|千分之|半数|过半|一半|个半|减半|折半|对半|半成|腰斩|翻番|翻一|翻了|翻几|[几数多]番"
            "|[翻增减成几数好多]倍|倍增|几成|数成|[单双]位数",
            r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
            r"|\w+teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?"
            r"|thousands?|millions?|billions?|dozens?|half|halved|twice|thrice|doubl(?:e|ed|ing)"
            r"|tripl(?:e|ed|ing)|quadrupl\w+|percent\w*)\b",
        ]
    ),
    re.I,
)
# 含“一”但不是数量的常见说法。
_PLAIN = re.compile(
    "进一步|统一|唯一|一致|一样|一定|一些|一下|一直|一起|一般|一旦|一切|同一|逐一|之一|单一"
    "|一体化|一方面|另一方面|万一|十分(?!之)|千万别|千万不|千万要|千万记|零售|零件"
    "|这一|那一|哪一|每一|任一|某一|同一|另一|下一|上一|前一|后一"
    "|一个(?!半)|一种|一项|一类|一条|一款|一句|一次|一段|一边|一是|二是|一点|一些|一部分|一方面"
)


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def strip_known(text: str, known: Iterable[str]) -> str:
    """去掉可以原样出现的名称，例如带编号的商品名。"""

    for word in sorted({w for w in known if w}, key=len, reverse=True):
        text = text.replace(word, "□")
    return text


def has_number(text: str) -> bool:
    """是否含有阿拉伯数字、其他数字字符或中文数量。"""

    # 先查原文，带圈数字等在规范化后可能变形。
    if any(ch.isnumeric() and not "\u4e00" <= ch <= "\u9fff" for ch in text):
        return True
    cleaned = _PLAIN.sub("□", _normalize(text))
    if _CN_NUMBER.search(cleaned):
        return True
    # 单独出现的中文数字也视为数量，“一”只在上面的数量用法里拦截。
    return any(ch.isnumeric() and ch != "一" for ch in cleaned)
