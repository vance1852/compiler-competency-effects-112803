"""抽象语法树节点。

所有节点携带源文本行号，诊断信息可直接指回教师写的那一行。
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Node:
    line: int


@dataclass(frozen=True)
class ResourceDecl(Node):
    name: str
    kind: str  # shared | borrowable | affine


@dataclass(frozen=True)
class LessonDecl(Node):
    name: str
    params: tuple
    body: tuple


@dataclass(frozen=True)
class Borrow(Node):
    name: str
    scoped: bool


@dataclass(frozen=True)
class ReturnStmt(Node):
    name: str


@dataclass(frozen=True)
class Observe(Node):
    name: str


@dataclass(frozen=True)
class Copy(Node):
    name: str


@dataclass(frozen=True)
class Consume(Node):
    name: str
    assessment: str


@dataclass(frozen=True)
class Call(Node):
    lesson: str
    args: tuple


@dataclass(frozen=True)
class If(Node):
    score: str | None
    op: str | None
    value: int | None
    then_body: tuple
    else_body: tuple | None


@dataclass(frozen=True)
class Award(Node):
    skill: str
    requires: tuple


@dataclass(frozen=True)
class Transfer(Node):
    lesson: str
    target: str


@dataclass(frozen=True)
class Program:
    resources: tuple = ()
    lessons: tuple = ()
    body: tuple = ()
