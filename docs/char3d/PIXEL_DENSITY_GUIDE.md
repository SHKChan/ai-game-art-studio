# 2D 像素游戏场景密度匹配与接入指南（基于 3D-to-Pixel 序列帧）

> 本指南针对当前流程导出的 **四向待机 / 四向走动序列帧**（详见 [CONCEPT_TO_3D_PIPELINE.md](CONCEPT_TO_3D_PIPELINE.md)），说明如何让角色像素密度（Texel Density / PPU）与游戏地图瓦片、道具、UI 严格统一，避免出现混杂不同像素大小的 **“Mixels（混合像素）”违和感**。

---

## 一、核心概念：什么是“像素密度统一”

像素风格游戏画面干净、像同一位画师画出来的唯一铁律：**同一屏内所有世界元素（地面瓦片、建筑、树木、角色、特效）必须共享相同的世界像素密度 `PPU`（Pixels Per Meter / 每米像素数），并且只能做整数倍缩放（1×、2×、3×…）。**

如果地面瓦片 1 像素在屏幕上占 `4×4` 屏幕像素，而角色 1 像素只占 `1.7×1.7` 屏幕像素，就会立刻产生两种不良观感：
1. **轮廓粗细打架**：场景黑边很粗、角色描边细成发丝，人物像“贴上去的高清贴纸”；
2. **移动闪烁（Pixel Shimmer）**：非整数缩放导致角色走动时像素格宽度忽宽忽窄。

### 当前 `purple-witch` 默认黄金档基准
由 [sprite_atlas_meta.json](assets/purple-witch/renders/sprite_atlas_meta.json) 实测：
- 单格画布：**`64 × 64 px`**（管线默认 `--hd-size 256 --pixel-size 64`）
- 正交视口总宽：`1.3958 m` → **角色资产原生密度 `PPU = 45.85 px/m`**
- 角色实际像素高（含帽）：**`56 ~ 58 px`**（对应三维身高 `1.21 m`）
- 统一脚底锚点：**`pivot_px = (32, 60)`**（归一化 `(0.50, 0.9375)`）
- 引擎推荐缩放：**整数 `scale = 2`**（`1` 美术像素 = `2×2` 屏幕像素，屏幕视觉高 `~116 px`，与 `16×16 / 32×32` 族地砖道具按 `scale = 2` 显示时像素颗粒 100% 统一）

---

## 二、选型对照表：你的场景瓦片该配多大角色？

按常见 2D 像素游戏瓦片规格与 1 个标准地块（约 `0.55 m ~ 0.70 m`）换算：

| 游戏美术定位 | 场景瓦片尺寸 | 推荐目标 `PPU` | 角色像素高（≈ 1.2m 高） | 推荐 `--pixel-size` | 适配建议 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **极简复古风**（GBA / 早期像素） | `16 × 16` | `24 ~ 30 px/m` | `28 ~ 36 px` | `40` 或 `48` | **不建议用 3D 转像素**（手绘更稳；36px 内很难保住法杖/回纹） |
| **经典/现代像素 RPG 黄金档（推荐默认）** | **`32 × 32`**（或 `16px×2`） | **`45 ~ 55 px/m`** | **`54 ~ 60 px`** | **`64`（当前默认成品）** | **直接拿现有 `64×64` 黄金档按 `scale = 2` 上线**：既有硬朗像素颗粒，又能看清五官与法杖，且与 `scale = 2` 场景瓦片零 Mixels |
| **高细节现代像素 RPG**（2.5D 俯视） | `48 × 48` | `68 ~ 80 px/m` | `82 ~ 96 px` | **`96`** | 走 **路线 A**：重出 `--hd-size 384 --pixel-size 96`（可清晰保住眼眸与帽饰） |
| **HD-2D / 近景特写像素**（八方旅人风格） | `64 × 64` | `90 ~ 95 px/m` | `110 ~ 115 px` | **`128`** | 可选高精档：传 `--hd-size 512 --pixel-size 128` 重出（注意若游戏以 `1×` 原生显示会弱化像素颗粒感，建议配高精地砖） |

> **经验比例尺**：2.5D 俯视 RPG 中，Q 版角色（含高帽）视觉高度通常在 **1.8 ~ 2.4 个地面瓦片高** 最协调（即 `64px` 瓦片配 `115px` 角色、`32px` 瓦片配 `58~68px` 角色）。

---

## 三、两条落地路线

### 路线 A（默认黄金档）：直接导出 `64×64`（`~58 px` 身高，引擎 `scale = 2`）

> [!WARNING]
> **切勿在图片编辑器/引擎里直接缩放大尺寸已像素化的精灵图！**
> 像素精灵图已经烘焙了 1px 外描边和内部墨线。直接缩小会导致 1px 黑线断成碎点或变粗成黑块，同时破坏硬边边缘。需要换尺寸时，**必须从 Blender 4× 整数倍四通道（如 `256×256`）重算下采样与 1px 描边**。

1. **管线默认黄金档与自调阈值**：
   - `export_sprite_sequence.py` 与 `postprocess_pixel_seq.py` 已默认设为 **`--hd-size 256 --pixel-size 64 --pixel-amp 2.8`**。
   - 当 `pixel_size <= 80` 时，`postprocess_pixel_seq.py` 自动启用黄金档墨线与连通域参数（`alpha_thresh = 0.42`、`min_comp = 2` 防止细法杖断碎、`depth_thresh = 0.08`、`crease_edge = 0.42`、`albedo_edge = 0.48`），只保留清晰大结构分割线，避免小图发黑糊成一团。
   - 若仅重出像素帧而保留现有的 `512×512` 墨线 HD 序列，可给 `postprocess_pixel_seq.py` 传入 **`--pixel-only`**。
2. **标准执行命令（输出 `64×64` 黄金档，含 5 套动作）**：
   ```powershell
   $tmp = "<scratch_tmp_dir>"
   $out = "d:\Code\games\resources\3d\assets\purple-witch\renders"
   # 1. 导出四向走动并锁定视口（默认 --hd-size 256 --pixel-size 64）
   & "D:\Blender 5.3\blender.exe" -b 3d\assets\purple-witch\outputs\purple_witch_npr_rigged.blend `
     -P 3d\scripts\export_sprite_sequence.py -- --action Walk_Ready --cycle-frames 48 --frames 8 `
     --directions down left right up --out-dir $out --tmp-dir $tmp\walk
   # 2. 用 walk 的 sprite_meta.json 锁框导出四向待机 / 施法 / 受击 / 死亡
   & "D:\Blender 5.3\blender.exe" -b 3d\assets\purple-witch\outputs\purple_witch_npr_rigged.blend `
     -P 3d\scripts\export_sprite_sequence.py -- --frames 8 --pixel-amp 2.8 `
     --directions down left right up --framing-from $tmp\walk\sprite_meta.json --out-dir $out --tmp-dir $tmp\idle
   # （同理传 --action Cast_Spell / Hit_React / Death_Fall 与 --framing-from $tmp\walk\sprite_meta.json）
   # 3. 合成并校验衔接（自动输出 PPU=45.85、pivot=[32,60]）
   & D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\postprocess_pixel_seq.py --out-dir $out --tmp-dir $tmp\walk --concept 3d\assets\purple-witch\concept\concept_original.png --prefix walk --frames 8 --fps 10
   & D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\postprocess_pixel_seq.py --out-dir $out --tmp-dir $tmp\idle --concept 3d\assets\purple-witch\concept\concept_original.png --prefix idle --frames 8 --fps 8
   & D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\verify_idle_walk_sync.py --renders-dir $out --walk-meta $tmp\walk\sprite_meta.json
   ```
3. **其他整数倍规格参考**（`hd_size = 4 × pixel_size`）：
   - `80×80`（配 `32~40px` 瓦片）：`--hd-size 320 --pixel-size 80`
   - `96×96`（配 `48px` 瓦片）：`--hd-size 384 --pixel-size 96`
   - `128×128`（HD-2D 极细近景）：`--hd-size 512 --pixel-size 128`

---

### 路线 B：直接复用现有 `64×64` 黄金档成品（`PPU = 45.85 px/m`，推荐 `scale = 2`）

直接采用 [walk_px_4dir_sheet.png](assets/purple-witch/renders/walk_seq_pixel/walk_px_4dir_sheet.png)、[idle_px_4dir_sheet.png](assets/purple-witch/renders/idle_seq_pixel/idle_px_4dir_sheet.png) 及 `cast/hit/death` 成品时：
1. **地图瓦片规格**：搭配 **`32 × 32 px`** 地砖（或 `16 × 16 px` 瓦片以 `scale = 2` 显示，即屏幕 `32 × 32 px`），角色在 `scale = 2` 下约占 1.8~2.2 格高，与地牢砖墙、火盆、宝箱的 **`2×2` 像素颗粒完全等大**，既有经典像素块质感又能清晰分辨眉眼与法杖；
2. **1px 描边匹配**：场景中可交互道具（宝箱、木桶、NPC、树木）同样使用 **1px `#160B22` 深紫黑外描边**（切勿用纯黑 `#000000` 或 2px 粗描边）；
3. **同级色阶与阴影**：环境色调避开高纯度死灰，投影用冷紫灰偏色（与角色 `Shadow Tint` 一致）；
4. **若混用不同比例 3D 资产转像素**：用固定公式锁定共同 `PPU`：
   `ortho_scale_m = pixel_size / target_ppu`（例如 `45.85 px/m` 黄金档下，`64px` 框固定 `ortho_scale = 1.3958`；大型 Boss 若用 `128px` 框，则 `ortho_scale = 128 / 45.85 = 2.7916`，这样 Boss 与小女巫的每个像素在世界里**严格等大**）。

---

## 四、引擎接入防失真检查清单（Godot / Unity / Phaser / RPG Maker）

无论选用路线 A 还是路线 B，引擎端必须满足以下设置：

| 检查项 | 正确配置 | 不这么做的后果 |
| :--- | :--- | :--- |
| **纹理过滤（Filter）** | **`Nearest` / `Point（无过滤）`** | Bilinear 会把 1px 墨线糊成半透明灰边 |
| **Mipmaps** | **关闭（`Generate Mipmaps = Off`）** | 摄像机稍微拉远就自动换用模糊缩略图 |
| **纹理压缩** | **无损（Uncompressed / RGBA32）** | DXT/ETC 有损块压缩会在紫金边缘产生脏色块 |
| **动作同框锁镜** | 后续增加攻击/受击/跑步时，必须传 `--framing-from <walk_sprite_meta.json>` | 待机↔走动切换时角色会突然放大/缩小或跳帧 |
| **脚底锚点（Pivot）** | 统一读取 `sprite_atlas_meta.json` 中的 `pivot_normalized`（当前 `64×64` 黄金档为 **`(0.5, 0.9375)`**） | 不同动作底部对齐不一致，停步时靴子会上下跳动 |
| **虚拟分辨率与缩放** | 游戏渲染到固定低分辨率离屏缓冲（如 `480×270` 或 `640×360`）再 **整数倍** 放大到屏幕，开启 **Pixel Snap** | 角色走动时亚像素偏移导致“像素蠕动 / 抖动” |
| **地面接触阴影** | 精灵表本身为纯二值透明（不含地影）；在引擎脚底锚点下单独挂一个半透明冷紫椭圆阴影（`#2A1E3D`, alpha ~0.32） | 若把半透明地影烤进序列帧，会导致与场景阴影叠黑且破坏二值 Alpha |
