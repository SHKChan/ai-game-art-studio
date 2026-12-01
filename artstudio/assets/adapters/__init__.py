"""Generic source adapters. A source descriptor (``source.json``) names one adapter and gives it a ``config``
block; adapters hold no pack-specific names or tags, so a new pack of a known shape needs only a descriptor.

Interface: ``available(root, config) -> bool``, ``items(root, options, config) -> [item]``,
``load(item, root, options, config) -> {frames: [(RGBA, ms)], canvas, pivot, loop, source_file, ...}``.
"""
from . import character_strips, effect_frames, image_folder, layered_character, tiled_tmx

ADAPTERS = {m.NAME: m for m in (character_strips, tiled_tmx, effect_frames, image_folder, layered_character)}
