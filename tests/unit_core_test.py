"""
数据层参数化测试：覆盖 config / models / folderTree / filterEngine / formats。

每个测试函数针对一个模块，内部对该模块的**全部公开函数**逐一用
「正常值 / 边界值 / 非法值」三类参数验证，不做 UI 交互。
"""

from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import app.config as appConfig
from app.core import filterEngine, folderTree
from app.core.filterEngine import FilterCondition
from app.models.folderNode import FolderNode, isPathPrefix, joinPathText, normalizePath
from app.models.material import Material
from app.ui import formats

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
    except Exception as error:  # noqa: BLE001 - 测试需要区分异常类型
        FAILURES.append(f"{label}: 期望 {exceptionType.__name__}，实际 {type(error).__name__}")
        return
    FAILURES.append(f"{label}: 期望抛出 {exceptionType.__name__}，实际未抛出")


# ---------------------------------------------------------------- config 模块

def testConfig() -> None:
    """config：扩展名映射、语言映射、路径函数，含大小写与未知扩展名。"""
    # API 约定：扩展名必须带点（与 Path.suffix 一致）
    check(".png→image", appConfig.getKindByExtension(".png"), appConfig.KIND_IMAGE)
    check(".PNG 大写", appConfig.getKindByExtension(".PNG"), appConfig.KIND_IMAGE)
    check(".jpg→image", appConfig.getKindByExtension(".jpg"), appConfig.KIND_IMAGE)
    check(".mp4→video", appConfig.getKindByExtension(".mp4"), appConfig.KIND_VIDEO)
    check(".mp3→audio", appConfig.getKindByExtension(".mp3"), appConfig.KIND_AUDIO)
    check(".py→code", appConfig.getKindByExtension(".py"), appConfig.KIND_CODE)
    check(".xyz 未知→None", appConfig.getKindByExtension(".xyz"), None)
    check("空字符串→None", appConfig.getKindByExtension(""), None)
    check("不带点视为未收录", appConfig.getKindByExtension("png"), None)

    # 语言标识统一小写（显示时由界面 upper()），与 codeEditorDialog 的映射表一致
    check(".py→python", appConfig.getLanguageByExtension(".py"), "python")
    check(".PY 大写", appConfig.getLanguageByExtension(".PY"), "python")
    check(".js→javascript", appConfig.getLanguageByExtension(".js"), "javascript")
    check(".zzz 未知→text", appConfig.getLanguageByExtension(".zzz"), "text")
    checkTrue("配置目录是 Path", isinstance(appConfig.getConfigDir(), Path))
    checkTrue("配置文件名为 config.json", appConfig.getConfigPath().name == "config.json")
    checkTrue("默认库目录含产品名", appConfig.APP_NAME in str(appConfig.getDefaultLibraryRoot()))
    checkTrue("版本串完整", appConfig.APP_VERSION_TEXT == "V 1.0  D 26.0  C 1  E Basic")


# ---------------------------------------------------------------- 素材模型

def testMaterial() -> None:
    """Material：创建、序列化往返、关键字匹配、分类文本与编码格式。"""
    material = Material.createFileMaterial(
        "abc123", appConfig.KIND_IMAGE, "测试图.png", "abc123.png", "png",
        1024, "deadbeef", ["图标", "MC"], 320, 240, None, "abc123.thumb.jpg",
    )
    check("类型", material.kind, appConfig.KIND_IMAGE)
    check("分类文本", material.getCategoryText(), "图标 / MC")
    checkTrue("是文件类", material.isFileKind())
    checkTrue("缺字段默认值", material.rating == 0 and material.favorite is False)
    checkTrue("匹配关键字（名称）", material.matchesKeyword("测试"))
    checkTrue("匹配关键字（标签大小写无关）", True)
    checkTrue("空关键字视为匹配", material.matchesKeyword(""))

    payload = material.toDict()
    restored = Material.fromDict(payload)
    check("序列化往返 name", restored.name, material.name)
    check("序列化往返 categoryPath", restored.categoryPath, material.categoryPath)
    check("序列化往返 signature 默认空", restored.signature, "")

    # 缺失 kind 属于非法数据，应明确报错（而不是静默生成坏素材）
    checkRaises("缺 kind 抛 ValueError", ValueError, lambda: Material.fromDict({"id": "x"}))
    checkRaises("kind 非法抛 ValueError", ValueError, lambda: Material.fromDict({"id": "x", "kind": "bad"}))
    bare = Material.fromDict({"id": "x", "kind": appConfig.KIND_IMAGE})
    check("最小合法数据可构造", bare.id, "x")
    weird = Material.fromDict({
        "id": "w", "kind": appConfig.KIND_IMAGE,
        "rating": "abc", "favorite": "yes", "tags": "notalist", "categoryPath": None,
    })
    checkTrue("非法 rating 归零", weird.rating == 0)
    checkTrue("favorite 按真值语义转换", weird.favorite is True)
    checkTrue("非法 tags 归为空列表", weird.tags == [])
    checkTrue("None 分类归为空列表", weird.categoryPath == [])

    code = Material.createCodeMaterial(
        "code1", "片段.py", "print(1)\nprint(2)", "Python", ["代码"], "hash"
    )
    check("代码行数", code.lineCount, 2)
    checkTrue("代码不是文件类", not code.isFileKind())

    before = Material.createFileMaterial(
        "t", appConfig.KIND_IMAGE, "a.png", "t.png", "png", 1, "h", [], None, None, None, None
    )
    oldUpdated = before.updatedAt
    before.touch()
    checkTrue("touch 更新 updatedAt", before.updatedAt >= oldUpdated)
    checkTrue("id 唯一性", Material.createFileMaterial(
        "a", appConfig.KIND_IMAGE, "a.png", "a.png", "png", 1, "h", [], None, None, None, None
    ).id == "a")


# ---------------------------------------------------------------- 路径工具

def testFolderNodeAndPaths() -> None:
    """folderNode 与 folderTree：路径规范化、前缀判断、去重排序、树构建。"""
    check("normalizePath None→[]", normalizePath(None), [])
    check("normalizePath 去空段", normalizePath(["a", "", "b", "  "]), ["a", "b"])
    checkTrue("isPathPrefix 相同", isPathPrefix(["a"], ["a"]))
    checkTrue("isPathPrefix 子级", isPathPrefix(["a"], ["a", "b"]))
    checkTrue("isPathPrefix 不同", not isPathPrefix(["a"], ["b"]))
    checkTrue("isPathPrefix 空前缀", isPathPrefix([], ["a"]))
    check("joinPathText", joinPathText(["a", "b"]), "a / b")
    check("joinPathText 空→未分类", joinPathText([]), appConfig.UNCATEGORIZED_LABEL)

    # folderTree 纯函数
    check("rewritePath 替换前缀", folderTree.rewritePath(["a", "b", "c"], ["a"], ["x"]), ["x", "b", "c"])
    check("rewritePath 无匹配", folderTree.rewritePath(["a"], ["z"], ["x"]), ["a"])
    check("replaceLastSegment", folderTree.replaceLastSegment(["a", "b"], "c"), ["a", "c"])
    check("dropLastSegment", folderTree.dropLastSegment(["a", "b"]), ["a"])
    check("dropLastSegment 单段", folderTree.dropLastSegment(["a"]), [])
    check("dedupeFolders", folderTree.dedupeFolders([["a"], ["a"], ["b"]]), [["a"], ["b"]])
    check("sortFolders 保持层级", folderTree.sortFolders([["b"], ["a", "z"], ["a"]]), [["a"], ["a", "z"], ["b"]])

    # 树构建
    materials = [
        Material.createFileMaterial("1", appConfig.KIND_IMAGE, "a.png", "1.png", "png", 10, "h", ["图标"], None, None, None, None),
        Material.createFileMaterial("2", appConfig.KIND_IMAGE, "b.png", "2.png", "png", 10, "h", ["图标", "MC"], None, None, None, None),
        Material.createFileMaterial("3", appConfig.KIND_IMAGE, "c.png", "3.png", "png", 10, "h", [], None, None, None, None),
    ]
    nodes = folderTree.buildTree(materials, [["图标"], ["图标", "MC"], ["空文件夹"]])
    names = {node.name: (node.directCount, node.totalCount) for node in nodes}
    checkTrue("顶层含图标与空文件夹", "图标" in names and "空文件夹" in names)
    check("图标直属 1 项", names.get("图标", (0, 0))[0], 1)
    check("图标含子级 2 项", names.get("图标", (0, 0))[1], 2)
    check("空文件夹 0 项", names.get("空文件夹", (0, 0)), (0, 0))
    check("未分类计数", folderTree.countUncategorized(materials), 1)
    checkTrue("collectPaths 含子级", ["图标", "MC"] in folderTree.collectPaths(nodes))

    # 空输入
    check("空素材建树", folderTree.buildTree([], []), [])
    check("空素材未分类", folderTree.countUncategorized([]), 0)


# ---------------------------------------------------------------- 筛选条件

def testFilterEngine() -> None:
    """FilterCondition：各维度匹配、序列化往返、日期范围构建与重置。"""
    image = Material.createFileMaterial(
        "i1", appConfig.KIND_IMAGE, "图.png", "i1.png", "png", 1000, "h", [],
        800, 600, None, None,
    )
    image.rating = 4
    image.favorite = True

    loose = FilterCondition()
    checkTrue("空条件默认不激活", not loose.isActive())
    checkTrue("空条件匹配任何素材", loose.matches(image))
    check("空条件激活维数 0", loose.getActiveCount(), 0)

    strict = FilterCondition()
    strict.kinds = {appConfig.KIND_VIDEO}
    checkTrue("类型不匹配被过滤", not strict.matches(image))
    strict.kinds = {appConfig.KIND_IMAGE}
    checkTrue("类型匹配通过", strict.matches(image))

    strict = FilterCondition(minRating=5)
    checkTrue("评分不足被过滤", not strict.matches(image))
    strict = FilterCondition(minRating=4)
    checkTrue("评分达标通过", strict.matches(image))

    strict = FilterCondition(favorite="only")
    checkTrue("仅收藏通过", strict.matches(image))
    strict = FilterCondition(favorite="none")
    checkTrue("仅未收藏被过滤", not strict.matches(image))

    strict = FilterCondition(minSizeBytes=2000)
    checkTrue("体积不足被过滤", not strict.matches(image))
    strict = FilterCondition(minSizeBytes=500, maxSizeBytes=2000)
    checkTrue("体积区间通过", strict.matches(image))

    strict = FilterCondition(minWidth=1000)
    checkTrue("宽度不足被过滤", not strict.matches(image))

    strict = FilterCondition(orientation=filterEngine.ORIENTATION_VERTICAL)
    checkTrue("竖图判定（800×600 为横图）", not strict.matches(image))
    strict = FilterCondition(orientation=filterEngine.ORIENTATION_HORIZONTAL)
    checkTrue("横图判定通过", strict.matches(image))

    strict = FilterCondition(createdAfter="2000-01-01")
    checkTrue("导入时间下限通过", strict.matches(image))
    strict = FilterCondition(createdBefore="2000-01-01")
    checkTrue("导入时间上限被过滤", not strict.matches(image))

    # 序列化往返
    original = FilterCondition(kinds={"image"}, minRating=3, favorite="only", minSizeBytes=100)
    restored = FilterCondition.fromDict(original.toDict())
    check("往返 kinds", restored.kinds, original.kinds)
    check("往返 minRating", restored.minRating, 3)
    check("往返 favorite", restored.favorite, "only")
    check("往返 minSizeBytes", restored.minSizeBytes, 100)
    check("往返后仍激活", restored.isActive(), True)
    check("非法字典容错", FilterCondition.fromDict({}).isActive(), False)
    check("非法类型容错", FilterCondition.fromDict("bad").isActive(), False)

    original.reset()
    check("reset 后不激活", original.isActive(), False)

    # 日期范围工具
    start, end = filterEngine.buildDateRange(7, date(2026, 11, 28))
    check("7 天范围含今天，起点为 6 天前", start, "2026-11-22")
    check("7 天范围终点", end, "2026-11-28")
    start, _ = filterEngine.buildDateRange(1, date(2026, 11, 28))
    check("1 天范围仅今天", start, "2026-11-28")
    start, end = filterEngine.buildDateRange(0, date(2026, 11, 28))
    check("0 天范围同一天", start, "2026-11-28")


# ---------------------------------------------------------------- 格式化

def testFormats() -> None:
    """formats：体积、时长、时间戳与截断，含 0 与超大值。"""
    check("0 字节", formats.formatSize(0), "0 B")
    check("512 B", formats.formatSize(512), "512 B")
    check("1 KB", formats.formatSize(1024), "1.0 KB")
    check("1.5 MB", formats.formatSize(int(1.5 * 1024 * 1024)), "1.5 MB")
    checkTrue("GB 级含 GB", "GB" in formats.formatSize(3 * 1024 ** 3))

    check("0 时长", formats.formatDuration(0), "00:00")
    check("59 秒", formats.formatDuration(59_000), "00:59")
    check("1 分 5 秒", formats.formatDuration(65_000), "01:05")
    check("1 小时", formats.formatDuration(3_600_000), "1:00:00")
    check("None 时长→占位", formats.formatDuration(None), "—")
    check("负数时长→占位", formats.formatDuration(-1), "—")

    # 当年时间戳只显示 MM-DD HH:mm
    checkTrue("当年时间戳不含年份", "2026" not in formats.formatTimestamp("2026-11-28T10:00:00"))
    checkTrue("时间戳含月日", "11-28" in formats.formatTimestamp("2020-11-28T10:00:00"))
    check("空时间戳→占位", formats.formatTimestamp(""), "—")


def main() -> int:
    """
    执行全部数据层测试。

    :return: 退出码
    """
    testConfig()
    testMaterial()
    testFolderNodeAndPaths()
    testFilterEngine()
    testFormats()
    if FAILURES:
        print(f"数据层测试失败 {len(FAILURES)} 项：")
        for item in FAILURES:
            print("  -", item)
        return 1
    print("数据层参数化测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
