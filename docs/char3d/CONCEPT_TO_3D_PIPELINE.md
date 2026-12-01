# 2D 概念图 → 通用绑骨 3D 角色 & 序列帧 / 真像素全流程规范（Agent SOP）

> 适用环境：**Windows + RTX 3060 6GB + ComfyUI v0.43.0（`D:\ComfyUI`）+ Blender 5.3（`D:\Blender 5.3\blender.exe`）+ `EL4CTEO/blender-skills`**。
> 按本手册可把任意单张 2.5D 角色概念图端到端还原为：**通用 22 骨绑定 PBR `.glb`、可逆赛璐璐 NPR `.blend`、`512×512` 手绘墨线 HD 序列帧、以及默认 `64×64` 黄金档（`58 px` 身高、`scale = 2`）锁定调色板真像素序列帧**。

> [!CAUTION]
> **架构铁律：3D 造型重建与 2D 描边/像素化必须彻底解耦！**
> 喂给 3D 重建的四视图与独立武器图**严禁出现 2D 黑描边或重手绘方向光影**（否则视角黑边会交叉烘焙进脸颊与衣袖，并误导稀疏体素把披风/靴子重建塌陷，见 [五代演进反例 compare_5way.png 第 3 列](assets/chibi-mage/renders/compare_5way.png)）。正确路线：**干净平滑 3D 底模 → 3D-to-UV 精修 → 导出引擎 GLB → 挂接 NPR / 多通道合成墨线与像素帧**。

> [!IMPORTANT]
> **动作铁律（Reference-First）：先查成熟 3D 游戏参考，再写任何关键帧！**
> 编写或适配任何职业武器与动作（走动、待机、攻击、受击、死亡）前，**必须先通过网络检索成熟 3D 游戏实机动作参考与体态拆解**（如《怪物猎人：世界/崛起》大剑蓄力斩与弓箭侧身蓄力射击、《黑暗之魂 / 艾尔登法环》重武器下劈与弓箭撒放节奏），明确重心移动、蓄力/爆发/恢复占比、肘部/腕部角度与四向轮廓可读性后再设关键帧。**严禁跳过参考凭空脑补；若单次检索触发限流或无具体游戏案例，必须换关键词重查直至拿全具体参考后再动手**。

![purple-witch 成品对比（原画 | 512 墨线 HD | 128 真像素）](assets/purple-witch/renders/idle_style_compare.png)

---

## 一、流程总览、前置动作规范与脚本索引

```mermaid
flowchart LR
    A["2D 概念图"] --> B["1. 干净 A-Pose 四视图 + 独立武器图<br/>(无黑描边 / 锁死特征与固有色)"]
    B --> C["2. 连通域切片 + 等高对齐<br/>prepare_multiview_inputs.py"]
    C --> D["3. ComfyUI Pixal3D 重建<br/>run_comfy_multiview.py"]
    D --> R["4a-0. 查成熟 3D 游戏动作参考<br/>(怪物猎人 / 魂系体态与节奏拆解)"]
    R --> E["4a. 通用骨架绑定 + 职业动作<br/>generic_humanoid_rig / idle_anim"]
    E --> F["4b. 3D-to-UV 贴图精修 + 导出 GLB<br/>texture_refine → stylize_npr_pipeline"]
    F --> G["5. 四通道序列渲染 + 真像素合成<br/>export_sprite_sequence → postprocess_pixel_seq"]
    G --> H["6. qa_check + rig_check + 目检"]
```

### 1.1 新武器 / 职业动作前置参考规范（Reference-First — 设帧前必读）

1. **先查具体游戏实机参考再设关键帧**：新增或修改任何武器类型与核心动作前，必须先联网检索**具体成熟 3D 游戏**的同武器动作模组与帧数据/体态拆解（如《怪物猎人》大剑/弓箭、魂系《艾尔登法环》特大剑/短弓、动作 RPG 持杖施法），确认以下四要素后才能编写曲线：
   - **重心与下盘**：站姿侧转角、弓步/下蹲深度、前后腿支撑分配；
   - **分段节奏占比**：起手前摇（Anticipation）→ 蓄力/引弓（Draw/Charge）→ 爆发/撒放（Hit/Release）→ 停顿/随挥（Hit-stop / Follow-through）→ 归位（Recovery）；
   - **四向轮廓可读性**：确保在 `down / left / right / up` 正交 `64×64` 像素网格下不与身体/头饰/披风粘连或被躯干完全遮挡；
   - **穿模边界**：武器轨线与肩甲、耳部、箭袋、披风、前片裙摆保持净空。
2. **分武器关键帧物理铁律**：
   - **重武器（大剑 / 陌刀，4:1–5:1 蓄力击打比）**：沉腰、微蹲、扭转躯干做长前摇蓄力，让重刃在低位或贴肩蓄势并用短促加速劈砍保留砸地停顿；**严禁直臂或把武器笔直挑高过顶**，全程保持曲肘（`45°–95°`）由腰背带动斜劈/横扫，收招贴身低弧回肩。
   - **弓箭（`bow`，参考《怪物猎人》弓蓄力 + 《艾尔登法环》射击）**：
     - **走动/持弓待机**：左持弓臂微曲前伸使弓身与弓弦避开肩甲与头部，右自由臂自然下垂摆动；
     - **攻击射击（`Attack_Shot`）**：进入大幅侧身切刃弓步（`~45°–56°` 侧转 + `Neck/Head` 分层反向锁视线），随蓄力身体向前膝前倾；右手前伸搭弦后拉，右肘抬高并大幅拉至肩后越过箭袋形成清晰三角轮廓；撒放时左弓微抬弹跳、右手沿肩线/下颌平面干脆后弹收势（**禁止高举耳旁像挥手**）。
3. **布料防撕扯与脚本校验门禁**：
   - 带后披风与前片裙摆的角色（如骑士、弓手）须启用 `add_knight_cloth_rig` / `add_archer_cloth_rig` 隔离 `Cape_Upper/Mid/Lower` 与 `Tabard_Front` 权重，并对 Q 版低颌角色将 `z >= 0.785` 锁定至 `Head`、领口平滑过渡，防转头撕裂下巴。
   - 动作首尾须经 `_ground_hips_to_mesh_floor` 对齐脚底，保证全程 `WALK_FOOT_Z` / `ATTACK_FOOT_Z` 贴地且武器最低点 `> 0.05`；导出 `.glb` 后必须在 `qa_check.py` 中确认 `zfighting: []`。

### 1.2 脚本与本地模型清单
- **脚本目录 `3d/scripts/`**：
  - [prepare_multiview_inputs.py](scripts/prepare_multiview_inputs.py)：连通域切片（`scipy.ndimage.label`）、方位角槽位重排、统一身高居中输出 `1024×1024` 至 `D:\ComfyUI\input\`。
  - [run_comfy_multiview.py](scripts/run_comfy_multiview.py)：提交 4 视角主体（35k tris）与单视角武器（15k tris）至 ComfyUI，已封装 `RemoveBackground → InvertMask → JoinImageWithAlpha` 与 V3 平铺参数；UI 参考：[workflows/pixal3d_multiview_6gb.json](workflows/pixal3d_multiview_6gb.json)。
  - [generic_humanoid_rig.py](scripts/generic_humanoid_rig.py)：自动检测 `neck_z` 与手部 `hand_z_min`，生成对称 **22 骨** `ARM_Humanoid`（19 变形骨 + `Root` + `Weapon_Socket.L/.R`），支持 `add_knight_cloth_rig` / `add_archer_cloth_rig` 扩展披风/前片与头颈隔离，自动计算 `hem_z` 并支持 `ART3D_HEAD_LOCK=1`。
  - [generic_idle_anim.py](scripts/generic_idle_anim.py)：兼容 Blender 5.3 分层 Action API，支持 `--weapon-style staff|greatsword|bow`，生成 30 fps `Idle_Ready`（60 帧）、`Idle_Unarmed`（60 帧）、`Walk_Ready`（48 帧）、`Walk_Unarmed`（48 帧）、职业攻击（`Cast_Spell` / `Attack_Slash` / `Attack_Shot` 48 帧）、`Hit_React`（24 帧）与 `Death_Fall`（32 帧），支持 `--pixel-amp`、`--render-walk`、`--render-attack` 及 `--export-glb`。
  - [texture_refine.py](scripts/texture_refine.py)：向量化 3D-to-UV 重心光栅化，升采样 `2048×2048` 投影回纹金边、帽檐冷灰紫、及按归一化高度 `z_rel` 提亮法杖金/蓝宝石。
  - [assemble_and_rig.py](scripts/assemble_and_rig.py) / [stylize_npr_pipeline.py](scripts/stylize_npr_pipeline.py)：端到端装配、调色、导出干净 PBR `.glb`、挂接 3 阶 NPR 赛璐璐与 `NPR_Outline` 并渲染质检图。
  - [export_sprite_sequence.py](scripts/export_sprite_sequence.py) / [postprocess_pixel_seq.py](scripts/postprocess_pixel_seq.py)：关闭 Solidify 壳，默认在 `256×256` 下导出 `Cel + Depth + Normal + FlatAlbedo` 四通道，合成 **`64×64` 黄金档**（`58 px` 身高、`scale = 2`、自动放宽内墨线阈值）锁定概念图调色板真像素序列（支持 `--palette-profile witch|knight|archer`、`--hd-size 512 --pixel-size 128` 及 `--pixel-only`）。
- **ComfyUI 模型（全部放 `D:\ComfyUI\models\`，下载前设 `HF_HOME=D:\ComfyUI\temp\hf_cache` 防占满 C 盘）**：
  - `diffusion_models/pixal3d_multiview_int8_convrot.safetensors`（多视角主体）、`diffusion_models/pixal3d_int8_convrot.safetensors`（单视角武器）
  - `clip_vision/dino_v3_L_naf_fp32.safetensors`、`vae/trellis_2_shape_vae_bf16.safetensors`、`vae/trellis_2_texture_vae_bf16.safetensors`
  - `geometry_estimation/moge_2_vitl_normal_fp16.safetensors`（仅单视角武器）、`background_removal/birefnet.safetensors`

---

## 二、标准执行步骤（以 `purple-witch` 为完整示例）

### Step 1：生成干净 3D PBR 四视图与独立武器图
1. **四视图要求**：16:9 横图，从左到右严格 `Front → Left Profile（面朝左）→ Back → Right Profile（面朝右）`，平视正交零俯视，双靴平踩同一水平地线，对称 A-Pose（双臂外展 ~35°、腋下分离、空手），纯白 `#FFFFFF` 无字无地面投影，**无任何 2D 黑描边/像素格**。
2. **武器图要求**：1:1 方图，垂直居中独立武器，无手无黑描边。
3. **强制锁定词**：逐条写清不能丢/不能多长的装饰（如单侧太阳胸针、双羽饰数量、希腊回纹金边）与固有色目标；生成后立刻 `read_file` 看图，有缺漏或黑边直接重出，**不带缺陷进 3D 重建**。

### Step 2：连通域切片与等高对齐
```powershell
& D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\prepare_multiview_inputs.py `
  --src-4view 3d\assets\purple-witch\concept\turnaround_4view_clean.jpg `
  --src-staff 3d\assets\purple-witch\concept\staff_standalone_clean.jpg `
  --out-dir 3d\assets\purple-witch\inputs --prefix witch_mv --slot-order front,right,back,left
```
- **检查**：`read_file` 查看 `inputs/sliced_4views_check.png`，确认顺序为 `front / left(面朝左) / back / right(面朝右)`、四格等高同底边、无邻格手部残片。

### Step 3：本地 ComfyUI（`--lowvram`）重建主体与武器
```powershell
# 后台启动 ComfyUI（6GB 显存必须带 --lowvram）
Set-Location "D:\ComfyUI"
& "D:\ComfyUI\venv\Scripts\python.exe" "D:\ComfyUI\main.py" --lowvram --listen 127.0.0.1 --port 8188 --disable-auto-launch

# 提交多视角主体 + 单视角法杖（实测主体 ~210s / 34,998 tris，法杖 ~60s / 15,000 tris）
& D:\ComfyUI\venv\Scripts\python.exe -u 3d\scripts\run_comfy_multiview.py `
  --out-dir 3d\assets\purple-witch\raw --prefix witch_mv
```
- 生成完 `raw/mage_body_raw.glb` 与 `raw/mage_staff_raw.glb` 后立即关闭 ComfyUI 后台进程释放显存。

### Step 4：通用 22 骨绑定 + 3D-to-UV 精修 + 导出 GLB 与 NPR `.blend`
- **前置动作参考**：若新增或修改职业动作（`bow` / `greatsword` 等），**必须先完成 [1.1 新武器 / 职业动作前置参考规范](#11-新武器--职业动作前置参考规范reference-first--设帧前必读)**，确认《怪物猎人》/魂系等成熟 3D 游戏参考体态、节奏与布料骨参数（`--archer-cloth-rig` / `--knight-cloth-rig`）后再执行绑定与动作导出。
```powershell
$env:ART3D_ASSET_DIR = "d:\Code\games\resources\3d\assets\purple-witch"
$env:ART3D_NAME = "purple_witch"
$env:ART3D_ARMATURE_NAME = "ARM_Humanoid"
$env:ART3D_BODY_H = "1.21"
$env:ART3D_STAFF_H = "1.10"
$env:ART3D_STAFF_GRIP_FRAC = "0.50"   # 握持点设在杖身中点（木杆顶端、花纹杖头下方）
$env:ART3D_HEAD_LOCK = "1"            # 宽帽/头饰 100% 绑定至 Head 骨
$env:ART3D_GRADE = "witch"
& "D:\Blender 5.3\blender.exe" -b -P 3d\scripts\stylize_npr_pipeline.py
```
- **内部顺序不可颠倒**：焊接归一化 → 自动探测 `LANDMARKS` 建 22 骨与蒙皮 → 披风/头部权重锁定 → 生成 5 段动作并推送 NLA → HSV 调色 + `texture_refine`（`2048×2048` 回纹、帽檐冷灰紫、法杖亮金）→ `smooth_outline_normals` → **先导出引擎用 `.glb`** → 最后挂 `toon_setup.run`（`bands=3, spec=0.0, outline=0.006/0.004`）与保存 `.blend`。

### Step 5：导出 V2 四通道序列帧与 `64×64` 黄金档真像素序列（5 动作四向）
```powershell
$tmp = "<scratch_tmp_dir>"
$out = "d:\Code\games\resources\3d\assets\purple-witch\renders"
# 1. 四向走动 / 待机 / 施法 / 受击 / 死亡（默认 --hd-size 256 --pixel-size 64，统一 --framing-from 锁同一正交视口）
& "D:\Blender 5.3\blender.exe" -b 3d\assets\purple-witch\outputs\purple_witch_npr_rigged.blend `
  -P 3d\scripts\export_sprite_sequence.py -- --action Walk_Ready --cycle-frames 48 --frames 8 --directions down left right up --out-dir $out --tmp-dir $tmp\walk
& "D:\Blender 5.3\blender.exe" -b 3d\assets\purple-witch\outputs\purple_witch_npr_rigged.blend `
  -P 3d\scripts\export_sprite_sequence.py -- --frames 8 --pixel-amp 2.8 --directions down left right up --framing-from $tmp\walk\sprite_meta.json --out-dir $out --tmp-dir $tmp\idle
& "D:\Blender 5.3\blender.exe" -b 3d\assets\purple-witch\outputs\purple_witch_npr_rigged.blend `
  -P 3d\scripts\export_sprite_sequence.py -- --action Cast_Spell --cycle-frames 48 --frames 12 --directions down left right up --framing-from $tmp\walk\sprite_meta.json --out-dir $out --tmp-dir $tmp\cast
& "D:\Blender 5.3\blender.exe" -b 3d\assets\purple-witch\outputs\purple_witch_npr_rigged.blend `
  -P 3d\scripts\export_sprite_sequence.py -- --action Hit_React --cycle-frames 24 --frames 8 --directions down left right up --framing-from $tmp\walk\sprite_meta.json --out-dir $out --tmp-dir $tmp\hit
& "D:\Blender 5.3\blender.exe" -b 3d\assets\purple-witch\outputs\purple_witch_npr_rigged.blend `
  -P 3d\scripts\export_sprite_sequence.py -- --action Death_Fall --cycle-frames 36 --frames 8 --directions down left right up --framing-from $tmp\walk\sprite_meta.json --out-dir $out --tmp-dir $tmp\death
# 2. 合成黄金档 64x64 序列并校验 5 动作对齐（若只更新像素保留既有 512 HD，可加 --pixel-only）
& D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\postprocess_pixel_seq.py --out-dir $out --tmp-dir $tmp\walk --concept 3d\assets\purple-witch\concept\concept_original.png --prefix walk --frames 8 --fps 10
& D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\postprocess_pixel_seq.py --out-dir $out --tmp-dir $tmp\idle --concept 3d\assets\purple-witch\concept\concept_original.png --prefix idle --frames 8 --fps 8
& D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\postprocess_pixel_seq.py --out-dir $out --tmp-dir $tmp\cast --concept 3d\assets\purple-witch\concept\concept_original.png --prefix cast --frames 12 --fps 12 --compare-frame 6
& D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\postprocess_pixel_seq.py --out-dir $out --tmp-dir $tmp\hit --concept 3d\assets\purple-witch\concept\concept_original.png --prefix hit --frames 8 --fps 14 --compare-frame 3
& D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\postprocess_pixel_seq.py --out-dir $out --tmp-dir $tmp\death --concept 3d\assets\purple-witch\concept\concept_original.png --prefix death --frames 8 --fps 10 --compare-frame 5
& D:\ComfyUI\venv\Scripts\python.exe 3d\scripts\verify_idle_walk_sync.py --renders-dir $out --walk-meta $tmp\walk\sprite_meta.json
```
- 5 套动作共用 `ortho_scale=1.3958`、`pivot_px=(32,60)`（`45.85 px/m`，黄金档 `64×64` 画布、人物高 `~58 px`，引擎推荐 `scale = 2`），锁定 42 色概念调色板；场景像素密度匹配与 `96/128` 档切换见 [PIXEL_DENSITY_GUIDE.md](PIXEL_DENSITY_GUIDE.md)。

### Step 6：强制 QA、Rig 校验与目检
```powershell
# 1. 对干净 GLB 跑网格 QA（切勿直接对开启 NPR_Outline 的 .blend 跑 game 规则）
& "D:\Blender 5.3\blender.exe" -b --python-expr "import sys,bpy; sys.path.insert(0,r'C:\Users\SHK\.agents\skills\blender-asset-qa\scripts'); bpy.ops.wm.read_factory_settings(use_empty=True); bpy.ops.import_scene.gltf(filepath=r'3d\assets\purple-witch\outputs\purple_witch_npr_rigged.glb'); import qa_check; print(qa_check.run(objects=['Mage_Body'],profile='game')); print(qa_check.run(objects=['Mage_Staff'],profile='game'))"

# 2. 对 NPR .blend 跑骨骼校验
& "D:\Blender 5.3\blender.exe" -b 3d\assets\purple-witch\outputs\purple_witch_npr_rigged.blend `
  -P "C:\Users\SHK\.agents\skills\blender-character-rigging\scripts\rig_check.py" -- --armature ARM_Humanoid --profile unity
```
- **`purple-witch` 实测通过指标**：`qa_check`（GLB）`pass: true`、`errors: []`、`ground_z: 0.0001`、法杖 `ground_z: 0.1024`（不穿地）、0 法线翻转/非流形/未加权顶点；`rig_check` `pass: true`、`errors: []`、`bones: 22`、`deform_bones: 19`、Unity Humanoid 槽位全映射；待机脚底 `IDLE_FOOT_Z min=-0.0060 max=0.0099`（含 6mm 描边壳）。（`generic_humanoid_rig` 亦在 `chibi-mage` 原始网格实测通过 `rig_check`）。
- **目检必看 4 图**：`detail_check.png`、`contact_sheet_rest.png`、`idle_style_compare.png`、`idle_8frame_compare.png`。

---

## 三、负面提示与踩坑红线（Anti-Patterns — 严禁再犯）

| 阶段 | 严禁做法（已踩过的坑） | 根因与正确替代方案 |
| :--- | :--- | :--- |
| **多视角** | 四视图画 2D 黑描边或重手绘阴影 | 交叉烤脏脸/袖并误导几何塌陷 → **重建图必须干净无描边无投影** |
| **多视角** | 用 2.5D 俯视单图直出 3D；或单独放大窄侧视图 | MoGe 误判后仰 15° 悬空、宽高比失真 → **平视正交四视图 + 统一缩放至同身高** |
| **多视角** | 侧视朝向画反且人物有单侧饰品时直接 `--flip-left` | 会把帽子单侧胸针/羽饰镜像到错误一侧 → **改用 `--slot-order front,right,back,left`** |
| **ComfyUI** | `RemoveBackground` 直连 `JoinImageWithAlpha`；或传嵌套 dict 给 V3 节点 | `JoinImageWithAlpha` 内部执行 `1-alpha` 会抠黑主体 → **中间必须接 `InvertMask`；用 `"sign_mode.fill"` 平铺键** |
| **模型下载** | 不设 `HF_HOME` 直接下 HuggingFace 模型 | 默认写进 C 盘缓存撑爆系统盘 → **务必设 `HF_HOME=D:\ComfyUI\temp\hf_cache`** |
| **绑骨权重** | 披风防翘阈值 `hem_z` 硬编码 `0.48`；或宽帽不锁 `Head` | 矮手角色手掌被误归还 `Hips/Spine` 导致手套拉扁握不住杖；帽子随肩拉歪 → **由 `generic_humanoid_rig` 自动取 `hand_z_min` 下方 + 开 `ART3D_HEAD_LOCK=1`** |
| **武器** | 握持点放在法杖下部（`0.33`）且不调外倾 | 杖顶高出帽顶 16 cm、下移后杖头易穿宽帽檐 → **设 `ART3D_STAFF_GRIP_FRAC=0.50` + 微外倾 `(0.28,0.02,0.96)`，贴图区改用归一化 `z_rel`** |
| **Blender 5.3** | 写脚本访问 `action.fcurves`；或保存时不关 `save_version` | 5.3 已移除 `action.fcurves` 报错；默认会留 `.blend1` 备份 → **遍历 `layers→strips→channelbags`；保存前设 `save_version = 0`** |
| **材质/GLB** | 挂完 `NPR_Toon` 后再导 GLB；或对哑光布料开 `Specular > 0` | `NPR_Toon` 用纯 `Emission` 导致引擎黑底；高光让布料出塑料白斑 → **必须先导 GLB 再挂 `toon_setup`；布料 `spec=0.0`** |
| **QA** | 对开启 `NPR_Outline` 的 `.blend` 直接跑 `qa_check --profile game` | 翻转外扩壳会被误报法线反转和 `-0.006` 穿地 → **对干净导出的 `.glb` 跑 `qa_check`** |
| **序列帧** | 仅导 `96×96` + 无内部结构墨线；或逐帧裁切/独立调色板 | 原画 29% 为墨线，小图仅靠外轮廓会糊掉眼/饰品；独立调色板会跨帧闪色 → **4× 超采四通道多线索墨线 + 锁定概念调色板 + 单正交缩放** |
| **序列帧** | 直接像素化 3D 小振幅待机；或全局拉高饱和度 | 5mm 呼吸在像素网格仅 0.3px 看不出动；奶白裙摆拉饱和会变桃色肤色 → **传 `--pixel-amp 2.4`；保护低饱和暖白布料** |
| **动作编排** | 凭想象硬写关键帧，把重型武器笔直举过头顶或手臂突然完全伸直 | 失去重量感且易穿模、出现僵硬直臂跳帧 → **新武器/职业动作必须先检索成熟 3D 游戏参考（如《怪物猎人》大剑 / 魂系特大剑），全程保持曲肘、下盘重心与腰背带动顺势前劈/横扫** |

---

## 四、骨架与动作跨角色复用及施法多档节奏规范

### 4.1 跨角色骨架与动作复用分级
- **同一角色内部**：`Idle_Ready` / `Walk_Ready` / `Cast_Spell` / `Hit_React` / `Death_Fall` 全部绑定同一套 22 骨 `ARM_Humanoid`，起止帧对齐同一待机基准姿态，可在 Blender / Unity / Godot 内无缝混合切换。
- **跨新角色复用边界**：

| 模块 / 动作 | 复用级别 | 说明与适配要求 |
| :--- | :--- | :--- |
| **22 骨 `ARM_Humanoid` 骨架** | **直接复用** | [generic_humanoid_rig.py](scripts/generic_humanoid_rig.py) 按新模型轮廓自动探测颈部、手掌、脚底与裙摆高度生成标准骨架，并全映射 Unity Humanoid 槽位（可直接吃引擎重定向或 Mixamo 动作）。 |
| **`Idle_Unarmed` / `Walk_Unarmed` / `Hit_React` / `Death_Fall`** | **直接复用（同比例人形）** | 基于世界空间朝向 + 逐帧自动贴地补偿编写，不依赖特定骨骼 Roll；同身高双足人形角色可直接套用（若新角色配长武器，`Hit` / `Death` 持武手需微调 `Weapon_Socket` 防穿地）。 |
| **`Idle_Ready` / `Walk_Ready` / `Cast_Spell`（及职业攻击）** | **按职业替换模板** | 当前手部与 `Weapon_Socket` 目标针对「左手长法杖 + 宽帽檐」调校；换为剑盾、双手大剑或弓箭时，需按职业维护各自的手臂/武器朝向预设。 |
| **不同身高比例（非 ~1.2m Q 版）** | **旋转复用、位移缩放** | 骨骼旋转角可直接沿用；`Hips` 位移量（如倒地 `dy=-0.17m`、下蹲 `dz=-0.03m`）须按目标身高与 `1.21m` 的比例缩放。 |
| **特殊结构（长披风/大帽檐/翅膀/四足）** | **微调或扩骨** | 宽帽檐与长披风需防穿模微调与权重锁定；四足、翅膀、长尾角色需在标准 22 骨之外增设附加骨骼。 |

### 4.2 单图集多档施法速度（快速 / 普通 / 长吟唱）
同一套 12 帧 `cast` 四向精灵表（[cast_px_4dir_sheet.png](assets/purple-witch/renders/cast_seq_pixel/cast_px_4dir_sheet.png)）可通过片段切分与帧索引 `frame_indices` 零额外贴图开销拆出三档施法节奏（已写入 [sprite_atlas_meta.json](assets/purple-witch/renders/sprite_atlas_meta.json)，对比预览见 [cast_speed_compare_x2.gif](assets/purple-witch/renders/cast_speed_compare_x2.gif)）：

| 档位标识 | 帧索引 `frame_indices` | 帧率 / 时长 | 引擎用法 |
| :--- | :--- | :--- | :--- |
| **`cast_fast`（快速施法）** | `[0, 4, 5, 6, 7, 8, 9, 10]` | `14 fps`（~0.57s） | 跳过举手吟唱帧 `[1, 2, 3]`，直接收势蓄力并瞬发。 |
| **`cast`（普通施法）** | `[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]` | `12 fps`（1.00s） | 完整播放 1 轮举手吟唱（`startup [0,1]` + `chant_loop [2,3]`）后释放。 |
| **`cast_heavy`（大招/长吟唱）** | `[0, 1, 2, 3, 2, 3, 2, 3, 4..11]` | `12 fps`（~1.33s） | 重复循环吟唱脉动段 `[2, 3]` × 3；状态机亦可按读条时长无限循环 `chant_loop [2,3]` 再切 `release [4..11]`。 |

*(动作前置参考规范、物理铁律与校验门禁已前移至开头 [1.1 新武器 / 职业动作前置参考规范](#11-新武器--职业动作前置参考规范reference-first--设帧前必读)。)*

---

## 五、`purple-witch` 参考资产索引

- **概念与重建输入**：[concept_original.png](assets/purple-witch/concept/concept_original.png) · [turnaround_4view_clean.jpg](assets/purple-witch/concept/turnaround_4view_clean.jpg) · [staff_standalone_clean.jpg](assets/purple-witch/concept/staff_standalone_clean.jpg) · [sliced_4views_check.png](assets/purple-witch/inputs/sliced_4views_check.png)
- **原始底模与最终 3D 资产**：[mage_body_raw.glb](assets/purple-witch/raw/mage_body_raw.glb) · [mage_staff_raw.glb](assets/purple-witch/raw/mage_staff_raw.glb) · [purple_witch_npr_rigged.glb](assets/purple-witch/outputs/purple_witch_npr_rigged.glb) · [purple_witch_npr_rigged.blend](assets/purple-witch/outputs/purple_witch_npr_rigged.blend)
- **3D 渲染与细节质检**：[contact_sheet_rest.png](assets/purple-witch/renders/contact_sheet_rest.png) · [detail_check.png](assets/purple-witch/renders/detail_check.png) · [idle_strip.png](assets/purple-witch/renders/idle_strip.png) · [idle_preview.gif](assets/purple-witch/renders/idle_preview.gif)
- **序列帧与黄金档真像素交付（`64×64`、`PPU=45.85`、`scale=2`）**：[idle_style_compare.png](assets/purple-witch/renders/idle_style_compare.png) · [idle_8frame_compare.png](assets/purple-witch/renders/idle_8frame_compare.png) · [idle_hd.gif](assets/purple-witch/renders/idle_hd.gif) · [idle_pixel_x4.gif](assets/purple-witch/renders/idle_pixel_x4.gif) · [idle_hd_sheet.png](assets/purple-witch/renders/idle_seq_hd/idle_hd_sheet.png) · [idle_px_sheet.png](assets/purple-witch/renders/idle_seq_pixel/idle_px_sheet.png) · [palette_swatch.png](assets/purple-witch/renders/idle_seq_pixel/palette_swatch.png)
- **四向待机与衔接验证交付**：[idle_4dir_compare.png](assets/purple-witch/renders/idle_4dir_compare.png) · [idle_hd_4dir_sheet.png](assets/purple-witch/renders/idle_seq_hd/idle_hd_4dir_sheet.png) · [idle_px_4dir_sheet.png](assets/purple-witch/renders/idle_seq_pixel/idle_px_4dir_sheet.png) · [idle_px_4dir_sheet_x2.png](assets/purple-witch/renders/idle_seq_pixel/idle_px_4dir_sheet_x2.png) · [idle_walk_transition_check.png](assets/purple-witch/renders/idle_walk_transition_check.png) · [idle_to_walk_4dir_x2.gif](assets/purple-witch/renders/idle_to_walk_4dir_x2.gif) · [sprite_atlas_meta.json](assets/purple-witch/renders/sprite_atlas_meta.json)
- **四向走动序列交付**：[walk_4dir_compare.png](assets/purple-witch/renders/walk_4dir_compare.png) · [walk_hd_4dir.gif](assets/purple-witch/renders/walk_hd_4dir.gif) · [walk_pixel_4dir_x2.gif](assets/purple-witch/renders/walk_pixel_4dir_x2.gif) · [walk_hd_4dir_sheet.png](assets/purple-witch/renders/walk_seq_hd/walk_hd_4dir_sheet.png) · [walk_px_4dir_sheet.png](assets/purple-witch/renders/walk_seq_pixel/walk_px_4dir_sheet.png) · [walk_px_4dir_sheet_x2.png](assets/purple-witch/renders/walk_seq_pixel/walk_px_4dir_sheet_x2.png)
- **四向施法、受击与倒地死亡序列交付**：[cast_4dir_compare.png](assets/purple-witch/renders/cast_4dir_compare.png) · [cast_hd_4dir.gif](assets/purple-witch/renders/cast_hd_4dir.gif) · [cast_pixel_4dir_x2.gif](assets/purple-witch/renders/cast_pixel_4dir_x2.gif) · [cast_speed_compare_x2.gif](assets/purple-witch/renders/cast_speed_compare_x2.gif) · [cast_hd_4dir_sheet.png](assets/purple-witch/renders/cast_seq_hd/cast_hd_4dir_sheet.png) · [cast_px_4dir_sheet.png](assets/purple-witch/renders/cast_seq_pixel/cast_px_4dir_sheet.png) · [cast_px_4dir_sheet_x2.png](assets/purple-witch/renders/cast_seq_pixel/cast_px_4dir_sheet_x2.png) · [hit_4dir_compare.png](assets/purple-witch/renders/hit_4dir_compare.png) · [hit_hd_4dir.gif](assets/purple-witch/renders/hit_hd_4dir.gif) · [hit_pixel_4dir_x2.gif](assets/purple-witch/renders/hit_pixel_4dir_x2.gif) · [hit_hd_4dir_sheet.png](assets/purple-witch/renders/hit_seq_hd/hit_hd_4dir_sheet.png) · [hit_px_4dir_sheet.png](assets/purple-witch/renders/hit_seq_pixel/hit_px_4dir_sheet.png) · [hit_px_4dir_sheet_x2.png](assets/purple-witch/renders/hit_seq_pixel/hit_px_4dir_sheet_x2.png) · [death_4dir_compare.png](assets/purple-witch/renders/death_4dir_compare.png) · [death_hd_4dir.gif](assets/purple-witch/renders/death_hd_4dir.gif) · [death_pixel_4dir_x2.gif](assets/purple-witch/renders/death_pixel_4dir_x2.gif) · [death_hd_4dir_sheet.png](assets/purple-witch/renders/death_seq_hd/death_hd_4dir_sheet.png) · [death_px_4dir_sheet.png](assets/purple-witch/renders/death_seq_pixel/death_px_4dir_sheet.png) · [death_px_4dir_sheet_x2.png](assets/purple-witch/renders/death_seq_pixel/death_px_4dir_sheet_x2.png) · [all_actions_sync_check.png](assets/purple-witch/renders/all_actions_sync_check.png) · [all_actions_4dir_x2.gif](assets/purple-witch/renders/all_actions_4dir_x2.gif)
- **像素密度指南**：[PIXEL_DENSITY_GUIDE.md](PIXEL_DENSITY_GUIDE.md)

*(历史基准参考 `assets/chibi-mage/` 与五代对比反例 [compare_5way.png](assets/chibi-mage/renders/compare_5way.png) 保留于原目录供对照。)*
