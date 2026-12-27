"""Browser test of the AI easel, picture to 3D, live dashboard, skill composer and agent access (Playwright), self-contained:
mock ComfyUI + TripoSR double (TEST FIXTURES). Screenshots: tests/ui_screens/ez_*.png.

    python tests/ui_easy_playwright.py
"""
import sys
import threading
from pathlib import Path

import ui_workbench_playwright as W
from playwright.sync_api import expect, sync_playwright

ROOT, OUT = W.ROOT, W.OUT
nav, page_for = W.nav, W.page_for


def main():
    s, pid, ids, url, _ = W.start()
    sys.path.insert(0, str(ROOT / "mock_comfyui"))
    from server import serve
    from artstudio.envs import service
    from artstudio.providers.base import ProviderStatus
    s.registry.get("codex").status = lambda: ProviderStatus(False, "off", {})
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
        pg = page_for(b, url, "zh-CN")
        shot = lambda n: pg.screenshot(path=str(OUT / f"ez_{n}.png"))  # noqa: E731
        # ---- nothing installed: the preparation page
        nav(pg, "AI 画室")
        E = pg.locator("#tab-easy")
        expect(E.locator("#ezSetup")).to_have_text("一键准备好")
        expect(E).to_contain_text("没有检测到 NVIDIA 显卡")
        shot("setup")
        # ---- a server with models: draw
        srv = serve(0, None, "ok", step_delay=.12)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        s.cfg.comfyui.url = f"http://127.0.0.1:{srv.server_address[1]}"
        s.reload_providers()
        nav(pg, "AI 画室")
        E.locator(".ezk", has_text="怪物").click()
        E.locator("#ezText").fill("戴着皇冠的绿色史莱姆，饕餮")
        expect(E.locator(".ezhear")).to_contain_text("green slime wearing crown")
        expect(E.locator(".ezhear .warntext")).to_contain_text("饕餮")
        E.locator("#ezText").fill("戴着皇冠的绿色史莱姆")
        expect(E.locator(".ezhear .warntext")).to_have_count(0)
        shot("draw")
        E.locator("#ezGo").click()
        expect(E.locator(".lvpic img")).to_be_visible(timeout=15000)
        expect(E.locator(".lvfacts")).to_contain_text("还需")
        expect(pg.locator("#livePill")).to_be_visible()
        shot("drawing")
        pg.locator("#livePill").click()
        V = pg.locator("#tab-live")
        expect(V.locator(".lv.big .lvpic img")).to_be_visible(timeout=10000)
        expect(V).to_contain_text("第几遍")
        shot("live")
        nav(pg, "AI 画室")
        expect(E.locator(".ezpic")).to_have_count(2, timeout=30000)
        shot("pictures")
        # ---- use it
        E.locator(".ezpic").first.get_by_role("button", name="用这张").click()
        D = pg.locator("dialog")
        expect(D.locator(".ezbig img")).to_have_attribute("src", __import__("re").compile("^data:image"))
        pg.wait_for_timeout(400)
        shot("use")
        D.get_by_role("button", name="存入资源库").click()
        expect(D).to_have_count(0)
        assert any(a.get("easy") for a in s.ws.list_assets(pid))
        E.locator(".ezimg").first.click()
        D.locator("summary").click()
        expect(D).to_contain_text("Checkpoint")
        shot("words")
        pg.keyboard.press("Escape")
        E.locator(".ezpic").first.get_by_role("button", name="改一改").click()
        D.locator("textarea").fill("戴着皇冠的红色史莱姆")
        D.get_by_role("button", name="开始画").click()
        expect(E.locator(".ezpic")).to_have_count(4, timeout=30000)
        # ---- an error with buttons
        srv.shutdown()
        srv.server_close()
        bad = serve(0, None, "fail", step_delay=.001)
        threading.Thread(target=bad.serve_forever, daemon=True).start()
        s.cfg.comfyui.url = f"http://127.0.0.1:{bad.server_address[1]}"
        s.reload_providers()
        E.locator("#ezGo").click()
        expect(E.locator(".why")).to_contain_text("显卡内存不够了", timeout=15000)
        expect(E.locator(".why").get_by_role("button", name="画小一点")).to_be_visible()
        shot("error")
        # ---- picture → 3D
        d = s.envs.root / "TripoSR"
        for f in ("tsr/system.py", "weights/model.ckpt", "weights/config.yaml"):
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_text("", encoding="utf-8")
        (d / "studio_install.json").write_text('{"ok": true}', encoding="utf-8")
        s.envs._remember(triposr_python=sys.executable)
        fk = s.envs.root / "fk"
        fk.mkdir()
        (fk / "triposr_run.py").write_text((ROOT / "tests" / "fake_triposr.py").read_text(encoding="utf-8"), encoding="utf-8")
        service.HERE = fk
        pg.evaluate("(id) => window.studioShowTab('easy3d', {asset: id})", ids["Chest"])
        T = pg.locator("#tab-easy3d")
        expect(T.locator("#ez3Go")).to_be_enabled(timeout=10000)
        T.locator("#ez3Go").click()
        expect(T.locator("canvas.v3d")).to_be_visible(timeout=20000)
        pg.wait_for_timeout(700)
        lit = T.locator("canvas.v3d").evaluate("""c => { const g = c.getContext('webgl2'); const w = c.width, h = c.height, a = new Uint8Array(4*w*h); g.readPixels(0,0,w,h,g.RGBA,g.UNSIGNED_BYTE,a); let n = 0; for (let i = 3; i < a.length; i += 4) if (a[i]) n++; return n / (w*h); }""")
        assert .05 < lit < .9, f"3D view shows nothing: {lit}"
        shot("shape")
        with pg.expect_download() as dl:
            T.get_by_role("link", name="下载 3D 模型").click()
        assert Path(dl.value.path()).read_bytes()[:4] == b"glTF"
        # ---- skill composer
        nav(pg, "Pixel Forge" if pg.locator(".side").get_by_role("button", name="Pixel Forge").count() else "像素工坊", "技能合成")
        K = pg.locator("#tab-skills")
        expect(K.locator(".trow")).to_have_count(2, timeout=15000)
        pg.wait_for_timeout(1200)
        shot("skill")
        K.locator(".combo", has_text="霜火弹").click()
        expect(K.locator("#skName")).to_have_value("霜火弹")
        K.locator(".rec", has_text="连续落下").click()
        expect(K.locator(".trow")).to_have_count(5, timeout=10000)
        K.locator(".slotb").first.click()
        D.locator("[data-b=lightning_strike]").click()
        expect(K.locator(".slotb").first).to_contain_text("闪电")
        pg.wait_for_timeout(1500)
        bar = K.locator(".tbar").nth(1)
        bar.scroll_into_view_if_needed()
        pg.wait_for_timeout(500)
        box = bar.bounding_box()
        pg.mouse.move(box["x"] + 6, box["y"] + 8)
        pg.mouse.down()
        pg.mouse.move(box["x"] + 90, box["y"] + 8, steps=5)
        pg.mouse.up()
        expect(K).to_contain_text("已在时间轴上手动调整")
        K.locator(".tbar").nth(1).click()
        expect(K.locator("#skClip")).to_contain_text("出现时间")
        pg.wait_for_timeout(900)
        shot("skill_edit")
        K.locator("#skUndo").click()
        K.locator("#skName").fill("雷雨")
        K.locator("#skSave").click()
        expect(K).to_contain_text("在资源库中查看", timeout=10000)
        assert any(a["name"] == "雷雨" and a.get("skill") for a in s.ws.list_assets(pid))
        # ---- agent access
        nav(pg, "AI 流程", "Agent 接入")
        A = pg.locator("#tab-agents")
        expect(A).to_contain_text("Agent 可以做什么")
        A.locator("[data-right=review] .track").click()
        pg.wait_for_timeout(400)
        assert s.flow.rights()["review"] and not s.flow.rights()["install"]
        shot("agents")
        pg.context.close()
        # ---- every new page: both languages, both themes, three widths
        for lang, theme, w in (("en", "light", 1500), ("zh-CN", "dark", 1100), ("en", "dark", 400), ("zh-CN", "light", 400)):
            pg = page_for(b, url, lang, theme, w)
            expect(pg.locator("#projectSelect option")).to_contain_text(["Dungeon RPG"], timeout=15000)
            for tab in ("easy", "easy3d", "live", "skills", "agents"):
                pg.evaluate("(t) => window.studioShowTab(t)", tab)
                pg.wait_for_timeout(1300)
                r = pg.locator(f"#tab-{tab}")
                txt = r.inner_text()
                assert "undefined" not in txt and "null" not in txt and "NaN" not in txt, (tab, lang, txt[:400])
                if lang == "en":
                    import re
                    zh = re.findall(r"[\u3400-\u9fff]+", txt)
                    assert not [z for z in zh if z not in ("戴着皇冠的绿色史莱姆", "戴着皇冠的红色史莱姆", "雷雨", "本机", "个人")], (tab, zh)
                over = pg.evaluate("() => { const m = document.getElementById('mainScroll'); return Math.max(m.scrollWidth - m.clientWidth, document.querySelector('.main').getBoundingClientRect().right - innerWidth); }")
                assert over <= 1, f"{tab} {lang} {w}: {over}px too wide"
                pg.screenshot(path=str(OUT / f"ez_{lang}_{theme}_{w}_{tab}.png"))
            pg.context.close()
        b.close()
        bad.shutdown()
    assert not W.ERRORS, W.ERRORS
    print("ui easy: all pass")


if __name__ == "__main__":
    main()
