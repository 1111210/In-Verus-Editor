# In Verus Editor

## 1. 项目简介

In Verus Editor 是游戏 《In Falsus》（[Steam 商店页](https://store.steampowered.com/app/3971950)）的非官方社区谱面编辑器，用于创建并编辑同时具有 6K 下落式和鼠标操作的双平面谱面。

编辑器产出的谱面推荐搭配播放器 [In Verus Player](https://github.com/1111210/In-Verus-Player) 游玩与练习。

以 MIT 许可发布，详见 [LICENSE](LICENSE)。

## 2. 主要特点

1. 流速与 bpm 设定分离。
2. 便捷的快捷键操作。对几乎所有原生操作定义了快捷键，且大部分快捷键符合通常软件习惯定义。部分功能支持修改快捷键。
4. 支持边界情况。专门处理了物件出界、按键重叠情况，从而尽可能支持大部分谱面。

## 3. 快速启动

### 3.1 运行发布版

在项目的 Release 页面下载 `InVerusEditor-windows-x64.zip`，解压后双击 `InVerusEditor.exe` 即可，无需安装 Python 与任何依赖。

### 3.2 从源码启动

需要 Python 3.10 或更高版本（见 `pyproject.toml` 的 `requires-python`），然后安装 PySide6 界面依赖与可选音频依赖：

```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1      # Windows PowerShell（其它系统用 source .venv/bin/activate）
pip install -r requirements.txt
python run_editor.py
```

### 3.3 重新打包 Windows 发布版

安装构建依赖并执行构建脚本：

```bash
pip install -e .[all,build]
python packaging/build_release.py
```

## 4. 插件

插件放在程序旁的 `plugins/`，每个子目录一个插件，包含清单 `plugin.json` 和入口 `main.py`。也可用环境变量 `INVERUS_PLUGINS_DIR` 指定插件目录。

执行时，编辑器将当前谱面整理成快照，在独立工作进程中调用插件函数，编辑器读取插件返回值确定谱面的更改。此方法不保证安全性，请确保插件中不包含恶意代码。

清单字段、参数类型、快照字段与返回值格式见 [插件接口说明](plugins/region_to_slides/README.md)。

## 5. 项目结构

```
.
├─ run_editor.py                # 免安装启动脚本：把 src 加入搜索路径后启动编辑器
├─ packaging/
│  ├─ InVerusEditor.spec        # PyInstaller onedir 发布配置
│  └─ build_release.py          # 校验依赖、打包与 ZIP 生成
├─ assets/notes/                # 由旧 Tk 渲染器导出的单键 / 长按贴图与说明
├─ requirements.txt             # 安装 pyproject.toml 中定义的完整可选依赖
├─ pyproject.toml               # 包元数据与入口点
├─ LICENSE                      # MIT 许可
├─ plugins/                     # 用户插件目录；仅 region_to_slides/ 被 Git 跟踪
│  └─ region_to_slides/         # 示例：空域转滑键（代码 + plugin.json + 接口文档）
└─ src/
   ├─ __main__.py               # `python src` 入口
   ├─ app/                      # Qt 主程序包
   │  ├─ main.py                # 命令行参数与 QApplication 启动
   │  ├─ editor.py              # EditorApp 装配、帧循环、测试谱面与控制器薄包装
   │  ├─ shell.py               # 主窗口/工具栏/画布构建、状态同步、画布事件与窗口状态
   │  ├─ files.py               # 新建 / 打开 / 保存 / 关闭命令
   │  ├─ editing.py             # 谱面编辑、自动检查、选择与撤销重做命令
   │  ├─ views.py               # 设置、视图、音量、网格与缩放命令
   │  ├─ playback.py            # PlaybackController：音频、倍速、音效时刻表与自动停止
   │  └─ plugins.py             # PluginController：插件参数、执行、错误处理和事务提交
   ├─ config.py                 # 跨层常量、默认值、缓动 / 数值辅助函数
   ├─ chart_io.py               # 谱面 JSON 读写与音频复制
   ├─ chart_testing.py          # 测试谱面：冻结输入、快照 / 清单与临时会话目录
   ├─ chart_test_runner.py      # 测试谱面：QProcess 启动、就绪握手、超时与会话回收
   ├─ audio/                    # 音频包
   │  ├─ deps.py                # 可选依赖、后端状态与 mixer 初始化
   │  ├─ formats.py             # 各音频格式采样率探测
   │  ├─ pcm.py                 # 线性插值变速、音效窗口与离线分析解码
   │  ├─ backends.py            # 静音 / pygame 流式 / 重采样播放后端
   │  └─ player.py              # AudioPlayer 门面、倍速与延迟补偿
   ├─ metronome.py              # 节拍音与打击音：预计算时刻表 + 混音合成
   ├─ bpm_detect.py             # 自动测定 BPM：频域谐波求和 + DP 拍点追踪
   ├─ demo.py                   # 示例谱面构造与无界面自检
   ├─ editor_settings.py        # 全局编辑设置模型（不写入谱面）
   ├─ global_settings.py        # 全局设置的读写（存程序旁边的 settings.json，不写进谱面）
   ├─ settings_migrations.py    # 全局设置的版本化迁移步骤
   ├─ settings_store.py         # 设置文件的路径解析与容错读写
   ├─ shortcuts.py              # 可配置快捷键的定义与规范化（Qt 转换见 ui/qt_keys.py）
   ├─ model/                    # 数据层（纯数据，可独立测试）
   │  ├─ timing.py              # BPM 列表与偏移：拍 ↔ 秒换算
   │  ├─ lanes.py               # 轨道编号、临时轨道与轨道数改变事件
   │  ├─ speed.py               # 速度组：位置由流速积分反推
   │  ├─ notes.py               # 物件模型、图层顺序、序列化与区域组归属
   │  ├─ chart.py               # 谱面聚合、序列化与派生索引
   │  ├─ document.py            # 撤销 / 重做（差量记录式）
   │  ├─ audio_file.py          # 音频路径解析与可读性检查
   │  ├─ segments.py            # 分段常量序列的公共排序 / 二分查询 / 区间辅助
   │  ├─ validation/            # 自动检查包：common / notes / chart / report
   │  └─ validate.py            # 兼容门面，重导出 model.validation 的公共 API
   ├─ plugin_system/            # 插件清单、快照、参数与返回值校验
   │  ├─ manifest.py            # 插件 / 函数清单模型与入口校验
   │  ├─ parameters.py          # 参数模型、清单参数解析、默认值检查与运行时转换
   │  ├─ registry.py            # 发现插件并隔离单个插件的加载错误
   │  ├─ snapshot.py            # 公共只读谱面数据
   │  ├─ sdk.py                 # 插件 chart 对象与横向范围查询
   │  ├─ changes.py             # 插件返回值检查与变更计划
   │  ├─ service.py             # 原子提交及撤销记录
   │  ├─ runner.py / worker.py  # 独立工作进程、超时取消与异常回传
   │  └─ errors.py              # 带出错环节的插件异常
   ├─ ui/                       # Qt 编辑器界面与画布计算
   │  ├─ theme.py               # 配色、字体、透明参数与 Qt 深色样式表
   │  ├─ scene.py               # QGraphicsScene / QPainter 图元后端（差分与贴图图元）
   │  ├─ canvas.py              # 左右双画布、叠加画布与原生可拖动 QSplitter
   │  ├─ qt_keys.py             # 规范快捷键 <-> QKeySequence / QKeySequenceEdit 转换
   │  ├─ view.py                # 布局几何与屏幕 ↔ 时间轴换算
   │  ├─ geometry.py            # 物件几何、裁剪与命中测试
   │  ├─ geometry_cache.py      # 组级滚动积分、物件世界坐标索引与区域形状骨架缓存
   │  ├─ dialogs/               # 对话框包：通用弹窗、时间轴、物件、偏好设置、插件与 BPM 向导
   │  ├─ renderer/              # 渲染包：帧入口、背景、6K 音符、鼠标平面、预览、贴图与网格样式
   │  ├─ interactions/          # 工具状态包：控制器核心、选择、放置与剪贴板幽灵
   │  ├─ toolbar.py             # QToolBar / QAction 顶部工具栏、快捷键与右侧控件
   │  └─ toolbar_menus.py       # 工具栏各菜单组与动作构建 Mixin
   └─ legacy/                   # 本机归档（不入库、不打包）：旧 Tk 界面、渲染器与贴图生成参考
```
