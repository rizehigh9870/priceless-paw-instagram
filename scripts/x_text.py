"""
X 用の短い文を作る。

X は無料アカウントだと 280 までで、日本語や絵文字は 1 文字を 2 と数える。
caption.txt はそれより長いので、見出しから段落ごとに入るところまでを使う。
URL は入れない（URL 付きの投稿は料金が約 13 倍になるため）。
"""

import re
import unicodedata

LIMIT = 280
CTA = "詳しくはプロフィールのリンクから🔍"

# X の数え方で「1」になる範囲。それ以外は「2」。
# 絵文字の組み合わせは実際より多く数えることがあるが、上限を超えない側にずれる。
_LIGHT_RANGES = ((0x0000, 0x10FF), (0x2000, 0x200D), (0x2010, 0x201F), (0x2032, 0x2037))
_URL = re.compile(r"https?://\S+")
_HASHTAG = re.compile(r"[#＃][^\s#＃]+")
_SEPARATOR = re.compile(r"^[━┈─\-=＝]{5,}")


def weight(text: str) -> int:
    total = 0
    for char in unicodedata.normalize("NFC", text):
        code = ord(char)
        total += 1 if any(lo <= code <= hi for lo, hi in _LIGHT_RANGES) else 2
    return total


def remove_urls(text: str) -> str:
    lines = []
    for line in text.splitlines():
        cleaned = _URL.sub("", line).rstrip()
        # URL だけの行は、行ごと落とす
        if cleaned or not _URL.search(line):
            lines.append(cleaned)
    return "\n".join(lines).strip()


def _truncate(text: str, limit: int) -> str:
    if weight(text) <= limit:
        return text
    while text and weight(text + "…") > limit:
        text = text[:-1]
    return text + "…"


def _paragraphs(caption: str) -> list[str]:
    """区切り線より上の本文を段落に分ける。ハッシュタグだけの行は除く"""
    paragraphs, current = [], []
    for line in remove_urls(caption).splitlines():
        line = line.strip()
        if _SEPARATOR.match(line):
            break
        if line and not _HASHTAG.sub("", line).strip():
            continue
        if line:
            current.append(line)
        elif current:
            paragraphs.append("\n".join(current))
            current = []
    if current:
        paragraphs.append("\n".join(current))
    return paragraphs


def shorten(caption: str) -> str:
    """長いキャプションから X 用の文を作る"""
    tags = " ".join(list(dict.fromkeys(_HASHTAG.findall(caption)))[:3])
    footer = "\n\n".join(part for part in (CTA, tags) if part)
    room = LIMIT - weight("\n\n" + footer)

    body = ""
    for paragraph in _paragraphs(caption):
        candidate = f"{body}\n\n{paragraph}" if body else paragraph
        if weight(candidate) > room:
            # 見出しすら入らないときだけ、途中で切る
            body = body or _truncate(paragraph, room)
            break
        body = candidate

    return f"{body}\n\n{footer}" if body else footer


def build_text(caption: str | None, x_caption: str | None) -> str:
    """x_caption.txt があれば優先し、上限を超える場合だけ短くする"""
    if x_caption:
        text = remove_urls(x_caption)
        if text:
            return text if weight(text) <= LIMIT else shorten(text)
    return shorten(caption or "")
