"""Browser test of the library, Remix, AI flow, connections, environments and settings (Playwright), self-contained:
starts the studio in-process with a fake AI server (tests/fake_ai_server.py). Screenshots: tests/ui_screens/wb_*.png.

    python tests/ui_workbench_playwright.py
"""
import os
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "ui_screens"
OUT.mkdir(exist_ok=True)
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
ERRORS = []


def start():
    w = tempfile.mkdtemp(prefix="artstudio-wb-")
    os.environ.update(ARTSTUDIO_WORKSPACE=w + "/ws", ARTSTUDIO_CONFIG=w + "/config.json", ARTSTUDIO_SECRETS=w + "/secrets.json",
                      ARTSTUDIO_CODEX=f"{sys.executable} {ROOT / 'tests' / 'fake_codex.py'}")
    import fake_ai_server
    from artstudio.config import load_config
    from artstudio.server.app import make_server, publish_server_info
    from artstudio.service import Studio
    cfg = load_config()
    cfg.comfyui.url = "http://127.0.0.1:9"
    cfg.envs.root = w + "/envs"
    s = Studio(cfg, workers=2)
    pid = s.ws.create_project("Dungeon RPG")["id"]
    cid = s.ws.create_character(pid, "Knight", direction_mode="side2")["id"]
    s.import_knight_sample(pid, cid, ["idle", "run", "light"])
    ids = {n: s.procedural(pid, b, {}, n)["id"] for b, n in (("potion", "Health potion"), ("fireball", "Fireball"), ("chest", "Chest"), ("ui_frame", "Slot frame"), ("weapon_icon", "Iron sword"))}
    srv = make_server(s, "127.0.0.1", 0)
    publish_server_info(s, srv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fsrv, furl = fake_ai_server.serve()
    return s, pid, ids, f"http://127.0.0.1:{srv.server_address[1]}/", furl


def page_for(b, url, lang="en", theme="dark", w=1500, h=950):
    ctx = b.new_context(viewport={"width": w, "height": h})
    ctx.add_init_script(f"try{{localStorage.setItem('artstudio.lang','{lang}');localStorage.setItem('artstudio.theme','{theme}')}}catch(e){{}}")
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: ERRORS.append(str(e)))
    pg.on("console", lambda m: ERRORS.append(m.text) if m.type == "error" and "400" not in m.text else None)
    pg.goto(url)
    return pg


def nav(pg, section, tab=None):
    pg.locator(".side").get_by_role("button", name=section).first.click()
    if tab:
        pg.locator("#subnav").get_by_role("tab", name=tab, exact=True).click()


def main():
    s, pid, ids, url, furl = start()
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = page_for(b, url)
        shot = lambda n: pg.screenshot(path=str(OUT / f"wb_{n}.png"))  # noqa: E731
        # ---- library: details, favourite, multi-select, collection, delete + undo
        nav(pg, "Asset manager")
        L = pg.locator("#tab-library")
        expect(L.locator(".asset")).to_have_count(8, timeout=20000)
        L.locator(".asset", has_text="Health potion").click()
        expect(L.locator(".libside .iname")).to_have_value("Health potion")
        pg.keyboard.press("f")
        expect(L.locator(".ri", has_text="Favourites").locator(".n")).to_have_text("1")
        L.locator(".asset", has_text="Fireball").click()
        L.locator(".asset", has_text="Chest").click(modifiers=["Control"])
        expect(L.locator(".batchbar")).to_contain_text("2 selected")
        L.locator(".batchbar select").first.select_option("+")
        pg.locator("dialog input").fill("Boss 1")
        pg.locator("dialog").get_by_role("button", name="Create with 2 assets").click()
        expect(L.locator(".asset")).to_have_count(2)
        shot("library")
        L.locator(".ri", has_text="All assets").click()
        L.locator("#libSearch").fill("chest")
        expect(L.locator(".asset")).to_have_count(1)
        L.locator(".asset").click()
        pg.keyboard.press("Delete")
        pg.locator("#toast").get_by_role("button", name="Undo").click()
        expect(L.locator(".asset")).to_have_count(1, timeout=10000)
        assert s.ws.get_asset(pid, ids["Chest"])
        L.locator(".chip", has_text="clear").click()
        # ---- remix: look, step, parameters, undo, layer another asset, save, batch looks
        L.locator(".asset", has_text="Health potion").click()
        L.locator(".libside").get_by_role("button", name="✦ Remix").click()
        R = pg.locator("#tab-remix")
        expect(R.locator(".look img")).to_have_count(20, timeout=30000)
        R.locator(".lookb", has_text="Ice").click()
        expect(R.locator(".stp")).to_have_count(1)
        R.locator("#rmxAdd").click()
        pg.locator("dialog [data-op=outline]").click()
        expect(R.locator(".stp.open")).to_contain_text("Outline")
        R.locator(".stp.open").get_by_label("Width").first.fill("3")
        R.locator("#rmxAdd").click()
        pg.locator("dialog [data-op=layer]").click()
        pg.locator("dialog .asset", has_text="Slot frame").click()
        R.locator(".stp.open").get_by_role("radio", name="behind").click()
        pg.wait_for_timeout(900)
        expect(R.locator(".rstage .errbox")).to_have_count(0)
        shot("remix")
        R.locator(".stph").first.click()
        pg.keyboard.press("Control+z")
        pg.keyboard.press("Control+z")
        expect(R.locator(".stp")).to_have_count(2)
        R.get_by_label("Name", exact=True).fill("Frost potion")
        R.locator("#rmxSave").click()
        expect(R.locator("#rmxOut")).to_contain_text("Saved", timeout=20000)
        made = next(a for a in s.ws.list_assets(pid) if a["name"] == "Frost potion")
        assert [x["op"] for x in made["remix"]["chain"]] == ["gradient_map", "outline"], made["remix"]
        assert made["remix"]["chain"][1]["width"] == 3
        for k in ("Fire", "Poison"):
            R.get_by_label(f"Tick {k}").check()
        R.get_by_role("button", name="Make 2 new assets").click()
        expect(R.locator(".lookbar .mini")).to_have_count(2, timeout=30000)
        # ---- connections: add an API, a wrong key is reported, then the right one
        nav(pg, "System & settings", "Connections")
        C = pg.locator("#tab-connections")
        C.locator("[data-type=openai_image]").click()
        D = pg.locator("dialog")
        D.get_by_label("Name", exact=True).fill("My gateway")
        D.get_by_label("Address").fill(furl + "/v1")
        D.get_by_label("API key").fill("wrong")
        D.get_by_role("button", name="Test & list models").click()
        expect(D).to_contain_text("The key was refused")
        D.get_by_label("API key").fill("test-key-123")
        D.get_by_role("button", name="Test & list models").click()
        expect(D).to_contain_text("2 models")
        D.get_by_label("Model", exact=True).fill("pix-1")
        shot("connection_form")
        D.get_by_role("button", name="Save").click()
        expect(C.locator(".profc")).to_contain_text("key …-123")
        assert "test-key-123" not in Path(os.environ["ARTSTUDIO_CONFIG"]).read_text(encoding="utf-8")
        assert "test-key-123" not in pg.content()
        cid = s.cfg.connections[0]["id"]
        # ---- AI flow: route, hold; AI redraw waits, is changed and let go; the prompt is on record
        nav(pg, "AI flow")
        F = pg.locator("#tab-flow")
        F.locator("#route-remix").select_option(cid)
        pg.wait_for_timeout(500)
        F.locator("#holdSeg button", has_text="All jobs").click()
        expect(F).to_contain_text("until you have looked at the prompt")
        shot("flow")
        nav(pg, "AI flow", "Profiles & rules")
        pg.locator("#tab-profiles [data-scope='*'] textarea").first.fill("dark fantasy")
        pg.locator("#tab-profiles [data-scope='*']").get_by_role("button", name="Save").click()
        pg.locator("#newProfile").click()
        D.get_by_label("Name", exact=True).fill("Big")
        D.get_by_label("Generator").select_option(cid)
        D.locator("[data-p=size]").fill("2048x2048")
        D.get_by_role("button", name="Save profile").click()
        expect(pg.locator("#tab-profiles .profc")).to_contain_text("size=2048x2048")
        shot("profiles")
        nav(pg, "Asset manager", "Library")
        L.locator(".ri", has_text="All assets").click()
        L.locator(".asset", has_text="Fireball").click()
        pg.keyboard.press("r")
        R.locator(".aicard summary").click()
        R.get_by_label("What should change").fill("make it blue")
        R.get_by_role("button", name="Redraw (1 call)").click()
        expect(R.locator(".aicard .jobline")).to_contain_text("Waiting for your go")
        expect(pg.locator("#nHeld")).to_have_text("1", timeout=10000)
        nav(pg, "AI flow", "Queue & runs")
        Q = pg.locator("#tab-queue")
        Q.locator(".jobc.held .jobh").click()
        Q.locator(".jform textarea").fill('{"work_size": 768, "size": "768x768"}')
        Q.get_by_role("button", name="Save and let it go").click()
        expect(Q.locator(".jobc.succeeded", has_text="AI redraw")).to_be_visible(timeout=30000)
        expect(Q.locator(".tcall")).to_have_count(1, timeout=10000)
        expect(Q.locator(".tcall summary")).to_contain_text("dark fantasy")
        expect(Q.locator(".tcall img")).to_be_visible()
        shot("queue")
        Q.locator("#qPause").click()
        expect(Q).to_contain_text("The queue is paused")
        Q.locator("#qPause").click()
        # ---- settings: change, validation message, in use at once
        nav(pg, "System & settings", "Settings")
        T = pg.locator("#tab-settings")
        T.locator("[data-key='comfyui.job_timeout_s'] input").fill("5")
        T.locator("#saveSettings").click()
        expect(pg.locator("#toast")).to_contain_text("must be between")
        T.locator("[data-key='comfyui.job_timeout_s'] input").fill("1200")
        T.locator("#saveSettings").click()
        expect(pg.locator("#toast")).to_contain_text("Saved and in use")
        assert s.cfg.comfyui.job_timeout_s == 1200
        # ---- environments: explains before installing; cancel does nothing
        nav(pg, "System & settings", "Environments")
        E = pg.locator("#tab-envs")
        E.locator("#installComfy").click(timeout=20000)
        expect(D).to_contain_text("changes nothing else on this computer")
        D.get_by_role("button", name="Cancel").click()
        assert not [j for j in s.jobs.list() if j["kind"] == "env_install"]
        shot("envs")
        # ---- Pixel Forge ideas
        nav(pg, "Pixel Forge")
        pg.locator("#forgeIdeas").click()
        expect(D.locator(".idea")).to_have_count(12, timeout=60000)
        shot("ideas")
        D.locator(".idea button").first.click()
        # ---- trash
        s.library.batch(pid, "delete", [ids["Iron sword"]])
        nav(pg, "Asset manager", "Trash & disk space")
        X = pg.locator("#tab-storage")
        X.locator(".titem").click()
        X.get_by_role("button", name="Put back (1)").click()
        expect(X).to_contain_text("The trash is empty", timeout=10000)
        # ---- Chinese, light, narrow: every new page renders, nothing wider than the window
        for lang, theme, w in (("zh-CN", "light", 1500), ("zh-CN", "dark", 1100), ("en", "light", 400)):
            q = page_for(b, url, lang, theme, w)
            q.wait_for_timeout(700)
            for t in ("inbox", "library", "remix", "flow", "queue", "profiles", "envs", "connections", "settings", "storage", "prop3d", "generate", "forge", "export"):
                q.evaluate(f"studioShowTab('{t}'" + (f", {{assets: ['{ids['Fireball']}']}}" if t == "remix" else "") + ")")
                q.wait_for_timeout(900)
                over = q.evaluate("(() => { const m = document.getElementById('mainScroll'); return m.scrollWidth - m.clientWidth; })()")
                over = max(over, q.evaluate("document.documentElement.scrollWidth - innerWidth"))
                assert over <= 1, f"{t} is {over}px wider than the window at {w}px"
                q.screenshot(path=str(OUT / f"wb_{lang}_{theme}_{w}_{t}.png"))
                txt = q.locator(f"#tab-{t}").inner_text()
                assert not any(x in txt for x in ("null", "undefined", "[object", "NaN")), f"{t}: {txt[:3000]}"
                if lang != "en":
                    assert any("\u4e00" <= ch <= "\u9fff" for ch in txt), t
            q.context.close()
        b.close()
    if ERRORS:
        print("Console errors:", *ERRORS, sep="\n  ")
        sys.stdout.flush()
        os._exit(1)
    print("Workbench UI test passed; screenshots in", OUT, flush=True)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        import traceback
        traceback.print_exc()
        print(*ERRORS, sep="\n")
        sys.stdout.flush()
        os._exit(1)
    os._exit(0)
