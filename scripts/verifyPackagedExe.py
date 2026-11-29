"""
验证 Nuitka 打包出的 MineBox.exe 能正常启动。

做法：用隔离的 APPDATA 和临时素材库启动 exe，等待窗口保持运行，
再检查库文件与启动日志，最后终止进程树。

用法：
    python scripts/verifyPackagedExe.py --exe dist/nuitka/standalone/MineBox.exe
    python scripts/verifyPackagedExe.py --exe dist/nuitka/onefile/MineBox.exe --wait 12
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import psutil

DEFAULT_CONFIG_DIR_NAME = "素材管理器"


def terminateTree(process: subprocess.Popen) -> None:
    """
    终止 exe 及其子进程（onefile 模式会派生真实业务进程）。

    :param process: 已启动的进程
    """
    if process.poll() is not None:
        return
    try:
        parent = psutil.Process(process.pid)
        targets = parent.children(recursive=True) + [parent]
        for target in targets:
            target.terminate()
        _, alive = psutil.wait_procs(targets, timeout=10)
        for target in alive:
            target.kill()
    except psutil.Error:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def verify(exe: Path, waitSeconds: int) -> None:
    """
    执行一次启动验证。

    :param exe: 待验证的可执行文件
    :param waitSeconds: 启动后等待窗口保持的秒数
    """
    exe = exe.resolve()
    if not exe.is_file():
        raise SystemExit(f"找不到 exe：{exe}")

    with tempfile.TemporaryDirectory(prefix="minebox_verify_") as tempName:
        tempRoot = Path(tempName)
        appData = tempRoot / "appdata"
        configDir = appData / DEFAULT_CONFIG_DIR_NAME
        configDir.mkdir(parents=True)
        library = tempRoot / "library"
        library.mkdir()

        config = {
            "libraryRoot": str(library),
            "theme": "system",
            "showPreview": True,
            "viewMode": "grid",
        }
        (configDir / "config.json").write_text(
            json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        environment = os.environ.copy()
        environment["APPDATA"] = str(appData)
        buildTemp = Path("C:/nkbuild/tmp")
        if buildTemp.is_dir():
            environment["TEMP"] = str(buildTemp)
            environment["TMP"] = str(buildTemp)

        process = subprocess.Popen([str(exe)], cwd=tempRoot, env=environment)
        try:
            time.sleep(waitSeconds)
            if process.poll() is not None:
                raise SystemExit(f"{exe.name} 在 {waitSeconds}s 内退出，退出码 {process.returncode}")

            logPath = library / "app.log"
            if not logPath.is_file():
                raise SystemExit(f"{exe.name} 未写入启动日志：{logPath}")

            logText = logPath.read_text(encoding="utf-8", errors="replace")
            if "启动，素材库位置" not in logText:
                raise SystemExit(f"{exe.name} 日志中缺少启动记录：{logText[-1000:]}")

            if not (library / "library.json").is_file():
                raise SystemExit(f"{exe.name} 未初始化 library.json")

            print(f"验证通过：{exe}")
            print(f"  进程保持运行 {waitSeconds}s，日志与素材库文件均已生成")
        finally:
            terminateTree(process)


def main() -> int:
    """
    命令行入口。

    :return: 进程退出码
    """
    parser = argparse.ArgumentParser(description="验证打包后的 MineBox.exe")
    parser.add_argument("--exe", required=True, help="待验证 exe 路径")
    parser.add_argument("--wait", type=int, default=10, help="启动后观察秒数，默认 10")
    args = parser.parse_args()
    verify(Path(args.exe), args.wait)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
