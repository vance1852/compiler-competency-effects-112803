"""教师命令行：检查课程、开课、接手、进行考核。

子命令
------
inspect  编译并诊断课程文本，输出凭据流路径与冲突来源
start    校验交换包并在模拟课堂回放事件，建立班级台账
handoff  中途转班，输出旧班结论、可用凭据与下一课段
examine  校务侧能力承认，完整合格才承认，部分合格列出具体缺口
"""

import argparse
import json
import sys
from pathlib import Path

from .analyzer import compile_source
from .bundle import BundleError, read_bundle
from .parser import ParseError
from .lexer import LexError
from .runtime import Classroom


def _emit(data, as_json):
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(_render_text(data))


def _render_text(data, indent=0):
    pad = "  " * indent
    lines = []
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, (dict, list)):
                lines.append(f"{pad}{key}:")
                text = _render_text(value, indent + 1)
                if text.strip():
                    lines.append(text)
            else:
                lines.append(f"{pad}{key}: {value}")
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, (dict, list)):
                lines.append(_render_text(item, indent))
            else:
                lines.append(f"{pad}- {item}")
    else:
        lines.append(f"{pad}{data}")
    return "\n".join(lines)


def _compile_or_fail(source):
    try:
        plan = compile_source(source)
    except (LexError, ParseError) as exc:
        return None, {"编译失败": str(exc)}
    return plan, None


def cmd_inspect(args):
    source = Path(args.source).read_text(encoding="utf-8")
    plan, fail = _compile_or_fail(source)
    if fail is not None:
        _emit(fail, args.json)
        return 2

    diagnostics = [
        {
            "级别": d.severity,
            "代号": d.code,
            "说明": d.message,
            "行号": d.line,
            "分支路径": list(d.branch),
            "来源标注": list(d.origin),
        }
        for d in plan.diagnostics
    ]
    paths = [
        {
            "路径": list(info.trace) or ["课程主线"],
            "凭据状态": info.states,
            "已完成考核": info.assessments,
            "已承认能力": list(info.awarded),
        }
        for info in plan.paths
    ]
    result = {
        "课程结论": "编译通过" if plan.valid else "存在编译错误",
        "错误数": len(plan.errors),
        "警告数": len(plan.warnings),
        "诊断": diagnostics,
        "路径分析": paths,
        "可继续共享的参考": list(plan.shareable),
        "课段参数类型": plan.param_kinds,
    }
    _emit(result, args.json)
    return 0 if plan.valid else 1


def _load_bundle(directory):
    source, records, _ = read_bundle(directory)
    return source, records


def cmd_start(args):
    try:
        source, records = _load_bundle(args.bundle)
    except BundleError as exc:
        _emit({"交接包错误": str(exc)}, args.json)
        return 2
    plan, fail = _compile_or_fail(source)
    if fail is not None:
        _emit(fail, args.json)
        return 2
    if not plan.valid and not args.force:
        _emit(
            {"拒绝开课": "课程存在编译错误，可先用 inspect 查看，或加 --force 仅做语法演练"},
            args.json,
        )
        return 1

    room = Classroom(plan, args.class_id, records.get("resources"))
    room.replay(records)
    state_path = Path(args.state)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(room.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    result = {
        "班级": args.class_id,
        "连接状态": "在线" if room.connected else "临时断开",
        "凭据台账": [
            {"编号": rec.rid, "名称": rec.name, "类型": rec.kind, "状态": rec.display()}
            for rec in room.credentials.values()
        ],
        "已完成考核": {
            name: {"凭据": rec.consumed_rid, "班级": rec.class_id, "作废": rec.voided}
            for name, rec in room.assessments.items()
        },
        "被拒绝的动作": [
            {"事件": item.event, "原因": item.reason} for item in room.rejected
        ],
        "状态文件": str(state_path),
    }
    _emit(result, args.json)
    return 0


def _restore(plan, state_file):
    data = json.loads(Path(state_file).read_text(encoding="utf-8"))
    return Classroom.from_dict(data, plan)


def cmd_handoff(args):
    try:
        source, _ = _load_bundle(args.bundle)
    except BundleError as exc:
        _emit({"交接包错误": str(exc)}, args.json)
        return 2
    plan, fail = _compile_or_fail(source)
    if fail is not None:
        _emit(fail, args.json)
        return 2
    room = _restore(plan, args.state)
    report, successor = room.handoff(args.new_class)
    out_path = Path(args.output)
    out_path.write_text(
        json.dumps(successor.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    payload = {
        "转班报告": {
            "原班": report.from_class,
            "接班": report.to_class,
            "旧班结论": report.old_conclusions,
            "凭据台账": report.ledger,
            "手中仍可用": report.usable,
            "已锁定不得再用": report.consumed_locked,
            "未达回执": report.pending,
            "新班可接课段": [
                {"课段": name, "缺口": list(missing) or "可直接进入"}
                for name, missing in report.next_lessons
            ],
            "能力评估": report.skill_results,
        },
        "接班状态文件": str(out_path),
    }
    _emit(payload, args.json)
    return 0


def cmd_examine(args):
    try:
        source, _ = _load_bundle(args.bundle)
    except BundleError as exc:
        _emit({"交接包错误": str(exc)}, args.json)
        return 2
    plan, fail = _compile_or_fail(source)
    if fail is not None:
        _emit(fail, args.json)
        return 2
    room = _restore(plan, args.state)
    results = room.evaluate_skills()
    payload = {
        "班级": room.class_id,
        "校务承认": [
            {
                "能力": r.skill,
                "结论": "承认" if r.awarded else "暂不承认",
                "已满足": list(r.fulfilled),
                "具体缺口": list(r.gaps),
            }
            for r in results
        ],
        "练习保留": [
            item.reason for item in room.rejected if "缺口" in item.reason
        ],
    }
    _emit(payload, args.json)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="mentorlang",
        description="带教脚本语言：编译期凭据流分析与模拟课堂运行",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="编译并诊断课程文本")
    p_inspect.add_argument("source", help="课程源文本路径")
    p_inspect.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_inspect.set_defaults(func=cmd_inspect)

    p_start = sub.add_parser("start", help="校验交换包并开课")
    p_start.add_argument("bundle", help="交换包目录（含 bundle.json）")
    p_start.add_argument("class_id", help="本班编号（虚构）")
    p_start.add_argument("--state", default="workspace_state/classroom.json", help="状态文件路径")
    p_start.add_argument("--force", action="store_true", help="课程有编译错误时仍强制回放")
    p_start.add_argument("--json", action="store_true")
    p_start.set_defaults(func=cmd_start)

    p_hand = sub.add_parser("handoff", help="中途转班并生成接手报告")
    p_hand.add_argument("bundle", help="交换包目录")
    p_hand.add_argument("state", help="原班状态文件")
    p_hand.add_argument("new_class", help="接班班级编号（虚构）")
    p_hand.add_argument("--output", default="workspace_state/successor.json", help="接班状态文件")
    p_hand.add_argument("--json", action="store_true")
    p_hand.set_defaults(func=cmd_handoff)

    p_exam = sub.add_parser("examine", help="校务侧能力承认与缺口")
    p_exam.add_argument("bundle", help="交换包目录")
    p_exam.add_argument("state", help="班级状态文件")
    p_exam.add_argument("--json", action="store_true")
    p_exam.set_defaults(func=cmd_examine)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
