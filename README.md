# 康复带教凭据语言 mentorlang

一门用 Python 标准库实现的可编译带教脚本语言。教师在本地编写课程文本，编译器做路径敏感的
凭据流分析，运行期在模拟课堂中维护凭据台账并支持中途转班。所有课程、编号、班级均为虚构，
仅演练带教凭据的使用，不涉及任何真实学员或业务数据。

## 领域模型：三类凭据

| 声明 | 语义 | 复用规则 |
| --- | --- | --- |
| `resource 名称 : shared` | 可复制的参考 | 可反复 `copy`/`observe`，无待办时始终可共享 |
| `resource 名称 : borrowable` | 借阅后需归还的观摩材料 | `borrow` 后必须 `return`，可按作用域 `renew`、由教师 `reclaim` |
| `resource 名称 : affine` | 必须独立核对的签认凭据 | 一份只能计入一个正式考核，`consume` 后任何班级不得再算一次 |

## 语言一览

```text
resource 示范手册 : shared
resource 观摩录像 : borrowable
resource 独立签认单 : affine

lesson 观摩课(观摩录像) {
  borrow 观摩录像 scope        # scope 表示按课段作用域借阅，退出前须归还
  observe 观摩录像
  copy 示范手册
  return 观摩录像
}

lesson 独立操作(独立签认单) {
  borrow 独立签认单
  return 独立签认单
  consume 独立签认单 in 适应考核   # 交回后才能由指导教师签认
}

call 观摩课(观摩录像)
if assisted then { call 独立操作(独立签认单) } else { observe 观摩录像 }
award 迁移适应能力 requires 适应考核
transfer lesson to 康复二站
```

语句：`borrow [scope]`、`return`、`observe`、`copy`、`consume ... in 考核`、
`call 课段(实参...)`、`if 条件 then { } else { }`（条件支持 `assisted` 或
`分数 >= 数字` 等比较）、`award 能力 requires 考核...`、`transfer lesson to 班级`。
`#` 到行尾为注释，标识符支持中文。

## 编译期：凭据流分析与诊断

`inspect` 对每条学生路径做符号执行，追踪凭据处于未开始/借用中/已用尽/可共享，并在路径汇合点
做来源比对。

- **重复计用**：同一份 affine 凭据两次 `consume` → `double-assessment`，诊断点名考核与来源行；
- **分支别名冲突**：两路看似都 `return`，但来源标注不同 → `branch-alias-conflict`，说明退出
  嵌套课段后无法确认还是同一项凭据；
- **部分分支用尽** → `branch-consume-conflict`；同一考核在不同分支由不同凭据签认
  → `assessment-source-conflict` / `global-assessment-conflict`；
- **课段泄漏**：退出课段时参数仍借用 → `leak-borrowed`；
- **能力缺口**：课程存在合法路径不代表所有学生能完成，无法兑现的路径给 `award-gap` 警告，
  列出具体缺失考核；
- 无待办的 shared 参考汇总为「可继续共享的参考」。

每条诊断携带行号、分支路径和来源标注，直接回答「哪一个分支与哪个实际签认来源冲突」。

## 运行期：模拟课堂台账

`start` 回放交换包中的 `trace`/`control`/`teacher_forms` 事件，维护每份物理凭据的状态机。
即使临时断开、返还回执迟到，也严格区分三种状态：

- **未开始 not_started**：在库可借；
- **借用中 borrowed**：实物在外；断连期间收到返还记 `pending_receipt`，重连后回执确认；
- **已用尽 consumed**：签认凭据已计入正式考核，锁定不可恢复（迟到回执仅归档）。

支持事件：`borrow` `return` `return_late` `consume` `observe` `copy` `disconnect`
`reconnect` `reclaim`（指导教师实际收回）`renew`（按作用域续借）`transfer_requested`，
以及校务 `share`/`award` 控制和教师 `approve`/`advance` 表单。非法动作进入拒绝清单并说明原因，
不会污染台账。

校务侧只有收到完整合格组合才承认能力；部分合格时保留具体缺口，已完成部分仅作为练习记录。

## 转班接手

`handoff` 产出的报告同时给出接班人必须看到的三件事：

1. **旧班结论**：已承认能力、进阶记录；
2. **手中还可用的凭据**：未开始/已交回可再借，shared 可共享，consumed 列入「已锁定不得再用」；
3. **新班真正能接的下一课段**：按编译计划的参数类型匹配可用凭据，份数不足时写明缺口。

接班状态完整序列化；新班对已锁定凭据再次 `consume` 会被拒绝，已用于正式考核的动作不会被算两次。

## 交换包与不可信数据处理

交换目录是不可信数据：每个包放在独立目录，含 `bundle.json`（各文件 SHA-256 清单）、
课程源文本和模拟事件。读取只做字节核对与 JSON 解析，**绝不执行包内代码**；教师侧统一用
`python -I` 隔离运行，交换目录不进入 `sys.path`，植入的 `json.py` 等同名模块不会被加载
（见 `tests/test_bundle_cli.py::test_untrusted_planted_module_is_never_imported`）。

## 教师命令

```bash
# 编译并诊断课程（返回码 0 通过，1 有编译错误，2 语法/交接包错误）
python -I mentorlang/__main__.py inspect samples/exchange_valid/lesson.txt
python -I mentorlang/__main__.py inspect samples/exchange_conflict/lesson.txt

# 校验交换包并开课，建立班级台账
python -I mentorlang/__main__.py start samples/exchange_valid L10 --state /tmp/ml/room.json

# 中途转班，输出旧班结论/可用凭据/下一课段，并写接班状态
python -I mentorlang/__main__.py handoff samples/exchange_valid /tmp/ml/room.json L20 --output /tmp/ml/next.json

# 校务侧能力承认与缺口
python -I mentorlang/__main__.py examine samples/exchange_valid /tmp/ml/room.json
```

所有命令加 `--json` 输出机器可读结果。

## 测试

仅依赖 Python 3.11+ 标准库。隔离模式下运行全部 64 个测试：

```bash
python -I run_tests.py
```

## 代码结构

```
mentorlang/
  lexer.py       词法分析，记号带行号
  parser.py      递归下降解析，AST 节点见 ast_nodes.py
  analyzer.py    路径敏感凭据流分析、来源标注与编译诊断
  runtime.py     课堂台账状态机、断连/回执、转班、能力承认
  bundle.py      交换包 SHA-256 校验与只读解析
  cli.py         inspect/start/handoff/examine 四个教师动作
samples/
  exchange_valid/      合法课程交换包（含断连、迟到回执、转班）
  exchange_conflict/   含双考核冲突的问题课程交换包
tests/                 编译器、运行期、交接包与命令行测试
```

原有的 `source_bundle.py` 两文件交接工具保持不变，`mentorlang.bundle` 兼容其目录结构。
