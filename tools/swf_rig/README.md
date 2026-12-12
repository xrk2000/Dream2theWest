# 从 SWF 母带制作可编辑的 Rigby2D 动作

在游戏仓库运行 `python -m tools.swf_rig`。每次只转换清单中的一个动作。工具按深度重建显示列表和嵌套时间轴，输出 Rigby 工程、Spine JSON 4.2、图集和逐帧对照。只在 `verify` 读取游戏旧 PNG。游戏开发开关、发布名单、战斗逻辑和旧资源保持原样。

## 从这里开始

在 PowerShell 7 执行。每个输出目录必须尚不存在。切换动作时更换 `$clip`，重跑用新的 `$job`。用同一个参数文件重建时可跳过 inspect。

```powershell
Set-Location E:\work\zmxy\zmxy1_pygame-main
$py = '.\.venv\Scripts\python.exe'
$stash = '../spine-animation-stash'
$env:PYTHONPATH = (Resolve-Path "$stash/perf-deps-mirror").Path
$clip = 'monster/11/hit2'
$job = "$stash/jobs/" + $clip.Replace('/', '-') + '-' + [guid]::NewGuid().ToString('N')
& $py -B -X utf8 tools/skeletal-pilot/migration.py inspect $clip
& $py -B -X utf8 -m tools.swf_rig inspect $clip --out "$job/input"
if ($LASTEXITCODE) { throw 'Inspect failed' }
Get-Content "$job/input/plan.json"
```

先读 `plan.json` 和 `trace.json`。核对动作来源、根矩阵、帧数、角色变体、需要分离的部件。若帧数不匹配，工具会把 `frame_map` 留空。按下文补全后再构建。

```powershell
& $py -B -X utf8 -m tools.swf_rig build "$job/input/plan.json" --out "$job/build"
if ($LASTEXITCODE) { throw "Build failed. See $job/build" }
& $py -B -X utf8 -m tools.swf_rig verify "$job/build" --out "$job/check"
if ($LASTEXITCODE) { throw 'Compare failed' }
Get-Content "$job/check/comparison.json" -Raw | ConvertFrom-Json | Select-Object -ExpandProperty summary
```

- **依赖**　inspect 用 Python 标准库。build 需要游戏虚拟环境中的 Pygame、工作区 `zmxy1_swf/jre` 和 `ffdec/ffdec-cli.jar`、PATH 中的 Node 以及 `spine-animation-stash/rigby2d/bin/rigby.js`。可用 `SWF_JAVA`、`SWF_FFDEC`、`SWF_RIGBY` 指向三个入口的绝对路径。verify 另需 NumPy、仓库 third_party/rigby2d 和 stash/skeletal_pixels_v2.dll。只验证可信的本地任务目录，验证会加载本地动态库。
- **失败恢复**　先看 `ffdec.log`、`rigby.log` 和异常。保留失败目录，调整输入 plan 后另选 build 和 check 目录。CLI 只在本机运行，无需启动编辑器或 Chrome。
- **交给美术**　从 build 取 `.rigby`，复制到独立美术目录后再改。inspect 和 build 的 plan 是制作参数，build 的 trace 是最终采样结果。build.json 记录轨道、原点、帧序、贴图数、源码及导出物哈希。verify 会检查原有构建指纹，避免美术改件混入自动回归。要处理手改工程，走[美术交付约定](../../../spine-animation-stash/animation-art-handoff.md)。

## 三种已经跑通的做法

| 目标 | 选项与结果 | 本地证据 |
| --- | --- | --- |
| 先还原合成和时序 | 默认按深度拆层。怪物 11 hit2 共 47 帧，4 个独立插槽，32 张去重贴图，保留换图轨。 | [参数](../../../spine-animation-stash/jobs/swf-rig-lab/monster11/input/plan.json) · [工程](../../../spine-animation-stash/jobs/swf-rig-lab/monster11/build/monster11_hit2.rigby) · [对照](../../../spine-animation-stash/jobs/swf-rig-lab/monster11/check/contact.png) |
| 复用整个刚性形体 | 悟空 jump2 选 `--motion 1`，一张透明贴图驱动 10 帧，1 条骨骼运动轨。 | [参数](../../../spine-animation-stash/jobs/swf-rig-lab/wukong-body/input/plan.json) · [工程](../../../spine-animation-stash/jobs/swf-rig-lab/wukong-body/build/wukong_jump2.rigby) · [对照](../../../spine-animation-stash/jobs/swf-rig-lab/wukong-body/check/contact.png) |
| 单独换装备或编辑部件 | 展开一级容器，6 个可见部件，6 张贴图，6 条运动骨骼。第 2 个装备外观单独占槽。对照右列只含旧版基础身体，不能用装备区的像素差判定错位。 | [参数](../../../spine-animation-stash/jobs/swf-rig-lab/wukong-parts/input/plan.json) · [工程](../../../spine-animation-stash/jobs/swf-rig-lab/wukong-parts/build/wukong_jump2.rigby) · [对照](../../../spine-animation-stash/jobs/swf-rig-lab/wukong-parts/check/contact.png) |

后两种只需把第一段 inspect 替换为下面一条，另选新的 `$job`，接着运行 build 和 verify。命令中的符号编号和路径只适用于这份 Role_v7 的 jump2。

```powershell
# 基础身体，隐藏原装备，服装时间轴停在基础外观
& $py -B -X utf8 -m tools.swf_rig inspect wukong/jump2 --motion 1 --hide 1/3@177 --freeze 1/7 --freeze 1/23 --freeze 1/38 --freeze 1/46 --sprite 539 --out "$job/input"

# 分件，切换装备子精灵 177 到第 2 帧
& $py -B -X utf8 -m tools.swf_rig inspect wukong/jump2 --sprite 539 --expand 1 --motion-all --freeze 1/3@177=2 --freeze 1/7 --freeze 1/23 --freeze 1/38 --freeze 1/46 --out "$job/input"
```

`--freeze` 选择本次导出的外观。要做第二个外观可另建任务、换成另一有效帧，核对相同的插槽、骨骼和注册点，再按美术约定组合皮肤。工具不会自动推断装备 ID、生成完整换装表或接管游戏纸娃娃。

## 参数与坐标

- **来源**　优先从 data/monsters.json 和母带 SymbolClass 定位外层，沿 FrameLabel 找命名为 body 的实例。可传 `--swf 文件 --outer 数字 --label 标签`。若只知道子精灵，`--sprite 数字` 会跳过外层矩阵，采用清单 body_offset，缺省为零。英雄按游戏 HERO_MANIFEST_ANCHOR 将 shift 的 Y 预置为 −45。悟空示例直接取 539，避免重复计入外层 X 平移。怪物不要照搬。母带 SHA-256、清单画布、锚点和帧数会在重建时校验。
- **帧号**　标签、子精灵、游戏逻辑帧和 frame_map 值均从 1 开始，frame_000.png 对应旧图第 1 帧。frame_map 中每个游戏帧给出一个母带帧号，允许重复或跳过。重复会重取同一个姿态，子层也随之停住。默认每秒 24 帧，事件、循环、碰撞由游戏负责。
- **时钟**　路径是从 body 开始的深度串，如 `26/1`。用 `26/1@151` 可限定具体符号，优先于裸路径。默认从放置帧开始 loop，移动继承计时，替换重新计时。单帧容器和 hold 到末帧的容器让子层继续走时。多帧父级回绕按新的本地周期求值。需要脚本控制的动作须核实。下面只让 151 播完后停在末帧。实际只填本动作存在的路径。

```json
{
  "clocks": {
    "26/1@151": {"mode": "hold", "offset": 0}
  }
}
```

  offset 是相对第 1 帧的整数，正数向前取样。freeze 使用固定 offset，CLI `--freeze 1/3@177=2` 对应 offset 1。hide 列表接受相同的路径语法，指定后整个子树在参考和候选中都隐藏，保留 trace 便于检查。
- **分层**　`--expand 1 --expand 1/3` 逐层展开。groups 从底到顶，每个路径必须且只能出现一次。修改 name 可给美术命名，合并 paths 可烘焙相邻部件。遮罩范围留在同组。跨层混合、交错顺序、展开带父效果的容器等会报错，优先保留父层。空白组保留在报告中，不创建虚假插槽。
- **运动**　默认 motion 为 false，在画布空间烘焙各层，每层有可编辑骨骼和换图轨。`--motion 深度路径` 可重复，`--motion-all` 批量选择单路径且不含顶层滤镜、遮罩或特殊混合的组。运动模式将局部贴图和变换分开，旋转、位移、缩放、Y 切变用阶梯关键帧，负行列式用有符号的 Y 缩放。展开后的骨骼统一挂 root，未自动推断关节链、权重、IK 或网格。换图轨较省运行时计算，运动轨可以减少重复贴图。实际收益要跑探针。
- **坐标**　矩阵为 `[a,b,c,d,x,y]`，点变换为 `(aX+cY+x,bX+dY+y)`。twip 除以 20 后用像素。world 按 `T(anchor+shift) × body × 各级局部矩阵` 组合，转 Rigby 时翻转 Y。各条 FFDec 轨道末帧的洋红方块标出原点，自动扣除裁边差，标记不进图集。局部轨的原点相对本骨骼。只有证据支持整段同向错位时才改 shift，先查首帧、中间和末帧。

## 逐帧定位问题

`check/contact.png` 从左到右是未按组拆分的 SWF 采样、Rigby 实际渲染、游戏旧图。抽首尾、四分点和候选对旧图差异最大的一帧。完整数值在 `comparison.json`。参考也经过同一套时间轴解析和显式 hide、freeze 规则。需结合游戏列发现共同错误。

| 指标 | 先检查什么 |
| --- | --- |
| swf_rig | 拆层顺序、透明叠加、局部注册点、滤镜、旋转采样 |
| swf_game | 子精灵计时、替换帧、外层矩阵、脚本控制、装备选择 |
| rig_game | 用户最终看到的差异。变体动作用 `verify ... --variant tangseng` 另验，缺省 wukong |
| mirror | 右向渲染与左向水平翻转。怪物经过 SkeletalMonsterRig，英雄只走 NativeRaster 预览 |
| clipped_frames / empty_rig_frames | 未拆参考的透明边界超出画布 / 候选为空。与 trace 交叉核对是否有意留空 |

差值为预乘 RGB 及 alpha 绝对差。over32 统计任意通道超过 32 的像素，total_over32 跨帧累计，peak_frame 为峰值帧。退出 0 仅表示比较完成。不能用这个数替代画面审阅、实战回归、资源和发布门槛。

**已知边界**　针对已还原 FWS/CWS、DefineSprite、PlaceObject 1–3 和矢量或位图图层。不会运行 ActionScript。ZWS、PlaceObject4、PO1 颜色变换、动态文本、按钮和视频需单独处理。混合模式：multiply/screen/additive（Flash 3/4/8）会写入运行时 skeleton 的 slot（additive 走 BlendSnapshot 合成到实时场景；参考轨道在透明画布烘焙 ADD 时黑底是已知伪影，verify 对 additive 仅比 RGB），difference/invert 等其余混合会显式拒绝而不是错画。FFDec 支持的滤镜与实际 Flash 可能有差异。Rigby CLI 对这些样例的 JSON 4.3 往返给出 changed 警告。本工具实际导出 4.2，并通过本项目运行时读回。保留原始 .rigby，不用 4.3 往返覆盖工程。

## 每次交付

在任务目录保留 plan、trace、build、check 以及 report.md。写明母带哈希、动作与目标、命令、部件和变体规则、最大残差帧、已验证与未验证项。回到[会话交接入口](../../../spine-animation-stash/START-HERE.md)执行对应的逻辑与资源检查。涉及明显差异或玩法时保留 PNG。工具回归命令为 `& $py -B -X utf8 -m unittest discover -s tests -p test_swf_rig.py`，完整测试去掉最后的 `-p test_swf_rig.py`。
