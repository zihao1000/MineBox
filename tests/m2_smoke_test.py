"""
M2 冒烟测试：分类、标签、筛选、批量操作、镜像导出与整库往返。

不启动主窗口，直接驱动仓储与对话框构造，重点验证数据一致性与边界规则。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PyQt5.QtWidgets import QApplication  # noqa: E402

import app.config as appConfig  # noqa: E402
from app.core.filterEngine import (  # noqa: E402
    FAVORITE_ONLY,
    ORIENTATION_HORIZONTAL,
    ORIENTATION_VERTICAL,
    FilterCondition,
)
from app.core.importer import importFiles, scanFiles  # noqa: E402
from app.core.repository import MaterialRepository  # noqa: E402
from app.storage import libraryIo, mirrorExport  # noqa: E402
from app.storage.fileVault import FileVault  # noqa: E402
from app.storage.libraryStore import LibraryStore  # noqa: E402
from app.ui.dialogs import BatchEditDialog, FolderPickerDialog, IntegrityDialog  # noqa: E402
from app.ui.filterPanel import FilterPanel  # noqa: E402


def buildLibrary(workspace: Path) -> tuple[MaterialRepository, Path]:
    """
    构造一个包含图片与代码的临时素材库。

    :param workspace: 临时工作目录
    :return: (仓储, 库根目录)
    """
    from PIL import Image

    sourceDir = workspace / "src"
    sourceDir.mkdir(parents=True, exist_ok=True)
    wideImage = sourceDir / "宽幅海报.png"
    Image.new("RGB", (1600, 900), (200, 60, 60)).save(wideImage)
    tallImage = sourceDir / "竖版封面.png"
    Image.new("RGB", (600, 1200), (60, 120, 200)).save(tallImage)
    codeFile = sourceDir / "工具函数.py"
    codeFile.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    libraryRoot = workspace / "库"
    store = LibraryStore(libraryRoot)
    store.ensureRoot()
    repository = MaterialRepository(store)
    repository.load()

    plan = scanFiles([wideImage, tallImage, codeFile], appConfig.MAX_FILE_SIZE)
    materials, result = importFiles(
        files=plan.known,
        categoryPath=["视觉", "海报"],
        existingHashes=set(),
        vault=FileVault(libraryRoot),
        maxFileSize=appConfig.MAX_FILE_SIZE,
    )
    assert result.imported == 3, f"应导入 3 条，实际 {result.imported}"
    repository.addMaterials(materials)
    repository.save()
    return repository, libraryRoot


def testFolders(repository: MaterialRepository) -> None:
    """
    验证分类的新建、重命名、移动与删除。

    :param repository: 仓储
    """
    assert repository.createFolder([], "项目A") == ""
    assert repository.createFolder(["项目A"], "参考") == ""
    assert "同级下已存在同名文件夹" in repository.createFolder(["项目A"], "参考")
    assert "不能包含斜杠" in repository.createFolder([], "a/b")

    image = next(item for item in repository.getMaterials() if item.kind == appConfig.KIND_IMAGE)
    originalUpdatedAt = image.updatedAt

    assert repository.renameFolder(["视觉"], "视觉素材") == ""
    assert image.categoryPath[0] == "视觉素材", f"路径未改写：{image.categoryPath}"
    assert image.updatedAt == originalUpdatedAt, "重命名文件夹不应刷新 updatedAt"

    assert "不能把文件夹移动到它自己" in repository.moveFolder(["视觉素材"], ["视觉素材", "海报"])
    assert repository.moveFolder(["视觉素材", "海报"], ["项目A"]) == ""
    assert image.categoryPath == ["项目A", "海报"], image.categoryPath

    affected = repository.deleteFolder(["项目A", "海报"], deleteMaterials=False)
    assert affected >= 1, "应有素材上移"
    assert image.categoryPath == ["项目A"], image.categoryPath
    assert not any(path[:2] == ["项目A", "海报"] for path in repository.getFolders())

    before = len(repository.getMaterials())
    repository.createFolder(["项目A"], "待删")
    repository.moveMaterial(image.id, ["项目A", "待删"])
    removed = repository.deleteFolder(["项目A", "待删"], deleteMaterials=True)
    assert removed == 1
    assert len(repository.getMaterials()) == before - 1
    print("分类操作通过")


def testTags(repository: MaterialRepository) -> None:
    """
    验证标签的追加、重命名、合并与删除。

    :param repository: 仓储
    """
    ids = [material.id for material in repository.getMaterials()]
    repository.addTagsToMaterials(ids, ["海报", "深色"])
    assert repository.addTagsToMaterials(ids, ["海报"]) == 0, "重复标签不应产生改动"

    first = repository.getMaterial(ids[0])
    assert set(first.tags) == {"海报", "深色"}

    affected = repository.renameTag("海报", "主视觉")
    assert affected >= 1
    assert "主视觉" in repository.getMaterial(ids[0]).tags

    repository.addTagsToMaterials([ids[0]], ["主视觉"])
    merged = repository.mergeTag("深色", "主视觉")
    assert merged >= 1
    tags = repository.getMaterial(ids[0]).tags
    assert tags.count("主视觉") == 1 and "深色" not in tags, tags

    removed = repository.deleteTag("主视觉")
    assert removed >= 1
    assert not repository.getMaterial(ids[0]).tags
    print("标签操作通过")


def testFilters(repository: MaterialRepository) -> None:
    """
    验证高级筛选条件的求值。

    :param repository: 仓储
    """
    condition = FilterCondition()
    assert not condition.isActive()
    assert len(repository.query(condition=condition)) == len(repository.getMaterials())

    condition.kinds = {appConfig.KIND_IMAGE}
    assert len(repository.query(condition=condition)) == 2
    assert condition.getActiveCount() == 1

    condition.reset()
    condition.orientation = ORIENTATION_HORIZONTAL
    horizontal = repository.query(condition=condition)
    assert len(horizontal) == 1 and horizontal[0].width > horizontal[0].height

    condition.reset()
    condition.orientation = ORIENTATION_VERTICAL
    vertical = repository.query(condition=condition)
    assert len(vertical) == 1 and vertical[0].height > vertical[0].width

    condition.reset()
    condition.minDurationMs = 1000
    assert not repository.query(condition=condition), "未知时长的素材不应命中时长条件"

    condition.reset()
    condition.favorite = FAVORITE_ONLY
    assert not repository.query(condition=condition)
    repository.setFavorite(repository.getMaterials()[0].id, True)
    assert len(repository.query(condition=condition)) == 1

    condition.reset()
    condition.minWidth = 1000
    assert len(repository.query(condition=condition)) == 1
    print("高级筛选通过")


def testMirrorExport(repository: MaterialRepository, workspace: Path) -> None:
    """
    验证镜像导出的目录结构与重名处理。

    :param repository: 仓储
    :param workspace: 临时目录
    """
    targetDir = workspace / "镜像"
    result = mirrorExport.exportMirror(
        repository.getMaterials(), repository.getLibraryRoot(), targetDir
    )
    assert result.exported == len(repository.getMaterials()), result
    exportedFiles = [path for path in targetDir.rglob("*") if path.is_file()]
    assert len(exportedFiles) == result.exported
    assert any(path.suffix == ".py" for path in exportedFiles), "代码素材应导出为 .py"

    duplicateDir = workspace / "镜像重复"
    sameNameMaterials = repository.getMaterials()[:2]
    for material in sameNameMaterials:
        material.name = "同名文件"
    mirrorExport.exportMirror(sameNameMaterials, repository.getLibraryRoot(), duplicateDir)
    names = sorted(path.name for path in duplicateDir.rglob("*") if path.is_file())
    assert len(names) == len(set(names)), f"重名未处理：{names}"
    print("镜像导出通过")


def testLibraryRoundTrip(repository: MaterialRepository, workspace: Path) -> None:
    """
    验证整库导出后能在空库中完整导回。

    :param repository: 仓储
    :param workspace: 临时目录
    """
    zipPath = workspace / "backup.zip"
    exported = libraryIo.exportLibrary(repository.getLibraryRoot(), zipPath)
    assert exported >= 4, f"导出文件数量异常：{exported}"

    newRoot = workspace / "新库"
    newStore = LibraryStore(newRoot)
    newStore.ensureRoot()
    from app.storage.libraryStore import LibraryData

    newStore.save(LibraryData(libraryId="test"))
    targetRepository = MaterialRepository(newStore)
    targetRepository.load()

    result = libraryIo.importLibrary(zipPath, targetRepository)
    assert result.imported == len(repository.getMaterials()), f"导入数量异常：{result}"
    assert result.failed == 0, result.errors

    sourceTags = sorted(tag for material in repository.getMaterials() for tag in material.tags)
    targetTags = sorted(tag for material in targetRepository.getMaterials() for tag in material.tags)
    assert sourceTags == targetTags, "标签未完整导入"

    again = libraryIo.importLibrary(zipPath, targetRepository)
    assert again.imported == 0 and again.skipped == len(repository.getMaterials()), "重复导入应全部跳过"
    print("整库往返通过")


def testIntegrity(repository: MaterialRepository) -> None:
    """
    验证完整性检查能发现缺失文件与未引用文件。

    :param repository: 仓储
    """
    report = repository.checkIntegrity(deep=True)
    assert report.isClean(), report

    strayFile = repository.getLibraryRoot() / "多余文件.bin"
    strayFile.write_bytes(b"stray")
    report = repository.checkIntegrity()
    assert "多余文件.bin" in report.unreferenced

    deleted = repository.deleteUnreferencedFiles(["多余文件.bin"])
    assert deleted == 1 and not strayFile.exists()

    image = next(item for item in repository.getMaterials() if item.isFileKind())
    target = repository.getLibraryRoot() / (image.file or "")
    target.unlink()
    repository.refreshMissingFlags()
    assert repository.getMaterial(image.id).missing
    print("完整性检查通过")


def testReplaceAndCode(repository: MaterialRepository, workspace: Path) -> None:
    """
    验证素材替换与代码素材的新建、编辑。

    :param repository: 仓储
    :param workspace: 临时目录
    """
    from PIL import Image

    image = next(item for item in repository.getMaterials() if item.kind == appConfig.KIND_IMAGE)
    originalName = image.name
    originalHash = image.sha256

    replacement = workspace / "替换图.png"
    Image.new("RGB", (400, 400), (10, 200, 10)).save(replacement)
    error = repository.replaceMaterialContent(image.id, replacement)
    assert error == "", error
    updated = repository.getMaterial(image.id)
    assert updated.name == originalName, "替换后名称应保留"
    assert updated.sha256 != originalHash, "哈希应更新"
    assert updated.thumb and (repository.getLibraryRoot() / updated.thumb).is_file()

    codeError = repository.replaceMaterialContent(
        next(item for item in repository.getMaterials() if item.kind == appConfig.KIND_CODE).id,
        replacement,
    )
    assert codeError != "", "代码素材不应走文件替换"

    material = repository.createCodeMaterial(
        name="新片段", content="print('hi')\n", language="python", categoryPath=["代码"]
    )
    assert material.lineCount == 2
    repository.updateCodeMaterial(
        materialId=material.id,
        name="改名片段",
        content="print('hello')\n",
        language="python",
        categoryPath=["代码"],
        tags=["片段"],
        note="备注",
    )
    assert repository.getMaterial(material.id).name == "改名片段"
    print("替换与代码素材通过")


def testDialogs(repository: MaterialRepository) -> None:
    """
    验证各对话框可正常构造（不弹出）。

    :param repository: 仓储
    """
    application = QApplication.instance()
    condition = FilterCondition()
    panel = FilterPanel(condition)
    panel.refreshFromCondition()
    panel.close()

    batch = BatchEditDialog(repository.getFolders(), 3)
    assert batch.getCategoryPath() is None, "默认应为不修改"
    assert batch.getFavoriteAction() == "unchanged"
    batch.close()

    picker = FolderPickerDialog(repository.getFolderNodes())
    picker.close()

    report = repository.checkIntegrity()
    integrity = IntegrityDialog(report)
    assert integrity.getFilesToDelete() == []
    integrity.close()

    assert application is not None
    print("对话框构造通过")


def main() -> int:
    """
    执行 M2 冒烟测试。

    :return: 退出码
    """
    application = QApplication(sys.argv)
    assert application is not None

    cases = (
        ("folders", lambda repo, work: testFolders(repo)),
        ("tags", lambda repo, work: testTags(repo)),
        ("filters", lambda repo, work: testFilters(repo)),
        ("mirror", testMirrorExport),
        ("roundtrip", testLibraryRoundTrip),
        ("integrity", lambda repo, work: testIntegrity(repo)),
        ("replace", testReplaceAndCode),
        ("dialogs", lambda repo, work: testDialogs(repo)),
    )
    with tempfile.TemporaryDirectory() as tempName:
        workspace = Path(tempName)
        for name, case in cases:
            caseWorkspace = workspace / name
            caseWorkspace.mkdir(parents=True, exist_ok=True)
            repository, _libraryRoot = buildLibrary(caseWorkspace)
            case(repository, caseWorkspace)

    print("\nM2 冒烟测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
