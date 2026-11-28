"""编译期凭据流分析。

对课程做路径敏感的符号执行，追踪每个凭据名在每条路径上的状态：
未开始、借用中、已用尽、可共享。状态带有「来源标注」，因此分支合并时
能够识别两路归还的其实不是同一项凭据。

诊断分为：
- error：非法课程（重复计用、未定义名称、退出课段仍借用等）；
- warning：合法但并非所有学生都能走通的路径（考核缺口）。
"""

from dataclasses import dataclass, field, replace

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

# 凭据的抽象状态
AVAILABLE = "available"    # 未开始，在库可借
BORROWED = "borrowed"      # 借用中，尚未归还
CONSUMED = "consumed"      # 已用尽（签认凭据计入正式考核）
SHARED = "shared"          # 参考，可反复使用

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"


@dataclass(frozen=True)
class Diagnostic:
    severity: str
    code: str
    message: str
    line: int | None = None
    branch: tuple = ()
    origin: tuple = ()


@dataclass(frozen=True)
class SourceState:
    """凭据名在某条路径上的状态及来源标注。"""

    status: str
    origins: tuple  # 描述该状态由哪些来源/分支汇聚而成


@dataclass
class Env:
    """一条分析路径上的凭据环境。"""

    states: dict
    # 考核名 -> 被消耗的凭据来源（路径溯源用）
    assessments: dict = field(default_factory=dict)
    # 已兑现的能力
    awarded: tuple = ()
    branch_trace: tuple = ()
    inside_lesson: str | None = None

    def copy(self):
        return Env(
            dict(self.states),
            dict(self.assessments),
            self.awarded,
            self.branch_trace,
            self.inside_lesson,
        )


@dataclass
class PathInfo:
    """一条终止路径的摘要，用于生成教师可读的诊断。"""

    trace: tuple
    states: dict
    assessments: dict
    awarded: tuple


@dataclass
class CompilePlan:
    """编译产物，运行期据此开课。"""

    program: Program
    resources: dict            # 名 -> 类型
    lessons: dict              # 名 -> LessonDecl
    param_kinds: dict          # 课段名 -> {参数名: 推断类型}
    diagnostics: tuple
    paths: tuple
    # 无待办、可继续共享的参考
    shareable: tuple
    valid: bool

    @property
    def errors(self):
        return [d for d in self.diagnostics if d.severity == SEVERITY_ERROR]

    @property
    def warnings(self):
        return [d for d in self.diagnostics if d.severity == SEVERITY_WARNING]


class Analyzer:
    def __init__(self, program: Program):
        self.program = program
        self.resources = {}
        self.lessons = {}
        self.diagnostics = []
        self.known_assessments = set()
        self.param_kinds = {}
        self._analyzing = set()

    # ------------------------------------------------------------------
    # 诊断工具
    # ------------------------------------------------------------------
    def error(self, code, message, line=None, env=None, origin=(), branch=None):
        self.diagnostics.append(
            Diagnostic(
                SEVERITY_ERROR,
                code,
                message,
                line,
                branch if branch is not None else (env.branch_trace if env is not None else ()),
                tuple(origin),
            )
        )

    def warning(self, code, message, line=None, env=None, origin=(), branch=None):
        self.diagnostics.append(
            Diagnostic(
                SEVERITY_WARNING,
                code,
                message,
                line,
                branch if branch is not None else (env.branch_trace if env is not None else ()),
                tuple(origin),
            )
        )

    # ------------------------------------------------------------------
    # 环境工具
    # ------------------------------------------------------------------
    @staticmethod
    def initial_env(resource_decls):
        states = {}
        for decl in resource_decls:
            states[decl.name] = SourceState(
                SHARED if decl.kind == "shared" else AVAILABLE,
                (f"声明:{decl.name}",),
            )
        return Env(states)

    def _require_name(self, name, stmt, env):
        if name in env.states:
            return True
        if name in self.resources:
            # 全局声明的资源在嵌套课段内可见，按当前状态惰性引入
            kind = self.resources[name]
            env.states[name] = SourceState(
                SHARED if kind == "shared" else AVAILABLE,
                (f"声明:{name}",),
            )
            return True
        self.error(
            "unknown-credential",
            f"凭据 {name!r} 未在 resource 中声明，也不是当前课段参数",
            stmt.line,
            env,
        )
        return False

    def do_borrow(self, stmt: Borrow, env: Env):
        if not self._require_name(stmt.name, stmt, env):
            return env
        state = env.states[stmt.name]
        kind = self._kind_of(stmt.name, env)
        if kind == "shared":
            self.error(
                "borrow-shared",
                f"参考 {stmt.name!r} 可直接复制观摩，无需借阅",
                stmt.line,
                env,
            )
            return env
        if state.status == BORROWED:
            self.error(
                "double-borrow",
                f"凭据 {stmt.name!r} 已在借用中（来源 {' / '.join(state.origins)}），不能重复借出",
                stmt.line,
                env,
                state.origins,
            )
        elif state.status == CONSUMED:
            self.error(
                "borrow-consumed",
                f"凭据 {stmt.name!r} 已用于正式考核并签认用尽，不能再次借出",
                stmt.line,
                env,
                state.origins,
            )
        env.states[stmt.name] = SourceState(
            BORROWED,
            (f"第{stmt.line}行借出",),
        )
        return env

    def do_return(self, stmt: ReturnStmt, env: Env):
        if not self._require_name(stmt.name, stmt, env):
            return env
        state = env.states[stmt.name]
        if state.status == AVAILABLE:
            self.error(
                "return-not-borrowed",
                f"凭据 {stmt.name!r} 当前未开始借用，没有可交回的实物",
                stmt.line,
                env,
            )
        elif state.status == CONSUMED:
            self.error(
                "return-consumed",
                f"凭据 {stmt.name!r} 已签认用尽，无法再交回",
                stmt.line,
                env,
                state.origins,
            )
        env.states[stmt.name] = SourceState(
            AVAILABLE,
            state.origins + (f"第{stmt.line}行交回",),
        )
        return env

    def do_consume(self, stmt: Consume, env: Env):
        if not self._require_name(stmt.name, stmt, env):
            return env
        state = env.states[stmt.name]
        kind = self._kind_of(stmt.name, env)
        if kind != "affine":
            self.error(
                "consume-non-affine",
                f"只有独立签认凭据（affine）可计入考核，{stmt.name!r} 类型为 {kind}",
                stmt.line,
                env,
            )
        if state.status == CONSUMED:
            prior = env.assessments.get(stmt.assessment)
            self.error(
                "double-assessment",
                (
                    f"凭据 {stmt.name!r} 已计入一次正式考核"
                    f"（来源 {' / '.join(state.origins)}），不能在考核 {stmt.assessment!r} 再算一次"
                ),
                stmt.line,
                env,
                state.origins,
            )
            return env
        if state.status == BORROWED:
            self.error(
                "consume-borrowed",
                f"凭据 {stmt.name!r} 仍在借用中，须先交回才能由指导教师签认",
                stmt.line,
                env,
                state.origins,
            )
        env.states[stmt.name] = SourceState(
            CONSUMED,
            state.origins + (f"第{stmt.line}行计入{stmt.assessment}",),
        )
        env.assessments[stmt.assessment] = stmt.name
        self.known_assessments.add(stmt.assessment)
        return env

    def do_observe(self, stmt: Observe, env: Env):
        if not self._require_name(stmt.name, stmt, env):
            return env
        state = env.states[stmt.name]
        kind = self._kind_of(stmt.name, env)
        if kind == "affine" and state.status == CONSUMED:
            self.error(
                "observe-consumed",
                f"签认凭据 {stmt.name!r} 已用尽，不能再作为观摩材料",
                stmt.line,
                env,
                state.origins,
            )
        if kind == "shared":
            # 参考无待办，始终可共享
            env.states[stmt.name] = SourceState(SHARED, state.origins)
        return env

    def do_copy(self, stmt: Copy, env: Env):
        if not self._require_name(stmt.name, stmt, env):
            return env
        kind = self._kind_of(stmt.name, env)
        if kind != "shared":
            self.error(
                "copy-non-shared",
                f"只有可复制参考（shared）允许 copy，{stmt.name!r} 类型为 {kind}",
                stmt.line,
                env,
            )
        return env

    def _kind_of(self, name, env):
        if name in self.resources:
            return self.resources[name]
        if env.inside_lesson is not None:
            return self.param_kinds.get(env.inside_lesson, {}).get(name, "affine")
        return "affine"

    # ------------------------------------------------------------------
    # 分支合并：来源标注让「还的不是同一项」浮出水面
    # ------------------------------------------------------------------
    def merge_states(self, left: Env, right: Env, line=None):
        merged = left.copy()
        joined_branch = tuple(sorted(set(left.branch_trace) | set(right.branch_trace)))
        for name, r_state in right.states.items():
            l_state = merged.states.get(name)
            if l_state is None:
                merged.states[name] = r_state
                continue
            if l_state.status == r_state.status:
                origins = tuple(sorted(set(l_state.origins) | set(r_state.origins)))
                merged.states[name] = SourceState(l_state.status, origins)
                continue
            # 状态不一致：逐对组合处理
            pair = {l_state.status, r_state.status}
            if pair == {BORROWED, AVAILABLE}:
                borrowed = l_state if l_state.status == BORROWED else r_state
                available = r_state if l_state.status == BORROWED else l_state
                origins = tuple(sorted(set(borrowed.origins) | set(available.origins)))
                self.error(
                    "branch-alias-conflict",
                    (
                        f"分支合并时凭据 {name!r} 来源不一致：一路仍在借用"
                        f"（{' / '.join(borrowed.origins)}），另一路已交回另一项"
                        f"（{' / '.join(available.origins)}）；退出嵌套课段后无法确认还是同一项凭据"
                    ),
                    line,
                    merged,
                    origins,
                    branch=joined_branch,
                )
                merged.states[name] = SourceState(BORROWED, origins)
            elif CONSUMED in pair:
                other = l_state if r_state.status == CONSUMED else r_state
                consumed = r_state if r_state.status == CONSUMED else l_state
                origins = tuple(sorted(set(consumed.origins) | set(other.origins)))
                self.error(
                    "branch-consume-conflict",
                    (
                        f"凭据 {name!r} 只在部分分支被签认用尽"
                        f"（用尽来源 {' / '.join(consumed.origins)}，另一路状态为 {other.status}），"
                        "合并后该项考核对部分学生不可达"
                    ),
                    line,
                    merged,
                    origins,
                    branch=joined_branch,
                )
                merged.states[name] = SourceState(CONSUMED, origins)
            else:
                origins = tuple(sorted(set(l_state.origins) | set(r_state.origins)))
                merged.states[name] = SourceState(l_state.status, origins)
        for assessment, source in right.assessments.items():
            if assessment in merged.assessments and merged.assessments[assessment] != source:
                self.error(
                    "assessment-source-conflict",
                    (
                        f"考核 {assessment!r} 在不同分支由不同凭据签认："
                        f"{merged.assessments[assessment]!r} 与 {source!r}"
                    ),
                    line,
                    merged,
                    branch=joined_branch,
                )
            merged.assessments.setdefault(assessment, source)
        merged.awarded = tuple(sorted(set(left.awarded) | set(right.awarded)))
        return merged

    # ------------------------------------------------------------------
    # 语句与块的路径执行
    # ------------------------------------------------------------------
    def analyze_block(self, stmts, env: Env):
        envs = [env]
        for stmt in stmts:
            next_envs = []
            for current in envs:
                next_envs.extend(self.analyze_stmt(stmt, current))
            envs = next_envs
        return envs

    def analyze_stmt(self, stmt, env: Env):
        if isinstance(stmt, Borrow):
            return [self.do_borrow(stmt, env.copy())]
        if isinstance(stmt, ReturnStmt):
            return [self.do_return(stmt, env.copy())]
        if isinstance(stmt, Observe):
            return [self.do_observe(stmt, env.copy())]
        if isinstance(stmt, Copy):
            return [self.do_copy(stmt, env.copy())]
        if isinstance(stmt, Consume):
            return [self.do_consume(stmt, env.copy())]
        if isinstance(stmt, Call):
            result = self.analyze_call(stmt, env.copy())
            return result if isinstance(result, list) else [result]
        if isinstance(stmt, If):
            return self.analyze_if(stmt, env)
        if isinstance(stmt, Award):
            return [self.analyze_award(stmt, env.copy())]
        if isinstance(stmt, Transfer):
            return [env.copy()]
        raise TypeError(f"未知语句类型 {type(stmt)!r}")

    def analyze_if(self, stmt: If, env: Env):
        """分支保持路径独立，冲突在课段/课程的汇合点统一检测。"""
        label = "assisted" if stmt.score == "assisted" else f"{stmt.score}{stmt.op}{stmt.value}"
        then_env = replace(env, branch_trace=env.branch_trace + (f"{label}=是",))
        then_results = self.analyze_block(stmt.then_body, then_env)
        if stmt.else_body is None:
            skip_env = replace(env, branch_trace=env.branch_trace + (f"{label}=否",))
            return then_results + [skip_env]
        else_env = replace(env, branch_trace=env.branch_trace + (f"{label}=否",))
        else_results = self.analyze_block(stmt.else_body, else_env)
        return then_results + else_results

    def join_paths(self, paths, line=None):
        """汇合点：把多条路径合并为一条，同时检测跨路径凭据冲突。"""
        if not paths:
            return None
        joined = paths[0].copy()
        for other in paths[1:]:
            joined = self.merge_states(joined, other, line)
        return joined

    def analyze_call(self, stmt: Call, env: Env):
        lesson = self.lessons.get(stmt.lesson)
        if lesson is None:
            self.error(
                "unknown-lesson",
                f"课段 {stmt.lesson!r} 未声明",
                stmt.line,
                env,
            )
            return env
        if len(stmt.args) != len(lesson.params):
            self.error(
                "arity-mismatch",
                f"课段 {stmt.lesson!r} 需要 {len(lesson.params)} 个参数，实际给出 {len(stmt.args)}",
                stmt.line,
                env,
            )
            return env
        for arg in stmt.args:
            if not self._require_name(arg, stmt, env):
                return env
        if stmt.lesson in self._analyzing:
            self.error(
                "recursive-lesson",
                f"课段 {stmt.lesson!r} 存在递归调用，带教课程不允许递归课段",
                stmt.line,
                env,
            )
            return env

        caller_states = dict(env.states)
        callee_env = Env({}, dict(env.assessments), env.awarded,
                         env.branch_trace + (f"调用{stmt.lesson}",), stmt.lesson)
        for param, arg in zip(lesson.params, stmt.args):
            source = caller_states[arg]
            callee_env.states[param] = SourceState(source.status, source.origins + (f"实参:{arg}",))

        exits = self._analyze_lesson_body(lesson, callee_env)
        if not exits:
            return env

        # 汇合检测跨分支冲突（诊断保留双方分支轨迹），但路径本身保持独立返回
        joined = None
        for exit_env in exits:
            joined = exit_env.copy() if joined is None else self.merge_states(joined, exit_env, stmt.line)

        # 每个退出路径逐一映射回调用者实参，分支轨迹不被合并抹平
        returned = []
        for exit_env in exits:
            caller_env = env.copy()
            for param, arg in zip(lesson.params, stmt.args):
                if param in exit_env.states:
                    caller_env.states[arg] = exit_env.states[param]
            caller_env.assessments = dict(exit_env.assessments)
            caller_env.awarded = exit_env.awarded
            # 调用者轨迹在前，课段内分支轨迹接其后，形成完整溯源链
            caller_env.branch_trace = tuple(env.branch_trace) + tuple(
                t for t in exit_env.branch_trace if t not in env.branch_trace
            )
            returned.append(caller_env)
        return returned[0] if len(returned) == 1 else returned

    def _analyze_lesson_body(self, lesson: LessonDecl, entry_env: Env):
        self._analyzing.add(lesson.name)
        exits = self.analyze_block(lesson.body, entry_env)
        self._analyzing.discard(lesson.name)

        kind_map = self.param_kinds[lesson.name]
        for exit_env in exits:
            for param in lesson.params:
                state = exit_env.states.get(param)
                if state is None:
                    continue
                if kind_map.get(param) == "affine" and state.status == BORROWED:
                    self.error(
                        "leak-borrowed",
                        (
                            f"课段 {lesson.name!r} 退出时参数 {param!r} 仍在借用"
                            f"（来源 {' / '.join(state.origins)}），签认凭据必须在课段内独立核对完毕"
                        ),
                        lesson.line,
                        exit_env,
                        state.origins,
                    )
        return exits

    def analyze_award(self, stmt: Award, env: Env):
        missing = []
        for assessment in stmt.requires:
            if assessment not in env.assessments:
                missing.append(assessment)
        if missing:
            self.warning(
                "award-gap",
                (
                    f"能力 {stmt.skill!r} 在该路径无法承认：缺少考核 "
                    f"{', '.join(missing)}；已完成部分只够继续练习"
                ),
                stmt.line,
                env,
            )
        else:
            env.awarded = tuple(sorted(set(env.awarded) | {stmt.skill}))
        return env

    # ------------------------------------------------------------------
    # 参数类型推断（不动点）与总入口
    # ------------------------------------------------------------------
    def infer_param_kinds(self):
        for lesson in self.lessons.values():
            self.param_kinds[lesson.name] = {p: "affine" for p in lesson.params}

        changed = True
        while changed:
            changed = False
            for lesson in self.lessons.values():
                kind_map = self.param_kinds[lesson.name]
                local = dict(kind_map)
                local.update(self.resources)
                for stmt in self._iter_stmts(lesson.body):
                    if isinstance(stmt, (Borrow, ReturnStmt, Observe, Copy, Consume)):
                        name = stmt.name
                        if name in kind_map:
                            if isinstance(stmt, Copy):
                                wanted = "shared"
                            elif isinstance(stmt, Borrow):
                                wanted = "borrowable" if not stmt.scoped else "borrowable"
                            elif isinstance(stmt, Consume):
                                wanted = "affine"
                            else:
                                continue
                            if local[name] != wanted and self._weaken(local[name], wanted):
                                local[name] = wanted
                                changed = True
                    elif isinstance(stmt, Call):
                        target = self.lessons.get(stmt.lesson)
                        if target and len(target.params) == len(stmt.args):
                            target_kinds = self.param_kinds.get(stmt.lesson, {})
                            for param, arg in zip(target.params, stmt.args):
                                if arg in kind_map:
                                    wanted = target_kinds.get(param, "affine")
                                    if local[arg] != wanted and self._weaken(local[arg], wanted):
                                        local[arg] = wanted
                                        changed = True
                self.param_kinds[lesson.name] = {p: local[p] for p in kind_map}

    @staticmethod
    def _weaken(current, wanted):
        # shared < borrowable < affine：按用途把推断向更严格方向收敛
        rank = {"shared": 0, "borrowable": 1, "affine": 2}
        return rank[wanted] > rank[current]

    @staticmethod
    def _iter_stmts(stmts):
        for stmt in stmts:
            yield stmt
            if isinstance(stmt, If):
                yield from Analyzer._iter_stmts(stmt.then_body)
                if stmt.else_body:
                    yield from Analyzer._iter_stmts(stmt.else_body)

    def analyze(self) -> CompilePlan:
        # 声明层检查
        seen = set()
        for decl in self.program.resources:
            if decl.name in seen:
                self.error("duplicate-resource", f"资源名 {decl.name!r} 重复声明", decl.line)
            seen.add(decl.name)
            self.resources[decl.name] = decl.kind
        lesson_names = set()
        for lesson in self.program.lessons:
            if lesson.name in lesson_names:
                self.error("duplicate-lesson", f"课段名 {lesson.name!r} 重复声明", lesson.line)
            lesson_names.add(lesson.name)
            dup_params = {p for p in lesson.params if lesson.params.count(p) > 1}
            for p in dup_params:
                self.error("duplicate-param", f"课段 {lesson.name!r} 的参数 {p!r} 重复", lesson.line)
            self.lessons[lesson.name] = lesson

        self.infer_param_kinds()

        # 逐课段分析（先分析被调用者也可，惰性进入即可）
        for lesson in self.program.lessons:
            entry = Env(
                {p: SourceState(AVAILABLE, (f"参数:{p}",)) for p in lesson.params},
                inside_lesson=lesson.name,
            )
            self._analyze_lesson_body(lesson, entry)

        # 课程主体
        root = self.initial_env(self.program.resources)
        terminal_envs = self.analyze_block(self.program.body, root)

        paths = tuple(
            PathInfo(
                env.branch_trace,
                {k: v.status for k, v in env.states.items()},
                dict(env.assessments),
                env.awarded,
            )
            for env in terminal_envs
        )

        # 全局双计用检查：同一考核在不同终止路径绑定不同凭据
        assessment_bindings = {}
        for env in terminal_envs:
            for assessment, source in env.assessments.items():
                assessment_bindings.setdefault(assessment, set()).add(source)
        for assessment, sources in assessment_bindings.items():
            if len(sources) > 1:
                self.error(
                    "global-assessment-conflict",
                    f"正式考核 {assessment!r} 在不同路径引用了不同签认来源：{', '.join(sorted(sources))}",
                )

        shareable = tuple(
            name for name, kind in self.resources.items()
            if kind == "shared" and all(
                info.states.get(name) is None or info.states[name] == SHARED
                for info in paths
            )
        )

        return CompilePlan(
            program=self.program,
            resources=self.resources,
            lessons=self.lessons,
            param_kinds=self.param_kinds,
            diagnostics=tuple(self.diagnostics),
            paths=paths,
            shareable=shareable,
            valid=not [d for d in self.diagnostics if d.severity == SEVERITY_ERROR],
        )


def compile_program(program: Program) -> CompilePlan:
    """编译入口：AST -> 编译计划。"""
    return Analyzer(program).analyze()


def compile_source(text: str) -> CompilePlan:
    """从源文本直接编译。"""
    from .parser import parse

    return compile_program(parse(text))
