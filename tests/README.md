# 测试说明与覆盖率基线

## 测试套件（11 套）

| 套件 | 覆盖范围 | 运行方式 |
| --- | --- | --- |
| `unit_core_test.py` | config / models / folderNode / folderTree / filterEngine / formats 的每个公开函数（正常 + 边界 + 非法参数） | 纯逻辑，无需 GUI |
| `unit_storage_test.py` | FileVault / LibraryStore / importer / thumbnail / perceptualHash / mirrorExport / libraryIo / configStore | 全在临时目录 |
| `feature_test.py` | F-46~F-52 功能（多库、排序、评分、标签色、EXIF、重复查找、Ctrl+滚轮、导航、Ctrl+F/V） | GUI |
| `gui_actions_test.py` | 16 个高风险菜单动作（每个在**独立子进程**验证不崩溃）+ 8 视图模式 + 7 排序 + 表格 + 筛选 + 面板 + 主题 + 快捷键 + 多库 | GUI，窗口会短暂闪现 |
| `gui_review_test.py` | 阅览模式全流程（F/P/X/U/M/滚轮/拖拽/切图/Esc）+ 预览面板各素材类型 + 主窗口联动 | GUI |
| `smoke_test.py` / `m2_smoke_test.py` | 核心数据流与导入链路 | 混合 |
| `startup_test.py` | 启动与关闭 | GUI |
| `drag_seek_test.py` | 媒体页拖拽与进度条节流 | GUI（coverage 下会超时，单独跑） |
| `preferences_test.py` | 首选项对话框 | GUI |
| `nav_view_test.py` | 快捷视图与标签 | GUI |
| `api_contract_test.py` | 调用契约（方法存在性） | 静态 |

## 覆盖率基线（2026-11-28）

```
TOTAL  7642 语句  2086 未覆盖  73%
```

关键模块：

| 模块 | 覆盖率 | 说明 |
| --- | --- | --- |
| materialDelegate | **89%** | 从 44% 提升，补了各视图模式的绘制分支 |
| reviewWindow | **77%** | 从 13% 提升，阅览模式交互全覆盖 |
| materialModel | 75% | |
| previewPanel | 74% | 各素材类型切换已覆盖 |
| repository | 78% | |
| mainWindow | 61% | 大量对话框动作在子进程执行，主进程统计不到 |
| navTree | 62% | 拖拽、右键菜单部分分支未覆盖 |
| thumbnail | 56% | 异常图片格式的降级分支 |
| probe | 54% | 需要真实视频/音频文件才能覆盖探测成功路径 |

测量方式：

```bash
python -m coverage run --source=app --parallel-mode tests/xxx.py
python -m coverage combine
python -m coverage report
```

## 已知盲区（无法或暂未覆盖）

| 盲区 | 原因 |
| --- | --- |
| `probe.py` 的成功路径 | 需要真实可解码的视频/音频文件；仓库不携带媒体样本 |
| `mainWindow` 对话框内部逻辑 | 动作在子进程触发，主进程覆盖率统计不到子进程代码 |
| 拖拽的真实鼠标事件 | `drag_seek_test` 用模拟事件覆盖，非系统级拖放 |
| 视觉正确性（配色/对齐/字体） | 自动化测不了，只能截图人工确认 |
| `themeManager` 跟随系统主题 | 依赖系统设置，测试中只能覆盖显式指定浅/深的路径 |

## 重要约定

1. **GUI 测试不能使用 `QT_QPA_PLATFORM=offscreen`**
   Qt 的 offscreen 平台下 `QMessageBox.information()` 等静态模态方法会直接 segfault
   （实测：offscreen 退出码 139，Windows 平台正常）。GUI 测试必须用真实窗口平台。

2. **每个高风险菜单动作跑在独立子进程里**
   GUI 动作可能因参数不匹配、未导入的类、线程时序等原因 abort/segfault；
   进程内遍历会中断整轮测试且无法定位。子进程隔离后退出码直接标明是哪个动作。

3. **主进程与子进程不能共用同一个素材库**
   同时读写 `library.json` 会引发竞态崩溃。子进程各自 `buildLibrary`，
   主窗口在动作阶段前先关闭并释放库。

4. **`os._exit` 会丢覆盖率**
   两个 GUI 套件为了规避 Qt 析构顺序导致的 abort 用了 `os._exit`，
   必须在退出前显式 `coverage.Coverage.current().stop()/save()`，
   否则覆盖率数据不会入库（已封装为 `_saveCoverageAndExit`）。

5. **测试断言要按实际 API 语义写**
   本轮踩过的坑：`PreferencesDialog` 参数顺序、`_magnifierSize` 实为 `_size`、
   `togglePanelActions` 实为 `toggleNavArea/togglePreview/toggleStatusBar`、
   `ReviewWindow` 只发 `flagChanged` 信号而不改对象。
   写断言前先读实现，不要猜属性名。

## 本轮测试发现并修复的产品缺陷

| 缺陷 | 影响 | 修复 |
| --- | --- | --- |
| `CodeMaterialDialog` 两处调用参数错位 | **「新建代码素材」「编辑代码」点了直接崩溃** | 按实际签名 `(themeName, folderOptions, material, defaultCategory, parent)` 传参 |
| `IntegrityDialog` 未导入 | **「检查库完整性」点了直接崩溃**（NameError → abort） | 补 import |
| `FilterPanel` 多传 `tagCounts` 实参 | 打开高级筛选时 parent 收到 dict，行为异常 | 移除多余实参 |
| `unit_core_test` 断言按旧产品名 | 改名后误报 | 改为按 `APP_NAME` 判断 |

其中前两项是**用户可直接触发的崩溃**，此前 10 套测试全部通过也没发现——
说明"只跑冒烟 + 数据层测试"无法覆盖真实点击路径。
