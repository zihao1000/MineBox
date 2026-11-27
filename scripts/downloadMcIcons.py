"""
把红河素材站的 Minecraft 图标批量导入素材库。

用法：
    python scripts/downloadMcIcons.py "F:/素材管理"

流程：拉取图标清单与中文名 → 并发下载到暂存目录 →
复用项目导入链路（哈希去重、复制入库、生成缩略图）→
统一设置分类「图标/MC/物品图标」与标签「图标」→ 落盘索引。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import app.config as appConfig
from app.core.importer import importFiles, scanFiles
from app.core.repository import MaterialRepository
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryStore

SITE = "https://honghemc.cn"
ASSETS_URL = f"{SITE}/assets.json?v=262"
NAMES_URL = f"{SITE}/zh_names.json?v=1"
TARGET_CATEGORY = ["图标", "MC", "物品图标"]
TARGET_TAGS = ["图标"]
MAX_WORKERS = 8
RETRY = 3


def fetchJson(url: str) -> object:
    """
    拉取并解析 JSON。

    :param url: 地址
    :return: 解析结果
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0", "Referer": f"{SITE}/app/index.html"}
    )
    with urllib.request.urlopen(request, timeout=40) as response:
        return json.loads(response.read().decode("utf-8"))


def download(url: str, target: Path) -> int:
    """
    下载单个文件，失败重试。

    :param url: 源地址
    :param target: 目标路径
    :return: 写入字节数
    """
    lastError: Exception | None = None
    for _attempt in range(RETRY):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": f"{SITE}/app/index.html",
                },
            )
            with urllib.request.urlopen(request, timeout=40) as response:
                payload = response.read()
            if not payload:
                raise ValueError("空响应")
            target.write_bytes(payload)
            return len(payload)
        except Exception as error:  # noqa: BLE001 - 网络异常种类多，统一重试
            lastError = error
    raise RuntimeError(f"下载失败：{url}（{lastError}）")


def buildItemUrl(item: dict) -> str:
    """
    按站点规则拼出原图地址。

    :param item: assets.json 中的条目
    :return: 绝对地址
    """
    parts = (
        [item["category"], item["subcategory"], item["file"]]
        if item.get("subcategory")
        else [item["category"], item["file"]]
    )
    encoded = "/".join(urllib.parse.quote(part) for part in parts)
    return f"{SITE}/images/{encoded}"


def sanitizeName(name: str) -> str:
    """
    清洗素材名中的非法文件名字符。

    :param name: 原始名称
    :return: 可用作文件名的名称
    """
    cleaned = "".join("_" if char in '\\/:*?"<>|' else char for char in name).strip()
    return cleaned or "图标"


def buildStageName(item: dict, zhNames: dict, used: set[str]) -> str:
    """
    生成暂存文件名（即最终素材名），重名加序号。

    :param item: 图标条目
    :param zhNames: 中文名映射
    :param used: 已占用的名称集合
    :return: 不含扩展名的素材名
    """
    raw = zhNames.get(item["file"]) or Path(item["file"]).stem.replace("_", " ")
    base = sanitizeName(raw)
    candidate = base
    index = 2
    while candidate.lower() in used:
        candidate = f"{base} {index}"
        index += 1
    used.add(candidate.lower())
    return candidate


def main() -> int:
    """
    执行下载与入库。

    :return: 进程退出码
    """
    parser = argparse.ArgumentParser(description="导入红河素材站 Minecraft 图标")
    parser.add_argument("libraryRoot", help="素材库根目录，如 F:/素材管理")
    parser.add_argument(
        "--skipDownload",
        action="store_true",
        help="跳过下载，仅把暂存目录里已有的文件导入库（用于网络中断后先入库）",
    )
    args = parser.parse_args()
    libraryRoot = Path(args.libraryRoot)
    if not libraryRoot.exists():
        print(f"库目录不存在：{libraryRoot}")
        return 1

    if args.skipDownload:
        stageDir = Path(tempfile.gettempdir()) / "mcIconsStage"
        if not stageDir.exists() or not any(stageDir.iterdir()):
            print("暂存目录为空，无法跳过下载")
            return 1
        print(f"跳过下载，直接导入暂存目录 {stageDir}")
        return importStage(stageDir, libraryRoot)

    print("拉取图标清单…")
    assets = fetchJson(ASSETS_URL)
    files = next(group["files"] for group in assets if group.get("files"))
    zhNames = fetchJson(NAMES_URL)
    print(f"清单 {len(files)} 条，中文名 {len(zhNames)} 条")

    # 固定暂存目录：中断后重跑可断点续传，避免重复下载
    stageDir = Path(tempfile.gettempdir()) / "mcIconsStage"
    stageDir.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    tasks: list[tuple[dict, Path]] = []
    for item in files:
        name = buildStageName(item, zhNames, used)
        tasks.append((item, stageDir / f"{name}{Path(item['file']).suffix.lower() or '.png'}"))

    done = 0
    skipped = 0
    failed: list[str] = []
    pending = [(item, target) for item, target in tasks if not (target.exists() and target.stat().st_size > 0)]
    skipped = len(tasks) - len(pending)
    print(f"断点续传：已有 {skipped} 个，待下载 {len(pending)} 个")
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {
            pool.submit(download, buildItemUrl(item), target): item for item, target in pending
        }
        for future in as_completed(futures):
            item = futures[future]
            try:
                future.result()
                done += 1
            except Exception as error:  # noqa: BLE001 - 单条失败不中断整体
                failed.append(f"{item['file']}: {error}")
            if done % 200 == 0 and done:
                print(f"  已下载 {done}/{len(files)}")
    print(f"下载完成：本次成功 {done}，跳过已有 {skipped}，失败 {len(failed)}")
    for line in failed[:10]:
        print("  失败:", line)

    return importStage(stageDir, libraryRoot)


def importStage(stageDir: Path, libraryRoot: Path) -> int:
    """
    把暂存目录里的文件导入素材库。

    :param stageDir: 暂存目录
    :param libraryRoot: 库根目录
    :return: 退出码
    """
    print("扫描暂存目录…")
    plan = scanFiles(sorted(stageDir.iterdir()), appConfig.MAX_FILE_SIZE)
    store = LibraryStore(libraryRoot)
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()
    vault = FileVault(libraryRoot)
    existing = {item.sha256 for item in repository.getMaterials() if item.sha256}

    print("导入素材库（哈希去重、复制、生成缩略图）…")
    materials, result = importFiles(
        plan.known, TARGET_CATEGORY, existing, vault, appConfig.MAX_FILE_SIZE
    )
    print(f"  入库 {len(materials)} 条，跳过重复 {getattr(result, 'duplicate', 0)}")

    repository.addMaterials(materials)
    repository.registerFolders([TARGET_CATEGORY])
    repository.addTagsToMaterials([item.id for item in materials], TARGET_TAGS)
    repository.save()
    print(f"库已保存：{len(repository.getMaterials())} 条素材")

    shutil.rmtree(stageDir, ignore_errors=True)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
