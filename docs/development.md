# 项目开发规范

适用于游戏代码、本地工具和动画任务。从 [README](../readme.md) 安装、运行游戏。仓库工作目录为 `zmxy1_pygame-main`，以下命令使用 PowerShell 7。

## 目录与依赖

| 放置位置 | 职责 |
| --- | --- |
| [main.py](../main.py) · [game/app.py](../game/app.py) | 入口、命令行、初始化、应用循环和场景切换 |
| [game/stages/](../game/stages/) | 管理菜单、战役、战斗场景的输入、更新和绘制 |
| [game/](../game/) | 运行时代码。实体和战斗逻辑按现有模块分工，公共常量归 constants，路径及资源加载复用现有接口 |
| [data/](../data/) | 动作、技能、关卡和配置。用稳定 ID 关联数据，保留既有字段含义 |
| [tests/](../tests/) | unittest 测试，固定随机种子，隔离存档、环境变量和输出 |
| [tools/](../tools/) | 离线任务。swf_rig 负责转换，skeletal-pilot 负责探针和打包，maintenance 负责维护 |
| [third_party/](../third_party/) | 第三方代码和许可证。升级时记录来源、版本、兼容性和验证结果 |
| `assets/` · `saves/` | 本地素材和玩家数据。分别备份，禁止清理脚本扫入 |
| `build/` · `dist/` · `shots/` | 构建中间件、版本分发物、调试截图。输出按版本或任务分开 |

应用运行时不导入离线工具、测试或 JRE、Node、FFDec。离线验证可调用实际游戏渲染器。新增功能先找相同职责的模块，避免在入口堆积业务代码。改变已导出的导入路径时，检查 CLI、PyInstaller、测试和外部脚本的调用方。

## 编码和数据约定

- Python 3.12，4 空格缩进，新增代码以 100 列为参考。模块、变量、函数用 snake_case，类用 PascalCase，常量用全大写。对外函数标明参数和返回类型。注释优先写单位、兼容原因和边界条件。
- 换行遵循 [.gitattributes](../.gitattributes)，编辑器默认值见 [.editorconfig](../.editorconfig)。新文本用 UTF-8。维护已有 JSON 时保留原缩进、键顺序和精度，避免整文件格式化。
- 路径从模块位置或显式参数推导，本机盘符只出现在本地文档或任务记录中。PowerShell 文件操作用完整命令名和 `-LiteralPath`，调用外部程序后检查退出码。
- 新场景实现 [Stage](../game/stages/base.py) 的输入、更新和绘制方法，在 [create_stages](../game/stages/__init__.py) 注册。切场景后停止消费旧场景的剩余事件。
- 使用 [FPS、ANIM_FPS、LOGIC_DT](../game/constants.py) 区分 60 Hz 应用更新和 24 Hz 逻辑帧。伤害、事件、碰撞、退出和存档更新由逻辑层驱动。绘制只读取姿态。标清 1 起始逻辑帧和 0 起始数组下标的转换点。
- 变更存档字段时保证旧档可加载，为缺失值设置兼容默认值。回归测试同时隔离 SAVE_DIR 和 SETTINGS_PATH。新运行依赖更新 requirements.txt，离线专用依赖单独说明。

## 动画与多人协作

1. 在改动前运行 `git status --short`。一次任务围绕一个功能、缺陷或动作。不要重置他人改动。改动同一份施工记录时先重读最新内容，再追加本次结果。
2. 动画从 SWF 母带取材，保留源哈希和制作参数。旧 PNG 用于兼容渲染和对拍。参考[转换器手册](../tools/swf_rig/README.md)，任务写入同级 `spine-animation-stash/jobs/<动作>-<唯一编号>/`，用 input、build、check 和 report.md 分开输入、产物、验收及结论。
3. 新动作实测正反朝向、首尾帧、循环或退出、装备、层序、碰撞和事件。报告写清误差、版本、复现命令和未覆盖项。未经验证保留 PNG 路径。当前正式骨骼候选限怪物 6 的 hit2。
4. 新探针归档在 `spine-animation-stash/probes/`。非循环动作对照两包各三轮窗口数据，取中位数。帧耗时 P95 增幅不超过 5%，工作集峰值和 ZIP 都要下降。资源结果与实战、画面结果分别记录。

## 开发检查

```powershell
$py = '.\.venv\Scripts\python.exe'
$numpy = '../spine-animation-stash/perf-deps-mirror'
if (Test-Path -LiteralPath $numpy) { $env:PYTHONPATH = (Resolve-Path -LiteralPath $numpy).Path }
& $py -B -X utf8 -m unittest discover -s tests
if ($LASTEXITCODE) { throw 'Regression failed' }
& $py -B -X utf8 main.py --headless --no-audio --seconds 0.05
if ($LASTEXITCODE) { throw 'Startup failed' }
git diff --check
git status --short
```

- 缺陷修复先添加能覆盖该场景的测试。纯文档改动检查链接和命令。脚本改动覆盖成功、失败及重复执行。依赖不足的跳过项须单列。
- 游戏行为改动运行相关测试和无窗口启动，跨模块或交付前跑完整回归。涉及交互、性能、发行包时另做真实窗口、关卡或打包验证。
- Git 提交按目的拆分，标题建议用“模块名 + 变更目的”。记录验证结果和回退方法。只暂存本次明确要提交的文件。检查新文件，避免提交本机资源、玩家数据、工具依赖和测量输出。

## 维护

先关闭相关打包和探针进程。运行[清理脚本](../tools/maintenance/clean.ps1)查看计划，确认范围后才加 `-Apply`。两种模式独立运行。

```powershell
.\tools\maintenance\clean.ps1
.\tools\maintenance\clean.ps1 -Archives
```

默认模式只处理列明的 Python、pytest、Zig 和原生测试缓存。归档模式只处理约定命名下的探针展开目录、pilot-assets 和对应发行版 build 下的暂存 assets。ZIP 内外文件集合、大小及 SHA-256 必须一致。缺件或不匹配显示 Keep-Unverified，遇到路径链接或读取失败会中止。保留 ZIP、报告、玩家存档、dist、已验收工程和第三方环境。自定义 SKELETAL_STASH 路径不在清理范围内。

### dist 版本保留策略

版本轮换单独执行，常规清理脚本仍跳过 `dist/`。

- 最新试装版、完整对照版、回滚版各保留一份。正在用于回归的基线保留到新基线验收完成。
- 历史里程碑只保留 ZIP 和验收报告。归档前校验 ZIP 完整性及 SHA-256，记录对应版本和证据路径。
- 新版通过冒烟后清理被替代的普通试装目录。构建失败时，保留诊断日志，及时清理该次构建的临时目录。
- 删除前预览清单，核对绝对路径、版本用途、存档和未归档证据。遇到路径链接、无法读取的文件或未确认的产物时停止清理该目录。
