"""课堂运行环境。

编译期回答「课程文本是否合法」，运行期回答「这一班实际走到了哪一步」。
运行期维护一份凭据台账，即使临时断开、返还回执迟到，也能区分：

- 未开始（not_started）：凭据仍在库，可随时借出；
- 借用中（borrowed）：实物在学生/课段手中，``pending_receipt`` 标记回执未到；
- 已用尽（consumed）：签认凭据已计入正式考核，任何新班不得再算一次。
"""

from dataclasses import dataclass, field, asdict

from .analyzer import BORROWED, CONSUMED, SHARED, CompilePlan

NOT_STARTED = "not_started"
BORROWED_STATUS = "borrowed"
RETURNED = "returned"
CONSUMED_STATUS = "consumed"

STATUS_CN = {
    NOT_STARTED: "未开始",
    BORROWED_STATUS: "借用中",
    RETURNED: "已交回",
    CONSUMED_STATUS: "已用尽",
}


@dataclass
class CredentialRecord:
    rid: str
    name: str
    kind: str
    status: str = NOT_STARTED
    holder: str | None = None
    pending_receipt: bool = False
    renewals: int = 0
    history: list = field(default_factory=list)
    note: str | None = None

    def log(self, event, detail):
        self.history.append({"event": event, "detail": detail})

    def display(self):
        if self.kind == "shared":
            text = "可共享"
        else:
            text = STATUS_CN[self.status]
        if self.pending_receipt:
            text += "（返还回执未到）"
        if self.holder and self.status == BORROWED_STATUS:
            text += f"，持有人 {self.holder}"
        if self.note:
            text += f"；{self.note}"
        return text


@dataclass
class AssessmentRecord:
    name: str
    consumed_rid: str | None = None
    class_id: str | None = None
    voided: bool = False


@dataclass
class SkillResult:
    skill: str
    requires: tuple
    fulfilled: tuple
    gaps: tuple
    awarded: bool


@dataclass
class RejectedAction:
    event: str
    reason: str
    raw: list


class Classroom:
    """一个班的模拟课堂。"""

    def __init__(self, plan: CompilePlan, class_id: str, resources=None):
        self.plan = plan
        self.class_id = class_id
        self.credentials = {}          # rid -> CredentialRecord
        self.assessments = {}          # 考核名 -> AssessmentRecord
        self.awarded_skills = {}       # 技能 -> 兑现班级
        self.rejected = []             # 被拒绝的动作
        self.connected = True
        self.pending_returns = []      # 断连期间排队的返还回执 [(rid, holder)]
        self.conclusions = []          # 旧班结论（转班时继承）
        self.events_seen = 0
        if resources:
            for rid, name, kind in resources:
                self.credentials[rid] = CredentialRecord(rid, name, kind)

    # ------------------------------------------------------------------
    # 事件回放
    # ------------------------------------------------------------------
    def replay(self, records: dict):
        """按顺序回放 trace、control、teacher_forms 三类模拟事件。"""
        for event in records.get("trace", []):
            self.apply_event(event)
        for event in records.get("control", []):
            self.apply_control(event)
        for form in records.get("teacher_forms", []):
            self.apply_teacher_form(form)
        self._flush_pending()
        return self

    def _reject(self, event, reason, raw):
        self.rejected.append(RejectedAction(event, reason, list(raw)))

    def apply_event(self, event):
        kind = event[0]
        self.events_seen += 1
        handler = {
            "borrow": self._ev_borrow,
            "return": self._ev_return,
            "return_late": self._ev_return_late,
            "consume": self._ev_consume,
            "observe": self._ev_observe,
            "copy": self._ev_copy,
            "disconnect": self._ev_disconnect,
            "reconnect": self._ev_reconnect,
            "reclaim": self._ev_reclaim,
            "renew": self._ev_renew,
            "transfer_requested": self._ev_transfer_requested,
        }.get(kind)
        if handler is None:
            self._reject(kind, "未知事件，已忽略", event)
            return
        handler(event)

    def _get(self, rid, event):
        record = self.credentials.get(rid)
        if record is None:
            self._reject(event[0], f"凭据 {rid!r} 不在模拟凭据目录中", event)
        return record

    def _ev_borrow(self, event):
        _, rid, holder = event
        record = self._get(rid, event)
        if record is None:
            return
        if record.kind == "shared":
            self._reject("borrow", f"{rid} 是可复制参考，无需借阅", event)
            return
        if record.status == BORROWED_STATUS:
            self._reject("borrow", f"{rid} 已在借用中，不能重复借出", event)
            return
        if record.status == CONSUMED_STATUS:
            self._reject("borrow", f"{rid} 已签认用尽，不能再次借出", event)
            return
        record.status = BORROWED_STATUS
        record.holder = holder
        record.pending_receipt = False
        record.log("borrow", f"借予 {holder}")

    def _ev_return(self, event):
        _, rid = event[0], event[1]
        holder = event[2] if len(event) > 2 else None
        record = self._get(rid, event)
        if record is None:
            return
        if record.status != BORROWED_STATUS:
            self._reject("return", f"{rid} 当前状态为 {STATUS_CN[record.status]}，无借用可还", event)
            return
        if not self.connected:
            # 临时断开：返还动作已发生，回执排队
            record.pending_receipt = True
            self.pending_returns.append((rid, holder or record.holder))
            record.log("return-pending", "断连期间返还，回执待确认")
            return
        record.status = RETURNED
        record.holder = None
        record.log("return", f"由 {holder or '持单人'} 交回")

    def _ev_return_late(self, event):
        _, rid, holder = event
        record = self._get(rid, event)
        if record is None:
            return
        if record.status == CONSUMED_STATUS:
            note = f"迟到回执：{rid} 已用于正式考核并签认用尽，回执仅归档不恢复凭据"
            record.note = note
            record.log("return_late", note)
            self._reject("return_late", note, event)
            return
        if record.status == BORROWED_STATUS:
            record.status = RETURNED
            record.holder = None
            record.log("return_late", f"离开原班 {holder} 后回执到达，补记交回")
        else:
            record.log("return_late", f"迟到回执归档（{holder}），当前状态 {STATUS_CN[record.status]}")

    def _ev_consume(self, event):
        _, rid, assessment = event
        record = self._get(rid, event)
        if record is None:
            return
        if record.kind != "affine":
            self._reject("consume", f"{rid} 不是独立签认凭据，不能计入考核", event)
            return
        if record.status == CONSUMED_STATUS:
            reason = (
                f"{rid} 已计入正式考核，{assessment} 不能重复签认；"
                "已用于正式考核的动作新班不得再算一次"
            )
            self._reject("consume", reason, event)
            return
        if record.status == BORROWED_STATUS:
            self._reject("consume", f"{rid} 仍在借用中，须先交回再签认", event)
            return
        record.status = CONSUMED_STATUS
        record.holder = None
        record.log("consume", f"计入考核 {assessment}（班级 {self.class_id}）")
        self.assessments[assessment] = AssessmentRecord(assessment, rid, self.class_id)

    def _ev_observe(self, event):
        rid = event[1]
        record = self._get(rid, event)
        if record is None:
            return
        if record.kind == "affine" and record.status == CONSUMED_STATUS:
            self._reject("observe", f"{rid} 已用尽，不能再作观摩材料", event)
            return
        record.log("observe", "观摩")

    def _ev_copy(self, event):
        rid = event[1]
        record = self._get(rid, event)
        if record is None:
            return
        if record.kind != "shared":
            self._reject("copy", f"{rid} 不是可复制参考", event)
            return
        record.log("copy", "复制参考")

    def _ev_disconnect(self, event):
        self.connected = False

    def _ev_reconnect(self, event):
        self.connected = True
        self._flush_pending()

    def _flush_pending(self):
        if not self.connected:
            return
        while self.pending_returns:
            rid, holder = self.pending_returns.pop(0)
            record = self.credentials.get(rid)
            if record is None or record.status != BORROWED_STATUS:
                continue
            record.status = RETURNED
            record.holder = None
            record.pending_receipt = False
            record.log("return-confirmed", f"连接恢复，{holder} 的返还回执确认")

    def _ev_reclaim(self, event):
        _, rid, teacher = event
        record = self._get(rid, event)
        if record is None:
            return
        if record.status != BORROWED_STATUS:
            self._reject("reclaim", f"{rid} 不在借用中，指导教师无法收回", event)
            return
        record.status = RETURNED
        record.holder = None
        record.pending_receipt = False
        record.log("reclaim", f"指导教师 {teacher} 实际收回")

    def _ev_renew(self, event):
        _, rid = event[0], event[1]
        scope = event[2] if len(event) > 2 else "当前课段"
        record = self._get(rid, event)
        if record is None:
            return
        if record.status != BORROWED_STATUS:
            self._reject("renew", f"{rid} 未在借用中，无法按作用域续借", event)
            return
        record.renewals += 1
        record.log("renew", f"按作用域 {scope} 续借")

    def _ev_transfer_requested(self, event):
        self._flush_pending()

    # ------------------------------------------------------------------
    # 校务侧控制与教师表单
    # ------------------------------------------------------------------
    def apply_control(self, event):
        kind = event[0]
        if kind == "share":
            _, rid, target_class = event
            record = self._get(rid, event)
            if record is None:
                return
            if record.kind != "shared":
                self._reject("share", f"{rid} 不是可复制参考，不能跨班共享", event)
                return
            record.log("share", f"共享至 {target_class}")
        elif kind == "award":
            _, lesson_id, rid = event
            record = self._get(rid, event)
            if record is None:
                return
            record.log("award-ref", f"{lesson_id} 引用历史凭据 {rid}")
        else:
            self._reject(kind, "未知控制事件", event)

    def apply_teacher_form(self, form):
        op = form.get("op")
        if op == "approve":
            self._form_approve(form)
        elif op == "advance":
            self._form_advance(form)
        else:
            self.rejected.append(RejectedAction("teacher_form", f"未知表单操作 {op!r}", form))

    def _form_approve(self, form):
        rid = form["credential"]
        skill = form["skill"]
        record = self.credentials.get(rid)
        if record is None:
            self.rejected.append(RejectedAction("approve", f"凭据 {rid} 不存在", form))
            return
        if record.status != CONSUMED_STATUS:
            self.rejected.append(
                RejectedAction(
                    "approve",
                    f"凭据 {rid} 状态为 {STATUS_CN[record.status]}，未经签认用尽不能批准能力 {skill}",
                    form,
                )
            )
            return
        for blocked in form.get("separate_from", []):
            for assessment, rec in self.assessments.items():
                if rec.consumed_rid == rid and blocked in assessment:
                    self.rejected.append(
                        RejectedAction(
                            "approve",
                            f"凭据 {rid} 已计入 {assessment}，须与 {blocked} 分离，不能再批准 {skill}",
                            form,
                        )
                    )
                    return
        # 一份独立签认只能对应一项正式能力：凭据已支撑过其他能力时拒绝重复签认
        approved = [
            h["detail"] for h in record.history
            if h["event"] == "approve"
        ]
        if approved:
            self.rejected.append(
                RejectedAction(
                    "approve",
                    f"凭据 {rid} 已签认能力（{approved[0]}），一次独立签认不能再批准 {skill}",
                    form,
                )
            )
            return
        self.awarded_skills.setdefault(skill, form.get("class", self.class_id))
        record.log("approve", f"指导教师签认能力 {skill}")

    def _form_advance(self, form):
        missing = [
            skill for skill in form.get("requires", [])
            if skill not in self.awarded_skills
        ]
        if missing:
            self.rejected.append(
                RejectedAction(
                    "advance",
                    f"进阶条件不完整，缺口：{', '.join(missing)}；已完成部分保留为练习记录",
                    form,
                )
            )
        else:
            self.conclusions.append(
                f"班级 {form.get('class')} 进阶批准，要求 {form['requires']} 全部满足"
            )

    # ------------------------------------------------------------------
    # 能力承认：完整合格才承认，部分合格保留具体缺口
    # ------------------------------------------------------------------
    def evaluate_skills(self):
        results = []
        award_nodes = [n for n in self.plan.program.body if hasattr(n, "skill")]
        fulfilled_assessments = {
            name for name, rec in self.assessments.items()
            if rec.consumed_rid and not rec.voided
        }
        for node in award_nodes:
            requires = tuple(node.requires)
            fulfilled = tuple(r for r in requires if r in fulfilled_assessments)
            gaps = tuple(r for r in requires if r not in fulfilled_assessments)
            awarded = not gaps and node.skill in self.awarded_skills
            if not gaps and node.skill not in self.awarded_skills:
                # 考核齐全但教师表单尚未签认：校务侧仍不承认
                awarded = False
            results.append(SkillResult(node.skill, requires, fulfilled, gaps, awarded))
        return results

    # ------------------------------------------------------------------
    # 转班接手
    # ------------------------------------------------------------------
    def usable_credentials(self):
        """新班手中还可用的凭据：未开始/已交回的可再借，参考可共享。"""
        usable = {}
        for rid, record in self.credentials.items():
            if record.status in (NOT_STARTED, RETURNED):
                usable.setdefault(record.name, []).append(rid)
            elif record.kind == "shared":
                usable.setdefault(record.name, []).append(rid)
        return usable

    def next_lessons(self):
        """根据编译计划推断新班真正能进入的下一课段。

        每个课段参数需要一份「类型匹配且当前可用」的物理凭据；
        同类型多参数按份数扣减，避免一份凭据同时满足两个参数。
        """
        available_pool = {}
        for rid, rec in self.credentials.items():
            if rec.kind == "shared":
                available_pool.setdefault(rec.kind, []).append(rid)
            elif rec.status in (NOT_STARTED, RETURNED):
                available_pool.setdefault(rec.kind, []).append(rid)

        suggestions = []
        for lesson_name, kind_map in self.plan.param_kinds.items():
            pool = {kind: list(rids) for kind, rids in available_pool.items()}
            missing = []
            for param, kind in kind_map.items():
                if pool.get(kind):
                    pool[kind].pop()
                else:
                    missing.append(f"{param}（需要 {kind} 类型凭据）")
            suggestions.append((lesson_name, tuple(missing)))
        return suggestions

    def handoff(self, new_class_id: str):
        """生成转班报告并构造接班课堂。"""
        self._flush_pending()
        report = HandoffReport.build(self, new_class_id)
        successor = Classroom(self.plan, new_class_id)
        successor.credentials = {
            rid: CredentialRecord(
                rec.rid, rec.name, rec.kind, rec.status, rec.holder,
                rec.pending_receipt, rec.renewals, list(rec.history), rec.note,
            )
            for rid, rec in self.credentials.items()
        }
        successor.assessments = {
            name: AssessmentRecord(rec.name, rec.consumed_rid, rec.class_id, rec.voided)
            for name, rec in self.assessments.items()
        }
        successor.awarded_skills = dict(self.awarded_skills)
        successor.rejected = list(self.rejected)
        successor.connected = self.connected
        successor.conclusions = list(self.conclusions) + [
            f"由 {self.class_id} 转班至 {new_class_id}：已用尽凭据保持历史结论，不得重复计用"
        ]
        return report, successor

    # ------------------------------------------------------------------
    # 持久化（接班人可在另一站点读出完整状态）
    # ------------------------------------------------------------------
    def to_dict(self):
        return {
            "class_id": self.class_id,
            "connected": self.connected,
            "credentials": {rid: asdict(rec) for rid, rec in self.credentials.items()},
            "assessments": {name: asdict(rec) for name, rec in self.assessments.items()},
            "awarded_skills": dict(self.awarded_skills),
            "rejected": [asdict(item) for item in self.rejected],
            "pending_returns": list(self.pending_returns),
            "conclusions": list(self.conclusions),
            "events_seen": self.events_seen,
        }

    @classmethod
    def from_dict(cls, data: dict, plan: CompilePlan):
        room = cls(plan, data["class_id"])
        room.connected = data["connected"]
        room.credentials = {
            rid: CredentialRecord(**item) for rid, item in data["credentials"].items()
        }
        room.assessments = {
            name: AssessmentRecord(**item) for name, item in data["assessments"].items()
        }
        room.awarded_skills = dict(data["awarded_skills"])
        room.rejected = [RejectedAction(**item) for item in data.get("rejected", [])]
        room.pending_returns = [tuple(x) for x in data.get("pending_returns", [])]
        room.conclusions = list(data.get("conclusions", []))
        room.events_seen = data.get("events_seen", 0)
        return room


@dataclass
class HandoffReport:
    from_class: str
    to_class: str
    old_conclusions: list
    ledger: list
    usable: dict
    consumed_locked: list
    pending: list
    next_lessons: list
    skill_results: list

    @classmethod
    def build(cls, room: Classroom, new_class_id: str):
        ledger = [
            {"rid": rec.rid, "name": rec.name, "kind": rec.kind, "状态": rec.display()}
            for rec in room.credentials.values()
        ]
        locked = [
            rid for rid, rec in room.credentials.items()
            if rec.status == CONSUMED_STATUS
        ]
        pending = [
            {"rid": rid, "holder": holder}
            for rid, holder in room.pending_returns
        ] + [
            {"rid": rid, "holder": rec.holder, "回执": "未到"}
            for rid, rec in room.credentials.items() if rec.pending_receipt
        ]
        return cls(
            room.class_id,
            new_class_id,
            list(room.conclusions) + [
                f"已承认能力：{', '.join(sorted(room.awarded_skills)) or '无'}"
            ],
            ledger,
            {name: list(rids) for name, rids in room.usable_credentials().items()},
            locked,
            pending,
            room.next_lessons(),
            [asdict(r) for r in room.evaluate_skills()],
        )
