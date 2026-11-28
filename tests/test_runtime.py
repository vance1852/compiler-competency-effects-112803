"""课堂运行环境测试：台账状态机、断连、转班、能力承认。"""

import unittest

from mentorlang.analyzer import compile_source
from mentorlang.runtime import (
    BORROWED_STATUS,
    CONSUMED_STATUS,
    Classroom,
    NOT_STARTED,
    RETURNED,
)

COURSE = """
resource handbook : shared
resource tape : borrowable
resource slip : affine
lesson watch(tape) {
  borrow tape scope
  observe tape
  return tape
}
call watch(tape)
if assisted then {
  borrow slip
  return slip
  consume slip in main_exam
}
award adapt requires main_exam
"""

RESOURCES = [
    ["r1", "handbook", "shared"],
    ["r2", "tape", "borrowable"],
    ["r3", "slip", "affine"],
]


def make_room(records=None):
    plan = compile_source(COURSE)
    assert plan.valid
    room = Classroom(plan, "L1", RESOURCES)
    if records:
        room.replay(records)
    return room


class LedgerTests(unittest.TestCase):
    def test_borrow_and_return_cycle(self):
        room = make_room({"trace": [["borrow", "r2", "L1"], ["return", "r2"]]})
        self.assertEqual(room.credentials["r2"].status, RETURNED)
        self.assertIsNone(room.credentials["r2"].holder)

    def test_double_borrow_rejected(self):
        room = make_room({"trace": [["borrow", "r2", "L1"], ["borrow", "r2", "L1"]]})
        self.assertEqual(room.credentials["r2"].status, BORROWED_STATUS)
        self.assertTrue(any(e.event == "borrow" for e in room.rejected))

    def test_consume_locks_credential(self):
        room = make_room({
            "trace": [
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
            ]
        })
        self.assertEqual(room.credentials["r3"].status, CONSUMED_STATUS)
        self.assertEqual(room.assessments["main_exam"].consumed_rid, "r3")

    def test_consume_twice_rejected_and_second_class_cannot_reuse(self):
        room = make_room({
            "trace": [
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
                ["consume", "r3", "repeat_exam"],
            ]
        })
        reasons = [r.reason for r in room.rejected if r.event == "consume"]
        self.assertTrue(any("不能重复签认" in x for x in reasons))
        self.assertNotIn("repeat_exam", room.assessments)
        # 原有正式考核保持有效，不受重复动作影响
        self.assertFalse(room.assessments["main_exam"].voided)
        self.assertEqual(room.credentials["r3"].status, CONSUMED_STATUS)

    def test_consume_while_borrowed_rejected(self):
        room = make_room({"trace": [["borrow", "r3", "L1"], ["consume", "r3", "main_exam"]]})
        self.assertTrue(any("仍在借用中" in r.reason for r in room.rejected))
        self.assertEqual(room.credentials["r3"].status, BORROWED_STATUS)

    def test_observe_consumed_affine_rejected(self):
        room = make_room({
            "trace": [
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
                ["observe", "r3"],
            ]
        })
        self.assertTrue(any(r.event == "observe" for r in room.rejected))

    def test_unknown_credential_is_rejected_not_crash(self):
        room = make_room({"trace": [["borrow", "rX", "L1"]]})
        self.assertTrue(room.rejected)
        self.assertNotIn("rX", room.credentials)


class DisconnectTests(unittest.TestCase):
    def test_pending_receipt_keeps_borrowed_distinction(self):
        room = make_room({
            "trace": [
                ["borrow", "r2", "L1"],
                ["disconnect"],
                ["return", "r2", "L1"],
            ]
        })
        record = room.credentials["r2"]
        # 断开期间：仍是借用中，但回执标记未到，与未开始/已用尽明确区分
        self.assertEqual(record.status, BORROWED_STATUS)
        self.assertTrue(record.pending_receipt)
        self.assertNotEqual(record.status, NOT_STARTED)
        self.assertNotEqual(record.status, CONSUMED_STATUS)

    def test_reconnect_confirms_queued_return(self):
        room = make_room({
            "trace": [
                ["borrow", "r2", "L1"],
                ["disconnect"],
                ["return", "r2", "L1"],
                ["reconnect"],
            ]
        })
        self.assertEqual(room.credentials["r2"].status, RETURNED)
        self.assertFalse(room.credentials["r2"].pending_receipt)

    def test_late_return_of_consumed_credential_is_archived(self):
        room = make_room({
            "trace": [
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
                ["return_late", "r3", "L1"],
            ]
        })
        self.assertEqual(room.credentials["r3"].status, CONSUMED_STATUS)
        self.assertIsNotNone(room.credentials["r3"].note)
        self.assertTrue(any(r.event == "return_late" for r in room.rejected))


class ReclaimRenewTests(unittest.TestCase):
    def test_teacher_reclaim(self):
        room = make_room({
            "trace": [["borrow", "r2", "L1"], ["reclaim", "r2", "指导教师甲"]]
        })
        self.assertEqual(room.credentials["r2"].status, RETURNED)
        self.assertTrue(any(e["event"] == "reclaim" for e in room.credentials["r2"].history))

    def test_renew_by_scope(self):
        room = make_room({
            "trace": [["borrow", "r2", "L1"], ["renew", "r2", "下一练习段"]]
        })
        self.assertEqual(room.credentials["r2"].renewals, 1)
        self.assertEqual(room.credentials["r2"].status, BORROWED_STATUS)

    def test_renew_without_borrow_rejected(self):
        room = make_room({"trace": [["renew", "r2", "段"]]})
        self.assertTrue(any(r.event == "renew" for r in room.rejected))


class SkillEvaluationTests(unittest.TestCase):
    def test_partial_completion_keeps_concrete_gap(self):
        # 没有任何考核被完成 -> 能力不承认，缺口写明 main_exam
        room = make_room({"trace": []})
        results = room.evaluate_skills()
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertFalse(result.awarded)
        self.assertEqual(result.gaps, ("main_exam",))

    def test_full_combination_recognized_after_form(self):
        room = make_room({
            "trace": [
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
            ],
            "teacher_forms": [
                {"class": "L1", "op": "approve", "credential": "r3", "skill": "adapt"}
            ],
        })
        result = room.evaluate_skills()[0]
        self.assertTrue(result.awarded)
        self.assertEqual(result.gaps, ())

    def test_advance_form_records_gap(self):
        room = make_room({
            "trace": [],
            "teacher_forms": [
                {"class": "L2", "op": "advance", "requires": ["adapt"]}
            ],
        })
        self.assertTrue(any("缺口" in r.reason for r in room.rejected))

    def test_separate_from_blocks_double_count(self):
        room = make_room({
            "trace": [
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
            ],
            "teacher_forms": [
                {
                    "class": "L1",
                    "op": "approve",
                    "credential": "r3",
                    "skill": "other",
                    "separate_from": ["main_exam"],
                }
            ],
        })
        self.assertTrue(any("分离" in r.reason for r in room.rejected))
        self.assertNotIn("other", room.awarded_skills)

    def test_one_credential_cannot_underwrite_two_skills(self):
        room = make_room({
            "trace": [
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
            ],
            "teacher_forms": [
                {"class": "L1", "op": "approve", "credential": "r3", "skill": "first"},
                {"class": "L2", "op": "approve", "credential": "r3", "skill": "second"},
            ],
        })
        self.assertIn("first", room.awarded_skills)
        self.assertNotIn("second", room.awarded_skills)
        self.assertTrue(any("一次独立签认" in r.reason for r in room.rejected))


class HandoffTests(unittest.TestCase):
    def test_handoff_carries_conclusions_usable_and_locked(self):
        room = make_room({
            "trace": [
                ["borrow", "r2", "L1"],
                ["return", "r2"],
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
            ],
            "teacher_forms": [
                {"class": "L1", "op": "approve", "credential": "r3", "skill": "adapt"}
            ],
        })
        report, successor = room.handoff("L2")

        self.assertEqual(report.from_class, "L1")
        self.assertEqual(report.to_class, "L2")
        # 已用尽的凭据被锁定
        self.assertIn("r3", report.consumed_locked)
        self.assertEqual(successor.credentials["r3"].status, CONSUMED_STATUS)
        # 已交回的可再借
        self.assertIn("r2", report.usable.get("tape", []))
        # 参考仍共享
        self.assertIn("r1", report.usable.get("handbook", []))
        # 旧班结论可见
        self.assertTrue(any("adapt" in c for c in report.old_conclusions))

    def test_successor_cannot_reconsume(self):
        room = make_room({
            "trace": [
                ["borrow", "r3", "L1"],
                ["return", "r3"],
                ["consume", "r3", "main_exam"],
            ]
        })
        _, successor = room.handoff("L2")
        successor.apply_event(["consume", "r3", "other_exam"])
        self.assertTrue(any(r.event == "consume" for r in successor.rejected))
        self.assertNotIn("other_exam", successor.assessments)

    def test_next_lessons_report_gaps(self):
        room = make_room({"trace": []})
        _, successor = room.handoff("L2")
        suggestions = dict(successor.next_lessons())
        self.assertIn("watch", suggestions)

    def test_next_lessons_detects_insufficient_copies(self):
        course = """
resource slip_a : affine
resource slip_b : affine
lesson two_hands(slip_a, slip_b) {
  borrow slip_a
  return slip_a
  borrow slip_b
  return slip_b
}
call two_hands(slip_a, slip_b)
"""
        from mentorlang.analyzer import compile_source
        plan = compile_source(course)
        self.assertTrue(plan.valid, [d.message for d in plan.diagnostics])
        # 只有一份物理签认单，却要满足两个 affine 参数
        room = Classroom(plan, "L9", [["r1", "slip_a", "affine"]])
        suggestions = dict(room.next_lessons())
        self.assertEqual(len(suggestions["two_hands"]), 1)
        self.assertIn("affine", suggestions["two_hands"][0])

    def test_state_roundtrip(self):
        room = make_room({
            "trace": [["borrow", "r2", "L1"], ["disconnect"], ["return", "r2", "L1"]]
        })
        restored = Classroom.from_dict(room.to_dict(), room.plan)
        self.assertEqual(restored.class_id, "L1")
        self.assertTrue(restored.credentials["r2"].pending_receipt)
        self.assertEqual(restored.credentials["r2"].status, BORROWED_STATUS)
        restored.apply_event(["reconnect"])
        self.assertEqual(restored.credentials["r2"].status, RETURNED)


if __name__ == "__main__":
    unittest.main()
