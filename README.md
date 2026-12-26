# MineBox（素材管理器）

> 本地离线、单用户的多媒体素材库，集中管理图片、视频、音频与代码片段。

MineBox 是 KitBash 产品线推出的本地单机素材管理软件，离线运行、不联网、不依赖账号，素材与索引全部保存在本地，便于备份与迁移。

当前版本：`V 1.0  D 26.0  C 1  E Basic`

## 功能特性

- **四类素材统一管理**：图片、视频、音频、代码片段，按扩展名自动识别类型。
- **分类与标签**：多级分类树（层级不限）、标签与层级标签、收藏、最近使用、类型快捷视图、智能集合、标签颜色。
- **检索与筛选**：关键字即时搜索（300ms 防抖）；高级筛选支持类型、大小、尺寸、时长、导入/更新时间、收藏、评分等条件叠加。
- **八种视图**：超大图标、大图标、中图标、小图标、列表、详细信息、平铺、内容；同时支持缩略图网格与表格。
- **预览与播放**：图片预览；视频 / 音频内置播放（0.5–2.0 倍速、进度条拖动、按素材记忆续播）；代码语法高亮；EXIF 关键字段；多选缩略图预览。
- **阅览模式**：空格进入 / 退出，滚轮缩放、左键拖动，`F` 键切换放大镜；`P` / `X` / `U` 标记选取、排除、清除。
- **导入与整理**：导入文件、导入文件夹（递归扁平化，目录层级映射为分类树）、拖拽导入、`Ctrl+V` 粘贴导入；文件夹增删改移、素材拖拽归类、批量编辑、素材替换、视频自定义封面。
- **导出与迁移**：整库 zip 导出 / 导入、镜像导出（按分类路径还原目录树）、复制文件（以素材名命名）、素材库位置迁移。
- **数据保护**：写前自动备份（最多 10 份）、原子写入与重试、损坏索引隔离、启动单向完整性检查、手动「检查库完整性」。
- **界面与主题**：深色 / 浅色 / 跟随系统三态主题、原生深色标题栏、可停靠面板、三套布局预设。

## 支持的文件类型

| 类型 | 扩展名 | 说明 |
| --- | --- | --- |
| 图片 | `.png` `.jpg` `.jpeg` `.webp` `.gif` `.bmp` `.svg` | 缩略图、预览、复制图像；SVG 通过 QtSvg 渲染 |
| 视频 | `.mp4` `.mov` `.avi` `.mkv` `.webm` `.wmv` | 缩略图、内置播放、自定义封面 |
| 音频 | `.mp3` `.wav` `.flac` `.m4a` `.ogg` `.aac` | 内置播放、时长懒加载 |
| 代码 | `.py` `.js` `.ts` `.sql` `.html` `.css` `.json` `.md` `.sh` `.bat` `.ps1` `.c` `.h` `.cpp` `.java` `.go` `.rs` `.yaml` `.toml` | 语法高亮、新建 / 编辑、复制文本 |

未收录的扩展名会按「是否可解码为文本」判定：可解码时汇总提示是否按代码素材导入，不可解码则跳过并计入失败。

## 环境要求

- 操作系统：Windows x64（开发验证环境为 Windows 11 x64）
- Python：3.12（开发验证版本 3.12.4）

已验证的依赖版本：

| 依赖 | 版本 | 用途 |
| --- | --- | --- |
| PyQt5 | 5.15.11 | 界面、音视频播放 |
| QScintilla（`PyQt5.Qsci`） | 2.14.1 | 代码高亮与编辑 |
| Pillow | 10.4.0 | 图片缩略图、尺寸与 EXIF |
| opencv-python | 4.10.0.84 | 视频首帧与元信息 |
| numpy | 2.0.0 | 图标生成脚本等 |

## 快速开始

```bash
pip install PyQt5==5.15.11 QScintilla==2.14.1 Pillow==10.4.0 opencv-python==4.10.0.84 numpy==2.0.0
python main.py
```

首次启动时选择素材库目录；取消选择时使用默认目录 `文档\MineBox库`。界面配置保存于 `%APPDATA%\素材管理器\config.json`。

## 打包为可执行文件

使用 Nuitka 构建 Windows 发行版：

```bash
python scripts/buildNuitka.py --mode both --jobs 4
```

- 前置条件：已安装 Nuitka 4.0.7、PyQt5、QScintilla，并具备可用的 C 编译器。
- 构建输出：
  - `dist/nuitka/onefile/MineBox.exe`（单文件）
  - `dist/nuitka/standalone/main.dist/MineBox.exe`（多文件）
- 含中文的构建路径由脚本自动处理：编译器与缓存位于 `C:/NuitkaCache`，临时目录与目录联接位于 `C:/nkbuild`。
- 启动验证：

```bash
python scripts/verifyPackagedExe.py --exe dist/nuitka/onefile/MineBox.exe --wait 12
```

## 数据存储

素材库是一个**扁平文件夹**：素材文件、缩略图、索引、备份与日志都在同一层，不创建子目录。

```text
<素材库根目录>/
├─ library.json                          # 索引：素材元信息、分类、标签等
├─ <id><ext>                             # 素材本体（文件名为 UUID）
├─ <id>.thumb.jpg                        # 缩略图
├─ library.backup-<YYYYmmdd-HHMMSS>.json # 写前自动备份（最多 10 份）
├─ library.corrupt-<YYYYmmdd-HHMMSS>.json# 损坏索引隔离副本（最多 5 份）
└─ app.log                               # 运行日志（单文件 2 MB，保留 2 个历史）
```

- 单文件大小上限：`1 GB`
- 缩略图长边上限：`320 px`（JPEG，质量 82）
- 界面配置：`%APPDATA%\素材管理器\config.json`
- 备份整个素材库只需复制该文件夹；也可使用「文件 → 导出素材库」导出 zip。

## 快捷键

| 快捷键 | 功能 |
| --- | --- |
| `Ctrl+I` / `Ctrl+Shift+I` | 导入文件 / 导入文件夹 |
| `Ctrl+N` | 新建代码素材 |
| `Ctrl+F` | 聚焦搜索框并全选 |
| `Ctrl+S` | 保存当前元信息 / 代码编辑 |
| `Ctrl+C` / `Ctrl+Shift+C` | 复制（图片 / 代码） / 复制文件 |
| `Ctrl+E` / `Ctrl+Shift+E` | 导出素材库 / 镜像导出 |
| `Ctrl+Shift+F` | 高级筛选面板 |
| `Ctrl+,` | 首选项 |
| `F2` | 编辑素材元信息 / 重命名文件夹 |
| `Delete` | 删除选中素材或文件夹（需确认） |
| `Space` | 素材区进入阅览模式；预览区播放 / 暂停 |
| `Esc` | 清空搜索 / 取消编辑；阅览模式退出 |
| `F5` | 重新加载素材库 |
| `Ctrl+V` | 粘贴导入（文件、文件夹或剪贴板图片） |
| `Ctrl+Shift+D` | 查找重复图片 |
| `Ctrl+0` – `Ctrl+5` | 设置评分（0 = 清除） |
| `Ctrl+Shift+1` – `Ctrl+Shift+8` | 切换八种视图 |
| `Ctrl+滚轮` | 在各视图档位间切换 |
| `Ctrl+A` | 全选当前视图内的素材 |
| `Home` / `End`、`PageUp` / `PageDown` | 跳转首项 / 末项、翻页 |
| 字母 / 数字 | 跳到下一个以该字符开头的素材（循环） |
| `Ctrl+Q` | 退出程序（先落盘并停止后台线程） |

## 项目结构

```text
MineBox/
├─ main.py                 # 应用入口：装配依赖、确定库目录并启动界面
├─ app/
│  ├─ config.py            # 常量、扩展名映射、资源路径解析
│  ├─ models/              # Material、FolderNode 数据模型
│  ├─ storage/             # 索引存储、文件库、整库导入导出、镜像导出
│  ├─ media/               # 缩略图、媒体探测、感知哈希、代码高亮
│  ├─ core/                # 仓储、筛选引擎、分类树、导入编排
│  └─ ui/                  # 主窗口、菜单、导航树、模型、预览、对话框、主题
├─ assets/                 # 应用图标（深色 / 浅色两套）
├─ scripts/                # 图标生成、Nuitka 构建、打包验证脚本
├─ tests/                  # 测试套件与测试说明
├─ AI提示词/               # 开发规格与待改进记录
├─ LICENSE                 # GPL-3.0
└─ README.md
```

## 测试

```bash
python tests/unit_core_test.py
python tests/unit_storage_test.py
python tests/startup_test.py
# 其余测试文件同理，详见 tests/README.md
```

- 共有 13 个测试文件，覆盖单元、功能、GUI 交互、阅览 / 预览与接口契约等。
- GUI 测试要求真实桌面环境，不支持 Qt offscreen 平台。
- 覆盖率基线（2026-11-28）：73%（7642 语句 / 2086 未覆盖），以 `tests/README.md` 记录为准。

## 已知限制

- 仅支持 Windows，当前为单机单用户应用，不含账号、权限与同步功能。
- 删除素材或文件夹不可撤销（无回收站）。
- 不提供图片编辑、视频剪辑 / 转码、AI 自动打标与云同步。
- 本仓库为 MineBox 1.0（Basic）成品源码；MineBox 1.0 Pro 为独立版本，不在本仓库内。

## 许可证

本项目基于 **GPL-3.0** 发布，详见 [LICENSE](LICENSE)。

主要第三方组件：PyQt5 与 QScintilla（GPL-3.0 / 商业双授权）、Qt 5（LGPL-3.0）、Pillow（HPND）、OpenCV（Apache-2.0）、NumPy（BSD-3-Clause）、Nuitka（Apache-2.0，构建工具）。商业使用前请自行确认并遵守各组件的许可要求。
