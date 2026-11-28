"""测试入口：在 ``python -I`` 隔离模式下显式加入项目根目录后运行全部测试。

用法：python -I run_tests.py
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# 先加载包，再发现测试，避免交换包中的同名文件干扰模块解析
import mentorlang  # noqa: F401,E402

LOADER = unittest.TestLoader()
suite = unittest.TestSuite()
suite.addTests(LOADER.loadTestsFromName("tests.test_analyzer"))
suite.addTests(LOADER.loadTestsFromName("tests.test_runtime"))
suite.addTests(LOADER.loadTestsFromName("tests.test_bundle_cli"))
suite.addTests(LOADER.loadTestsFromName("test_source_bundle"))

result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
