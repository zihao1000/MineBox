"""
冒烟测试：不启动界面，验证存储层、导入流程与模型装配。

在无显示环境下以 offscreen 平台运行，用于快速发现导入、落盘与模型构造中的错误。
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
from app.core.importer import importFiles, scanFiles  # noqa: E402
from app.core.repository import MaterialRepository  # noqa: E402
from app.storage.fileVault import FileVault  # noqa: E402
from app.storage.libraryStore import LibraryStore  # noqa: E402
from app.ui import themeManager  # noqa: E402
from app.ui.mainWindow import MainWindow  # noqa: E402
from app.ui.materialModel import COLUMN_NAME, COLUMN_SIZE, COLUMN_THUMB  # noqa: E402


def makeSampleFiles(directory: Path) -> list[Path]:
    """
    生成测试用的图片与代码文件。

    :param directory: 输出目录
    :return: 文件路径列表
    """
    from PIL import Image

    sources: list[Path] = []

    imagePath = directory / "海报-测试.png"
    Image.new("RGBA", (800, 600), (200, 60, 60, 128)).save(imagePath)
    sources.append(imagePath)

    codePath = directory / "demo.py"
    codePath.write_text(
        "def formatDt(dt):\n    return dt.strftime('%Y-%m-%d')\n",
        encoding="utf-8",
    )
    sources.append(codePath)

    textPath = directory / "note.unknownext"
    textPath.write_text("这是一段可解码的文本", encoding="utf-8")
    sources.append(textPath)

    svgPath = directory / "icon.svg"
    svgPath.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="180">'
        '<rect width="240" height="180" fill="#ff0000"/></svg>',
        encoding="utf-8",
    )
    sources.append(svgPath)

    return sources


def main() -> int:
    """
    执行冒烟测试。

    :return: 进程退出码，0 表示全部通过
    """
    application = QApplication(sys.argv)
    application.setStyle("Fusion")
    themeManager.applyTheme(application, themeManager.THEME_DARK)

    with tempfile.TemporaryDirectory() as tempName:
        workspace = Path(tempName)
        libraryRoot = workspace / "库"
        libraryRoot.mkdir()
        sourceDir = workspace / "素材"
        sourceDir.mkdir()
        sources = makeSampleFiles(sourceDir)

        store = LibraryStore(libraryRoot)
        store.ensureRoot()
        repository = MaterialRepository(store)
        repository.load()

        plan = scanFiles(sources, appConfig.MAX_FILE_SIZE)
        assert len(plan.known) == 3, f"已知类型应为 3，实际 {len(plan.known)}"
        assert len(plan.unknown) == 1, f"未知类型应为 1，实际 {len(plan.unknown)}"
        print(f"扫描通过：已知 {len(plan.known)}，未知 {len(plan.unknown)}")

        vault = FileVault(libraryRoot)
        materials, result = importFiles(
            files=plan.known + plan.unknown,
            categoryPath=["测试", "海报"],
            existingHashes=set(),
            vault=vault,
            maxFileSize=appConfig.MAX_FILE_SIZE,
        )
        assert result.imported == 4, f"应导入 4 条，实际 {result.imported}（{result.errors}）"
        assert result.failed == 0, f"不应有失败：{result.errors}"
        print(f"导入通过：{result.getSummaryText()}")

        repository.addMaterials(materials)
        repository.save()

        reloaded = MaterialRepository(LibraryStore(libraryRoot))
        reloaded.load()
        assert len(reloaded.getMaterials()) == 4, "重新加载条数不一致"
        reloaded.refreshMissingFlags()
        assert reloaded.countMissing() == 0, "不应存在丢失文件"
        print("落盘与重载通过")

        repeated, repeatedResult = importFiles(
            files=plan.known,
            categoryPath=[],
            existingHashes=reloaded.getExistingHashes(),
            vault=vault,
            maxFileSize=appConfig.MAX_FILE_SIZE,
        )
        assert repeatedResult.duplicated == 3, f"重复数应为 3，实际 {repeatedResult.duplicated}"
        assert not repeated, "重复导入不应产生新素材"
        print("去重通过")

        folderNodes = reloaded.getFolderNodes()
        assert len(folderNodes) == 1 and folderNodes[0].name == "测试", "分类树构建异常"
        assert folderNodes[0].totalCount == 4, f"分类计数应为 4，实际 {folderNodes[0].totalCount}"
        print(f"分类树通过：{folderNodes[0].name}（{folderNodes[0].totalCount}）")

        assert len(reloaded.query("", ["测试"])) == 0, "父级不应命中子文件夹里的素材"
        assert reloaded.getFolderNodes()[0].directCount == 0, "父级直属数应为 0"
        assert len(reloaded.query("", ["测试", "海报"])) == 4, "子级筛选应命中 4 条"
        assert len(reloaded.query("demo", ["测试", "海报"])) == 1, "关键词筛选应命中 1 条"
        assert len(reloaded.query("", [])) == 0, "未分类应为 0 条"
        print("筛选通过")

        window = MainWindow(reloaded, {"theme": themeManager.THEME_DARK, "libraryRoot": str(libraryRoot)})
        window.loadLibrary()
        model = window._model
        assert model.rowCount() == 4, f"模型行数应为 4，实际 {model.rowCount()}"
        assert model.data(model.index(0, COLUMN_NAME)), "名称列不应为空"
        assert model.data(model.index(0, COLUMN_SIZE)), "大小列不应为空"
        thumbIcon = model.data(model.index(0, COLUMN_THUMB), 1)
        assert thumbIcon is not None, "缩略图列不应为空"
        print("主窗口与模型通过")

        code = [item for item in reloaded.getMaterials() if item.kind == appConfig.KIND_CODE]
        assert len(code) == 2, "应有 2 条代码素材（.py 与未知扩展名）"
        assert all(item.content for item in code), "代码正文不应为空"
        print("代码素材通过")

        images = [item for item in reloaded.getMaterials() if item.kind == appConfig.KIND_IMAGE]
        assert len(images) == 2, "应有 2 条图片素材（png 与 svg）"
        for image in images:
            assert image.thumb and (libraryRoot / image.thumb).is_file(), "缩略图文件应存在"
        print(f"缩略图通过：{len(images)} 张")

        svgMaterial = [item for item in images if (item.file or "").endswith(".svg")][0]
        from PIL import Image as PilImage

        with PilImage.open(libraryRoot / svgMaterial.thumb) as thumbImage:
            red, green, blue = thumbImage.convert("RGB").getpixel(
                (thumbImage.width // 2, thumbImage.height // 2)
            )
        assert red > 150 and blue < 100, f"SVG 缩略图颜色通道异常：({red},{green},{blue})"
        print(f"SVG 缩略图颜色正确：RGB({red},{green},{blue})")

        firstId = reloaded.getMaterials()[0].id
        reloaded.markUsed(firstId)
        reloaded.save()

        libraryFiles = sorted(path.name for path in libraryRoot.iterdir())
        assert any(name.startswith("library.backup-") for name in libraryFiles), "第二次写入应产生备份"
        assert reloaded.getMaterial(firstId).useCount == 1, "使用计数应累加"
        subDirs = [path for path in libraryRoot.iterdir() if path.is_dir()]
        assert not subDirs, f"库内不应有子目录：{subDirs}"
        print(f"库目录结构通过：{len(libraryFiles)} 个文件，无子目录")

        window.close()

    print("\n全部冒烟测试通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
