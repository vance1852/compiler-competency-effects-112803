"""读取外站交换来的课程包。

交换包是不可信数据：目录中可能出现同名标准库模块等植入文件，因此
- 每个交换包放在独立目录，调用方负责不把它放进 ``sys.path``；
- 本模块只做字节读取、SHA-256 核对和 JSON 解析，绝不执行包内代码；
- 兼容原有 samples 两文件结构（lesson.txt + records.json）与多文件结构。
"""

import hashlib
import json
from pathlib import Path


class BundleError(Exception):
    """交接包结构或校验失败。"""


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def read_bundle(folder):
    """核对并读取交换包，返回 (课程源文本, 模拟事件字典, 原始文件表)。"""
    root = Path(folder)
    if not root.is_dir():
        raise BundleError(f"交换目录不存在：{folder}")

    index_file = root / "bundle.json"
    if not index_file.exists():
        raise BundleError("缺少 bundle.json 交接清单")
    try:
        index = json.loads(index_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BundleError(f"bundle.json 不是合法 JSON：{exc}") from exc

    hashes = index.get("sha256")
    if not isinstance(hashes, dict) or not hashes:
        raise BundleError("bundle.json 中缺少 sha256 文件清单")

    files = {}
    for filename, expected in hashes.items():
        path = root / filename
        if not path.is_file():
            raise BundleError(f"清单声明的文件缺失：{filename}")
        raw = path.read_bytes()
        actual = _sha256(raw)
        if actual != expected:
            raise BundleError(f"交接校验不一致 {filename}（期望 {expected[:12]}…，实际 {actual[:12]}…）")
        files[filename] = raw

    lesson_name = index.get("lesson_file") or "lesson.txt"
    if lesson_name not in files:
        raise BundleError(f"清单未包含课程源文本 {lesson_name}")
    source = files[lesson_name].decode("utf-8")

    records_name = index.get("records_file") or "records.json"
    records = {}
    if records_name in files:
        try:
            records = json.loads(files[records_name].decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise BundleError(f"{records_name} 不是合法 JSON：{exc}") from exc

    return source, records, files


def write_bundle(folder, files: dict):
    """写出一个带 SHA-256 清单的交换包（files: 文件名 -> 字节串）。"""
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for filename, raw in files.items():
        (root / filename).write_bytes(raw)
        hashes[filename] = _sha256(raw)
    (root / "bundle.json").write_text(
        json.dumps({"sha256": hashes}, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return hashes
