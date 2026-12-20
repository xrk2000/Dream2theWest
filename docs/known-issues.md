# 遗留项清单

代码 review 中发现、经评估**暂不修复**的问题。每项记录现状、不修的理由与解决条件。
简单可修项已直接修复并随本文件同批提交；本文件只收录需要设计决策、较大测试投入
或明确触发条件才值得动手的条目。

最近更新：2026-12-20（P8.7-C 键位修复：#18 两项收口之后）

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

### 12. P4.5 审批/构建工具的低危项 —— ✅ 已收口（2026-12-15 专项批次）
- **收口内容**：①rows.json 按本次 actions 过滤（此前已入）；②schema 不符
  独立报错文案；③check `--approval` 缺失/不可用时友好 SystemExit +
  `--variant full` 特判（无裁剪面不产报告）；④构建失败打印孤儿目录提示；
  ⑤P1A 导出路径常量去重（build_release 引用 approval.EXPORT）；
  ⑥gate 测试摘除顶层模块名泄漏；⑦audit 默认口径守卫（--actions 超出
  导出内容时明确 SystemExit）；⑧merge clash 诊断打印当前冲突键的
  add 侧内容（原打印循环残留变量）。附带：require 接受目录形态
  （与报告 §6 复跑命令写法一致）；merge 先校验后落盘 + 记录
  normalized_table_sha256；candidates/merge 文档口径修正；
  cmd_build 失败路径经实测验证（拆分 `_build` 时曾 NameError，由
  孤儿提示捕获）。
- **证据链**：审计重跑 `audit/p52-jump3-closure3`（17,472 键，rows 与
  p52-jump3 逐字节一致——收口修复零绘制影响）；visual-review 121 键
  重绑至 closure3；slim 重建 `dist/hero-slim-20261215-222544`
  （194,343,126 字节，构建前后 require 复核 + hero_release.validate
  全过）；成品隔离冒烟 PASS（frozen 英雄表激活，hero_cache=352）。
- **过程记录**：执行中暴露两处收口自身的问题并当场修复——_build 拆分
  遗漏 require 导入（NameError，孤儿提示正常工作）、require 不接受
  目录形态；每次工具改动后审计随之重跑（closure/closure2/closure3
  三代，rows 始终零漂移）。

### 13. 英雄骨骼渲染管线工具限制（P5.6 报告 §8 留档）——两项已消解，残留备查（2026-12-17 P5.7/P5.8）
- **render.py DefineSprite 缺 Bounds RECT**：原 hit7 分歧的疑似根因，P5.7
  经 E2b 实验证伪废弃——不存在画布裁剪；真根因是极端放置矩阵
  [4.6,0,0,0.782] 下运行时 PNG smoothscale 重放 vs 母带矢量栅格化的发散
  （同 art f9 单位缩放逐像素一致）。hit7 已改由导出侧画布烘焙交付
  （hero_export --canvas-bake：compiler.track 与母带参考同路径烘焙为
  画布锚定附件，运行时零改动），「补 RECT → 参考重渲染 → 重新领取」
  路线不再需要（P5.7 报告 §10/§11）。
- **audit.py 比较窗口 240×260 固定**：hit10 专项未动窗口——空帧负例口径
  落地（compare 单侧空 fail-closed、双侧空如实通过）后审计全绿：hit10
  f3–70 母带真值空帧双侧空、f1/f2 画布 54×77 在窗内，6,720 行零错误
  （P5.8 报告 §2/§4）。
- **不修原因**：残留限制仅为「窗口固定」——当前 17 个已提名动作审计
  全绿不受影响；动态窗口属审计管线改造，无现实触发例。
- **解决条件**：未来动作的非空帧内容超出 240×260 比较窗时，再改动态窗口。

### 14. audit 层序比较的测试/诊断缺口 —— 审批面已闭环（2026-12-19 P6.4），残余降级备查
- **已闭环（2026-12-19 P6.4）**：①「非空小部件伪装 0×0」端到端负例
  （P6.3 N2 + 单测契约）；②同符号两处出现的互换定位——P6.4 起审批指纹
  面新增 verify_body_paths：母带侧逐帧有序深度路径链（含空叶）vs 导出
  entries 逐 (path, symbol) 比对，同符号不同路径互换在结构面逐名点出
  （hit7 烘焙帧以 frames JSON 摘要硬钉，改动即须复核）。
- **现状（残余）**：audit 行级层序比较仍按符号序列（像素行口径不变）；
  P5.9 单撤 walk 退出 9px 差保留不重测（stash LEDGER L117）。
- **不修原因**：结构面已拦截互换与伪空，行级口径改动无正确性收益；
  9px 归因需专用探针。
- **解决条件**：P7 唐僧扩展动作的行级验收如需实例路径诊断再立项。

### 15. 唐僧开发试装链的代码指纹滞后 —— ✅ 已收口（2026-12-19 P7.E/P8）
- **收口内容**：P7.E 收口发生——release02 双英雄候选包走 dual_approval
  （悟空 require + 唐僧 require_trial 双门，构建前后双校验）；P8 批次的
  p8-unified wk 重绑以最终工具（含怪物侧 game 改动）覆盖提交树，
  require 端到端通过（digest `77ff2557…`，指纹面 440 项全对齐）。
- **过程记录**：B3 时期报告的 tang_play.py 滞后随 P7.C/D/P8 各批重绑
  自然消除；release01 冒烟失败（34 条唐僧旧 band 清单残留）已隔离禁发，
  release02 修复（prune_bands fail-closed：仅移除完全属于已迁移动作且
  全部被裁的辅助图层，任何保留帧缺失禁止冻结）。

### 16. 双英雄候选包的两项未达标指标（P7.E release02，候选未分发）
- **现状**：双英雄精简包（29 动作/1,765 附件，裁 2,939 旧图+34 band）
  候选构建完成：P95 门达标（连续动作 −6.52%）、工作集门达标、24 轮
  矩阵零焦点丢失；但 **ZIP 较同源帧动画包 +78,992B（+0.04%）**（包体
  下降目标未满足——保留全部必要共享资源，不擅自删差值）、**首帧
  +0.689s**（4.025→4.713s，骨骼预载扩大）。
- **不修原因**：双包含 12 动作唐僧新增附件，ZIP 差值本质是内容量差；
  首帧换战斗就绪收益。两项均如实留证（release02 报告），发布决策独立。
- **解决条件**：正式分发前由用户对包体/首帧口径拍板（回滚路径=切回
  上一已验收完整包，不在精简包内逐动作移除）。

### 17. 行存再生的环境同构要求（±1 LSB 显示状态舍入）
- **现状**：`SkeletalHeroRegistry.art_surface` 在有显示 surface 时走
  `convert_alpha()`，无显示时用原始加载面——两条路径混合舍入差 ±1 RGB
  （alpha 不变，0.04% 像素），行存 `draw_sha256` 随进程是否初始化 display
  而不同；门指标（over32/errors/silhouette）不受影响（阈值 32 远大于 1）。
- **2026-12-20 实录**：P9.4-A1 交付的 `tools/swf_rig/effect.py` 加入
  source_hashes 指纹面（9→10 项），P7.B1 老 fixture（hero-ts-hood-01）
  判 stale；集成会话按既有再生惯例更新 fixture/build/reference/binding.json
  的 source 戳（其余键不动），带 display 重生 rows 与既有 trial 行存
  **逐字节全同**（row0 `54540821…` 一致），trial/checked.json 无需改动。
- **解决条件**：无（行为已归因留档）；将来任何行存/fixture 再生必须与
  原环境同构（display 初始化状态一致），否则先做字节级比对归因。

### 18. 玩法判定遗留两项 —— ✅ 已收口（2026-12-20 用户拍板修复，p8-7c-keyfix）
- **修复 1｜竞技场松键快照 + P2 快速松键蓄力不释放**：病理完整定位为
  两条失效路径叠加——①`request_tang_release` 前置条件时序性错过（竞技
  场事件循环先于身体更新，1 tick 快速松键 KEYUP 到达时动作还叫 hit1，
  `name=="hit2"` 前置必然不满足 → pending 永不置位 → 蓄力冻结永不释
  放）；②冻结窗口丢 KEYUP（`_step` 冻结分支早退与事件触发冻结后
  return 都把同批 KEYUP 一并丢弃）。修复：前置放宽为 hit1/hit2 记
  pending（进入冻结由 _update_body 消费、纯快速点按由动作 reset 清掉，
  误置无害）+ `arena._apply_release_events` 在两处冻结出口保 KEYUP 语
  义（KEYDOWN 冻结丢弃语义保持不变）。检查 9/9 全绿（含 121 样本病理
  场景、长按蓄力回归、冻结同批松键）。
- **修复 2｜玄冰阵 D 键串触**：改绑小键盘 4（`K_d` 与 P1 右移同一
  KEYDOWN 双路由，仅"P2=唐僧"座次串触发）。P1 按住 D 不再引 P2 施法、
  KP4 施放正常、P1 D 右移回归 ✓。
- **残余**：帮助图 help.png 的"C/D/E/F"文案与代码不一致（预渲染素材，
  更新图源另行）；真机双人未实测（行为面由合成事件逐拍断言覆盖，与
  P8.7-C 复验同载体口径）。水魔爆左右命中不对称（attack_range 朝向判
  定）仍为既有行为，如需改判定另立玩法单。
