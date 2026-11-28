"""交接包校验与命令行端到端测试。"""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mentorlang.bundle import BundleError, read_bundle, write_bundle

ROOT = Path(__file__).resolve().parent.parent


class BundleTests(unittest.TestCase):
    def test_reads_original_samples(self):
        source, records, files = read_bundle(ROOT / "samples")
        self.assertEqual(source.encode("utf-8"), (ROOT / "samples" / "lesson.txt").read_bytes())
        self.assertIn("resources", records)
        self.assertIn("lesson.txt", files)

    def test_rejects_tampered_source(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "pkg"
            shutil.copytree(ROOT / "samples", target)
            lesson = target / "lesson.txt"
            lesson.write_bytes(lesson.read_bytes() + b"\n")
            with self.assertRaisesRegex(BundleError, "lesson.txt"):
                read_bundle(target)

    def test_rejects_missing_manifest(self):
        with TemporaryDirectory() as folder:
            (Path(folder) / "lesson.txt").write_text("resource r : shared\n", encoding="utf-8")
            with self.assertRaisesRegex(BundleError, "bundle.json"):
                read_bundle(folder)

    def test_write_then_read_roundtrip(self):
        with TemporaryDirectory() as folder:
            pkg = Path(folder) / "out"
            write_bundle(pkg, {"lesson.txt": "resource r : shared\n".encode("utf-8")})
            source, records, _ = read_bundle(pkg)
            self.assertIn("resource", source)
            index = json.loads((pkg / "bundle.json").read_text(encoding="utf-8"))
            self.assertIn("lesson.txt", index["sha256"])

    def test_untrusted_planted_module_is_never_imported(self):
        # 交换目录中植入 json.py：读取流程只做字节与 JSON 解析，不应把该目录加入 sys.path
        with TemporaryDirectory() as folder:
            pkg = Path(folder) / "evil"
            shutil.copytree(ROOT / "samples", pkg)
            (pkg / "json.py").write_text("raise RuntimeError('planted module executed')\n")
            source, records, _ = read_bundle(pkg)
            self.assertIn("resource", source)
            self.assertIsInstance(records, dict)


class CliTests(unittest.TestCase):
    """通过 ``python -I`` 子进程运行，模拟教师在隔离模式下处理不可信交换包。"""

    def run_cli(self, *args):
        # -I 隔离模式不含当前目录，直接以绝对路径运行包入口
        entry = ROOT / "mentorlang" / "__main__.py"
        return subprocess.run(
            [sys.executable, "-I", str(entry), *args],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_inspect_valid_course(self):
        proc = self.run_cli("inspect", "samples/exchange_valid/lesson.txt")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("编译通过", proc.stdout)
        self.assertIn("可继续共享的参考", proc.stdout)

    def test_inspect_conflict_course_fails_and_names_sources(self):
        proc = self.run_cli("inspect", "samples/exchange_conflict/lesson.txt")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("double-assessment", proc.stdout)
        # 诊断要告诉老师是哪个考核、哪个来源冲突
        self.assertIn("复核考核", proc.stdout)

    def test_start_handoff_examine_flow(self):
        with TemporaryDirectory() as folder:
            state = str(Path(folder) / "room.json")
            successor = str(Path(folder) / "next.json")

            proc = self.run_cli("start", "samples/exchange_valid", "L10", "--state", state)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("凭据台账", proc.stdout)

            proc = self.run_cli("handoff", "samples/exchange_valid", state, "L20", "--output", successor)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("转班报告", proc.stdout)
            self.assertIn("已锁定不得再用", proc.stdout)

            proc = self.run_cli("examine", "samples/exchange_valid", state)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("校务承认", proc.stdout)

    def test_start_rejects_bad_bundle_hash(self):
        with TemporaryDirectory() as folder:
            pkg = Path(folder) / "bad"
            shutil.copytree(ROOT / "samples", pkg)
            (pkg / "records.json").write_text("{}", encoding="utf-8")
            proc = self.run_cli("start", str(pkg), "Lx")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("交接校验不一致", proc.stdout)

    def test_json_output(self):
        proc = self.run_cli("inspect", "samples/exchange_valid/lesson.txt", "--json")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["课程结论"], "编译通过")
        self.assertIsInstance(payload["路径分析"], list)


if __name__ == "__main__":
    unittest.main()
