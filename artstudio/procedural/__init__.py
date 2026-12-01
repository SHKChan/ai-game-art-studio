"""Procedural builders for Pixel Forge. Each builder is a deterministic generator of pixel-engine tool
calls (DESCRIPTION, PARAMS, ASSET_TYPE, build(**params) -> list[call]). The engine executes them,
stores the layered document and records its own replayable `doc.recipe`."""
from importlib import import_module

_NAMES = ["potion", "chest", "chest_open", "fireball", "sword_slash", "ice_spear", "hero_shrine",
          "heal", "buff_aura", "lightning_strike", "shield_barrier", "frost_nova", "poison_cloud",
          # v0.6 — top-down grid skills, JRPG item / skill / status icons
          "lava_burn", "meteor", "fire_pillar", "earth_spike", "whirlpool", "gale", "ice_field", "holy_judgment",
          "dark_vortex", "life_drain",
          "weapon_icon", "armor_icon", "consumable_icon", "material_icon", "skill_icon", "status_icon",
          # v0.6 — UI kit
          "ui_panel", "ui_button", "ui_bar", "ui_frame", "ui_icon",
          # v0.7 — character kit (Craftpix base + class costumes; needs the local base pack)
          "character_kit"]
BUILDERS = {}
for _n in _NAMES:
    try:
        BUILDERS[_n] = import_module(f"{__name__}.{_n}")
    except ModuleNotFoundError as _e:  # builder not present in this build
        if _e.name != f"{__name__}.{_n}":
            raise


def available_builders(cfg=None) -> dict:
    """Builders whose REQUIRES_SOURCES (asset sources under assets_local) are mounted; the others are hidden."""
    from ..assets import sources as src
    mounted = set()
    for s in src.sources(cfg):
        mounted |= {s.id, *s.provides}
    return {k: b for k, b in BUILDERS.items() if set(getattr(b, "REQUIRES_SOURCES", ())) <= mounted}


_BUILD_CACHE: "dict[str, list]" = {}


def cached_build(name: str, params: dict | None = None) -> list:
    """Builders are deterministic, so the call list for (builder, params) is cached: in the Forge editor most
    changes are edits (speed, colours, outline …) that re-render the same calls. Returns a private copy."""
    import copy
    import json
    key = name + json.dumps(params or {}, sort_keys=True, default=str)
    if key not in _BUILD_CACHE:
        if len(_BUILD_CACHE) >= 64:
            _BUILD_CACHE.pop(next(iter(_BUILD_CACHE)))
        _BUILD_CACHE[key] = BUILDERS[name].build(**(params or {}))
    return copy.deepcopy(_BUILD_CACHE[key])
