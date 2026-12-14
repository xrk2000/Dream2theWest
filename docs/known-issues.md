# 遗留项清单

代码 review 中发现、经评估**暂不修复**的问题。每项记录现状、不修的理由与解决条件。
简单可修项已直接修复并随本文件同批提交；本文件只收录需要设计决策、较大测试投入
或明确触发条件才值得动手的条目。

最近更新：2026-12-14（P4.5 审批门/参照审计批次 review 之后）

## tools/swf_rig/

### 0. hero_export 未入转换器手册
- **现状**：`tools/swf_rig/README.md` 只覆盖 inspect/build/verify，hero_export
  （P1A 导出、--no-art、--inject 故障注入自证）未写入手册。P2 接线已落地，
  本条原定解决条件已过期。
- **不修原因**：手册章节结构（子命令手册 vs 管线工具）需团队定。
- **解决条件**：下一次文档翻新时补章；短期以 P1/P2 作业报告为准。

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
  （现只测了未知附件键）、非 loop 动作的帧号钳制分支、`MAX_CACHE` 驱逐
  尚未覆盖；P2 批次已补 `tests/test_hero_integration.py`（blit_pos 脚注册、
  背包预览英雄分支、导出结构钉），像素摆位代数已有咬合断言。
- **不修原因**：GameApp 接线层（prepare 循环、48 守卫、PilotConflict→
  整体置 None、stderr 上报）的 in-repo 单测仍缺，目前靠作业目录
  `verify_forms.py`/`p2_failure_drills.py` 演练补偿。
- **解决条件**：P3A 扩提名清单前补接线层单测（可复用
  test_hero_integration 的合成导出 fixture）。

### 9b. 外观预热依赖 f1 全部件事实
- **现状**：启动 48 组合守卫用 f1 合成预热全部外观 PNG，恰好因 wait 的
  f1 含全部 cloth part 与武器行而完备；未来动作若 f1 不含某 part，
  该 part 将运行时懒加载且不被守卫验证。
- **不修原因**：当前唯一提名词 wait 已实测成立；改"按全帧 art 键集
  验证+预热"属 P3A 扩清单时的必改项。
- **解决条件**：P3A 把 jump2/hurt 加入提名清单前重写守卫的键集来源。

### 9c. test_blit_pos 断言与实现同式
- **现状**：`test_hero_integration` 的 blit_pos 断言是公式同式重述，对
  "语义选错"（如误用 manifest anchor）不敏感。
- **不修原因**：像素级独立期望值需要手工推导锚点场景，收益中等。
- **解决条件**：P3A 接线回归时补一条独立推导的期望像素位置断言。

### 10. hero_export 共享标记的固有局限（备查）
- **现状**：登记标记用纯品红 (255,0,255,255)；若某附件内容本身含该
  精确颜色且为不透明纯色，会被掩码误判为标记。与 `render.Track` 共享
  该假设，非本次引入；运行时已有 `Marker missing` 自证断言兜底
  （标记缺席即响亮失败）。
- **不修原因**：母带美术无此颜色用法；改标记编码（如四角标记）需动
  render.py 公共路径。
- **解决条件**：未来母带素材出现品红内容时，改用双标记或异色标记。

### 11. hero 试装包裁剪数量无硬 pin
- **现状**：`tools/skeletal-hero/build_release.py` 的裁剪面由独占性校验
  fail-closed 把关（clip 帧/paperdoll band/附件名三重），打包后核对文件
  集合与 manifest/paperdoll 内容摘要；但**裁剪数量无硬编码 pin**（对照
  试点工具的 `len(excluded) != 83` 门），manifest/paperdoll 结构变化会
  静默改变裁剪面大小，不可见。
- **不修原因**：数量随动作提名清单与素材演进变化，硬 pin 会频繁误报；
  独占性校验已保证"只裁真正独占的文件"。
- **解决条件**：P4 三动作裁剪面稳定后（首个试装包验收），把 trim 数量
  写进 release.json 的验收基线并在 check 模式比对。

### 12. P4.5 审批/构建工具的低危项（保持 audit3 零漂移，一并挂账）
- **现状**：P4.5 review 确认可推送，以下低危项经权衡**刻意不修**——
  `approval.py`/`audit.py`/`build_release.py` 均在 audit3 的 inputs 哈希
  钉内（已核验零漂移），任何改动都会打破该状态，需重跑 14976
  checkpoint 审计才能恢复：
  1. `approval.py:97` rows.json 未按本次 actions 过滤比对——过严方向
     （fail-closed），当前 90 行 over32 全在 hurt 上无跨动作污染；
  2. `approval.py:75` schema 不符时报错文案误为 "not approved"；
  3. `build_release.py` check `--approval` 缺失时裸 OSError（build 有
     友好文案）；`--variant full` 无特判（trim 报告对 full 有误导）；
     构建/验收失败路径的孤儿时间戳目录无清理提示；
  4. P1A 导出路径常量在 approval.py/build_release.py 双处定义；
  5. `test_hero_release_gate` 顶层 import 有 sys.modules/path 副作用；
  6. `main.py` P4.4 守卫 required 集合由打包内 manifest 推导——P5 若
     扩 `renderer=skeletal` 动作须同步提名清单（有意耦合）。
- **不修原因**：见上；全部是 fail-closed 方向的不便或提示级问题，无
  安全缺口。
- **解决条件**：下一次触发 audit 重跑（新动作提名/母带更新）时，随
  同一次工具迭代批量收口，避免单独打破漂移状态两次。
