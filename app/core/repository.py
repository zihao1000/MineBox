"""
素材仓储：加载、筛选、统计与全部增删改操作。

上层界面只与本模块交互，不直接接触配置文件或库内文件；
本模块持有内存中的素材集合，并在变更后统一负责落盘。

所有「改变素材属性」的操作都会刷新 `updatedAt`，而仅改变分类归属的操作
（移动素材、重命名文件夹）不会——整理目录结构不应打乱按更新时间的排序。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import app.config as appConfig
from app.core.filterEngine import FilterCondition
from app.core.folderTree import (
    buildTree,
    countUncategorized,
    dedupeFolders,
    dropLastSegment,
    isPrefixOf,
    replaceLastSegment,
    rewritePath,
    sortFolders,
)
from app.media.probe import computeSha256, computeTextSha256, probeImageSize, probeVideoInfo
from app.media.thumbnail import buildThumbnail
from app.models.folderNode import FolderNode, normalizePath
from app.models.material import Material, createMaterialId, getNowIso
from app.storage.fileVault import FileVault
from app.storage.libraryStore import LibraryData, LibraryStore

logger = logging.getLogger(__name__)

ROLE_FILE_PREFIXES = ("library.json", "library.backup-", "library.corrupt-", "app.log")


@dataclass
class IntegrityReport:
    """
    库完整性检查结果。

    :ivar missing: 索引中有、磁盘上缺失的素材文件
    :ivar unreferenced: 磁盘上存在但未被任何素材引用的文件
    :ivar hashMismatch: 内容哈希与索引不一致的素材名称
    :ivar unknownDirs: 库根目录下出现的子目录
    """

    missing: list[str] = field(default_factory=list)
    unreferenced: list[str] = field(default_factory=list)
    hashMismatch: list[str] = field(default_factory=list)
    unknownDirs: list[str] = field(default_factory=list)

    def isClean(self) -> bool:
        """
        判断是否没有任何异常。

        :return: 全部为空返回 True
        """
        return not (self.missing or self.unreferenced or self.hashMismatch or self.unknownDirs)


class MaterialRepository:
    """素材集合的内存视图与持久化入口。"""

    def __init__(self, store: LibraryStore) -> None:
        """
        绑定存储层。

        :param store: 素材库配置文件读写器
        """
        self._store = store
        self._vault = FileVault(store.getRoot())
        self._data = LibraryData(libraryId="")
        self._dirty = False

    # ------------------------------------------------------------------ 基础

    def setBackupCount(self, backupCount: int) -> None:
        """
        调整库备份份数。

        :param backupCount: 保留份数
        """
        self._store.setBackupCount(backupCount)

    def getLibraryRoot(self) -> Path:
        """
        返回库根目录，供界面拼接缩略图等文件路径。

        :return: 库根目录
        """
        return self._store.getRoot()

    def load(self) -> int:
        """
        从磁盘加载素材库。

        :return: 加载到的素材条数
        """
        self._data = self._store.load()
        self._dirty = False
        return len(self._data.materials)

    def getMaterials(self) -> list[Material]:
        """
        返回全部素材的副本。

        :return: 素材列表
        """
        return list(self._data.materials)

    def getMaterialsByIds(self, materialIds: list[str]) -> list[Material]:
        """
        按编码批量取素材，单遍扫描，避免逐条查找的 O(n²)。

        :param materialIds: 素材编码列表
        :return: 命中的素材对象（保持传入顺序）
        """
        wanted = set(materialIds)
        if not wanted:
            return []
        index = {item.id: item for item in self._data.materials if item.id in wanted}
        return [index[materialId] for materialId in materialIds if materialId in index]

    def getMaterial(self, materialId: str) -> Material | None:
        """
        按编码查找素材。

        :param materialId: 素材编码
        :return: 素材对象，找不到返回 None
        """
        for material in self._data.materials:
            if material.id == materialId:
                return material
        return None

    def getExistingHashes(self) -> set[str]:
        """
        返回库内已有内容的哈希集合，用于导入去重。

        :return: 哈希集合
        """
        return {material.sha256 for material in self._data.materials if material.sha256}

    def isDirty(self) -> bool:
        """
        判断内存改动是否需要落盘。

        :return: 有未保存改动返回 True
        """
        return self._dirty

    def getStore(self):
        """
        返回底层存储对象（供后台保存线程使用）。

        :return: `LibraryStore` 实例
        """
        return self._store

    def getData(self):
        """
        返回内存库数据对象（只读用途，用于生成保存快照）。

        :return: `LibraryData`
        """
        return self._data

    def markSaved(self) -> None:
        """
        在把快照交给后台线程时提前清除脏标记。

        若后台写盘失败，界面会提示；后续任何改动会重新标脏并重写，
        下一次写入的内容包含本次改动，不会丢数据。
        """
        self._dirty = False

    def markDirty(self) -> None:
        """标记内存已有改动，交由界面决定何时落盘。"""
        self._dirty = True

    def save(self) -> None:
        """
        把内存中的素材集合写回磁盘。

        :raises LibraryError: 写入失败
        """
        self._data.folders = sortFolders(dedupeFolders(self._data.folders))
        self._store.save(self._data)
        self._dirty = False

    # ------------------------------------------------------------------ 查询

    def query(
        self,
        searchText: str = "",
        folderPath: list[str] | None = None,
        kinds: set[str] | None = None,
        tags: list[str] | None = None,
        condition: FilterCondition | None = None,
        sortKey: str = "updated",
        tagPrefix: str | None = None,
    ) -> list[Material]:
        """
        按分类、关键词、类型、标签与高级条件筛选素材。

        分类采用**精确匹配**：选中父文件夹时只列出直属该文件夹的素材，
        不包含子文件夹的内容（与资源管理器一致）。需要看某个子树的全部
        素材时请直接选中对应子文件夹。
        `folderPath` 传空列表表示只列「未分类」，传 None 表示不限分类。
        多个标签取交集；高级条件与其余条件取交集。

        :param searchText: 搜索框文本，按空格分词后取交集
        :param folderPath: 分类路径
        :param kinds: 允许的素材类型；为空表示不限
        :param tags: 必须同时具备的标签
        :param condition: 高级筛选条件
        :param sortKey: 排序键：`updated`（默认）/ `name` / `rating` / `usage` /
            `size`（体积）/ `dimension`（像素面积）/ `duration`（时长）
        :param tagPrefix: 标签前缀（层级标签用）：命中该前缀自身或 `前缀/子级`
        :return: 命中素材，按指定键排序
        """
        keywords = [token for token in searchText.lower().split() if token]
        requiredTags = [tag.lower() for tag in (tags or [])]
        result: list[Material] = []

        for material in self._data.materials:
            if kinds and material.kind not in kinds:
                continue
            if folderPath is not None:
                path = normalizePath(material.categoryPath)
                if folderPath == []:
                    if path:
                        continue
                elif normalizePath(folderPath) != path:
                    continue
            if requiredTags:
                owned = {tag.lower() for tag in material.tags}
                if any(tag not in owned for tag in requiredTags):
                    continue
            if tagPrefix:
                prefix = tagPrefix.lower()
                nestedPrefix = prefix + "/"
                if not any(
                    tag.lower() == prefix or tag.lower().startswith(nestedPrefix)
                    for tag in material.tags
                ):
                    continue
            if keywords and not all(material.matchesKeyword(token) for token in keywords):
                continue
            if condition is not None and not condition.matches(material):
                continue
            result.append(material)

        sorters = {
            "updated": lambda item: (item.updatedAt, item.name),
            "name": lambda item: item.name.lower(),
            "rating": lambda item: (-item.rating, item.updatedAt),
            "usage": lambda item: (-(item.useCount or 0), item.updatedAt),
            # 体积从大到小：找「哪张最占地方」是最常见的用途
            "size": lambda item: (-(item.sizeBytes or 0), item.name),
            # 按像素面积从大到小，缺少尺寸信息的排末尾
            "dimension": lambda item: (
                -((item.width or 0) * (item.height or 0)), item.name
            ),
            "duration": lambda item: (-(item.durationMs or 0), item.name),
        }
        result.sort(key=sorters.get(sortKey, sorters["updated"]))
        return result

    def getRecentMaterials(self, limit: int = 20) -> list[Material]:
        """
        返回最近取用过的素材。

        :param limit: 条数上限
        :return: 按最近使用时间倒序
        """
        used = [item for item in self._data.materials if item.lastUsedAt]
        used.sort(key=lambda item: item.lastUsedAt or "", reverse=True)
        return used[:limit]

    def getFolderNodes(self) -> list[FolderNode]:
        """
        返回当前分类树。

        :return: 顶层节点列表
        """
        return buildTree(self._data.materials, self._data.folders)

    def getFolders(self) -> list[list[str]]:
        """
        返回显式创建过的分类路径集合。

        :return: 路径列表的副本
        """
        return [list(path) for path in self._data.folders]

    def getUncategorizedCount(self) -> int:
        """
        返回未分类素材数量。

        :return: 数量
        """
        return countUncategorized(self._data.materials)

    def getTotalBytes(self) -> int:
        """
        返回素材占用的总字节数。

        :return: 字节数
        """
        return sum(material.sizeBytes for material in self._data.materials)

    def countMissing(self) -> int:
        """
        返回文件已丢失的素材数量。

        :return: 数量
        """
        return sum(1 for material in self._data.materials if material.missing)

    def getTagCounts(self) -> list[tuple[str, int]]:
        """
        汇总全库标签及其引用数量。

        比较不区分大小写，展示用首次出现的写法。

        :return: (标签, 数量) 列表，按数量倒序
        """
        counter: dict[str, tuple[str, int]] = {}
        for material in self._data.materials:
            for tag in material.tags:
                key = tag.lower()
                display, count = counter.get(key, (tag, 0))
                counter[key] = (display, count + 1)
        return sorted(counter.values(), key=lambda item: (-item[1], item[0]))

    def applyMissingFlags(self, missingIds: set[str]) -> int:
        """
        应用后台线程算出的缺失标记。

        `missing` 只用于展示，不参与排序与检索，因此后台检查完成后再
        统一刷新一次模型即可，无需在主线程逐文件 stat。

        :param missingIds: 缺失的素材编码集合
        :return: 标记发生变化的条数
        """
        changed = 0
        for material in self._data.materials:
            if not material.isFileKind():
                continue
            shouldMiss = material.id in missingIds
            if material.missing != shouldMiss:
                material.missing = shouldMiss
                changed += 1
        return changed

    def refreshMissingFlags(self) -> None:
        """按库内文件是否存在刷新丢失标记。"""
        for material in self._data.materials:
            if material.isFileKind():
                material.missing = not self._vault.exists(material.file)

    def getFolderStats(self) -> dict[tuple, tuple[int, int]]:
        """
        统计每个分类的素材数量与总体积（一次遍历，O(n)）。

        :return: `{分类路径元组: (条数, 字节数)}`
        """
        stats: dict[tuple, list[int]] = {}
        for material in self._data.materials:
            key = tuple(material.categoryPath)
            entry = stats.setdefault(key, [0, 0])
            entry[0] += 1
            entry[1] += material.sizeBytes or 0
        return {key: (value[0], value[1]) for key, value in stats.items()}

    def getStatistics(self) -> dict:
        """
        返回状态栏所需的统计信息。

        :return: 含总数、容量、丢失数与备份数的字典
        """
        return {
            "total": len(self._data.materials),
            "bytes": self.getTotalBytes(),
            "missing": self.countMissing(),
            "backups": self.getConfigBackupCount(),
        }

    def getConfigBackupCount(self) -> int:
        """
        返回现有备份文件数量，供界面展示。

        :return: 备份份数
        """
        return len(list(self._store.getRoot().glob("library.backup-*.json")))

    # ------------------------------------------------------------------ 素材增删改

    def addMaterials(self, materials: list[Material]) -> None:
        """
        把新素材并入集合，不立即落盘。

        :param materials: 新素材列表
        """
        self._data.materials.extend(materials)
        for material in materials:
            if material.categoryPath:
                self._ensureFolderRegistered(material.categoryPath)
        self._dirty = True

    def registerFolders(self, paths: list[list[str]]) -> None:
        """
        登记一批分类路径及其祖先，用于保留空文件夹。

        :param paths: 分类路径列表
        """
        for path in paths:
            normalized = normalizePath(path)
            if normalized:
                self._ensureFolderRegistered(normalized)
        self._dirty = True

    def deleteMaterial(self, materialId: str) -> bool:
        """
        删除一条素材及其库内文件。

        删除顺序为：先移除索引项，再删除物理文件；物理文件删除失败只记录
        日志，不影响索引的一致性。

        :param materialId: 素材编码
        :return: 删除成功返回 True
        """
        material = self.getMaterial(materialId)
        if material is None:
            return False
        self._data.materials = [item for item in self._data.materials if item.id != materialId]
        self._vault.delete(material.file)
        self._vault.delete(material.thumb)
        self._dirty = True
        return True

    def deleteMaterials(self, materialIds: list[str]) -> int:
        """
        批量删除素材。

        :param materialIds: 素材编码列表
        :return: 实际删除的条数
        """
        return sum(1 for materialId in materialIds if self.deleteMaterial(materialId))

    def markUsed(self, materialId: str) -> None:
        """
        记录一次「取出」：使用次数加一，并刷新最近使用时间。

        :param materialId: 素材编码
        """
        material = self.getMaterial(materialId)
        if material is None:
            return
        material.useCount += 1
        material.lastUsedAt = getNowIso()
        self._dirty = True

    def updateMeta(
        self,
        materialId: str,
        name: str | None = None,
        categoryPath: list[str] | None = None,
        tags: list[str] | None = None,
        note: str | None = None,
        favorite: bool | None = None,
        rating: int | None = None,
        source: str | None = None,
        author: str | None = None,
    ) -> bool:
        """
        更新素材的元信息，只改动传入的字段。

        :param materialId: 素材编码
        :param name: 新名称
        :param categoryPath: 新分类路径
        :param tags: 新标签列表
        :param note: 新备注
        :param favorite: 新收藏状态
        :param rating: 新评分（0–5）
        :param source: 新来源
        :param author: 新作者
        :return: 素材存在并更新成功返回 True
        """
        material = self.getMaterial(materialId)
        if material is None:
            return False
        if name is not None:
            cleanName = name.strip()
            if cleanName:
                material.name = cleanName[: appConfig.MAX_NAME_LENGTH]
        if categoryPath is not None:
            material.categoryPath = normalizePath(categoryPath)
            if material.categoryPath:
                self._ensureFolderRegistered(material.categoryPath)
        if tags is not None:
            material.tags = self._normalizeTags(tags)
        if note is not None:
            material.note = note[: appConfig.MAX_NOTE_LENGTH]
        if favorite is not None:
            material.favorite = bool(favorite)
        if rating is not None:
            material.rating = max(0, min(5, int(rating)))
        if source is not None:
            material.source = source[:200]
        if author is not None:
            material.author = author[:40]
        material.touch()
        self._dirty = True
        return True

    def setSignatures(self, signatures: dict[str, str]) -> int:
        """
        批量写入图片签名（后台计算完成后调用）。

        :param signatures: `{素材编码: 384 位十六进制签名}`
        :return: 实际更新的条数
        """
        changed = 0
        for material in self._data.materials:
            value = signatures.get(material.id)
            if value and material.signature != value:
                material.signature = value
                changed += 1
        if changed:
            self._dirty = True
        return changed

    def getMaterialsMissingSignature(self) -> list[tuple[str, str]]:
        """
        返回尚未计算签名的图片素材（编码, 缩略图文件名）。

        :return: 待计算列表
        """
        return [
            (material.id, material.thumb)
            for material in self._data.materials
            if material.kind == appConfig.KIND_IMAGE and material.thumb
            and not material.signature
        ]

    def findSimilarGroups(self, threshold: float | None = None, progress=None) -> list[list]:
        """
        找出「几乎逐像素相同」的图片分组（两阶段判定）。

        为什么必须两阶段：8×8 签名对「同风格不同素材」（同系列图标、同一建筑
        的不同截图）几乎没有分辨力，只能做粗筛；真正的判定要在 256×256 上
        计算 MAE 与差异像素占比。

        阈值取自实测：
            同图重压缩   MAE 0.63 / 差异像素 0.0%
            同图轻微缩放 MAE 0.19 / 0.5%
            不同素材最小 MAE 0.43 / 1.0%（同建筑不同角落）
        → 默认 0.7 / 0.8% 能挡住不同素材，代价是漏掉大幅缩小版本。

        :param threshold: 精算 MAE 上限，默认 `PRECISE_MAE`
        :param progress: 进度回调 `(done, total) -> None`，可为 None
        :return: 分组列表（每组按分辨率降序）；仅返回 ≥2 条的组
        """
        from app.media.perceptualHash import (
            PRECISE_CHANGED_PERCENT,
            PRECISE_MAE,
            compareThumbnails,
            signatureValues,
        )

        limit = PRECISE_MAE if threshold is None else float(threshold)
        root = self.getLibraryRoot()
        candidates = [
            material
            for material in self._data.materials
            if material.signature and material.kind == appConfig.KIND_IMAGE
            and material.thumb
        ]
        if len(candidates) < 2:
            return []

        # 阶段一：8×8 签名粗筛（阈值 2.0 实测不漏，候选约 400 对）
        pairs = self._coarsePairs(candidates, 2.0)
        total = len(pairs) or 1

        # 阶段二：256×256 精算
        adjacency: dict[int, list[int]] = {}
        # 记录「像素完全一致」的组：这类组里所有文件承载相同信息，
        # 应保留体积最小者（例如同图的 PNG 262 KB 与 JPEG 50 KB 像素相同，
        # 保留 PNG 只是白占 200 KB）。
        identicalPairs: set[tuple[int, int]] = set()
        for index, (first, second) in enumerate(pairs, start=1):
            materialA = candidates[first]
            materialB = candidates[second]
            mae, changed = compareThumbnails(
                root / materialA.thumb, root / materialB.thumb
            )
            if mae <= limit and changed <= PRECISE_CHANGED_PERCENT:
                adjacency.setdefault(first, []).append(second)
                adjacency.setdefault(second, []).append(first)
                if mae <= 0.01 and changed == 0.0:
                    identicalPairs.add((materialA.id, materialB.id))
            if progress is not None and index % 50 == 0:
                progress(index, total)

        used = [False] * len(candidates)
        result: list[list] = []
        for first in range(len(candidates)):
            if used[first]:
                continue
            used[first] = True
            members = [candidates[first]]
            for other in adjacency.get(first, ()):
                if used[other]:
                    continue
                used[other] = True
                members.append(candidates[other])
            if len(members) > 1:
                result.append(members)

        for members in result:
            members.sort(key=lambda item: -(item.sizeBytes or 0))
            if self._groupIsIdentical(members, identicalPairs):
                # 像素完全一致：信息相同，保留体积最小者（编码更高效）
                members.sort(key=lambda item: (item.sizeBytes or 0, item.name))
            else:
                # 存在真实画质差异：保留分辨率与体积最大者（信息最多）
                members.sort(
                    key=lambda item: (
                        -((item.width or 0) * (item.height or 0)),
                        -(item.sizeBytes or 0),
                        item.name,
                    )
                )
        result.sort(key=lambda members: -len(members))
        return result

    def _groupIsIdentical(self, members: list, identicalPairs: set) -> bool:
        """
        判断组内是否所有成员两两像素完全一致。

        :param members: 组内素材
        :param identicalPairs: 像素完全一致的素材编码对
        :return: 全部一致返回 True
        """
        if len(members) < 2:
            return False
        for firstIndex in range(len(members)):
            for secondIndex in range(firstIndex + 1, len(members)):
                first = members[firstIndex]
                second = members[secondIndex]
                if (first.id, second.id) not in identicalPairs and (
                    second.id, first.id
                ) not in identicalPairs:
                    return False
        return True

    def _coarsePairs(self, candidates: list, coarseLimit: float) -> list[tuple[int, int]]:
        """
        用 8×8 签名粗筛候选对（MAE ≤ coarseLimit）。

        :param candidates: 素材列表（均带签名与缩略图）
        :param coarseLimit: 粗筛阈值
        :return: 索引对列表
        """
        from app.media.perceptualHash import SIGNATURE_VALUES, signatureValues

        values = [signatureValues(material.signature) for material in candidates]
        if any(not value for value in values):
            return []

        pairs: list[tuple[int, int]] = []
        try:
            import numpy as np

            matrix = np.array(values, dtype=np.int16)
            limitTotal = coarseLimit * SIGNATURE_VALUES
            batch = 128
            for start in range(0, len(candidates), batch):
                block = matrix[start:start + batch]
                sums = np.abs(block[:, None, :] - matrix[None, :, :]).sum(axis=2)
                for offset, row in enumerate(sums <= limitTotal):
                    index = start + offset
                    for other in np.nonzero(row)[0]:
                        otherIndex = int(other)
                        if otherIndex > index:
                            pairs.append((index, otherIndex))
            return pairs
        except ImportError:
            logger.warning("未安装 numpy，相似粗筛退化为纯 Python（较慢）")

        limitTotal = coarseLimit * SIGNATURE_VALUES
        for first in range(len(candidates)):
            base = values[first]
            for second in range(first + 1, len(candidates)):
                other = values[second]
                total = 0
                for valueA, valueB in zip(base, other):
                    total += abs(valueA - valueB)
                    if total > limitTotal:
                        break
                if total <= limitTotal:
                    pairs.append((first, second))
        return pairs

    def setFlag(self, materialId: str, flag: str) -> bool:
        """
        设置审阅标记（选取 / 排除 / 清除），不刷新 `updatedAt`。

        :param materialId: 素材编码
        :param flag: `pick` / `reject` / 空字符串
        :return: 成功返回 True
        """
        material = self.getMaterial(materialId)
        if material is None:
            return False
        clean = flag if flag in ("pick", "reject") else ""
        if material.flag == clean:
            return True
        material.flag = clean
        self._dirty = True
        return True

    def setRating(self, materialId: str, rating: int) -> bool:
        """
        设置素材评分（0–5 星），不刷新 `updatedAt`——轻量操作，不打乱排序。

        :param materialId: 素材编码
        :param rating: 0–5
        :return: 成功返回 True
        """
        material = self.getMaterial(materialId)
        if material is None:
            return False
        material.rating = max(0, min(5, int(rating)))
        self._dirty = True
        return True

    def setFavorite(self, materialId: str, favorite: bool) -> bool:
        """
        切换收藏状态。

        :param materialId: 素材编码
        :param favorite: 目标状态
        :return: 成功返回 True
        """
        material = self.getMaterial(materialId)
        if material is None:
            return False
        material.favorite = bool(favorite)
        self._dirty = True
        return True

    def setMaterialsRating(self, materialIds: list[str], rating: int) -> int:
        """
        批量设置评分。

        :param materialIds: 素材编码列表
        :param rating: 0–5（0 表示清除评分）
        :return: 实际修改的数量
        """
        clean = max(0, min(5, int(rating)))
        changed = 0
        # 走批量查询：逐条 getMaterial 在 3000 条全选时是 O(n²)（实测 4.7 秒）。
        # 评分不 touch()——与单条 setRating 一致，不打乱「最近更新」排序。
        for material in self.getMaterialsByIds(list(materialIds)):
            if material.rating == clean:
                continue
            material.rating = clean
            self._dirty = True
            changed += 1
        return changed

    def setMaterialsFavorite(self, materialIds: list[str], favorite: bool) -> int:
        """
        批量设置收藏状态。

        :param materialIds: 素材编码列表
        :param favorite: 目标状态
        :return: 影响条数
        """
        return sum(1 for materialId in materialIds if self.setFavorite(materialId, favorite))

    def moveMaterial(self, materialId: str, targetPath: list[str]) -> bool:
        """
        把素材移动到目标分类。

        仅改变组织位置，不刷新 `updatedAt`。

        :param materialId: 素材编码
        :param targetPath: 目标分类路径
        :return: 成功返回 True
        """
        material = self.getMaterial(materialId)
        if material is None:
            return False
        material.categoryPath = normalizePath(targetPath)
        if material.categoryPath:
            self._ensureFolderRegistered(material.categoryPath)
        self._dirty = True
        return True

    def moveMaterials(self, materialIds: list[str], targetPath: list[str]) -> int:
        """
        批量移动素材。

        :param materialIds: 素材编码列表
        :param targetPath: 目标分类路径
        :return: 成功条数
        """
        return sum(1 for materialId in materialIds if self.moveMaterial(materialId, targetPath))

    def createCodeMaterial(
        self,
        name: str,
        content: str,
        language: str,
        categoryPath: list[str],
        tags: list[str] | None = None,
        note: str = "",
    ) -> Material:
        """
        新建一条代码素材。

        :param name: 素材名称
        :param content: 代码正文
        :param language: 语言标识
        :param categoryPath: 所属分类
        :param tags: 标签
        :param note: 备注
        :return: 新建的素材
        :raises ValueError: 名称为空或正文为空
        """
        cleanName = name.strip()
        if not cleanName:
            raise ValueError("素材名称不能为空")
        if not content.strip():
            raise ValueError("代码内容不能为空")

        material = Material.createCodeMaterial(
            materialId=createMaterialId(),
            name=cleanName[: appConfig.MAX_NAME_LENGTH],
            content=content,
            language=language,
            categoryPath=normalizePath(categoryPath),
            sha256=computeTextSha256(content),
        )
        material.tags = self._normalizeTags(tags or [])
        material.note = note[: appConfig.MAX_NOTE_LENGTH]
        self._data.materials.append(material)
        if material.categoryPath:
            self._ensureFolderRegistered(material.categoryPath)
        self._dirty = True
        return material

    def updateCodeMaterial(
        self,
        materialId: str,
        name: str,
        content: str,
        language: str,
        categoryPath: list[str],
        tags: list[str],
        note: str,
    ) -> bool:
        """
        更新代码素材的正文与元信息。

        :param materialId: 素材编码
        :param name: 名称
        :param content: 正文
        :param language: 语言标识
        :param categoryPath: 分类路径
        :param tags: 标签
        :param note: 备注
        :return: 成功返回 True
        :raises ValueError: 名称或正文为空
        """
        material = self.getMaterial(materialId)
        if material is None or material.kind != appConfig.KIND_CODE:
            return False
        cleanName = name.strip()
        if not cleanName:
            raise ValueError("素材名称不能为空")
        if not content.strip():
            raise ValueError("代码内容不能为空")

        material.name = cleanName[: appConfig.MAX_NAME_LENGTH]
        material.content = content
        material.language = language
        material.categoryPath = normalizePath(categoryPath)
        material.tags = self._normalizeTags(tags)
        material.note = note[: appConfig.MAX_NOTE_LENGTH]
        material.sizeBytes = len(content.encode("utf-8"))
        material.lineCount = content.count("\n") + 1
        material.sha256 = computeTextSha256(content)
        if material.categoryPath:
            self._ensureFolderRegistered(material.categoryPath)
        material.touch()
        self._dirty = True
        return True

    def replaceMaterialContent(self, materialId: str, source: Path) -> str:
        """
        用新文件替换素材内容，保留名称与全部元信息。

        只允许同类型替换；新文件与库内其他素材重复时拒绝。文件按
        「先复制成功、再删除旧文件」的顺序处理，避免中途失败丢失内容。

        :param materialId: 素材编码
        :param source: 新文件路径
        :return: 空字符串表示成功，否则为失败原因
        """
        material = self.getMaterial(materialId)
        if material is None:
            return "素材不存在"
        if not material.isFileKind():
            return "代码素材请直接编辑内容"

        extension = source.suffix.lower()
        if appConfig.getKindByExtension(extension) != material.kind:
            kindLabel = appConfig.KIND_LABELS.get(material.kind, material.kind)
            return f"只能替换为同类文件（当前为{kindLabel}）"

        size = source.stat().st_size
        if size > appConfig.MAX_FILE_SIZE:
            return "文件超过单文件体积上限"

        digest = computeSha256(source)
        for other in self._data.materials:
            if other.id != materialId and other.sha256 == digest:
                return f"该文件已存在于素材「{other.name}」"

        oldFile = material.file
        oldThumb = material.thumb
        newFileName = self._vault.buildFileName(material.id, extension)
        self._vault.copyInto(source, newFileName)

        material.file = newFileName
        material.ext = extension
        material.sha256 = digest
        material.sizeBytes = size
        material.thumbSource = "auto"
        material.missing = False

        if material.kind == appConfig.KIND_IMAGE:
            material.width, material.height = probeImageSize(source)
            material.durationMs = None
        elif material.kind == appConfig.KIND_VIDEO:
            material.width, material.height, material.durationMs = probeVideoInfo(source)

        if material.kind in (appConfig.KIND_IMAGE, appConfig.KIND_VIDEO):
            thumbName = self._vault.buildThumbName(material.id)
            material.thumb = thumbName if buildThumbnail(source, self._vault.resolve(thumbName)) else None
        else:
            material.thumb = None

        if oldFile and oldFile != newFileName:
            self._vault.delete(oldFile)
        if oldThumb and oldThumb != material.thumb:
            self._vault.delete(oldThumb)

        material.touch()
        self._dirty = True
        return ""

    def setCustomThumb(self, materialId: str, thumbName: str) -> bool:
        """
        把素材的缩略图标记为用户自定义封面。

        :param materialId: 素材编码
        :param thumbName: 缩略图文件名
        :return: 成功返回 True
        """
        material = self.getMaterial(materialId)
        if material is None:
            return False
        material.thumb = thumbName
        material.thumbSource = "custom"
        self._dirty = True
        return True

    def updateDuration(self, materialId: str, durationMs: int) -> None:
        """
        回写音频时长（首次预览时由播放器异步取得）。

        :param materialId: 素材编码
        :param durationMs: 毫秒时长
        """
        material = self.getMaterial(materialId)
        if material is None or durationMs <= 0:
            return
        if material.durationMs == durationMs:
            return
        material.durationMs = durationMs
        self._dirty = True

    # ------------------------------------------------------------------ 分类

    def createFolder(self, parentPath: list[str], name: str) -> str:
        """
        新建文件夹。

        :param parentPath: 父路径，空列表表示建在顶层
        :param name: 文件夹名称
        :return: 空字符串表示成功，否则为失败原因
        """
        cleanName = name.strip()
        error = self._validateSegment(cleanName)
        if error:
            return error
        newPath = normalizePath(parentPath) + [cleanName]
        if self._folderExists(newPath):
            return "同级下已存在同名文件夹"
        self._data.folders.append(newPath)
        self._dirty = True
        return ""

    def renameFolder(self, oldPath: list[str], newName: str) -> str:
        """
        重命名文件夹，连带改写子孙素材的路径。

        不刷新素材的 `updatedAt`。

        :param oldPath: 原路径
        :param newName: 新名称
        :return: 空字符串表示成功，否则为失败原因
        """
        cleanName = newName.strip()
        error = self._validateSegment(cleanName)
        if error:
            return error
        if not oldPath:
            return "不能重命名根节点"
        newPath = replaceLastSegment(oldPath, cleanName)
        if newPath == oldPath:
            return ""
        if self._folderExists(newPath):
            return "同级下已存在同名文件夹"

        self._rewriteAllPaths(oldPath, newPath)
        return ""

    def moveFolder(self, oldPath: list[str], newParentPath: list[str]) -> str:
        """
        把文件夹移动到另一个节点下。

        禁止移动到自身或自身的子孙节点。

        :param oldPath: 原路径
        :param newParentPath: 目标父路径
        :return: 空字符串表示成功，否则为失败原因
        """
        if not oldPath:
            return "不能移动根节点"
        if isPrefixOf(oldPath, normalizePath(newParentPath)):
            return "不能把文件夹移动到它自己或它的子文件夹中"
        newPath = normalizePath(newParentPath) + [oldPath[-1]]
        if newPath == oldPath:
            return ""
        if self._folderExists(newPath):
            return "目标位置已存在同名文件夹"
        self._rewriteAllPaths(oldPath, newPath)
        return ""

    def deleteFolder(self, path: list[str], deleteMaterials: bool) -> int:
        """
        删除文件夹。

        两种策略：仅删除文件夹（素材上移到上一层），或连同素材一并删除。

        :param path: 文件夹路径
        :param deleteMaterials: 是否同时删除其中的素材
        :return: 受影响的素材条数
        """
        if not path:
            return 0
        affected = [
            material for material in self._data.materials
            if isPrefixOf(path, normalizePath(material.categoryPath))
        ]
        if deleteMaterials:
            for material in affected:
                self._vault.delete(material.file)
                self._vault.delete(material.thumb)
            affectedIds = {material.id for material in affected}
            self._data.materials = [
                material for material in self._data.materials if material.id not in affectedIds
            ]
        else:
            parentPath = dropLastSegment(path)
            for material in affected:
                material.categoryPath = parentPath

        self._data.folders = [
            folder for folder in self._data.folders if not isPrefixOf(path, folder)
        ]
        self._dirty = True
        return len(affected)

    # ------------------------------------------------------------------ 标签

    def renameTag(self, oldTag: str, newTag: str) -> int:
        """
        重命名标签，与新标签冲突时自动合并。

        :param oldTag: 原标签
        :param newTag: 新标签
        :return: 受影响素材条数
        """
        cleanNew = newTag.strip()[: appConfig.MAX_TAG_LENGTH]
        if not cleanNew:
            return 0
        oldKey = oldTag.lower()
        affected = 0
        for material in self._data.materials:
            if not any(tag.lower() == oldKey for tag in material.tags):
                continue
            material.tags = self._normalizeTags(
                [cleanNew if tag.lower() == oldKey else tag for tag in material.tags]
            )
            material.touch()
            affected += 1
        if affected:
            self._dirty = True
        return affected

    def mergeTag(self, sourceTag: str, targetTag: str) -> int:
        """
        把源标签的引用并入目标标签。

        :param sourceTag: 源标签
        :param targetTag: 目标标签
        :return: 受影响素材条数
        """
        if sourceTag.lower() == targetTag.lower():
            return 0
        return self.renameTag(sourceTag, targetTag)

    def deleteTag(self, tag: str) -> int:
        """
        删除标签，仅移除标记，不删除素材。

        :param tag: 标签
        :return: 受影响素材条数
        """
        key = tag.lower()
        affected = 0
        for material in self._data.materials:
            if not any(item.lower() == key for item in material.tags):
                continue
            material.tags = [item for item in material.tags if item.lower() != key]
            material.touch()
            affected += 1
        if affected:
            self._dirty = True
        return affected

    def addTagsToMaterials(self, materialIds: list[str], tags: list[str]) -> int:
        """
        给一批素材追加标签。

        :param materialIds: 素材编码列表
        :param tags: 追加的标签
        :return: 实际改动条数
        """
        additions = self._normalizeTags(tags)
        if not additions:
            return 0
        affected = 0
        for materialId in materialIds:
            material = self.getMaterial(materialId)
            if material is None:
                continue
            merged = self._normalizeTags(list(material.tags) + additions)
            if merged == material.tags:
                continue
            material.tags = merged
            material.touch()
            affected += 1
        if affected:
            self._dirty = True
        return affected

    def removeTagsFromMaterials(self, materialIds: list[str], tags: list[str]) -> int:
        """
        从一批素材中移除标签。

        :param materialIds: 素材编码列表
        :param tags: 要移除的标签
        :return: 实际改动条数
        """
        removals = {tag.lower() for tag in tags if tag.strip()}
        if not removals:
            return 0
        affected = 0
        for materialId in materialIds:
            material = self.getMaterial(materialId)
            if material is None:
                continue
            remaining = [tag for tag in material.tags if tag.lower() not in removals]
            if remaining == material.tags:
                continue
            material.tags = remaining
            material.touch()
            affected += 1
        if affected:
            self._dirty = True
        return affected

    # ------------------------------------------------------------------ 完整性

    def checkIntegrity(self, deep: bool = False) -> IntegrityReport:
        """
        检查库目录与索引的一致性。

        :param deep: 是否逐文件校验哈希（较慢）
        :return: 检查结果
        """
        report = IntegrityReport()
        referenced: set[str] = set()
        roleFiles = self._listRoleFiles()

        for material in self._data.materials:
            for fileName in (material.file, material.thumb):
                if not fileName:
                    continue
                referenced.add(fileName)
                if fileName == material.file and not self._vault.exists(fileName):
                    report.missing.append(f"{material.name}（{fileName}）")

        for entry in self._rootEntries():
            if entry.is_dir():
                report.unknownDirs.append(entry.name)
                continue
            if entry.name in roleFiles or entry.name in referenced:
                continue
            report.unreferenced.append(entry.name)

        if deep:
            for material in self._data.materials:
                if not material.file or not material.sha256:
                    continue
                path = self._vault.resolve(material.file)
                if not path.is_file():
                    continue
                try:
                    if computeSha256(path) != material.sha256:
                        report.hashMismatch.append(material.name)
                except OSError as error:
                    logger.warning("哈希校验失败：%s（%s）", material.file, error)

        return report

    def deleteUnreferencedFiles(self, fileNames: list[str]) -> int:
        """
        删除用户确认过的未引用文件。

        :param fileNames: 文件名列表
        :return: 实际删除数量
        """
        deleted = 0
        for fileName in fileNames:
            path = self._vault.resolve(fileName)
            try:
                path.unlink(missing_ok=True)
                deleted += 1
            except OSError as error:
                logger.warning("删除未引用文件失败：%s（%s）", fileName, error)
        return deleted

    # ------------------------------------------------------------------ 内部

    def _rootEntries(self) -> list[Path]:
        """
        返回库根目录下的一级条目。

        :return: 路径列表
        """
        try:
            return sorted(self._store.getRoot().iterdir())
        except OSError:
            return []

    def _listRoleFiles(self) -> set[str]:
        """
        返回属于「系统角色」的文件名，这些文件不参与素材统计。

        :return: 文件名集合
        """
        names: set[str] = set()
        for entry in self._rootEntries():
            if entry.is_dir():
                continue
            if any(entry.name.startswith(prefix) for prefix in ROLE_FILE_PREFIXES):
                names.add(entry.name)
            elif entry.name.endswith(".thumb.jpg"):
                names.add(entry.name)
        return names

    def _ensureFolderRegistered(self, path: list[str]) -> None:
        """
        确保路径及其全部祖先都登记在 `folders` 中。

        :param path: 分类路径
        """
        normalized = normalizePath(path)
        for index in range(1, len(normalized) + 1):
            candidate = normalized[:index]
            if not self._folderExists(candidate):
                self._data.folders.append(candidate)

    def _folderExists(self, path: list[str]) -> bool:
        """
        判断分类路径是否已被登记或已被素材占用。

        :param path: 分类路径
        :return: 存在返回 True
        """
        normalized = normalizePath(path)
        for folder in self._data.folders:
            if normalizePath(folder) == normalized:
                return True
        for material in self._data.materials:
            if normalizePath(material.categoryPath) == normalized:
                return True
        return False

    def _rewriteAllPaths(self, oldPath: list[str], newPath: list[str]) -> None:
        """
        把全库中以 oldPath 为前缀的路径改写为 newPath。

        :param oldPath: 旧前缀
        :param newPath: 新前缀
        """
        for material in self._data.materials:
            current = normalizePath(material.categoryPath)
            if isPrefixOf(oldPath, current):
                material.categoryPath = rewritePath(current, oldPath, newPath)

        rewritten: list[list[str]] = []
        for folder in self._data.folders:
            current = normalizePath(folder)
            if isPrefixOf(oldPath, current):
                rewritten.append(rewritePath(current, oldPath, newPath))
            else:
                rewritten.append(current)
        self._data.folders = dedupeFolders(rewritten)
        self._dirty = True

    def _validateSegment(self, name: str) -> str:
        """
        校验单个分类名称。

        :param name: 名称
        :return: 空字符串表示合法，否则为原因
        """
        if not name:
            return "名称不能为空"
        if len(name) > appConfig.MAX_CATEGORY_SEGMENT:
            return f"名称不能超过 {appConfig.MAX_CATEGORY_SEGMENT} 个字符"
        if any(char in name for char in ("/", "\\", "\n", "\r")):
            return "名称不能包含斜杠或换行"
        if name in (".", ".."):
            return "名称不合法"
        return ""

    def _normalizeTags(self, tags: list[str]) -> list[str]:
        """
        规范化标签：去空、截断、按不区分大小写去重。

        :param tags: 原始标签
        :return: 规范化后的标签列表
        """
        result: list[str] = []
        seen: set[str] = set()
        for tag in tags:
            clean = str(tag).strip()[: appConfig.MAX_TAG_LENGTH]
            if not clean:
                continue
            key = clean.lower()
            if key in seen:
                continue
            seen.add(key)
            result.append(clean)
        return result
