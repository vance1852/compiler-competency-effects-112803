"""编译期凭据流分析测试。"""

import unittest

from mentorlang.analyzer import (
    AVAILABLE,
    BORROWED,
    CONSUMED,
    SHARED,
    compile_source,
)
from mentorlang.parser import parse
from mentorlang.lexer import LexError
from mentorlang.parser import ParseError


VALID_COURSE = """
resource handbook : shared
resource tape : borrowable
resource slip : affine

lesson watch(tape) {
  borrow tape scope
  observe tape
  copy handbook
  return tape
}

lesson solo(slip) {
  borrow slip
  return slip
  consume slip in main_exam
}

call watch(tape)
if assisted then {
  call solo(slip)
} else {
  observe tape
}
award skill_adapt requires main_exam
"""


class LexerParserTests(unittest.TestCase):
    def test_parses_full_course(self):
        program = parse(VALID_COURSE)
        self.assertEqual(len(program.resources), 3)
        self.assertEqual({l.name for l in program.lessons}, {"watch", "solo"})
        self.assertGreaterEqual(len(program.body), 3)

    def test_line_numbers_attached(self):
        program = parse(VALID_COURSE)
        self.assertEqual(program.lessons[0].line, 6)

    def test_bad_character(self):
        with self.assertRaises(LexError):
            parse("resource r : shared\nresource $x : shared\n")

    def test_unknown_statement(self):
        with self.assertRaises(ParseError):
            parse("resource r : shared\nfrobnicate r\n")

    def test_bad_resource_kind(self):
        with self.assertRaises(ParseError):
            parse("resource r : magic\n")


class ValidCourseAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.plan = compile_source(VALID_COURSE)

    def test_compiles_clean(self):
        self.assertTrue(self.plan.valid, [d.message for d in self.plan.diagnostics])
        self.assertEqual(self.plan.errors, [])

    def test_two_terminal_paths(self):
        self.assertEqual(len(self.plan.paths), 2)
        traces = [tuple(p.trace) for p in self.plan.paths]
        self.assertTrue(any("assisted=是" in t for t in traces))
        self.assertTrue(any("assisted=否" in t for t in traces))

    def test_slip_consumed_only_on_assisted_path(self):
        for path in self.plan.paths:
            if "assisted=是" in path.trace:
                self.assertEqual(path.states["slip"], CONSUMED)
                self.assertIn("main_exam", path.assessments)
            else:
                self.assertEqual(path.states["slip"], AVAILABLE)

    def test_shared_resource_remains_shareable(self):
        self.assertEqual(self.plan.shareable, ("handbook",))
        for path in self.plan.paths:
            self.assertEqual(path.states["handbook"], SHARED)

    def test_tape_returned_on_both_paths(self):
        for path in self.plan.paths:
            self.assertEqual(path.states["tape"], AVAILABLE)

    def test_param_kind_inference(self):
        self.assertEqual(self.plan.param_kinds["watch"]["tape"], "borrowable")
        self.assertEqual(self.plan.param_kinds["solo"]["slip"], "affine")

    def test_warning_when_award_unreachable_on_some_path(self):
        # assisted=否 路径没有 main_exam，应给出能力缺口警告
        warnings = [d for d in self.plan.warnings if d.code == "award-gap"]
        self.assertTrue(warnings)
        self.assertIn("main_exam", warnings[0].message)


class ConflictAnalysisTests(unittest.TestCase):
    CONFLICT = """
resource slip : affine
lesson seg(slip) {
  borrow slip
  if assisted then {
    return slip
    consume slip in main_exam
  } else {
    return slip
  }
}
call seg(slip)
consume slip in review_exam
"""

    def test_double_consume_detected(self):
        plan = compile_source(self.CONFLICT)
        codes = {d.code for d in plan.diagnostics}
        self.assertIn("double-assessment", codes)
        self.assertFalse(plan.valid)

    def test_diagnostic_names_branch_and_origin(self):
        plan = compile_source(self.CONFLICT)
        diag = next(d for d in self.CONFLICT and plan.diagnostics if d.code == "double-assessment")
        # 重复计用发生在 then 路径：该路径已把签认单计入主考核
        self.assertIn("assisted=是", diag.branch)
        self.assertIn("调用seg", diag.branch)
        self.assertTrue(diag.origin)
        self.assertIn("review_exam", diag.message)

    def test_branch_traces_kept_separate_at_top_level(self):
        plan = compile_source(self.CONFLICT)
        traces = [tuple(p.trace) for p in plan.paths]
        self.assertTrue(any("assisted=是" in t for t in traces))
        self.assertTrue(any("assisted=否" in t for t in traces))
        # 课段汇合处的跨分支冲突诊断必须同时点出两条分支
        join_diag = next(d for d in plan.diagnostics if d.code == "branch-consume-conflict")
        self.assertIn("assisted=是", join_diag.branch)
        self.assertIn("assisted=否", join_diag.branch)

    def test_branch_alias_conflict(self):
        course = """
resource slip : affine
lesson seg(slip) {
  borrow slip
  if assisted then {
    return slip
  } else {
    observe slip
  }
}
call seg(slip)
"""
        plan = compile_source(course)
        codes = {d.code for d in plan.diagnostics}
        self.assertIn("branch-alias-conflict", codes)
        diag = next(d for d in plan.diagnostics if d.code == "branch-alias-conflict")
        self.assertIn("同一项凭据", diag.message)

    def test_consumed_cannot_be_borrowed_again(self):
        course = """
resource slip : affine
consume slip in exam_a
borrow slip
"""
        plan = compile_source(course)
        self.assertIn("borrow-consumed", {d.code for d in plan.diagnostics})

    def test_cannot_consume_without_return(self):
        course = """
resource slip : affine
borrow slip
consume slip in exam_a
"""
        plan = compile_source(course)
        self.assertIn("consume-borrowed", {d.code for d in plan.diagnostics})

    def test_leaving_lesson_with_borrowed_param_is_error(self):
        course = """
resource slip : affine
lesson seg(slip) {
  borrow slip
  observe slip
}
call seg(slip)
"""
        plan = compile_source(course)
        self.assertIn("leak-borrowed", {d.code for d in plan.diagnostics})

    def test_global_assessment_source_conflict(self):
        course = """
resource slip_a : affine
resource slip_b : affine
if assisted then {
  consume slip_a in main_exam
} else {
  consume slip_b in main_exam
}
"""
        plan = compile_source(course)
        self.assertIn("global-assessment-conflict", {d.code for d in plan.diagnostics})
        diag = next(d for d in plan.diagnostics if d.code == "global-assessment-conflict")
        self.assertIn("slip_a", diag.message)
        self.assertIn("slip_b", diag.message)

    def test_unknown_name_reported(self):
        plan = compile_source("resource r : shared\nobserve ghost\n")
        self.assertIn("unknown-credential", {d.code for d in plan.diagnostics})

    def test_recursive_lesson_rejected(self):
        course = """
resource r : affine
lesson a(r) { call a(r) }
call a(r)
"""
        plan = compile_source(course)
        self.assertIn("recursive-lesson", {d.code for d in plan.diagnostics})

    def test_legal_path_exists_but_not_for_every_student(self):
        # 课程本身有一条合法路径，但另一路径无法兑现能力
        course = """
resource slip : affine
if assisted then {
  consume slip in exam_a
}
award sk requires exam_a
"""
        plan = compile_source(course)
        self.assertTrue(any(d.code == "award-gap" for d in plan.diagnostics))


class SemanticCheckTests(unittest.TestCase):
    def test_copy_requires_shared(self):
        plan = compile_source("resource r : borrowable\ncopy r\n")
        self.assertIn("copy-non-shared", {d.code for d in plan.diagnostics})

    def test_borrow_shared_is_error(self):
        plan = compile_source("resource r : shared\nborrow r\n")
        self.assertIn("borrow-shared", {d.code for d in plan.diagnostics})

    def test_consume_non_affine_is_error(self):
        plan = compile_source("resource r : borrowable\nborrow r\nreturn r\nconsume r in e\n")
        self.assertIn("consume-non-affine", {d.code for d in plan.diagnostics})

    def test_duplicate_resource_decl(self):
        plan = compile_source("resource r : shared\nresource r : affine\n")
        self.assertIn("duplicate-resource", {d.code for d in plan.diagnostics})

    def test_unknown_lesson_call(self):
        plan = compile_source("call ghost()\n")
        self.assertIn("unknown-lesson", {d.code for d in plan.diagnostics})

    def test_arity_mismatch(self):
        course = """
resource r : affine
lesson seg(r) { observe r }
call seg()
"""
        plan = compile_source(course)
        self.assertIn("arity-mismatch", {d.code for d in plan.diagnostics})


if __name__ == "__main__":
    unittest.main()
