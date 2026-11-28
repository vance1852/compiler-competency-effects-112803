"""递归下降解析器：记号流 -> 抽象语法树。

简单语句按关键字决定取词数量，分号为可选分隔；
嵌套课段和条件分支使用花括号块，便于表达作用域。
"""

from .ast_nodes import (
    Award,
    Borrow,
    Call,
    Consume,
    Copy,
    If,
    LessonDecl,
    Observe,
    Program,
    ResourceDecl,
    ReturnStmt,
    Transfer,
)
from .lexer import tokenize

RESOURCE_KINDS = {"shared", "borrowable", "affine"}
RESERVED_WORDS = {
    "resource", "lesson", "borrow", "return", "observe", "copy", "consume",
    "in", "call", "if", "then", "else", "award", "requires", "transfer",
    "scope", "assisted",
}
SIMPLE_STARTERS = {"borrow", "return", "observe", "copy", "consume", "call", "if"}
TOP_STARTERS = SIMPLE_STARTERS | {"resource", "lesson", "award", "transfer"}


class ParseError(Exception):
    """语法错误，信息中带行号。"""

    def __init__(self, message, token=None):
        where = f"第 {token.line} 行：" if token is not None else ""
        super().__init__(where + message)
        self.token = token


class Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    @property
    def cur(self):
        return self.tokens[self.pos]

    def eat(self, kind=None, value=None):
        tok = self.cur
        if kind is not None and tok.kind != kind:
            raise ParseError(f"期望 {kind}，实际得到 {tok.value!r}", tok)
        if value is not None and tok.value != value:
            raise ParseError(f"期望关键字 {value!r}，实际得到 {tok.value!r}", tok)
        self.pos += 1
        return tok

    def ident(self, what="名称"):
        tok = self.eat("IDENT")
        if tok.value in RESERVED_WORDS:
            raise ParseError(f"期望{what}，实际得到关键字 {tok.value!r}", tok)
        return tok.value, tok

    def skip_semicolon(self):
        while self.cur.kind == ";":
            self.pos += 1

    def parse_program(self):
        resources = []
        lessons = []
        body = []
        while self.cur.kind != "EOF":
            self.skip_semicolon()
            if self.cur.kind == "EOF":
                break
            tok = self.cur
            if tok.kind != "IDENT" or tok.value not in TOP_STARTERS:
                raise ParseError(
                    f"期望 resource/lesson/award/transfer 或语句开头，实际得到 {tok.value!r}",
                    tok,
                )
            if tok.value == "resource":
                resources.append(self.parse_resource())
            elif tok.value == "lesson":
                lessons.append(self.parse_lesson())
            elif tok.value == "award":
                body.append(self.parse_award())
            elif tok.value == "transfer":
                body.append(self.parse_transfer())
            else:
                body.append(self.parse_stmt())
            self.skip_semicolon()
        return Program(tuple(resources), tuple(lessons), tuple(body))

    def parse_resource(self):
        start = self.eat(value="resource")
        name, _ = self.ident("资源名")
        self.eat(":")
        kind_tok = self.eat("IDENT")
        if kind_tok.value not in RESOURCE_KINDS:
            raise ParseError(
                f"资源类型必须是 shared/borrowable/affine，实际为 {kind_tok.value!r}",
                kind_tok,
            )
        return ResourceDecl(start.line, name, kind_tok.value)

    def parse_lesson(self):
        start = self.eat(value="lesson")
        name, _ = self.ident("课段名")
        self.eat("(")
        params = []
        if self.cur.kind != ")":
            while True:
                param, _ = self.ident("参数名")
                params.append(param)
                if self.cur.kind == ",":
                    self.pos += 1
                    continue
                break
        self.eat(")")
        block = self.parse_block()
        return LessonDecl(start.line, name, tuple(params), block)

    def parse_block(self, then_keyword=False):
        if then_keyword:
            self.eat(value="then")
        self.eat("{")
        stmts = []
        self.skip_semicolon()
        while self.cur.kind != "}":
            if self.cur.kind == "EOF":
                raise ParseError("花括号未闭合，缺少 }", self.cur)
            stmts.append(self.parse_stmt())
            self.skip_semicolon()
        self.eat("}")
        return tuple(stmts)

    def parse_stmt(self):
        tok = self.cur
        word = tok.value
        if tok.kind != "IDENT" or word not in SIMPLE_STARTERS:
            raise ParseError(f"无法识别的语句开头 {tok.value!r}", tok)
        if word == "borrow":
            return self.parse_borrow()
        if word == "return":
            self.eat(value="return")
            name, _ = self.ident()
            return ReturnStmt(tok.line, name)
        if word == "observe":
            self.eat(value="observe")
            name, _ = self.ident()
            return Observe(tok.line, name)
        if word == "copy":
            self.eat(value="copy")
            name, _ = self.ident()
            return Copy(tok.line, name)
        if word == "consume":
            return self.parse_consume()
        if word == "call":
            return self.parse_call()
        return self.parse_if()

    def parse_borrow(self):
        start = self.eat(value="borrow")
        name, _ = self.ident()
        scoped = False
        if self.cur.kind == "IDENT" and self.cur.value == "scope":
            self.eat(value="scope")
            scoped = True
        return Borrow(start.line, name, scoped)

    def parse_consume(self):
        start = self.eat(value="consume")
        name, _ = self.ident()
        self.eat(value="in")
        assessment, _ = self.ident()
        return Consume(start.line, name, assessment)

    def parse_call(self):
        start = self.eat(value="call")
        lesson, _ = self.ident()
        self.eat("(")
        args = []
        if self.cur.kind != ")":
            while True:
                arg, _ = self.ident()
                args.append(arg)
                if self.cur.kind == ",":
                    self.pos += 1
                    continue
                break
        self.eat(")")
        return Call(start.line, lesson, tuple(args))

    def parse_if(self):
        start = self.eat(value="if")
        score = None
        op = None
        value = None
        first = self.eat("IDENT")
        if first.value == "assisted":
            score = "assisted"
        else:
            score = first.value
            cmp_tok = self.eat("CMP")
            num_tok = self.eat("NUMBER")
            op = cmp_tok.value
            value = int(num_tok.value)
        then_body = self.parse_block(then_keyword=True)
        else_body = None
        if self.cur.kind == "IDENT" and self.cur.value == "else":
            self.eat(value="else")
            else_body = self.parse_block()
        return If(start.line, score, op, value, then_body, else_body)

    def parse_award(self):
        start = self.eat(value="award")
        skill, _ = self.ident()
        self.eat(value="requires")
        requires = []
        while True:
            req, _ = self.ident()
            requires.append(req)
            if self.cur.kind == ",":
                self.pos += 1
                continue
            break
        return Award(start.line, skill, tuple(requires))

    def parse_transfer(self):
        start = self.eat(value="transfer")
        self.eat(value="lesson")
        self.eat(value="to")
        target, _ = self.ident()
        # 形如 transfer lesson to 目标班：课段名语义上就是“当前课程”，这里记录目标
        return Transfer(start.line, "lesson", target)

def parse(text):
    """便捷入口：源文本 -> Program。"""
    return Parser(tokenize(text)).parse_program()
