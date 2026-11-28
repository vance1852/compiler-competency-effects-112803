"""词法分析：把课程源文本切分为带行号的记号。

课程由教师在本地编写，记号种类保持精简：
- 关键字与标识符用同一规则取词，由语法层按位置区分；
- 换行不作为记号，简单语句自带终止边界，分号仅作可选分隔；
- ``#`` 到行尾为注释。
"""

from dataclasses import dataclass

SYMBOL_TOKENS = {"(", ")", "{", "}", ",", ":", ";", "="}
COMPARATORS = (">=", "<=", "==", ">", "<")


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    line: int
    col: int


class LexError(Exception):
    """词法错误，携带行号便于教师定位。"""

    def __init__(self, message, line, col):
        super().__init__(f"第 {line} 行第 {col} 列：{message}")
        self.line = line
        self.col = col


def _is_ident_start(ch):
    return ch == "_" or ch.isalpha()


def _is_ident_part(ch):
    return ch == "_" or ch.isalnum()


def tokenize(text):
    """返回记号列表，末尾追加一个 EOF 记号。"""
    tokens = []
    i = 0
    line = 1
    col = 1
    n = len(text)

    def advance(count=1):
        nonlocal i, line, col
        for _ in range(count):
            if i < n and text[i] == "\n":
                line_n = line + 1
                col_n = 1
            else:
                line_n = line
                col_n = col + 1
            i += 1
            line, col = line_n, col_n

    while i < n:
        ch = text[i]
        if ch in " \t\r":
            advance()
            continue
        if ch == "\n":
            advance()
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                advance()
            continue
        if ch.isdigit():
            start = col
            digits = []
            while i < n and text[i].isdigit():
                digits.append(text[i])
                advance()
            tokens.append(Token("NUMBER", "".join(digits), line, start))
            continue
        two = text[i:i + 2]
        if two in COMPARATORS:
            tokens.append(Token("CMP", two, line, col))
            advance(2)
            continue
        if ch in SYMBOL_TOKENS:
            tokens.append(Token(ch, ch, line, col))
            advance()
            continue
        if _is_ident_start(ch):
            start = col
            parts = []
            while i < n and _is_ident_part(text[i]):
                parts.append(text[i])
                advance()
            tokens.append(Token("IDENT", "".join(parts), line, start))
            continue
        raise LexError(f"无法识别的字符 {ch!r}", line, col)

    tokens.append(Token("EOF", "", line, col))
    return tokens
