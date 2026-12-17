# AgentNodes 品牌视觉规范（第一版）

> 状态：第一版候选 · 两组方向并列待选
> 生成工具：图片生成插件（MiniMax-H3-Image，4K，比例 auto）
> 参考图来源：`tmp/mascot/v10-an-refined-transparent.png`（上一轮定稿的章鱼 AN 融合标）
> 目录：`docs/brand/`

---

## 1. 两条候选方向

| | 章鱼 AN（方向 A） | 节点生物（方向 B） |
|---|---|---|
| 核心概念 | 章鱼身体写出 AN，A 右竖与 N 左竖共用一条笔画 | 发光节点连成的小生物，像神经元也像星图（v3 为当前定稿方向） |
| 语义落点 | 图执行（节点与边）+ 多智能体（八腕分工）+ RSI（章鱼=灵活适应） | 图执行引擎的节点与连线，可视化 Agent 群 |
| 缩到 32px | 字母 AN 可辨，章鱼特征弱 | v1 糊成一团 · v2 轮廓清晰 · **v3 保留发光星图感且轮廓可辨** |
| 缩到 16px | 仅剩字母轮廓 | v1 完全不可读 · v2 主体可辨 · **v3 星图轮廓仍可辨（卫星点并成色点）** |
| 适合场景 | 主标志、favicon、GitHub/README 头图 | 头像/贴纸（v3 主体占满画布）、深色背景大图 |
| 配色 | 天蓝 `#6db9dc` + 奶油 `#fffad8` + 深蓝描边 `#0f172a` | 天蓝主球 + 琥珀/薄荷/淡紫节点 + 深色底 |

小尺寸实测见 `_size-test-32.png`（64 / 32 / 16 px 三档并排）。

**结论（v2 复测后修订）**：节点生物 v1 在真实使用尺寸下不可用作标志；v2 收简后 32px 已可辨轮廓、16px 仍保留主体，不再糊成一团，已具备作为图标标的资格。但章鱼 AN 在 16px 只剩字母轮廓、章鱼特征全失，两条线在小尺寸上的表现仍各有所长（节点生物胜在"还能看出是个生物"，章鱼胜在"字母更清晰"）。

---

## 2. 配色来源（全部取自项目现有主题）

### 2.1 章鱼 AN 组

| 用途 | 色值 | 取自 |
|---|---|---|
| 主体天蓝 | `#6db9dc` | WebUI 天空色阶 `--accent-400` 档位（`webui/frontend/src/styles/globals.css:35,40`），比 `#38bdf8` 降一档明度以适配深蓝描边 |
| 奶油腹 | `#fffad8` | 架构图 L2 琥珀底色 `#fef3c7` 的提亮版（`docs/architecture-diagram.html:115`） |
| 深蓝描边 | `#0f172a` | 架构图正文色（`docs/architecture-diagram.html:42`）= Tailwind slate-900 |
| 字标正文 | `#171717` | WebUI 浅色主题 `--primary`（`globals.css:431`） |

### 2.2 节点生物组

| 用途 | 色值 | 取自 |
|---|---|---|
| 主球天蓝 | `#38bdf8` → `#0ea5e9` | WebUI `--accent-400` / `--accent-500`（`globals.css:35,40`） |
| 琥珀节点 | `#fcd34d` | 架构图 L2 描边色（`architecture-diagram.html:115`） |
| 薄荷节点 | `#86efac` | 架构图 L4 描边色（`architecture-diagram.html:290`） |
| 淡紫高光 | `#ede6ff` | 现有 favicon 高光色（`webui/frontend/public/favicon.svg`） |
| 深色底 | `#262626` | WebUI 深色主题 `--background`（`globals.css:8`） |

> 注：章鱼组实际出图受生成模型限制，天蓝会漂到 `#78a2c6`、奶油漂到 `#fce4ae`。**若要正式发布，需按本表色值做一次矢量重绘归色**，不要直接用 PNG。

---

## 3. 业界 logo 方法论调研结论

### 3.1 网格与光学修正
- 数学对齐不等于视觉对齐；标志需要"光学修正"（optical correction）——同样的数学尺寸在不同形状上视觉重量不同，圆形显得小、方块显得大，需按 keyline 归重。
  来源：Inkbot Design《Logo Grid Systems》— https://inkbotdesign.com/designing-logos-grid-system/
- Grid Maker Pro 的图标网格方法：先定 bounding box + live area（留 padding 让图形不贴边），再选贴合轮廓的 keyline（方/圆/竖/横），最后按 keyline 而不是 box 放形。
  来源：https://gridmakerpro.com/grids/design-templates/icon-grid
- 研究侧佐证：Ming Shao、Zi Che、Yizhou Lu（2023, *Displays*）用 48 个界面图标做了 4 组实验，明确区分 optical alignment 与 bounding-box alignment。
  转引自：https://inkbotdesign.com/designing-logos-grid-system/

### 3.2 净空与最小尺寸
- 净空必须用标志自身几何推导的单位 X（常用 X = 0.5×标志总高，或 X = 字标某个字母的 cap height），不能用固定像素；X 四边留空。
  来源：Branded Web Design《Logo Clear Space》— https://www.brandedwebdesign.com/logo-clear-space-how-much-room-to-leave-around-your-logo-with-measurement-rules/
- 另一套公式同样是 0.5H 或 cap height；导航栏内算 padding 而不是净空，栏高可压到 64px 以内。
  来源：Branding Identity Design《How to Set Logo Clearspace and Minimum Digital and Print Sizes》— https://brandingidentitydesign.com/guides/logo-clearspace-minimum-size
- 最小尺寸分档（该来源给出的一组推荐值）：

  | 资产形态 | 数字最小 | 印刷最小（300dpi） | 低于下限的降级动作 |
  |---|---|---|---|
  | 方形图标 / 字母标 | 16px（favicon）/ 24px（UI） | 6.4mm | 简化为 1–2 个实心几何形 |
  | 横向字标 | 96px 宽 | 25mm | 换成方形图标标 |
  | 字标 + 副标语 | 160px 宽 | 42mm | 整条去掉副标语 |

- Material 的度量体系：8dp 基线网格，toolbar 图标对 4dp 网格；图标在 16/24px 目标下应做像素对齐（pixel snap），半像素笔画会糊。
  来源：Material Design《Metrics & keylines》— https://20170801t144119-dot-material-io.appspot.com/archive/guidelines/layout/metrics-keylines.html
  来源：Grid Maker Pro（像素对齐段）— https://gridmakerpro.com/grids/design-templates/icon-grid
- favicon 常用档位：16×16（标签页）、32×32（书签栏）、48×48、180×180 / 192×192（手机主屏），母版 512×512；细节多的图在 16px 会糊。
  来源：PC Tech Mag《Favicon Dimensions》— https://pctechmag.co.uk/favicon-dimensions/

### 3.3 响应式 logo 分档
- 一套标志要分档：完整横排（>160px）→ 去掉副标语（96–160px）→ 只剩方形图标标（16–96px），每档是单独设计的资产，不是同一张图缩放。
- tag 在小尺寸会变成 5–7px 高的灰糊，应在规范里明确授权"无副标语版"。
  来源：Branding Identity Design（同上）— https://brandingidentitydesign.com/guides/logo-clearspace-minimum-size

### 3.4 AI 出图后矢量化的限制
- AI 生图输出是栅格；放大后像素可见，且**无法保证精确色值**——所以出图色值漂移是模型固有行为，不是提示词能完全消除的。
  来源：Evoke Studio《The Complete Guide to AI Logo Vectorization》— https://madebyevoke.com/blog/ai-logo-vectorization-complete-guide
- 自动描摹（auto-trace）会产出"数百个冗余锚点、路径不精确、不反映原始意图"的结果；专业做法是**人工重绘每一条路径**，用数学拟合而非光学拟合。
  来源：同上 — https://madebyevoke.com/blog/ai-logo-vectorization-complete-guide
- Inkscape 的 Trace Bitmap 底层是 Potrace；其"多色 / 分层描摹"模式对扁平 logo 更合适，照片和渐变则效果差。
  来源：Convertlo《Raster to Vector》— https://convertlo.pro/blog/raster-to-vector.html

### 3.5 这些结论会怎么改变这枚标志

| 结论 | 对本标志的具体改动 | 优先级 |
|---|---|---|
| 描摹路径噪声大、终���"融化" | 不用 auto-trace，章鱼 AN 必须人工重绘 SVG；PNG 只作概念稿 | **必做** |
| 出图色值必然漂移 | 现 PNG 色值（`#78a2c6`/`#fce4ae`）不可发布，需按 §2.1 归色 | **必做** |
| 净空用 X 单位而非固定像素 | 取 X = 章鱼 AN 标志总高的 0.5（或眼白圆直径），四边留空 | **必做** |
| 分档是分别设计，不是缩放 | 需另做"16px 极简版"（去掉眼白细节、去掉奶油分界） | 建议 |
| 16px 要像素对齐 | 16/24px 版的描边宽度需取整像素，不能出现半像素 | 建议 |
| 数学对齐 ≠ 视觉对齐 | 章鱼头比字母重，需上移或减重做视觉配平 | 建议 |
| 保持统一 keyline | 吉祥物头像与标志用同一套描边粗细比例 | 建议 |

---

## 4. 本轮实际改动（v10 → v12）

针对已确认的三个问题：

| 问题 | v10 状态 | v12 处理 |
|---|---|---|
| 腕与腕之间没分开 | A 的左侧腕糊成一大块 | 每条腕是独立锥形臂，邻臂之间留出背景间隙；平切尖端 |
| 奶油只在头顶一小块 | 只有脸上一小块 | 扩大为连成一体的腹面（头下半 + 体基），仍严格限制在章鱼轮廓内，不进入 N |
| 笔画气球感、收尾不利落 | 曲线外鼓、末端圆钝 | 笔画粗细均匀、末端平切，采用 v11 吉祥物的利落画法 |
| （顺带修）v11 奶油溢进 N | 破坏共用竖笔结构 | v12 明确"letter N 全部保持天蓝"，共用竖笔与 A 触腕横杠、N 交叉腕都保住 |

**保留未动**：共用竖笔、A 触腕横杠、N 交叉腕、配色三件套、单眼 + 微笑。

---

## 5. 尚未解决、需要人工矢量重绘的部分

1. **色值归色**：现 PNG 天蓝 ≈ `#78a2c6`、奶油 ≈ `#fce4ae`，需按 §2.1 改回 `#6db9dc` / `#fffad8`。
2. **重新描路径**：出图是栅格，笔画的圆角与光顺需要人工调 Bézier 控制点，自动描摹不可用。
3. **16px 极简版**：目前 16px 下章鱼特征全失（见 `_size-test-32.png`），需单独设计一版只保留 AN 骨架、放大描边的简化标志。
4. **净空与最小尺寸规则**：写进规范并配一份"使用规范"表（何时用横排、何时只用图标标）。
5. **字标字体**：当前 "AgentNodes" 是模型生成的位图字，重绘时应改为真实字体排版（几何无衬线，A/N 加重）。

---

## 6. 文件清单

### 方向 A · 章鱼 AN
- `docs/brand/octopus-an/agentnodes-an-mark-v12-transparent.png` — 标志本体，透明底，1024×578，228 KB
- `docs/brand/octopus-an/agentnodes-octopus-mascot-v12-transparent.png` — 独立吉祥物，透明底，1024×578，193 KB
- `docs/brand/octopus-an/agentnodes-logo-lockup-v12.jpg` — 横排 logo 组合，白底，1024×578，48 KB
- `docs/brand/octopus-an/agentnodes-an-mark-v12.png` — 标志白底版，1024×578，414 KB
- `docs/brand/octopus-an/agentnodes-octopus-mascot-v12.png` — 吉祥物白底版，1024×578，399 KB
- `docs/brand/octopus-an/agentnodes-logo-lockup-v11.jpg` — 上一轮横排版（**唯一保留的历史版本**，标志为旧结构，留作对照），1024×578，47 KB

### 方向 B · 节点生物
- `docs/brand/node-creature/agentnodes-node-mascot-v5-transparent.png` — 吉祥物成品（**定稿方向**），透明底，1024×1024，209 KB
- `docs/brand/node-creature/agentnodes-node-mascot-v5-white.jpg` — 浅色底成品，1024×1024，48 KB
- `docs/brand/node-creature/agentnodes-node-logo-lockup-v3-transparent.png` — 横排 logo 组合（沿用 v3），透明底，1024×575，152 KB
- `docs/brand/node-creature/agentnodes-node-logo-lockup-v3e.jpg` — 横排组合白底（沿用 v3），1024×575，38 KB
- `docs/brand/node-creature/agentnodes-node-mascot-v4j.png` — v5 的出图基准（**唯一保留的历史版本**），1024×1024，704 KB

### 验证材料
- `docs/brand/_size-test-32.png` — 三组资产在 64/32/16px 的并排实测，288×288，24 KB
- `docs/brand/_compare_base-v5.png` — 基准 v4j vs v5 并排对照，1024×507，247 KB

> **资产精简（2026-12-08）**：中间版本（节点生物 v1–v4 及其横排/试稿、章鱼 AN v11 白底版等）已移出仓库，
> 原件归档在仓库外 `D:\Github\_brand_archive_20261208\`（**未入版本库，删了不可恢复**）。
> 保留图片统一按长边 **1024 px** 重采样（对齐已入库的 `webui/frontend/public/brand/` 运行时资产），
> PNG 走 RGBA + optimize（**无损**，逐像素 MAE=0），白底 JPG 走 q88；因此本文各节记录的
> 「4096×4096 / 5472×3072」等原始出图尺寸仍指**归档原件**，入库文件尺寸以本节为准。


## 7. 节点生物 v2（2026-12-08 简化重做）

方向不变，仍是「由发光节点连成的小生物」。本轮针对 v1 在 64/32/16px 的实测问题（32px 糊成一团、16px 完全不可读）做造型收简。

### 7.1 具体改了什么

| 项 | v1 | v2 |
|---|---|---|
| 节点数量 | 1 大 + 2 中 + 6~7 个小卫星点 | **恰好 5 个**：1 大核心球 + 4 个中等卫星球 |
| 连线 | 细光线 + 白色接头圆点 | **粗实心管状连接**，近直线，无接头圆点 |
| 节点相对大小 | 卫星点只有核心球的约 1/8 | 卫星球约为核心球的 1/3~1/2，放大到可辨 |
| 光效 | 径向渐变 + 外发光光晕 + 外圈亮环 | **全平涂**，无渐变、无光晕、无亮环 |
| 描边 | 白色高光描边 | **统一深蓝 `#0f172a` 等粗描边**（与章鱼组同一套描边语言） |
| 主体占比 | 约 45% 画布 | 约 80% 画布，四周均匀留白 |
| 面部 | 两个大白眼点 | 两个实心深蓝眼点 + 一条弧线微笑（实心形状，缩小不糊） |

配色沿用项目主题未另起一套：核心球天蓝 `#38bdf8`、卫星球琥珀 `#fcd34d` / 薄荷 `#86efac` / 淡天 `#7dd3fc` / 紫 `#863bff`、描边深蓝 `#0f172a`。

### 7.2 小尺寸实测（64 / 32 / 16 px）

对照图：`docs/brand/_size-test-node-v2.png`（第 1 行 v1、第 2 行 v2、第 3 行章鱼 AN v12 参照）。

| 资产 | 64px | 32px | 16px |
|---|---|---|---|
| 节点生物 v1 | 可辨 | **糊成一团** | **完全不可读** |
| 节点生物 v2 | 清晰可辨 | **轮廓清晰，四臂与卫星球可数** | **主体实心蓝球+四臂轮廓仍在**，卫星球并成色点 |
| 章鱼 AN v12 | 清晰 | 字母 AN 可辨，章鱼特征弱 | 仅剩字母轮廓 |

结论：v2 把"缩小即糊"的问题解决了主要部分；16px 下卫星节点颜色会并成小点，但主体轮廓与整体姿态仍能认出，这是 16px 级别的合理表现（参照 favicon 档位实际观感）。

### 7.3 仍未解决

- **色值仍漂移**：v2 实测核心球 ≈ `#55affa`（目标 `#38bdf8`）、描边 ≈ `#05143c`（目标 `#0f172a`）。发布前仍需人工矢量重绘归色（见 §3.4 结论）。
- **字标是模型生成的位图字**："AgentNodes" 拼写已核正确，但重绘时应换成真实字体排版。
- **横排图里的图标与吉祥物一致性**：首版横排图 v2 里的图标自动变成了多节点星图（与吉祥物对不上），已重出 `v2b` 修正。若后续再改吉祥物，横排图需同步重出。
- **本轮未做深色底版本**：v2 线条是深蓝描边，深色底上会糊；如需深色底使用，需另出一版浅色描边版本。

### 7.4 v2 文件清单（已归档，未入库）

本节文件在 2026-12-08 精简时移出仓库，原件在 `D:\Github\_brand_archive_20261208\docs\brand\`：

- `node-creature/agentnodes-node-mascot-v2-transparent.png` — 吉祥物，透明底，4096×4096
- `node-creature/agentnodes-node-mascot-v2.png` — 吉祥物，白底版
- `node-creature/agentnodes-node-logo-lockup-v2-transparent.png` — 横排组合，透明底，5472×3072
- `node-creature/agentnodes-node-logo-lockup-v2b.jpg` — 横排组合，白底版（图标与吉祥物一致的那版）
- `node-creature/agentnodes-node-logo-lockup-v2.jpg` — 横排组合首版（图标为多节点星图，仅留作对照）
- `_size-test-node-v2.png` — v1 / v2 / 章鱼 三行 × 64/32/16px 对照实测

> 设计结论见本节正文（v2 的取舍与未解决问题），图片本身已归档。

---

## 8. 节点生物 v3（2026-12-08 定稿方向）

用户看过 v2 后决定回到 v1 的观感——原话「太少了」，v2 的问题是节点砍到 5 个、丢了 v1 的发光星图质感。v3 以 v1 观感为准，只吸收 v2 里有效的改进。

### 8.1 v3 相比 v1 改了什么

| 项 | v1 | v3 |
|---|---|---|
| 节点数量 | 1 核心 + 2 中 + 6~7 卫星点 | **1 核心 + 8 卫星点 = 9 个**，回到 v1 的密度与「大小不一」感 |
| 主体占画布 | 宽 33% · 高 39% | **宽 100% · 高 92%**（做头像不再显小） |
| 连线 | 细光线 | **粗实心发光管**，明显加粗 |
| 光效 | 径向渐变 + 外发光 | **完整保留**：渐变球体 + 彩色光晕 + 亮白描边高光 |
| 噪点细节 | 有白色接头点、微小卫星点 | **已清除**：无接头圆点、无微卫星点、无细碎闪点 |
| 卫星点尺寸 | 有几个很小 | 全部放大到可辨，但**保留大小不一**的层次 |

配色仍取自项目主题未另起一套：核心球天蓝 `#38bdf8`（WebUI `--accent-400`，`globals.css:35`）、卫星球琥珀 `#fcd34d` / 薄荷 `#86efac`（架构图 L2/L4 描边，`architecture-diagram.html:115,290`）、淡天 `#7dd3fc`、紫 `#863bff`（现有 favicon 主色）、连线亮蓝 `#0ea5e9`。

### 8.2 小尺寸实测（64 / 32 / 16 px）

对照图：`docs/brand/_size-test-node-v3.png`（第 1 行 v1、第 2 行 v2、第 3 行 v3）。

| 资产 | 64px | 32px | 16px |
|---|---|---|---|
| v1 | 可辨 | **糊成一团** | **完全不可读** |
| v2 | 清晰 | 轮廓清晰，4 臂 + 4 卫星可数 | 主体实心蓝球 + 四臂轮廓仍在 |
| **v3** | **清晰，9 节点与发光感俱在** | **主体与卫星球均可辨** | **星图轮廓仍可辨**，卫星点并成小色点 |

v3 兼顾两点：既有 v1 的丰富节点与发光质感，又比 v1 在小尺寸下明显更耐缩——因为卫星点被放大、连线被加粗、噪点被清除。

### 8.3 仍未解决

- **色值仍漂移**：出图模型给不出精确色值，发布前仍需人工矢量重绘归色（见 §3.4 结论）。
- **字标是模型生成的位图字**：`AgentNodes` 拼写已逐图核对正确，正式版应换成真实字体排版。
- **横排图里的图标与吉祥物同源但非同图**：横排 v3 的图标是模型依据吉祥物重绘的同款造型，节点排布与吉祥物不完全一致。若要求严格一致，需在矢量阶段用同一个图标源文件拼装。
- **深色底版本未做**：v3 依赖白底上的发光晕效果，尚未出深底版。

### 8.4 v3 文件清单

**横排组合沿用 v3 且仍在库**（v5 未改动横排）：

- `docs/brand/node-creature/agentnodes-node-logo-lockup-v3-transparent.png` — 横排组合，透明底，1024×575，152 KB
- `docs/brand/node-creature/agentnodes-node-logo-lockup-v3e.jpg` — 横排组合，白底版，1024×575，38 KB

**吉祥物本体已归档**（原件在 `D:\Github\_brand_archive_20261208\docs\brand\`）：

- `node-creature/agentnodes-node-mascot-v3-transparent.png` — 吉祥物，透明底，4096×4096，主体占 100%×92%
- `node-creature/agentnodes-node-mascot-v3e.jpg` — 吉祥物，白底版
- `_size-test-node-v3.png` — v1 / v2 / v3 三行 × 64/32/16px 对照实测

> v1、v2 全部文件保留未动，便于对比。中间试稿 v3b / v3c / v3d 亦保留（分别为 52% 构图、54% 构图、黑底裁切构图），仅供过程追溯，非交付物。

---

## 9. 节点生物 v4（2026-12-08 吉祥物返工）

用户实际打开 v3 交付图后发现两处实质缺陷：左右两侧节点被画布边缘截断、核心球被画成横向椭圆。本版只重出吉祥物（横排组合沿用 v3，不动）。

### 9.1 v3 缺陷的实测确认

| 缺陷 | 实测 |
|---|---|
| 左右节点被切 | 吉祥物 alpha 包围盒 x 范围 `0..4095`，**顶到左右画布边缘**，左侧橙球与右侧淡天蓝球圆周不完整 |
| 核心球成椭圆 | 中心窗口蓝色包围盒宽高比 **0.919**（<1 即横向偏宽） |
| 横向排布太宽 | 卫星节点左右分布过开，是模型每次把主体顶到边缘的根因 |

### 9.2 v4 的处理

| 项 | v3 | v4 |
|---|---|---|
| 节点数量 | 1 核心 + 8 卫星 | **1 核心 + 8 卫星 = 9 个**，不变 |
| 核心球形状 | 横向椭圆（0.919） | **正圆，包围盒宽高比 1.0000** |
| 节点完整性 | 左右两颗被切 | **9 颗全部完整，无一触边**（四边留白 7.3%~8.0%） |
| 主体占画布 | 100% × 92%（触边） | **透明底实测 83.9% × 85.2%** |
| 排布 | 左右舒展、轮廓偏宽 | **改为紧凑近圆形环**，轮廓宽高接近，放大到 85% 也不触边 |
| 光效 | 渐变 + 彩色光晕 + 白描边高光 | **完全保留** |

配色不变：核心球天蓝 `#38bdf8`、卫星球琥珀 `#fcd34d` / 薄荷 `#86efac` / 淡天 `#7dd3fc` / 紫 `#863bff`、连线 `#0ea5e9`，来源见 §2.2。

### 9.3 小尺寸实测（64 / 32 / 16 px）

对照图：`docs/brand/_size-test-node-v4.png`（第 1 行 v1、第 2 行 v3、第 3 行 v4）。

| 资产 | 64px | 32px | 16px |
|---|---|---|---|
| v1 | 可辨 | 糊成一团 | 完全不可读 |
| v3 | 清晰 | 主体与卫星可辨 | 星图轮廓可辨 |
| **v4** | **清晰，9 节点环状可数** | **核心 + 环绕卫星结构可辨** | **仍可看出中心核心 + 卫星环** |

v4 的紧凑环形排布在小尺寸下比 v3 更稳（形状更接近圆形，缩小时不易散）。

### 9.4 v4 文件清单（已归档，未入库）

本节文件在 2026-12-08 精简时移出仓库，原件在 `D:\Github\_brand_archive_20261208\docs\brand\`：

- `node-creature/agentnodes-node-mascot-v4-transparent.png` — 吉祥物，透明底，4096×4096，主体占 83.9%×85.2%
- `node-creature/agentnodes-node-mascot-v4k.png` — 吉祥物，白底版（出图原件）
- `_size-test-node-v4.png` — v1 / v3 / v4 三行 × 64/32/16px 对照实测

> 横排组合沿用 v3：`agentnodes-node-logo-lockup-v3-transparent.png` 与 `agentnodes-node-logo-lockup-v3e.jpg`，未改动，**仍在库**。
> v1 / v2 / v3 的吉祥物本体与中间试稿 v4 / v4b~v4j 均已归档，仅供过程追溯，非交付物。

---

## 10. 节点生物 v5（2026-12-08 以 v4j 为基准的精修）

用户否定 v4（环形排布），指定以 `agentnodes-node-mascot-v4j.png` 为唯一基准，只做精修、不重新设计。

### 10.1 基准构图（v4j 实测，作为不可变约束）

核心球居中偏上，带两只白色实心眼；周围 9 颗大小不一的卫星节点，位置关系固定：正上紫、左上小绿、右上小橙、左侧大橙、右侧浅蓝、右下绿、下中橙、右下蓝、左下绿；10 根连接线走向不规则。

### 10.2 v5 做了什么（只提精致度，不动构图）

| 项 | 处理 |
|---|---|
| 边缘 | 球体轮廓重绘为干净利落的圆边，去掉基准图的糊边与不匀 |
| 光晕 | 各球外发光改为平滑均匀的渐变，不再斑驳 |
| 球体质感 | 更细腻的内部渐变 + 细腻亮边高光，读起来更像精致球体 |
| 连线 | 走线与基准一致，粗细按所连球体大小重新配平，边缘更干净 |
| 眼睛 | 位置不变，仍是核心球上半部两只实心白圆 |

**未改动**：节点数量、位置、大小不一的感觉、连线走向、眼睛位置、配色、整体比例。

### 10.3 构图一致性核对（白描边环特征定位，基准 vs v5）

| 特征 | 基准 v4j | v5 |
|---|---|---|
| 左眼 | cx=0.445 cy=0.452 | cx=0.445 cy=0.453 |
| 右眼 | cx=0.554 cy=0.452 | cx=0.555 cy=0.453 |
| 主体占画布 | 宽 55.2% · 高 48.2% | 宽 55.8% · 高 48.6%（白底版） |

并排对照图：`docs/brand/_compare_base-v5.png`（左=基准 v4j，右=v5）。

### 10.4 v5 文件清单

- `docs/brand/node-creature/agentnodes-node-mascot-v5-transparent.png` — 透明底成品（**定稿**），1024×1024，alpha 通道真实透明（90.2% 像素全透明），主体占 54.3%×47.7%
- `docs/brand/node-creature/agentnodes-node-mascot-v5-white.jpg` — 浅色底成品，1024×1024，同一构图
- `docs/brand/node-creature/agentnodes-node-mascot-v4j.png` — 基准 v4j（**唯一保留的历史版本**），1024×1024
- `docs/brand/_compare_base-v5.png` — 基准 vs v5 并排对照，1024×507

> 横排 logo 组合未改动（沿用 v3，仍在库）。v1–v4 的吉祥物本体与中间试稿已归档（见 §6）。
> 上表尺寸为入库文件实测；原始出图尺寸（4096×4096）见 §6 归档说明。

### 10.5 v5 仍未解决

- **色值漂移（模型固有）**：v5 实测主色为核心球 `#6ebef0`、紫 `#beaae6`、橙 `#b4640a`、绿 `#aadcbe`、浅蓝 `#a0dcfa`，与目标值（`#38bdf8` / `#863bff` / `#fcd34d` / `#86efac` / `#7dd3fc`）仍有差距。正式发布需人工矢量重绘归色（见 §3.4）。
- **光晕在深色底上会被吃掉**：v5 依赖浅底上的彩色发光，深底使用需另出版本。
- **主体占幅偏小**：沿用基准 v4j 的 55%，若要当头像用需要放大版本（放大后需重新核对节点是否触边）。
