"""Asset manager (P2): mounted sources, linked vs owned assets, unmount/remount, fork, migration, AssetIndex,
generator requirements. Uses the synthetic fixture packs from test_packs (geometric fixtures, no third-party art)."""
import json
import os
import unittest
from pathlib import Path

from helpers import cleanup, studio, temp_workspace
from PIL import Image
from test_packs import blob, make_fixture_packs

from artstudio import ops
from artstudio.animation import edit_frames
from artstudio.assets import index, sources
from artstudio.procedural import available_builders
from artstudio.util import StudioError


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_workspace()
        self.packs = make_fixture_packs(self.tmp / "packs")
        self.env = {k: os.environ.get(k) for k in ("ARTSTUDIO_PACKS_DIR", "ARTSTUDIO_CHARKIT_DIR", "ARTSTUDIO_ASSETS_LOCAL")}
        os.environ["ARTSTUDIO_ASSETS_LOCAL"] = str(self.tmp / "assets_local")   # never the developer's real folder
        os.environ["ARTSTUDIO_PACKS_DIR"] = str(self.packs)
        os.environ["ARTSTUDIO_CHARKIT_DIR"] = str(self.tmp / "no-charkit")
        self.s = studio(self.tmp / "ws")
        self.pid = self.s.ws.create_project("Sources")["id"]

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cleanup(self.tmp)

    def unmount(self):
        os.environ["ARTSTUDIO_PACKS_DIR"] = str(self.tmp / "empty")

    def mount(self):
        os.environ["ARTSTUDIO_PACKS_DIR"] = str(self.packs)

    def test_descriptors_and_mount_state(self):
        ids = {s.id for s in sources.sources()}
        self.assertEqual(ids, {"tiny-rpg", "craftpix-dungeon", "pvfx-foundry"})          # craftpix-base not mounted
        missing = {t["id"]: t for t in sources.not_installed()}
        self.assertIn("craftpix-base", missing)
        self.assertIn("setup_character_base", missing["craftpix-base"]["install"])
        self.assertNotIn("character_kit", available_builders())                        # generator needs craftpix-base
        self.assertIn("potion", available_builders())
        r = ops.call(self.s, "source_list", {})
        self.assertEqual({x["id"] for x in r["sources"]}, ids)

    def test_link_has_no_frames_in_project_and_unmount_hides_it(self):
        r = self.s.import_pack(self.pid, "tiny-rpg", tags=["soldier"])
        self.assertEqual(r["ownership"], "linked")
        proj = self.s.ws.project_dir(self.pid)
        self.assertFalse(any((proj / "assets").glob("*/frames/*.png")))                 # nothing copied into the project
        self.assertEqual(len(list((proj / "links").glob("*.json"))), len(r["imported"]))
        a = self.s.ws.get_asset(self.pid, r["imported"][0])
        self.assertEqual(a["ownership"], "linked")
        self.assertTrue((self.s.ws.asset_dir(self.pid, a["id"]) / a["animation"]["frames"][0]["file"]).is_file())
        self.assertEqual(len(self.s.ws.list_characters(self.pid)), 1)
        # unplug assets_local: linked assets, their characters and the sources disappear; the frame cache is deleted
        self.unmount()
        self.assertEqual(self.s.ws.list_assets(self.pid), [])
        self.assertEqual(self.s.ws.list_characters(self.pid), [])
        self.assertFalse(self.s.ws.linked_cache_dir(self.pid, a["id"]).exists())
        with self.assertRaises(StudioError) as e:
            self.s.ws.get_asset(self.pid, a["id"])
        self.assertEqual(e.exception.code, "source_unmounted")
        self.assertEqual(ops.call(self.s, "source_list", {})["sources"], [])
        self.assertEqual(ops.call(self.s, "asset_search", {"project": self.pid})["count"], 0)
        # plug it back in: everything returns (cache rebuilt from the source)
        self.mount()
        self.assertEqual(len(self.s.ws.list_assets(self.pid)), len(r["imported"]))
        self.assertEqual(len(self.s.ws.list_characters(self.pid)), 1)

    def test_linked_is_read_only_fork_is_owned(self):
        aid = self.s.import_pack(self.pid, "tiny-rpg", ["orc/walk"])["imported"][0]
        a = self.s.ws.get_asset(self.pid, aid)
        with self.assertRaises(StudioError) as e:
            edit_frames(self.s.ws, a, "delete", index=0)
        self.assertEqual(e.exception.code, "linked_readonly")
        a["tags"] = a["tags"] + ["boss"]                     # metadata edits are kept in the link record
        self.s.ws.save_asset(a)
        self.assertIn("boss", self.s.ws.get_asset(self.pid, aid)["tags"])
        b = ops.call(self.s, "asset_fork", {"project": self.pid, "asset": aid, "name": "Orc walk (mine)"})
        self.assertEqual(b["ownership"], "owned")
        self.assertEqual(b["derived_from"]["item_id"], "orc/walk")
        n = len(b["animation"]["frames"])
        b = edit_frames(self.s.ws, b, "delete", index=0)
        self.assertEqual(len(b["animation"]["frames"]), n - 1)
        self.unmount()
        self.assertEqual([x["id"] for x in self.s.ws.list_assets(self.pid)], [b["id"]])  # the owned copy stays

    def test_copy_only_for_redistributable_sources(self):
        with self.assertRaises(StudioError) as e:
            self.s.import_pack(self.pid, "tiny-rpg", ["orc/walk"], link=False)
        self.assertEqual(e.exception.code, "not_redistributable")
        r = self.s.import_pack(self.pid, "pvfx-foundry", ["fire/fireball-impact"], link=False)
        self.assertEqual(r["ownership"], "owned")
        self.assertTrue((self.s.ws.project_dir(self.pid) / "assets" / r["imported"][0] / "asset.json").is_file())

    def test_user_source_descriptor(self):
        d = self.packs / "my-icons"
        (d / "potions").mkdir(parents=True)
        blob(16, 16, [(3, 3, 12, 12)]).save(d / "potions" / "red.png")
        Image.new("RGBA", (48, 16)).save(d / "spark_strip.png")
        (d / "source.json").write_text(json.dumps({
            "id": "my-icons", "title": "My icons", "adapter": "image_folder", "license": "mine", "redistributable": True,
            "config": {"tags": ["icon"], "cell": [16, 16]}}), encoding="utf-8")
        s = sources.get("my-icons")
        self.assertTrue(s.mounted)
        its = {i["id"]: i for i in sources.items(s)}
        self.assertEqual(set(its), {"potions/red", "spark_strip"})
        self.assertEqual(its["spark_strip"]["frames"], 3)
        self.assertIn("potions", its["potions/red"]["tags"])
        r = self.s.import_pack(self.pid, "my-icons", ["potions/red"])
        self.assertEqual(index.search(self.s, self.pid, source="my-icons")["count"], 1)
        self.assertEqual(r["ownership"], "linked")
        (d / "source.json").write_text(json.dumps({"id": "Bad Id", "title": "x", "adapter": "image_folder"}), encoding="utf-8")
        self.assertNotIn("Bad Id", {x.id for x in sources.sources()})       # bad descriptors are skipped, not fatal

    def test_unrecognised_folder_three_choices(self):
        # a pack copied in by hand (no source.json): listed as unrecognised, nothing shown, nothing written
        dun = self.packs / "craftpix-dungeon"
        (dun / "source.json").unlink()
        manual = self.packs / "my-strips"
        manual.mkdir()
        Image.new("RGBA", (64, 16)).save(manual / "coin.png")
        junk = self.packs / "notes"
        junk.mkdir()
        (junk / "readme.txt").write_text("x", encoding="utf-8")
        un = {u["folder"]: u for u in sources.unrecognised()}
        self.assertEqual(set(un), {"packs/craftpix-dungeon", "packs/my-strips", "packs/notes"})
        self.assertEqual(un["packs/craftpix-dungeon"]["template"], "craftpix-dungeon")
        self.assertIsNone(un["packs/my-strips"]["template"])
        self.assertNotIn("craftpix-dungeon", {s.id for s in sources.sources()})
        # all three actions are human decisions
        with self.assertRaises(StudioError) as e:
            ops.call(self.s, "source_apply_template", {"folder": "packs/craftpix-dungeon"})
        self.assertEqual(e.exception.code, "human_only")
        # 1) apply the matching template
        r = ops.call(self.s, "source_apply_template", {"folder": "packs/craftpix-dungeon"}, human=True)
        self.assertEqual(r["items"], len(sources.items(sources.get("craftpix-dungeon"))))
        self.assertTrue((dun / "source.json").is_file())
        # 2) fill one in by hand — checked against the folder before it is saved
        bad = {"id": "coins", "title": "Coins", "adapter": "effect_frames"}
        with self.assertRaises(StudioError) as e:
            ops.call(self.s, "source_create", {"folder": "packs/my-strips", "descriptor": bad}, human=True)
        self.assertEqual(e.exception.code, "layout_mismatch")
        good = {"id": "coins", "title": "Coins", "adapter": "image_folder", "license": "mine",
                "config": {"cell": [16, 16], "tags": ["coin"]}}
        ops.call(self.s, "source_create", {"folder": "packs/my-strips", "descriptor": good}, human=True)
        self.assertEqual(sources.find_item(sources.get("coins"), "coin")["frames"], 4)
        with self.assertRaises(StudioError) as e:   # ids stay unique across folders
            ops.call(self.s, "source_create", {"folder": "packs/notes", "descriptor": dict(good)}, human=True)
        # 3) ignore
        ops.call(self.s, "source_ignore", {"folder": "packs/notes"}, human=True)
        self.assertEqual(sources.unrecognised(), [])
        ops.call(self.s, "source_ignore", {"folder": "packs/notes", "undo": True}, human=True)
        self.assertEqual([u["folder"] for u in sources.unrecognised()], ["packs/notes"])
        with self.assertRaises(StudioError):   # only scanned folders can be written
            ops.call(self.s, "source_ignore", {"folder": "../outside"}, human=True)

    def test_character_base_found_by_descriptor_not_by_name(self):
        from artstudio.charkit.base import base_dir
        os.environ.pop("ARTSTUDIO_CHARKIT_DIR", None)
        al = self.tmp / "al"
        body = al / "my-base-bodies"
        for sex in ("male", "female"):
            (body / sex / "PNG").mkdir(parents=True)
        os.environ["ARTSTUDIO_ASSETS_LOCAL"] = str(al)
        self.assertNotIn("character_kit", available_builders())
        self.assertEqual(sources.unrecognised()[-1]["template"], "craftpix-base")
        sources.apply_template("my-base-bodies")
        self.assertEqual(base_dir().resolve(), body.resolve())
        self.assertIn("character_kit", available_builders())

    def test_index_filters_and_source_items(self):
        self.s.import_pack(self.pid, "tiny-rpg", ["orc/walk"])
        self.s.procedural(self.pid, "potion")
        r = index.search(self.s, self.pid)
        self.assertEqual({x["ownership"] for x in r["assets"]}, {"linked", "owned"})
        self.assertEqual(index.search(self.s, self.pid, tags=["orc"])["count"], 1)
        self.assertEqual(index.search(self.s, self.pid, ownership="owned")["assets"][0]["type"], "item")
        r = index.search(self.s, self.pid, source="tiny-rpg", include_source_items=True)
        self.assertNotIn("orc/walk", [x["item_id"] for x in r["source_items"]])
        self.assertIn("soldier/idle", [x["item_id"] for x in r["source_items"]])

    def test_migrate_copied_pack_items_to_links(self):
        own = self.s.import_pack(self.pid, "pvfx-foundry", ["fire/fireball-impact"], link=False)["imported"][0]
        dry = ops.call(self.s, "assets_migrate_links", {"project": self.pid})
        self.assertEqual(dry["would_link"], [own])
        with self.assertRaises(StudioError) as e:
            ops.call(self.s, "assets_migrate_links", {"project": self.pid, "confirm": True})
        self.assertEqual(e.exception.code, "human_only")
        done = ops.call(self.s, "assets_migrate_links", {"project": self.pid, "confirm": True}, human=True)
        self.assertEqual(done["linked"], [own])
        self.assertFalse((self.s.ws.project_dir(self.pid) / "assets" / own).exists())
        self.assertTrue(any((self.s.ws.root / "tmp" / "trash").iterdir()))
        a = self.s.ws.get_asset(self.pid, own)                                       # same id, now a link
        self.assertEqual((a["ownership"], a["link"]["item_id"]), ("linked", "fire/fireball-impact"))

    def test_backup_excludes_linked_cache(self):
        self.s.import_pack(self.pid, "tiny-rpg", ["orc/walk"])
        self.s.ws.list_assets(self.pid)
        import zipfile
        z = zipfile.ZipFile(self.s.ws.backup(self.tmp / "b.zip"))
        names = z.namelist()
        self.assertFalse([n for n in names if n.startswith("cache/")])
        self.assertTrue([n for n in names if "/links/" in n])


if __name__ == "__main__":
    unittest.main()
