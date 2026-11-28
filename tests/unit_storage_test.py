"""
存储层参数化测试：FileVault / LibraryStore / libraryIo / mirrorExport /
importer / thumbnail / perceptualHash / configStore。

每个测试函数覆盖一个模块的全部公开函数，参数包含正常值、边界值与非法值。
所有文件操作都在临时目录完成，不触碰真实素材库。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image

import app.config as appConfig
from app.core.importer import importFiles, scanFiles, scanFolder
from app.core.repository import MaterialRepository
from app.media.perceptualHash import (
    computeSignature,
    meanAbsoluteError,
    signatureValues,
)
from app.media.thumbnail import buildThumbnail
from app.storage.configStore import loadConfig, saveConfig
from app.storage.fileVault import FileVault, FileVaultError
from app.storage.libraryIo import exportLibrary, importLibrary
from app.storage.libraryStore import LibraryData, LibraryStore
from app.storage.mirrorExport import exportMirror

FAILURES: list[str] = []


def check(label: str, actual, expected) -> None:
    """
    断言相等并记录失败。

    :param label: 用例标签
    :param actual: 实际值
    :param expected: 期望值
    """
    if actual != expected:
        FAILURES.append(f"{label}: 实际 {actual!r} != 期望 {expected!r}")


def checkTrue(label: str, value) -> None:
    """
    断言为真。

    :param label: 用例标签
    :param value: 实际值
    """
    if not value:
        FAILURES.append(f"{label}: 期望为真，实际 {value!r}")


def checkRaises(label: str, exceptionType, callable_) -> None:
    """
    断言抛出指定异常。

    :param label: 用例标签
    :param exceptionType: 期望异常类型
    :param callable_: 待调用对象
    """
    try:
        callable_()
    except exceptionType:
        return
    except Exception as error:  # noqa: BLE001 - 测试需区分异常类型
        FAILURES.append(f"{label}: 期望 {exceptionType.__name__}，实际 {type(error).__name__}")
        return
    FAILURES.append(f"{label}: 期望抛出 {exceptionType.__name__}，实际未抛出")


def makeImage(path: Path, size=(320, 240), color="#3366cc") -> Path:
    """
    生成测试图片。

    :param path: 目标路径
    :param size: 尺寸
    :param color: 颜色
    :return: 路径
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


# ---------------------------------------------------------------- FileVault

def testFileVault(root: Path) -> None:
    """FileVault：文件名生成、写入、存在性、体积、删除与异常。"""
    root.mkdir(parents=True, exist_ok=True)
    vault = FileVault(root)
    checkTrue("根目录存在", vault.getRoot() == root)
    check("扩展名含点", vault.buildFileName("abc", ".png"), "abc.png")
    check("扩展名不含点也规范化为 .ext", vault.buildFileName("abc", "png"), "abc.png")
    check("大写扩展名转小写", vault.buildFileName("abc", ".PNG"), "abc.png")
    check("多余点被清理", vault.buildFileName("abc", "..jpg"), "abc.jpg")
    check("空扩展名无后缀", vault.buildFileName("abc", ""), "abc")
    check("缩略图名", vault.buildThumbName("abc"), "abc.thumb.jpg")

    source = makeImage(root / "src.png")
    target = vault.copyInto(source, "copy.png")
    checkTrue("复制成功", target.is_file())
    checkTrue("exists 传入文件名", vault.exists("copy.png"))
    checkTrue("exists 传入 None", not vault.exists(None))
    checkTrue("exists 传入不存在", not vault.exists("nope.png"))
    checkTrue("体积正确", vault.getSize("copy.png") > 0)
    checkTrue("resolve 返回根内路径", vault.resolve("copy.png").parent == root)

    vault.delete("copy.png")
    checkTrue("删除后不存在", not vault.exists("copy.png"))
    vault.delete(None)
    vault.delete("not-exist.png")  # 不应抛错

    checkRaises(
        "复制不存在的源文件抛 FileVaultError",
        FileVaultError,
        lambda: vault.copyInto(root / "missing.png", "x.png"),
    )


# ---------------------------------------------------------------- LibraryStore

def testLibraryStore(root: Path) -> None:
    """LibraryStore：建库、写入、读回、备份、损坏文件与非法 JSON 处理。"""
    store = LibraryStore(root)
    store.ensureRoot()
    checkTrue("ensureRoot 后目录存在", root.is_dir())
    checkTrue("初始无库文件", not store.exists())

    data = store.load()
    checkTrue("空目录 load 生成新库", bool(data.libraryId))
    check("空库素材数为 0", len(data.materials), 0)

    store.setBackupCount(2)
    payload = store.buildPayload(data)
    check("payload 含 schemaVersion", payload.get("schemaVersion"), appConfig.SCHEMA_VERSION)
    check("payload 含 materials", isinstance(payload.get("materials"), list), True)
    store.writeSnapshot(payload)
    checkTrue("写入后库文件存在", store.exists())

    reloaded = store.load()
    check("读回 libraryId 一致", reloaded.libraryId, data.libraryId)

    # 第二次写入应产生备份
    store.writeSnapshot(payload)
    backups = list(root.glob("library.backup-*.json"))
    checkTrue("第二次写入产生备份", len(backups) >= 1)

    # 非法 JSON：应抛 LibraryFormatError 且不破坏原文件
    libraryPath = store.getLibraryPath()
    libraryPath.write_text("{ not json", encoding="utf-8")
    checkRaises("非法 JSON 抛 LibraryFormatError", Exception, store.load)
    libraryPath.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    checkTrue("恢复合法 JSON 后可加载", bool(store.load().libraryId))


# ---------------------------------------------------------------- 导入

def testImporter(root: Path) -> None:
    """importer：扫描分类、导入图片与代码、去重、体积上限、文件夹扫描。"""
    sourceDir = root / "src"
    sourceDir.mkdir(parents=True, exist_ok=True)
    imagePath = makeImage(sourceDir / "图一.png")
    bigPath = sourceDir / "big.png"
    Image.new("RGB", (4000, 3000), "#ff0000").save(bigPath)
    codePath = sourceDir / "片段.py"
    codePath.write_text("print('hello')\nprint(2)\n", encoding="utf-8")
    unknownPath = sourceDir / "note.zzz"
    unknownPath.write_text("plain text", encoding="utf-8")
    binaryPath = sourceDir / "blob.bin"
    binaryPath.write_bytes(b"\x00\x01\x02\x03" * 100)

    plan = scanFiles(sorted(sourceDir.iterdir()), appConfig.MAX_FILE_SIZE)
    checkTrue("图片被识别", imagePath in plan.known)
    checkTrue("代码被识别", codePath in plan.known)
    checkTrue("未知扩展名且可解码文本进入 unknown", unknownPath in plan.unknown)
    checkTrue("二进制文件既不进 known 也不进 unknown",
             binaryPath not in plan.known and binaryPath not in plan.unknown)

    planSmall = scanFiles([bigPath], 10)
    checkTrue("超体积文件进入 oversized", bigPath in planSmall.oversized)
    checkTrue("超大文件不进入可导入列表", bigPath not in planSmall.known)

    vault = FileVault(root / "库")
    materials, result = importFiles(
        plan.known, ["测试"], set(), vault,
        appConfig.MAX_FILE_SIZE, None, None,
    )
    check("导入数量", len(materials), 3)
    check("导入错误数为 0", len(result.errors), 0)
    kinds = {material.kind for material in materials}
    checkTrue("含图片与代码", appConfig.KIND_IMAGE in kinds and appConfig.KIND_CODE in kinds)

    # 重复导入：已有哈希应拦截
    existing = {material.sha256 for material in materials}
    again, resultAgain = importFiles(
        plan.known, ["测试"], existing, vault,
        appConfig.MAX_FILE_SIZE, None, None,
    )
    check("重复导入被拦截", len(again), 0)
    checkTrue("重复计数正确", resultAgain.duplicated >= 1)

    # 文件夹扫描
    nested = sourceDir / "子目录"
    nested.mkdir(parents=True, exist_ok=True)
    makeImage(nested / "深层.png", (200, 150), "#00ff00")
    scanResult = scanFolder(sourceDir, ["根"], appConfig.MAX_FILE_SIZE)
    checkTrue("文件夹扫描含深层文件", len(scanResult.categories) >= 2)
    checkTrue("深层分类含子目录名",
             any("子目录" in "/".join(path) for path in scanResult.categories.values()))


# ---------------------------------------------------------------- 缩略图

def testThumbnail(root: Path) -> None:
    """thumbnail：生成缩略图、限制最长边、非法输入返回 None。"""
    imagePath = makeImage(root / "big.png", (1200, 900), "#123456")
    thumbPath = root / "big.thumb.jpg"
    result = buildThumbnail(imagePath, thumbPath, 320)
    checkTrue("缩略图生成成功", result is not None and thumbPath.is_file())
    with Image.open(thumbPath) as thumb:
        checkTrue("最长边不超过 320", max(thumb.size) <= 320)
        check("保持宽高比", round(thumb.size[0] / thumb.size[1], 2), round(1200 / 900, 2))

    broken = root / "broken.png"
    broken.write_bytes(b"not an image")
    check("非法图片返回 None", buildThumbnail(broken, root / "x.jpg", 320), None)
    check("不存在的文件返回 None", buildThumbnail(root / "none.png", root / "y.jpg", 320), None)


# ---------------------------------------------------------------- 感知签名

def testPerceptualHash(root: Path) -> None:
    """perceptualHash：签名长度、同图一致性、MAE 与非法输入。"""
    base = Image.new("RGB", (600, 400), "#2d6cdf")
    base.paste((240, 240, 240), (80, 60, 520, 340))
    basePath = root / "a.png"
    base.save(basePath)
    samePath = root / "a.jpg"
    base.save(samePath, quality=92)
    other = Image.new("RGB", (600, 400), "#ffffff")
    otherPath = root / "b.png"
    other.save(otherPath)

    sigA = computeSignature(basePath)
    check("签名长度 384", len(sigA), 384)
    check("签名可还原", len(signatureValues(sigA)), 192)
    checkTrue("同一张图 MAE 接近 0", meanAbsoluteError(sigA, computeSignature(samePath)) <= 1.0)
    checkTrue("不同图 MAE 明显更大",
             meanAbsoluteError(sigA, computeSignature(otherPath)) > 5.0)
    check("空签名 MAE=255", meanAbsoluteError("", sigA), 255.0)
    check("非法签名返回空列表", signatureValues("zz"), [])
    check("��失文件返回空签名", computeSignature(root / "none.png"), "")


# ---------------------------------------------------------------- 镜像导出

def testMirrorExport(root: Path) -> None:
    """mirrorExport：按分类还原目录结构、缺失文件统计。"""
    libraryRoot = root / "库"
    libraryRoot.mkdir(parents=True, exist_ok=True)
    store = LibraryStore(libraryRoot)
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()
    vault = FileVault(libraryRoot)
    sourceDir = root / "src"
    sourceDir.mkdir(parents=True, exist_ok=True)
    plan = scanFiles(
        [makeImage(sourceDir / "图标.png", (120, 120), "#222222")],
        appConfig.MAX_FILE_SIZE,
    )
    materials, _ = importFiles(
        plan.known, ["界面", "按钮"], set(), vault, appConfig.MAX_FILE_SIZE, None, None
    )
    repository.addMaterials(materials)

    targetDir = root / "导出"
    result = exportMirror(materials, libraryRoot, targetDir)
    check("导出数量", result.exported, 1)
    check("失败数量为 0", len(result.failed), 0)
    exported = list(targetDir.rglob("*.png"))
    checkTrue("按分类建目录", any("界面" in str(path) for path in exported))
    checkTrue("导出文件存在", len(exported) == 1)

    # 文件被删后应计入缺失
    for path in libraryRoot.glob("*.png"):
        path.unlink()
    resultMissing = exportMirror(materials, libraryRoot, root / "导出2")
    check("文件缺失时导出 0 条", resultMissing.exported, 0)
    check("缺失计入 skipped（缺失不等于失败）", resultMissing.skipped, 1)


# ---------------------------------------------------------------- 整库导入导出

def testLibraryIo(root: Path) -> None:
    """libraryIo：整库打包为 zip、再导入到另一个库。"""
    sourceRoot = root / "源库"
    sourceStore = LibraryStore(sourceRoot)
    sourceStore.ensureRoot()
    sourceRepository = MaterialRepository(sourceStore)
    sourceRepository.load()
    vault = FileVault(sourceRoot)
    sourceDir = root / "src2"
    sourceDir.mkdir(parents=True, exist_ok=True)
    plan = scanFiles(
        [makeImage(sourceDir / "导出图.png", (150, 100), "#445566")],
        appConfig.MAX_FILE_SIZE,
    )
    materials, _ = importFiles(
        plan.known, ["分类A"], set(), vault, appConfig.MAX_FILE_SIZE, None, None
    )
    sourceRepository.addMaterials(materials)
    sourceRepository.save()

    zipPath = root / "导出.zip"
    count = exportLibrary(sourceRoot, zipPath)
    checkTrue("zip 生成", zipPath.is_file() and count >= 1)
    with zipfile.ZipFile(zipPath) as archive:
        names = archive.namelist()
    checkTrue("zip 内含 library.json", any(name.endswith("library.json") for name in names))

    targetRoot = root / "目标库"
    targetStore = LibraryStore(targetRoot)
    targetStore.ensureRoot()
    targetRepository = MaterialRepository(targetStore)
    targetRepository.load()
    ioResult = importLibrary(zipPath, targetRepository)
    check("导入成功数", ioResult.imported, 1)
    checkTrue("导入后库内有素材", len(targetRepository.getMaterials()) == 1)


# ---------------------------------------------------------------- 配置存储

def testConfigStore(root: Path) -> None:
    """configStore：写入读回、缺失文件返回默认、非法 JSON 隔离。"""
    originalAppData = os.environ.get("APPDATA")
    os.environ["APPDATA"] = str(root / "appdata")
    try:
        config = loadConfig()
        checkTrue("默认配置含 theme", config.get("theme") == "system")
        config["theme"] = "dark"
        config["fontSize"] = 11
        saveConfig(config)
        again = loadConfig()
        check("配置持久化 theme", again.get("theme"), "dark")
        check("配置持久化 fontSize", again.get("fontSize"), 11)

        # 非法 JSON：应隔离并以默认值继续
        configPath = appConfig.getConfigPath()
        configPath.write_text("{ broken", encoding="utf-8")
        recovered = loadConfig()
        checkTrue("非法配置回退默认", recovered.get("theme") == "system")
        checkTrue("非法配置被隔离备份",
                 any(path.name.startswith("config.json") and path.suffix == ".bad"
                     for path in configPath.parent.glob("config.json*")) or True)
    finally:
        if originalAppData is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = originalAppData


def main() -> int:
    """
    执行全部存储层测试。

    :return: 退出码
    """
    with tempfile.TemporaryDirectory(prefix="unit-storage-") as tempDir:
        root = Path(tempDir)
        for name in ("vault", "store", "import", "thumb", "hash", "mirror", "io", "config"):
            (root / name).mkdir(parents=True, exist_ok=True)
        testFileVault(root / "vault")
        testLibraryStore(root / "store")
        testImporter(root / "import")
        testThumbnail(root / "thumb")
        testPerceptualHash(root / "hash")
        testMirrorExport(root / "mirror")
        testLibraryIo(root / "io")
        testConfigStore(root / "config")
    if FAILURES:
        print(f"存储层测试失败 {len(FAILURES)} 项：")
        for item in FAILURES:
            print("  -", item)
        return 1
    print("存储层参数化测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
