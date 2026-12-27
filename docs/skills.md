# Skill composer / 技能合成

*Pixel Forge → Skill composer.* Two basic skills + how they meet = a new skill. Everything runs offline and stays editable.
*像素工坊 → 技能合成*：两个基础技能 + 衔接方式 = 新技能。离线运行，保存后可随时再改。

| Recipe | 衔接方式 | Example |
|---|---|---|
| `strike_spread` | A 劈下 → 变成 B 扩散 | lightning → lava 闪电 → 岩浆 |
| `shot_burst` | A 飞过去 → B 炸开 | fireball → ice field 火球 → 冰封 |
| `charge_release` | A 蓄力 → 释放 B | whirlpool → fire pillar |
| `fusion` | A + B 融合 | gale + poison cloud |
| `trail` | A 飞过 → 沿途留下 B | slash + frost |
| `rain` | A 连续落下 → 最后 B | lightning ×4 → holy judgment |

Then on the timeline: drag bars, change place, size, speed, colours, "turns into", spreading, fading, layer. A and B can be any
effect of the project, also a skill composed before. The hit moment is stored as a `hit` event and exported.

## For agents / Agent 用法

```bash
python -m artstudio skill create --project P --name "雷霆熔岩" --recipe strike_spread --a lightning_strike --b lava_burn
```
MCP: `skill_recipes`, `skill_preview`, `skill_create`, `skill_change`.

## Data

`asset.skill = {clips: [{id, source: {builder, params} | {asset}, start, length, x, y, to_x, to_y, ease, scale, rotate, flip, speed, repeat, fade_in,
fade_out, grow, become, become_ms, layer, blend, opacity, trail, look}], step, loop, shake, hit, recipe}`. (0, 0) is the point the skill
aims at. Limits: 12 clips, 96 frames, 640 px, 12 s. A new effect builder should get an entry in `skill.META` (where it aims, when it hits).
