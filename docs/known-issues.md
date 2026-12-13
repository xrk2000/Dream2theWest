# 遗留项清单

代码 review 中发现、经评估**暂不修复**的问题。每项记录现状、不修的理由与解决条件。
简单可修项已直接修复并随本文件同批提交；本文件只收录需要设计决策、较大测试投入
或明确触发条件才值得动手的条目。

最近更新：2026-12-13（英雄骨骼 P1A/P1B 批次 review 之后）

## tools/swf_rig/

### 0. hero_export 未入转换器手册
- **现状**：`tools/swf_rig/README.md` 只覆盖 inspect/build/verify，新增的
  hero_export（P1A 导出、--inject 故障注入自证）未写入手册。
- **不修原因**：手册章节结构（子命令手册 vs 管线工具）需团队定；P2 接线
  时文档会整体翻新。
- **解决条件**：P2 英雄运行时接线时随文档翻新补章。

### 0b. compiler_build 复刻 render.Compiler.build 的 SWF 头组装
- **现状**：hero_export.compiler_build 自行组装 SWF 文件头（docstring 已
  自认），与 render.py 的实现存在漂移风险。
- **不修原因**：render.build 输出的是带标记轨道的完整 sprite 结构，直接
  复用需要大改接口；重复的只是 ~4 行头部字节。
- **解决条件**：render.py 头部组装逻辑变化时同步此处（hero_export 的
  母带 SHA 钉死 + 导出自证校验会在漂移时暴露）。

## tools/swf_rig/

### 1. render.py 组内混合内容检查缺针对性单测
- **现状**：`Compiler.build()` 中"混合 blend 内容必须独占单路径组"的门
  （`Mixed blend content ... in group`）已有实现，`tests/test_swf_rig.py` 只覆盖了
  scene.py 层的等价门（`test_blend_needs_single_path_group`），render 层的检查没有
  直接断言。
- **不修原因**：构造能触达该分支的最小 `Compiler` 用例需要完整的 movie/plan fixture，
  投入远超收益（该路径当前只有 additive 怪物会走到）。
- **解决条件**：下一个真实 additive 母带接入时，顺带用其样本补端到端用例。

### 2. 退化情形报错信息不直观
- **现状**：blend 组所有帧都无可见内容时 slot 不会被导出，`convert()` 的
  `check(title in index)` 以 "Missing exported slot" 失败。响亮失败、不会错画，
  但使用者难以从文案定位到"该组无可见内容"这一根因。
- **不修原因**：属错误文案打磨；真实触发例尚未出现。
- **解决条件**：首次被此报错困扰时，把检查上移到组层面并写明根因。

## tools/skeletal-pilot/

### 3. loop 标志双源
- **现状**：`verify_monster.py` 从 `assets/manifest.json` 读 loop，
  `probe_monster.py` 从 `data/monsters.json` 读 loop。两处目前一致
  （`migration.py` 的 `loop_mismatch` 校验会拦住不一致），但事实来源有两个。
- **不修原因**：哪个是权威需要设计决策（manifest 属渲染资产、monsters.json 属
  行为数据，语义上各有道理）；在决策前靠既有校验兜底是安全的。
- **解决条件**：多动作扫荡正式铺开前，指定唯一权威源并让另一处派生。

### 4. probe 构建脚本的 stdout 契约
- **现状**：`build_windows_probe_monster.ps1` 末尾向 stdout 追加
  `work=$work` 一行，与每变体一行的既有输出混在一起。当前人工使用无碍，
  但未来若有包装脚本按行解析会受影响。
- **不修原因**：纯输出格式约定，尚无消费方；改动反而可能破坏既有习惯。
- **解决条件**：出现第一个自动化消费方时，改为 `Write-Host` 或显式声明契约。

## tools/maintenance/

### 5. clean.ps1 默认模式缓存清单硬编码
- **现状**：默认（预览/清理 `__pycache__`）模式用显式白名单，新增工具目录的
  `__pycache__` 需要手工加条目（本次已加入 `tools/swf_rig/__pycache__`）。
- **不修原因**：显式清单是**有意选择**——自动发现目录树会违背"只清理明确的
  生成物"的工作区约定；宁可手动加一行。
- **解决条件**：无。仅当新增工具目录时记得同步清单。

## game/

### 6. Registry 单动作门面属性暂无调用方
- **现状**：`SkeletalMonsterRegistry.action` / `enemy_type` 目前无调用方
  （`clip_name` 有）。作为文档承诺的单 clip 门面保留。
- **不修原因**：保留成本为零，且是单 rig 清单（现行发布配置）的兼容承诺。
- **解决条件**：若未来确认无人使用且单 rig 清单淘汰，一并删除。

### 7. assets.py 的编辑器换行符行为
- **现状**：曾有工具把 assets.py 整文件重写为 CRLF；`.gitattributes` 会在提交时
  规范化为 LF（diff 只含真实改动），故无害。
- **不修原因**：仓库侧已兜底；属本地编辑器行为问题。
- **解决条件**：无。编辑器遵循 `.editorconfig` / `.gitattributes` 即可。

## 测试覆盖缺口

### 8. Registry inline 配置路径无单测
- **现状**：`SkeletalMonsterRegistry` 的错误隔离与空清单已有纯 JSON 单测
  （`RegistryErrorTest`），但 inline mapping 条目、多条目混合成功/失败、
  重复键记录 errors 的路径未覆盖（需要 DLL/骨架 fixture 才能走完整构造）。
- **不修原因**：完整构造依赖 native DLL 与真实导出；拆桩收益低。
- **解决条件**：多动作生产清单首次接入时，用真实清单样本补集成断言
  （`errors` 必须为空即生产冒烟要求）。

### 9. 英雄注册表的测试分支缺口
- **现状**：`game/skeletal_hero.py` 的 `_require_art`"PNG 文件缺失"分支
  （现只测了未知附件键）、非 loop 动作的帧号钳制分支、`MAX_CACHE` 驱逐、
  `draw()` 实际 blit 位置均未覆盖；合成 fixture 已具备，补齐成本低但
  优先级排在 P2 接线之后。
- **不修原因**：P2 接线（player 集成）才是下一道关口，届时断言形态会变。
- **解决条件**：P2 接线批次内随集成测试补齐。

### 10. hero_export 共享标记的固有局限（备查）
- **现状**：登记标记用纯品红 (255,0,255,255)；若某附件内容本身含该
  精确颜色且为不透明纯色，会被掩码误判为标记。与 `render.Track` 共享
  该假设，非本次引入；运行时已有 `Marker missing` 自证断言兜底
  （标记缺席即响亮失败）。
- **不修原因**：母带美术无此颜色用法；改标记编码（如四角标记）需动
  render.py 公共路径。
- **解决条件**：未来母带素材出现品红内容时，改用双标记或异色标记。
