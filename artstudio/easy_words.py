"""Plain words for the easy AI page: what to draw, which look — and a small Chinese → English word list.

Stable Diffusion models only follow English, and beginners write Chinese. The list below covers what game assets are made of; the
longest entry wins, modifiers keep their order (Chinese and English agree on that), and words that are not in the list are
reported instead of being dropped silently. When a text AI is connected, unknown words go there (see ``easy.py``).
"""
from __future__ import annotations

import re

KINDS = [
    {"id": "item", "name": "Item", "name_zh": "道具", "hint": "sword, potion, treasure chest", "hint_zh": "剑、药水、宝箱", "thumb": "potion", "cut": True, "shape": "square", "type": "item",
     "sd": "a single {x}, game item, centered, whole object visible, plain light gray background, no shadow",
     "talk": "one {x} as a game item, centred, the whole object visible, on a plain light gray background without a shadow",
     "ideas": [("a flaming broadsword", "燃烧的大剑"), ("a round bottle of blue mana potion", "圆瓶子的蓝色魔法药水"), ("an ancient magic book with a golden lock", "带金色锁的古老魔法书"), ("a crystal staff", "水晶法杖")]},
    {"id": "character", "name": "Character", "name_zh": "角色", "hint": "knight, witch, archer", "hint_zh": "骑士、女巫、弓箭手", "thumb": None, "cut": True, "shape": "tall", "type": "character_sprite",
     "sd": "full body {x}, single character, standing, side view facing right, whole body visible from head to feet, game character design, plain light gray background, no shadow",
     "talk": "one {x}, full body from head to feet, standing, side view facing right, game character design, on a plain light gray background without a shadow",
     "ideas": [("a young witch with a big purple hat", "戴着紫色大帽子的年轻女巫"), ("a knight in silver armor holding a shield", "穿着银色盔甲拿着盾牌的骑士"), ("a hooded elf archer", "戴兜帽的精灵弓箭手")]},
    {"id": "monster", "name": "Monster", "name_zh": "怪物", "hint": "slime, dragon, skeleton", "hint_zh": "史莱姆、龙、骷髅", "thumb": None, "cut": True, "shape": "square", "type": "character_sprite",
     "sd": "a single {x}, game monster, full body visible, creature design, centered, plain light gray background, no shadow",
     "talk": "one {x} as a game monster, the whole body visible, centred, on a plain light gray background without a shadow",
     "ideas": [("a cute green slime", "可爱的绿色史莱姆"), ("a small fire dragon", "小火龙"), ("an armored skeleton warrior", "穿着盔甲的骷髅战士"), ("a poisonous giant mushroom", "有毒的巨大蘑菇")]},
    {"id": "building", "name": "Building & prop", "name_zh": "建筑与摆件", "hint": "house, tree, statue", "hint_zh": "房子、树、雕像", "thumb": "hero_shrine", "cut": True, "shape": "square", "type": "environment",
     "sd": "a single {x}, game asset, isolated, three-quarter view from slightly above, whole object visible, centered, plain light gray background, no shadow",
     "talk": "one {x} as a game asset, isolated, seen from slightly above, the whole object visible, on a plain light gray background without a shadow",
     "ideas": [("a small wooden tavern", "小木屋酒馆"), ("an old stone well", "古老的石头水井"), ("a glowing magic tree", "发光的魔法树")]},
    {"id": "scene", "name": "Background", "name_zh": "场景背景", "hint": "forest, dungeon, village", "hint_zh": "森林、地牢、村庄", "thumb": None, "cut": False, "shape": "wide", "type": "environment",
     "sd": "{x}, wide game background, scenery, detailed environment, no characters, no text",
     "talk": "{x} as a wide game background without characters or text",
     "ideas": [("a mysterious forest at night", "夜晚的神秘森林"), ("a dark dungeon with torches", "有火把的黑暗地牢"), ("a floating island in the sky", "天空中的浮空岛")]},
    {"id": "icon", "name": "Icon", "name_zh": "技能图标", "hint": "fireball, heal, lightning", "hint_zh": "火球、治疗、闪电", "thumb": "skill_icon", "cut": False, "shape": "square", "type": "icon",
     "sd": "{x}, game skill icon, bold simple shape filling the square, strong contrast, dark background, no text, no border",
     "talk": "{x} as a square game skill icon, one bold simple shape filling the square, strong contrast, dark background, no text, no border",
     "ideas": [("a fireball", "火球"), ("a lightning strike", "闪电"), ("a green healing leaf", "绿色的治疗叶子")]},
]
STYLES = [
    {"id": "pixel", "name": "Pixel art", "name_zh": "像素风", "sd": "pixel art, 16-bit retro game sprite, crisp pixels, limited palette, clean outline", "neg": "blurry, smooth gradient, anti-aliasing, photo"},
    {"id": "cartoon", "name": "Cartoon", "name_zh": "卡通", "sd": "cartoon style, bold outline, flat bright colors, cel shading, cute, mobile game art", "neg": "photo, realistic, noisy"},
    {"id": "anime", "name": "Anime", "name_zh": "日系动漫", "sd": "anime style, clean line art, cel shading, vibrant colors", "neg": "photo, 3d render"},
    {"id": "painted", "name": "Hand-painted", "name_zh": "手绘厚涂", "sd": "hand-painted fantasy illustration, rich brush strokes, dramatic light, concept art", "neg": "photo, flat"},
    {"id": "realistic", "name": "Realistic", "name_zh": "写实", "sd": "realistic, highly detailed, physically based materials, soft studio light", "neg": "cartoon, sketch"},
    {"id": "lowpoly", "name": "Low-poly 3D", "name_zh": "低多边形 3D", "sd": "low poly 3d render, simple shapes, soft light, isometric game asset", "neg": "photo, noisy texture"},
]
NEG = "text, watermark, signature, logo, frame, border, cropped, cut off, multiple views, duplicate, deformed, low quality"
KIND, STYLE = {k["id"]: k for k in KINDS}, {s["id"]: s for s in STYLES}

_W = """
剑=sword 长剑=longsword 大剑=greatsword 短剑=shortsword 巨剑=giant sword 圣剑=holy sword 魔剑=cursed sword 光剑=glowing energy sword 宝剑=jeweled sword 刀=blade 武士刀=katana 弯刀=scimitar 匕首=dagger 斧=axe 斧头=axe 战斧=battle axe 锤=hammer 锤子=hammer 战锤=war hammer 长矛=spear 矛=spear 长枪=lance 三叉戟=trident 镰刀=scythe 弓=bow 长弓=longbow 弩=crossbow 箭=arrow 箭矢=arrow 飞镖=throwing star 法杖=magic staff 魔杖=wand 权杖=scepter 盾=shield 盾牌=shield 圆盾=round shield 枪=gun 手枪=pistol 步枪=rifle 激光枪=laser gun 炸弹=bomb 大炮=cannon 鞭子=whip 拳套=gauntlets 武器=weapon
头盔=helmet 盔甲=armor 铠甲=armor 胸甲=breastplate 重甲=heavy armor 皮甲=leather armor 靴子=boots 鞋子=shoes 手套=gloves 披风=cape 斗篷=cloak 长袍=robe 法袍=wizard robe 帽子=hat 大帽子=big hat 尖帽子=pointed hat 兜帽=hood 皇冠=crown 王冠=crown 面具=mask 戒指=ring 项链=necklace 护符=amulet 腰带=belt 裙子=dress 衣服=clothes 眼镜=glasses 围巾=scarf 背包=backpack 翅膀=wings
药水=potion 魔法药水=magic potion 生命药水=red health potion 红药水=red potion 蓝药水=blue potion 毒药=poison bottle 瓶子=bottle 圆瓶子=round bottle 玻璃瓶=glass bottle 宝箱=treasure chest 箱子=chest 木箱=wooden crate 木桶=wooden barrel 桶=barrel 钥匙=key 锁=lock 金币=gold coin 硬币=coin 钱袋=coin pouch 宝石=gem 水晶=crystal 水晶球=crystal ball 钻石=diamond 红宝石=ruby 蓝宝石=sapphire 绿宝石=emerald 珍珠=pearl 矿石=ore 金条=gold bar 铁锭=iron ingot 书=book 魔法书=magic spellbook 卷轴=scroll 地图=map 藏宝图=treasure map 信=letter 羽毛=feather 蜡烛=candle 灯=lamp 灯笼=lantern 火把=torch 提灯=lantern 镜子=mirror 时钟=clock 沙漏=hourglass 齿轮=gear 杯子=cup 圣杯=holy grail 锅=pot 坩埚=cauldron 礼物=gift box 礼盒=gift box 旗帜=banner 旗子=flag 铃铛=bell 骰子=dice 工具=tool 铲子=shovel 镐=pickaxe 鱼竿=fishing rod 绳子=rope 骨头=bone 头骨=skull 骷髅头=skull 种子=seed 道具=item 玩具=toy 球=ball
面包=bread 苹果=apple 肉=meat 烤肉=roasted meat 鱼=fish 蛋糕=cake 奶酪=cheese 蘑菇=mushroom 胡萝卜=carrot 草莓=strawberry 水果=fruit 披萨=pizza 汉堡=burger 寿司=sushi 咖啡=coffee 糖果=candy 饼干=cookie 蛋=egg 食物=food 南瓜=pumpkin 西瓜=watermelon 葡萄=grapes
骑士=knight 圣骑士=paladin 战士=warrior 勇士=brave hero 勇者=hero 英雄=hero 女巫=witch 巫师=wizard 魔法师=mage 法师=mage 牧师=priest 弓箭手=archer 射手=archer 刺客=assassin 盗贼=rogue 忍者=ninja 武士=samurai 海盗=pirate 国王=king 王后=queen 公主=princess 王子=prince 村民=villager 商人=merchant 铁匠=blacksmith 农夫=farmer 士兵=soldier 猎人=hunter 侠客=wuxia swordsman 剑客=swordsman 道士=taoist priest 仙女=fairy 天使=angel 恶魔=demon 魔王=demon king 吸血鬼=vampire 狼人=werewolf 精灵=elf 矮人=dwarf 兽人=orc 半人马=centaur 美人鱼=mermaid 机器人=robot 宇航员=astronaut 科学家=scientist 医生=doctor 厨师=chef 女孩=girl 男孩=boy 少女=young woman 少年=young man 女人=woman 男人=man 老人=old man 老奶奶=old lady 小孩=child 主角=hero 角色=character
史莱姆=slime 哥布林=goblin 骷髅=skeleton 骷髅兵=skeleton soldier 骷髅战士=skeleton warrior 僵尸=zombie 幽灵=ghost 鬼=ghost 巨魔=troll 食人魔=ogre 巨人=giant 石头人=stone golem 石像鬼=gargoyle 龙=dragon 小龙=baby dragon 火龙=fire dragon 小火龙=small fire dragon 冰龙=ice dragon 中国龙=chinese dragon 凤凰=phoenix 独角兽=unicorn 狮鹫=griffin 蜘蛛=spider 蝙蝠=bat 蛇=snake 狼=wolf 熊=bear 老虎=tiger 狮子=lion 狐狸=fox 九尾狐=nine-tailed fox 猫=cat 狗=dog 兔子=rabbit 老鼠=rat 鸟=bird 乌鸦=crow 猫头鹰=owl 马=horse 牛=cow 猪=pig 羊=sheep 鸡=chicken 青蛙=frog 乌龟=turtle 螃蟹=crab 章鱼=octopus 鲨鱼=shark 蜜蜂=bee 蝴蝶=butterfly 昆虫=insect 食人花=carnivorous plant 树精=tree spirit 元素=elemental 火元素=fire elemental 冰元素=ice elemental 怪物=monster 野兽=beast 首领=boss monster 恐龙=dinosaur 眼球=eyeball 外星人=alien 熊猫=panda 猴子=monkey 企鹅=penguin
房子=house 小屋=cottage 木屋=wooden cabin 小木屋=small wooden cabin 城堡=castle 塔=tower 高塔=tall tower 箭塔=arrow tower 防御塔=defense tower 神殿=temple 寺庙=temple 教堂=church 酒馆=tavern 商店=shop 铁匠铺=blacksmith shop 市场=market 村庄=village 小镇=town 城市=city 桥=bridge 门=door 大门=gate 传送门=magic portal 城墙=stone wall 墙=wall 围栏=fence 栅栏=fence 水井=well 井=well 喷泉=fountain 雕像=statue 墓碑=tombstone 祭坛=altar 王座=throne 椅子=chair 桌子=table 床=bed 书架=bookshelf 路灯=street lamp 路牌=signpost 帐篷=tent 篝火=campfire 船=ship 海盗船=pirate ship 风车=windmill 农场=farm 工厂=factory 实验室=laboratory 图书馆=library 宫殿=palace 废墟=ruins 遗迹=ancient ruins 亭子=chinese pavilion 宝塔=pagoda 飞船=spaceship 建筑=building
树=tree 大树=big tree 松树=pine tree 樱花树=cherry blossom tree 枯树=dead tree 花=flower 玫瑰=rose 草=grass 灌木=bush 仙人掌=cactus 藤蔓=vines 叶子=leaf 树叶=leaves 石头=stone 岩石=rock 森林=forest 丛林=jungle 草原=grassland 沙漠=desert 雪地=snowfield 雪山=snowy mountain 山=mountain 山洞=cave 洞穴=cave 火山=volcano 海边=seaside 海滩=beach 大海=ocean 海底=underwater 湖=lake 河流=river 瀑布=waterfall 沼泽=swamp 天空=sky 云=clouds 浮空岛=floating island 岛=island 岛屿=island 地牢=dungeon 地下城=dungeon 监狱=prison 竞技场=arena 战场=battlefield 墓地=graveyard 太空=outer space 星球=planet 星空=starry sky 月亮=moon 太阳=sun 星星=stars 彩虹=rainbow 街道=street 花园=garden 房间=room 走廊=corridor 屋顶=rooftop 竹林=bamboo forest 田野=field 夜晚=at night 晚上=at night 白天=daytime 黄昏=at sunset 日落=sunset 清晨=early morning 下雪=snowing 下雨=raining 雾=fog 冬天=winter 秋天=autumn 春天=spring 夏天=summer 未来城市=futuristic city 赛博朋克=cyberpunk
火=fire 火焰=flames 火球=fireball 火箭=fire arrow 冰=ice 冰锥=ice spike 冰霜=frost 雪花=snowflake 雷=lightning 闪电=lightning bolt 雷电=lightning 毒=poison 毒雾=poison cloud 光=light 圣光=holy light 光环=halo 暗影=shadow 黑暗=dark 风=wind 龙卷风=tornado 水=water 水流=water stream 岩浆=lava 熔岩=lava 地震=earthquake 爆炸=explosion 治疗=healing 护盾=magic shield 护罩=barrier 陨石=meteor 流星=meteor 剑气=sword slash wave 斩击=slash 冲刺=dash 诅咒=curse 祝福=blessing 魔法=magic 魔法阵=magic circle 召唤=summoning 隐身=invisibility 加速=speed boost 血=blood 心=heart 爱心=heart 能量=energy 粒子=particles 烟雾=smoke 气泡=bubbles
红=red 红色=red 蓝=blue 蓝色=blue 绿=green 绿色=green 黄=yellow 黄色=yellow 紫=purple 紫色=purple 橙色=orange 粉色=pink 粉红色=pink 黑=black 黑色=black 白=white 白色=white 灰色=gray 棕色=brown 金色=golden 银色=silver 青色=cyan 彩色=colorful 透明=transparent 深色=dark 浅色=light colored 深蓝色=dark blue 浅蓝色=light blue 深红色=dark red
金=gold 银=silver 铜=bronze 铁=iron 钢=steel 木=wood 木头=wooden 木制=wooden 石制=stone 皮革=leather 玻璃=glass 金属=metal 黄金=golden 冰做的=made of ice 骨制=bone 布=cloth 丝绸=silk 玉=jade
大=big 小=small 巨大=giant 巨型=giant 迷你=tiny 长=long 短=short 高=tall 圆=round 圆形=round 方形=square 尖=pointed 厚=thick 细=thin 胖=chubby 瘦=slim 古老=ancient 旧=old 破旧=worn 破碎=broken 生锈=rusty 崭新=brand new 华丽=ornate 精美=exquisite 简单=simple 可爱=cute 帅气=handsome 漂亮=beautiful 美丽=beautiful 恐怖=scary 可怕=scary 邪恶=evil 神圣=holy 神秘=mysterious 魔法的=magical 发光=glowing 闪亮=shiny 闪闪发光=sparkling 燃烧=burning 着火=on fire 冰冻=frozen 有毒=poisonous 剧毒=highly poisonous 强大=powerful 传说=legendary 史诗=epic 稀有=rare 普通=common 高级=high-class 愤怒=angry 生气=angry 开心=happy 微笑=smiling 悲伤=sad 睡觉=sleeping 年轻=young 年老=old 勇敢=brave 机械=mechanical 蒸汽朋克=steampunk 科幻=sci-fi 奇幻=fantasy 中世纪=medieval 古代=ancient 古风=ancient chinese style 中国风=chinese style 日式=japanese style 西方=western 未来=futuristic 哥特=gothic Q版=chibi 黑暗风=dark fantasy 温馨=cozy 热闹=lively 荒凉=desolate 宁静=peaceful
戴着=wearing 穿着=wearing 戴=wearing 穿=wearing 拿着=holding 拿=holding 手持=holding 握着=holding 举着=raising 背着=carrying on the back 骑着=riding 坐在=sitting on 站在=standing on 飞=flying 飞行=flying 飞翔=flying 跑=running 奔跑=running 跳=jumping 跳跃=jumping 战斗=fighting 攻击=attacking 施法=casting a spell 睡着=asleep 带着=with 带=with 有=with 长着=with 装着=filled with 装满=full of 充满=full of 围绕=surrounded by 环绕=surrounded by 里=inside 里面=inside 上=on 上面=on top 旁边=beside 前面=in front 后面=behind 中=in 中的=in 天空中=in the sky 从=from 没有=without 不=not 和=and 与=and 或=or 以及=and 还有=and 双手=both hands 手=hand 头发=hair 长发=long hair 短发=short hair 金发=blonde hair 黑发=black hair 白发=white hair 红发=red hair 马尾=ponytail 胡子=beard 眼睛=eyes 大眼睛=big eyes 红眼睛=red eyes 尾巴=tail 角=horns 牙齿=teeth 爪子=claws 耳朵=ears 猫耳=cat ears 脸=face 身体=body 头=head 伤疤=scar 纹身=tattoo 花纹=ornament 图案=pattern 符文=runes 边框=trim 镶嵌=inlaid with 镶着=inlaid with 丝带=ribbon
一个= 一把= 一只= 一位= 一名= 一瓶=a bottle of 一座= 一棵= 一条= 一本= 一张= 一件= 一顶= 一双=a pair of 一对=a pair of 一群=a group of 一堆=a pile of 两个=two 三个=three 两把=two 正在= 的= 地= 得= 着= 了= 是= 在=at 请= 画= 帮我= 我要= 我想要= 生成= 那种= 感觉= 风格=style 看起来=looking 非常=very 很=very 特别=very 超级=super 有点=slightly 微微=slightly 半透明=translucent 青铜=bronze 古铜=bronze 古=ancient 剑柄=sword hilt 剑刃=blade edge 刀刃=blade edge 手柄=handle 把手=handle 瓶身=bottle body 瓶塞=cork 木塞=cork 龙纹=dragon ornament 雷霆=thunder 寒冰=ice 烈焰=blazing flames 魔法少女=magical girl 小=small 大=big 机甲=mecha 坦克=tank 汽车=car 飞机=airplane 火车=train 电脑=computer 手机=phone 女战士=female warrior 女骑士=female knight 女法师=female mage 女孩子=girl 男孩子=boy 小女孩=little girl 小男孩=little boy 小猫=kitten 小狗=puppy 小鸟=little bird 圣诞树=christmas tree 雪人=snowman 灵魂=soul 鬼火=ghost fire 骷髅王=skeleton king 树人=treant 魔像=golem 冰川=glacier 地狱=hell 天堂=heaven 沙滩=beach 小溪=stream 山谷=valley 悬崖=cliff 石桥=stone bridge 石板路=stone path 台阶=stairs 柱子=pillar 窗户=window 地板=floor 天花板=ceiling
"""
WORDS: dict[str, str] = {}
for _p in _W.replace("\n", " ").split(" "):
    if "=" in _p:
        _k, _cur = _p.split("=", 1)
        WORDS[_k] = _cur
    elif _p and WORDS:         # values with spaces continue here
        WORDS[_k] += " " + _p
_MAX = max(map(len, WORDS))
CJK = re.compile(r"[\u3400-\u9fff]")
_PUNCT = {"，": ", ", "。": ", ", "、": ", ", "；": ", ", "！": ", ", "？": ", ", "：": ", ", "（": " (", "）": ") ", "“": " ", "”": " "}


def has_chinese(text: str) -> bool:
    return bool(CJK.search(text or ""))


# a phrase that starts with one of these and ends with 的 describes what follows: in English it goes behind the noun
_BEHIND = ("wearing", "holding", "raising", "carrying", "riding", "sitting", "standing", "with", "without", "filled", "full of", "surrounded", "inlaid", "in the sky", "at night", "at sunset")

_ADJ = set("red blue green yellow purple orange pink black white gray brown golden silver cyan colorful dark big small giant tiny long short tall round pointed old new ancient cute glowing shiny".split())


def _order(tokens: list[str]) -> str:
    """tokens of one comma part, "\0" marks 的."""
    parts, cur = [], []
    for t in tokens:
        if t == "\0":
            parts.append((" ".join(cur), True))
            cur = []
        else:
            cur.append(t)
    parts.append((" ".join(cur), False))
    if not parts[-1][0]:
        return " ".join(p for p, _ in parts if p)
    for i in range(len(parts) - 2, 0, -1):      # "wearing red 的 hat 的 witch": the inner 的 belongs to the hat
        a, b = parts[i - 1], parts[i]
        if a[1] and b[1] and a[0].startswith(_BEHIND) and a[0].split(" ")[-1] in _ADJ:
            parts[i - 1:i + 1] = [(a[0] + " " + b[0], True)]
    front = [p for p, de in parts if p and not (de and p.startswith(_BEHIND))]
    behind = [p for p, de in parts if p and de and p.startswith(_BEHIND)]
    # "wearing a red cape 的": what stands between the verb and 的 stays together, also over an inner 的
    return " ".join(front + behind)


def translate(text: str) -> tuple[str, list[str]]:
    """(English, words that are not in the list)."""
    out, unknown, i, run = [], [], 0, ""
    s = str(text or "").strip()

    def flush():
        nonlocal run
        if run:
            unknown.append(run)
            run = ""
    while i < len(s):
        ch = s[i]
        if CJK.match(ch) or (ch == "Q" and s[i:i + 2] == "Q版"):
            for n in range(min(_MAX, len(s) - i), 0, -1):
                w = s[i:i + n]
                if w in WORDS:
                    flush()
                    if WORDS[w].strip() or w == "的":
                        out.append(WORDS[w].strip() or "\0")
                    i += n
                    break
            else:
                run += ch
                i += 1
            continue
        flush()
        if ch in _PUNCT:
            out.append(_PUNCT[ch].strip() or "")
            i += 1
        else:
            j = i
            while j < len(s) and not CJK.match(s[j]) and s[j] not in _PUNCT:
                j += 1
            out.append(s[i:j].strip())
            i = j
    flush()
    segs, seg = [], []
    for x in [*out, ","]:
        if x == ",":
            if seg:
                segs.append(_order(seg))
            seg = []
        elif x:
            seg.append(x)
    en = re.sub(r"\s+([,)])", r"\1", ", ".join(segs))
    en = re.sub(r"(,\s*)+", ", ", en).strip(" ,")
    return en, list(dict.fromkeys(unknown))


def prompt(kind: str, style: str, words: str, *, sd: bool) -> tuple[str, str]:
    """(positive, negative) for an image model. sd: keyword style for Stable Diffusion; else a sentence for chat-like models."""
    k, st = KIND[kind], STYLE[style]
    x = words.strip().rstrip(".。")
    x = re.sub(r"^(a|an|the)\s+", "", x, flags=re.I) if "a single {x}" in k["sd"] and sd or "one {x}" in k["talk"] and not sd else x
    neg = ", ".join(v for v in (NEG, st["neg"], "" if k["cut"] else "people" if kind == "scene" else "") if v)
    if sd:
        return f"{k['sd'].format(x=x)}, {st['sd']}", neg
    return f"Draw {k['talk'].format(x=x)}. Style: {st['sd']}. No text, no watermark, one picture only.", neg
