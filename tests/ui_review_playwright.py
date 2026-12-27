"""Browser test of the P4 review flow (Playwright), self-contained: seeds a temporary workspace with test fixtures
(tests/seed_review_demo.py: a 3D-pipeline character at its G3 gates via the fake Blender, three Pixel Forge assets
submitted for review), starts the studio in-process and drives the inbox, the four-direction review view (keyboard,
reason codes, annotation pin, rework / approve), the batch accept view and the board. Screenshots in dark / light
and English / Chinese go to tests/ui_screens/review_*.png.

    python tests/ui_review_playwright.py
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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))


def start():
    os.environ["ARTSTUDIO_WORKSPACE"] = tempfile.mkdtemp(prefix="artstudio-review-ui-")
    from seed_review_demo import seed
    from artstudio.config import load_config
    from artstudio.server.app import make_server, publish_server_info
    from artstudio.service import Studio
    s = Studio(load_config(), workers=1)
    info = seed(s)
    srv = make_server(s, "127.0.0.1", 0)
    publish_server_info(s, srv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return s, info, f"http://127.0.0.1:{srv.server_address[1]}/"


def page_for(b, url, lang="en", theme="dark", w=1440, h=900):
    ctx = b.new_context(viewport={"width": w, "height": h})
    ctx.add_init_script(f"try{{localStorage.setItem('artstudio.lang','{lang}');localStorage.setItem('artstudio.theme','{theme}')}}catch(e){{}}")
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: ERRORS.append(str(e)))
    pg.on("console", lambda m: ERRORS.append(m.text) if m.type == "error" else None)
    pg.goto(url)
    return pg


ERRORS = []


def main():
    s, info, url = start()
    pid, cid = info["project"], info["character"]
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = page_for(b, url)
        expect(pg.locator(".qitem")).to_have_count(5, timeout=20000)          # 4 G3 gates + 1 batch of 3 assets
        expect(pg.locator("#nInbox")).to_have_text("5")
        pg.screenshot(path=str(OUT / "review_inbox_dark_en.png"))
        pg.locator(".qitem").first.click()
        expect(pg.locator(".dirp canvas")).to_have_count(4)
        expect(pg.locator("#rvFno")).to_contain_text("/ 8")
        first = pg.locator(".ph h3").inner_text()
        # rework without a reason is refused, with a message
        pg.keyboard.press("r")
        expect(pg.locator("#rvErr")).to_contain_text("at least one reason")
        pg.locator('[data-code="silhouette"]').click()
        pg.keyboard.press("r")
        expect(pg.locator("#rvErr")).to_contain_text("direction")
        pg.locator("#rvArgs button", has_text="silhouette:left").click()
        bb = pg.locator(".dirp canvas").nth(1).bounding_box()
        pg.mouse.click(bb["x"] + bb["width"] * 0.5, bb["y"] + bb["height"] * 0.3)
        expect(pg.locator(".pins .pin")).to_have_count(1)
        pg.locator(".pins input").fill("staff crosses the hat brim")
        expect(pg.locator("#rvNext")).to_contain_text("char3d_rerun anim_")
        pg.screenshot(path=str(OUT / "review_gate_dark_en.png"))
        pg.locator("#rvRework").click()
        expect(pg.locator(".ph h3")).not_to_have_text(first, timeout=10000)   # moved on to the next item
        gate = first.split("·")[-1].strip()
        rec = s.char3d.review_get(pid, cid, f"g3_{gate}")
        assert rec["status"] == "rejected", rec["status"]
        last = rec["reviews"][-1]
        assert last["reasons"] == ["silhouette:left"] and last["annotations"][0]["direction"] == "left", last
        assert last["annotations"][0]["note"] == "staff crosses the hat brim", last
        # approve the next one with the keyboard; 1-4 solo view and back
        expect(pg.locator(".dirp canvas")).to_have_count(4)
        pg.keyboard.press("2")
        expect(pg.locator(".dirp canvas")).to_have_count(1)
        pg.keyboard.press("0")
        expect(pg.locator(".dirp canvas")).to_have_count(4)
        second = pg.locator(".ph h3").inner_text()
        pg.keyboard.press("a")
        expect(pg.locator(".ph h3")).not_to_have_text(second, timeout=10000)
        assert s.char3d.review_get(pid, cid, "g3_" + second.split("·")[-1].strip())["status"] == "approved"
        # batch accept: accept two, rework one with a note
        pg.locator(".side").get_by_role("button", name="Review").first.click()
        pg.locator(".qitem", has_text="Accept").click()
        expect(pg.locator(".bt")).to_have_count(3)
        pg.locator("#rvSubmit").click()
        expect(pg.locator(".errm").last).to_contain_text("undecided")
        pg.locator(".bt").nth(0).get_by_role("button", name="↺ Rework").click()
        pg.locator(".bt input").fill("make it more orange")
        pg.get_by_role("button", name="Accept the rest").click()
        pg.screenshot(path=str(OUT / "review_batch_dark_en.png"))
        pg.locator("#rvSubmit").click()
        expect(pg.locator(".ph h3")).not_to_contain_text("Accept", timeout=10000)
        st = {a: s.ws.get_asset(pid, a)["qa"]["manual"] for a in info["assets"]}
        assert st[info["assets"][0]]["decision"] == "rejected" and st[info["assets"][0]]["note"] == "make it more orange", st
        assert all(st[a]["decision"] == "approved" for a in info["assets"][1:]), st
        # inbox now shows the sent-back items; the board shows the gate states
        pg.locator(".side").get_by_role("button", name="Review").first.click()
        expect(pg.locator(".rw")).to_have_count(2)
        pg.locator(".side").get_by_role("button", name="Characters").click()
        expect(pg.locator("#tab-board .cell.rejected")).to_have_count(1)
        expect(pg.locator("#tab-board .cell.approved").first).to_be_visible()
        pg.screenshot(path=str(OUT / "review_board_dark_en.png"))
        # Ctrl+K palette
        pg.keyboard.press("Control+k")
        pg.keyboard.type("system")
        pg.keyboard.press("Enter")
        expect(pg.locator("#tab-system h1")).to_have_text("System & settings")
        # light / Chinese screenshots of the inbox and a gate
        for lang, theme in (("en", "light"), ("zh-CN", "dark"), ("zh-CN", "light")):
            q = page_for(b, url, lang, theme)
            expect(q.locator(".qitem").first).to_be_visible(timeout=20000)
            if lang == "zh-CN":
                expect(q.locator(".ph h1")).to_have_text("待审查")
            q.screenshot(path=str(OUT / f"review_inbox_{theme}_{lang}.png"))
            q.locator(".qitem").first.click()
            expect(q.locator(".dirp canvas")).to_have_count(4)
            q.wait_for_timeout(500)
            q.screenshot(path=str(OUT / f"review_gate_{theme}_{lang}.png"))
            q.context.close()
        # phone width: no sideways scroll
        m = page_for(b, url, w=400, h=860)
        expect(m.locator(".qitem").first).to_be_visible(timeout=20000)
        assert m.evaluate("document.documentElement.scrollWidth") <= 400
        m.screenshot(path=str(OUT / "review_inbox_phone.png"), full_page=True)
        b.close()
    if ERRORS:
        print("Console errors:", *ERRORS, sep="\n  ")
        sys.exit(1)
    print("Review UI test passed; screenshots in", OUT)


if __name__ == "__main__":
    main()
    os._exit(0)
