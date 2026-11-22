"""
启动流程冒烟：完整跑一遍 main.main() 的装配过程。

把 APPDATA 指向临时目录、预置配置与空库，用不发消息循环的 QApplication
替身执行，验证「读配置 → 确定库位置 → 初始化日志与库文件 → 建窗」整条链路。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

RUN_CYCLES = 5


def main() -> int:
    """
    执行启动流程测试。

    :return: 退出码
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tempName:
        workspace = Path(tempName)
        appDataDir = workspace / "AppData"
        appDataDir.mkdir()
        os.environ["APPDATA"] = str(appDataDir)

        libraryRoot = workspace / "素材库"
        libraryRoot.mkdir()
        configDir = appDataDir / "素材管理器"
        configDir.mkdir()
        (configDir / "config.json").write_text(
            json.dumps({"libraryRoot": str(libraryRoot), "theme": "dark"}, ensure_ascii=False),
            encoding="utf-8",
        )

        from PyQt5.QtWidgets import QApplication

        import main as entryModule

        class TestApplication(QApplication):
            """不发消息循环的 QApplication 替身。"""

            def exec_(self) -> int:
                """
                处理若干轮事件后直接返回。

                :return: 退出码 0
                """
                for _ in range(RUN_CYCLES):
                    self.processEvents()
                for widget in self.topLevelWidgets():
                    widget.close()
                return 0

        entryModule.QApplication = TestApplication
        exitCode = entryModule.main()
        assert exitCode == 0, f"启动返回码异常：{exitCode}"

        libraryFiles = sorted(path.name for path in libraryRoot.iterdir())
        assert "library.json" in libraryFiles, f"未初始化素材库：{libraryFiles}"
        assert "app.log" in libraryFiles, f"未创建日志：{libraryFiles}"
        assert not [path for path in libraryRoot.iterdir() if path.is_dir()], "库内不应有子目录"

        savedConfig = json.loads((configDir / "config.json").read_text(encoding="utf-8"))
        assert savedConfig.get("libraryRoot") == str(libraryRoot), "配置未记录库位置"
        assert savedConfig.get("theme") == "dark", "配置未保留主题"

        for handler in list(logging.getLogger().handlers):
            handler.close()
            logging.getLogger().removeHandler(handler)
        print(f"启动流程通过：{libraryFiles}")

    print("\n启动冒烟测试通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
