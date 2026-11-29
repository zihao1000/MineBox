"""
使用 Nuitka 构建 MineBox 的 Windows 发行版。

支持两种模式：
- standalone：多文件目录，构建输出 dist/nuitka/standalone/main.dist/MineBox.exe
- onefile：单文件，构建输出 dist/nuitka/onefile/MineBox.exe

当前发行成品已移至 dist/OneDir/ 与 dist/OneFile/，不再从 dist/nuitka/ 分发。

用法：
    python scripts/buildNuitka.py                 # 两种都构建
    python scripts/buildNuitka.py --mode standalone
    python scripts/buildNuitka.py --mode onefile
    python scripts/buildNuitka.py --python "C:/path/to/python.exe"

前置条件：该 Python 环境已安装 nuitka、PyQt5、PyQt5-Qsci，且系统有可用 C 编译器。

Windows 中文路径的三个坑（由脚本自动处理）：
1. winlibs 的 ccache 扫描到中文 PATH 会抛 `Illegal byte sequence`。
   使用 C:/NuitkaCache 中已禁用 ccache 的编译器副本；不要在含中文的路径放编译器。
2. Nuitka 缓存与 TEMP 默认在用户目录（含中文），统一重定向到 C:/NuitkaCache、
   C:/nkbuild/tmp。
3. 项目路径含中文，用目录联接 C:/nkbuild/minebox 指向项目根作为构建入口。
   联接与真实路径是同一物理目录，因此必须用 os.path.realpath 判等，跳过产物复制，
   否则自我复制会把 exe 截断为 0 字节。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FINAL_OUTPUT_ROOT = PROJECT_ROOT / "dist" / "nuitka"

CACHE_DIR = Path("C:/NuitkaCache")
BUILD_ROOT = Path("C:/nkbuild")
BUILD_TEMP = BUILD_ROOT / "tmp"
BUILD_WORK = BUILD_ROOT / "work"
SOURCE_LINK = BUILD_ROOT / "minebox"


def samePhysicalPath(left: Path, right: Path) -> bool:
    """
    判断两个路径是否指向同一物理位置（解析联接与符号链接）。

    :param left: 路径一
    :param right: 路径二
    :return: 同一物理位置时返回 True
    """
    return Path(os.path.realpath(left)) == Path(os.path.realpath(right))


def prepareBuildEnvironment() -> Path:
    """
    准备 ASCII 构建环境：缓存、TEMP、工作目录与项目目录联接。

    :return: 用于 Nuitka 的 ASCII 源码根目录
    """
    if not CACHE_DIR.is_dir():
        raise SystemExit(f"缺少编译器缓存目录：{CACHE_DIR}")

    for directory in (BUILD_TEMP, BUILD_WORK):
        directory.mkdir(parents=True, exist_ok=True)

    os.environ["NUITKA_CACHE_DIR"] = str(CACHE_DIR)
    os.environ["TEMP"] = str(BUILD_TEMP)
    os.environ["TMP"] = str(BUILD_TEMP)

    if not SOURCE_LINK.exists():
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(SOURCE_LINK), str(PROJECT_ROOT)],
            check=True,
        )

    if not samePhysicalPath(SOURCE_LINK, PROJECT_ROOT):
        raise SystemExit(f"目录联接 {SOURCE_LINK} 未指向 {PROJECT_ROOT}")

    print(f"[build] 构建入口：{SOURCE_LINK}", flush=True)
    return SOURCE_LINK


def buildCommand(
    mode: str, python: str, sourceRoot: Path, buildOutputRoot: Path, jobs: int | None
) -> list[str]:
    """
    拼接单个模式的 Nuitka 命令。

    :param mode: standalone 或 onefile
    :param python: 用于运行 Nuitka 的 Python 解释器
    :param sourceRoot: 源码目录
    :param buildOutputRoot: 构建输出根目录
    :param jobs: 并行编译任务数，None 表示交给 Nuitka 决定
    :return: 可直接传给 subprocess 的参数列表
    """
    assetDir = sourceRoot / "assets"
    command = [
        python,
        "-m",
        "nuitka",
        f"--mode={mode}",
        "--enable-plugin=pyqt5",
        f"--include-data-dir={assetDir}=assets",
        f"--windows-icon-from-ico={assetDir / 'app-dark.ico'}",
        "--windows-console-mode=disable",
        "--output-filename=MineBox.exe",
        f"--output-dir={buildOutputRoot / mode}",
        "--assume-yes-for-downloads",
    ]
    if jobs is not None:
        command.append(f"--jobs={jobs}")
    command.append(str(sourceRoot / "main.py"))
    return command


def runBuild(
    mode: str,
    python: str,
    sourceRoot: Path,
    jobs: int | None,
    clean: bool,
) -> None:
    """
    执行一种模式的构建。

    :param mode: standalone 或 onefile
    :param python: Python 解释器路径
    :param sourceRoot: 源码目录（目录联接）
    :param jobs: 并行编译任务数
    :param clean: 构建前是否清空输出目录
    """
    buildDir = sourceRoot / "dist" / "nuitka" / mode
    finalDir = FINAL_OUTPUT_ROOT / mode
    if clean and buildDir.exists():
        shutil.rmtree(buildDir)
    buildDir.mkdir(parents=True, exist_ok=True)

    command = buildCommand(mode, python, sourceRoot, FINAL_OUTPUT_ROOT, jobs)
    print(f"[{mode}] 开始构建：{' '.join(command)}", flush=True)

    logPath = buildDir / "build.log"
    with logPath.open("w", encoding="utf-8", errors="replace") as logFile:
        process = subprocess.Popen(
            command,
            cwd=BUILD_WORK,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None
        for line in process.stdout:
            logFile.write(line)
            print(f"[{mode}] {line}", end="", flush=True)
        returnCode = process.wait()

    if returnCode != 0:
        raise SystemExit(f"[{mode}] 构建失败，退出码 {returnCode}，日志：{logPath}")

    # standalone 模式把可执行文件和依赖放进 main.dist/，onefile 直接放在输出目录。
    relativeExe = Path("main.dist/MineBox.exe") if mode == "standalone" else Path("MineBox.exe")
    exePath = buildDir / relativeExe
    if not exePath.is_file():
        raise SystemExit(f"[{mode}] 构建结束但未找到 {exePath}")
    if exePath.stat().st_size == 0:
        raise SystemExit(f"[{mode}] 生成的 exe 为 0 字节：{exePath}")

    # 联接与真实目录是同一物理位置，复制会截断文件，必须跳过。
    if not samePhysicalPath(buildDir, finalDir):
        if finalDir.exists():
            shutil.rmtree(finalDir)
        finalDir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(buildDir, finalDir)

    finalExe = finalDir / relativeExe
    print(f"[{mode}] 构建完成：{finalExe}", flush=True)
    print(f"[{mode}] 启动文件：{finalExe}", flush=True)


def main() -> int:
    """
    命令行入口。

    :return: 进程退出码
    """
    parser = argparse.ArgumentParser(description="使用 Nuitka 构建 MineBox")
    parser.add_argument(
        "--mode",
        choices=("standalone", "onefile", "both"),
        default="both",
        help="构建模式，默认两种都构建",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="运行 Nuitka 的 Python 解释器，默认当前解释器",
    )
    parser.add_argument("--jobs", type=int, default=None, help="并行编译任务数")
    parser.add_argument("--clean", action="store_true", help="构建前清空输出目录")
    args = parser.parse_args()

    python = str(Path(args.python).resolve())
    sourceRoot = prepareBuildEnvironment()
    modes = ("standalone", "onefile") if args.mode == "both" else (args.mode,)
    for mode in modes:
        runBuild(mode, python, sourceRoot, args.jobs, args.clean)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
