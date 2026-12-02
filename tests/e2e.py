# /// script
# requires-python = ">=3.10"
# dependencies = ["playwright>=1.40"]
# ///
"""E2E テスト: ローカルに HTTP サーバーを立て、実際のブラウザで 3 ページを操作する。

    uv run tests/e2e.py

ブラウザは Microsoft Edge（Windows には標準で入っている）を使う。
Edge がない環境では先に `uv run --with playwright playwright install chromium` を実行する。
Google Fonts への通信は空の CSS で置き換えるので、オフラインでも動く。
"""

from __future__ import annotations

import functools
import json
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import Browser, Page, expect, sync_playwright

REPO = Path(__file__).resolve().parent.parent
GAMES = json.loads((REPO / "data" / "games.json").read_text(encoding="utf-8"))["games"]
GI = {g["id"]: g for g in GAMES}
LOCAL_KEY = "touhou-stg-tools:clear-tracker:v1"
LIGHT_BG, DARK_BG = "rgb(243, 244, 249)", "rgb(10, 11, 17)"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class E2E(unittest.TestCase):
    browser: Browser
    base: str

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(REPO)))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.pw = sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch(channel="msedge")
        except Exception:
            cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()

    def open(self, path: str, *, scheme: str = "light", width: int = 1100, height: int = 900) -> Page:
        """新しいコンテキスト（localStorage は空）でページを開く。コンソールのエラーは記録して最後に確かめる。"""
        ctx = self.browser.new_context(color_scheme=scheme, viewport={"width": width, "height": height})
        self.addCleanup(ctx.close)
        ctx.route("https://fonts.googleapis.com/**", lambda r: r.fulfill(status=200, content_type="text/css", body=""))
        ctx.route("https://fonts.gstatic.com/**", lambda r: r.abort())
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("console", lambda m: m.type == "error" and "fonts.gstatic.com" not in m.text and errors.append(m.text))
        self.addCleanup(lambda: self.assertEqual(errors, [], f"{path} でエラーが出ました"))
        page.goto(self.base + path)
        return page

    def bg(self, page: Page) -> str:
        return page.evaluate("getComputedStyle(document.body).backgroundColor")

    def assert_no_horizontal_scroll(self, page: Page):
        sw, iw = page.evaluate("[document.documentElement.scrollWidth, innerWidth]")
        self.assertLessEqual(sw, iw, "横スクロールが出ています")

    # ---------- トップページ ----------

    def test_top_page(self):
        page = self.open("/")
        expect(page).to_have_title("touhou-stg-tools")
        expect(page.locator(".tool")).to_have_count(3)
        expect(page.locator("style#design")).to_have_count(1)
        expect(page.locator(".chip.accent")).to_have_text("公開中")
        self.assertEqual(self.bg(page), LIGHT_BG)
        page.get_by_role("link", name="デザインの見本").click()
        expect(page).to_have_url(self.base + "/design/")
        page.go_back()
        page.locator("a.tool").click()
        expect(page.locator("h1")).to_have_text("東方クリア表")

    def test_top_page_follows_dark_mode(self):
        page = self.open("/", scheme="dark")
        self.assertEqual(self.bg(page), DARK_BG)

    # ---------- デザインの見本 ----------

    def test_design_page_renders_tokens_and_games(self):
        page = self.open("/design/")
        expect(page.locator("#colors .sw")).to_have_count(17)
        expect(page.locator("#colors .sw .hex").first).to_have_text("#f3f4f9")
        expect(page.locator("#hues .hue")).to_have_count(len(GAMES))
        expect(page.locator("#space > div")).to_have_count(7)

    def test_design_page_theme_switch(self):
        page = self.open("/design/", scheme="dark")
        html = page.locator("html")
        self.assertEqual(self.bg(page), DARK_BG)
        page.get_by_role("radio", name="ライト").click()
        expect(html).to_have_attribute("data-theme", "light")
        self.assertEqual(self.bg(page), LIGHT_BG)
        expect(page.locator("#colors .sw .hex").first).to_have_text("#f3f4f9")
        page.get_by_role("radio", name="ダーク").click()
        expect(html).to_have_attribute("data-theme", "dark")
        self.assertEqual(self.bg(page), DARK_BG)
        expect(page.locator("#colors .sw .hex").first).to_have_text("#0a0b11")
        page.get_by_role("radio", name="自動").click()
        self.assertIsNone(html.get_attribute("data-theme"))
        expect(page.get_by_role("radio", name="自動")).to_have_attribute("aria-checked", "true")

    def test_design_page_demo_controls(self):
        page = self.open("/design/")
        tog = page.locator("#demoTogs .tog").nth(1)
        expect(tog).to_have_attribute("aria-pressed", "false")
        tog.click()
        expect(tog).to_have_attribute("aria-pressed", "true")
        page.locator("#demoSeg button", has_text="クリア").click()
        expect(page.locator("#demoSeg [aria-checked=true]")).to_have_text("クリア")

    # ---------- 東方クリア表 ----------

    def stored(self, page: Page) -> dict:
        return page.evaluate(f"JSON.parse(localStorage.getItem({LOCAL_KEY!r}) || 'null')")

    def wait_saved(self, page: Page, gid: str, key: str):
        page.wait_for_function(
            f"(() => {{ const j = JSON.parse(localStorage.getItem({LOCAL_KEY!r}) || 'null');"
            f" return !!(j && j.games[{gid!r}] && j.games[{gid!r}].cells[{key!r}]); }})()")

    def test_tracker_overview(self):
        page = self.open("/clear-tracker/")
        expect(page.locator(".gcard")).to_have_count(len(GAMES))
        expect(page.locator(".brow")).to_have_count(5)
        expect(page.locator(".notice")).to_contain_text("このブラウザに保存されます")
        expect(page.locator(".recent")).to_have_count(0)

    def test_tracker_record_no_continue_and_persist(self):
        g = GI["th08"]
        page = self.open("/clear-tracker/")
        page.locator(".gcard", has_text=g["title"]).click()
        expect(page).to_have_url(self.base + "/clear-tracker/#th08")
        expect(page.locator(".ghead h1")).to_have_text(g["title"])
        expect(page.locator(".cell")).to_have_count(len(g["shots"]) * len(g["difficulties"]))

        shot = g["shots"][0]
        cell = page.locator(f'.cell[data-s="{shot}"][data-d="L"]')
        cell.click()
        sheet = page.get_by_role("dialog")
        expect(sheet).to_be_visible()
        expect(sheet.locator("#shT")).to_have_text(shot)
        sheet.get_by_role("radio", name="ノーコン").click()
        expect(sheet.get_by_role("radio", name="ノーコン")).to_have_attribute("aria-checked", "true")
        sheet.locator("#fNote").fill("6面で2ボム")
        sheet.get_by_role("button", name="完了").click()
        expect(sheet).to_have_count(0)
        expect(cell).to_have_class("cell t2")
        expect(cell).to_have_text("1cc")

        self.wait_saved(page, "th08", f"{shot}|L")
        page.wait_for_function(f"JSON.parse(localStorage.getItem({LOCAL_KEY!r})).games.th08.cells[{f'{shot}|L'!r}].note === '6面で2ボム'")
        rec = self.stored(page)["games"]["th08"]["cells"][f"{shot}|L"]
        self.assertTrue(rec["c"] and rec["cc"])
        self.assertRegex(rec["date"], r"^\d{4}-\d{2}-\d{2}$")

        page.reload()
        expect(page.locator(f'.cell[data-s="{shot}"][data-d="L"]')).to_have_class("cell t2")
        page.get_by_role("link", name="作品一覧").click()
        expect(page.locator(".recent li")).to_have_count(1)
        expect(page.locator(".recent .chip")).to_have_text("1cc")
        expect(page.locator(".recent .chip")).to_have_class("chip t2")

    def test_tracker_nmnb_implies_lower_levels(self):
        page = self.open("/clear-tracker/#th06")
        cell = page.locator('.cell[data-s="霊夢A"][data-d="N"]')
        cell.click()
        sheet = page.get_by_role("dialog")
        sheet.get_by_role("button", name="ノーミスノーボム").click()
        for name in ("ノーボム", "ノーミス", "ノーミスノーボム"):
            expect(sheet.get_by_role("button", name=name, exact=True)).to_have_attribute("aria-pressed", "true")
        expect(sheet.get_by_role("radio", name="ノーコン")).to_have_attribute("aria-checked", "true")
        sheet.get_by_role("button", name="完了").click()
        expect(cell).to_have_class("cell t4")
        expect(cell).to_have_text("NMNB")
        self.wait_saved(page, "th06", "霊夢A|N")
        rec = self.stored(page)["games"]["th06"]["cells"]["霊夢A|N"]
        self.assertTrue(all(rec.get(k) for k in ("c", "cc", "nb", "nm", "nmnb")), rec)

    def test_tracker_extra_uses_ex_shots_and_saves_clear_as_cc(self):
        g = GI["th16"]
        page = self.open("/clear-tracker/#th16")
        expect(page.locator(".subh")).to_have_text("EXTRA")
        expect(page.locator('.cell[data-d="Ex"]')).to_have_count(len(g["exShots"]))
        expect(page.locator('.cell[data-d="E"]')).to_have_count(len(g["shots"]))
        shot = g["exShots"][0]
        page.locator(f'.cell[data-s="{shot}"][data-d="Ex"]').click()
        sheet = page.get_by_role("dialog")
        expect(sheet.get_by_role("radio")).to_have_count(2)  # Extra にはノーコンの選択肢がない
        sheet.get_by_role("radio", name="クリア").click()
        sheet.get_by_role("button", name="完了").click()
        self.wait_saved(page, "th16", f"{shot}|Ex")
        rec = self.stored(page)["games"]["th16"]["cells"][f"{shot}|Ex"]
        self.assertTrue(rec["c"] and rec["cc"], rec)
        expect(page.locator(f'.cell[data-s="{shot}"][data-d="Ex"]')).to_have_text("Clear")

    def open_share(self, route: str) -> Page:
        """記録を 1 つ入れた状態で SNS 用の画像のページを開き、画像ができるまで待つ。"""
        page = self.open("/clear-tracker/")
        page.evaluate(f"localStorage.setItem({LOCAL_KEY!r}, JSON.stringify("
                      "{version: 1, games: {th06: {cells: {'霊夢A|N': {c: true, cc: true, nb: true, nm: true, nmnb: true}}}}}))")
        page.goto(self.base + "/clear-tracker/#" + route)
        page.reload()
        expect(page.get_by_role("button", name="画像を保存")).to_be_enabled()
        return page

    def test_share_links(self):
        page = self.open("/clear-tracker/")
        page.get_by_role("link", name="SNS用の画像を作る").click()
        expect(page).to_have_url(self.base + "/clear-tracker/#share")
        page.get_by_role("link", name="作品一覧").click()
        page.locator('.gcard[href="#th06"]').click()
        page.get_by_role("link", name="SNS用の画像").click()
        expect(page).to_have_url(self.base + "/clear-tracker/#share/th06")
        page.get_by_role("link", name="作品に戻る").click()
        expect(page).to_have_url(self.base + "/clear-tracker/#th06")

    def test_share_image_overview(self):
        page = self.open_share("share")
        cv = page.locator("#shareCv")
        self.assertEqual(page.evaluate("shareCv.width"), 2400)
        expect(cv).to_have_attribute("aria-label", "東方クリア表の画像。ノーコン以上 1 / 614")
        # 記録のない作品は既定では載せない（1 作品だけなので高さが低い）
        h1 = page.evaluate("shareCv.height")
        page.get_by_role("button", name="まだ記録のない作品も載せる").click()
        expect(page.get_by_role("button", name="画像を保存")).to_be_enabled()
        self.assertGreater(page.evaluate("shareCv.height"), h1)
        # 名前は見出しに入り、次に開いたときも残る
        page.locator("#shName").fill("テスト")
        expect(cv).to_have_attribute("aria-label", "テスト の東方クリア表の画像。ノーコン以上 1 / 614")
        page.get_by_role("radio", name="ライト").click()
        expect(page.get_by_role("radio", name="ライト")).to_have_attribute("aria-checked", "true")
        page.reload()
        expect(page.locator("#shName")).to_have_value("テスト")
        expect(page.get_by_role("radio", name="ライト")).to_have_attribute("aria-checked", "true")
        expect(page.get_by_role("button", name="画像を保存")).to_be_enabled()
        with page.expect_download() as dl:
            page.get_by_role("button", name="画像を保存").click()
        self.assertRegex(dl.value.suggested_filename, r"^touhou_clear_all_\d{4}-\d{2}-\d{2}\.png$")
        with open(dl.value.path(), "rb") as f:
            self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")

    def test_share_image_game(self):
        g = GI["th16"]
        page = self.open_share("share/th16")
        expect(page.locator("#shareCv")).to_have_attribute(
            "aria-label", f"{g['title']}の画像。ノーコン以上 0 / {len(g['shots']) * 4 + len(g['exShots'])}")
        expect(page.get_by_role("button", name="まだ記録のない作品も載せる")).to_have_count(0)
        with page.expect_download() as dl:
            page.get_by_role("button", name="画像を保存").click()
        self.assertRegex(dl.value.suggested_filename, r"^touhou_clear_th16_\d{4}-\d{2}-\d{2}\.png$")

    def test_tracker_dark_mode(self):
        page = self.open("/clear-tracker/#th08", scheme="dark")
        self.assertEqual(self.bg(page), DARK_BG)

    # ---------- スマホ幅 ----------

    def test_phone_width_has_no_horizontal_scroll(self):
        for path in ("/", "/design/", "/clear-tracker/", "/clear-tracker/#th19", "/clear-tracker/#share"):
            with self.subTest(path=path):
                page = self.open(path, width=375, height=812)
                page.wait_for_load_state("networkidle")
                self.assert_no_horizontal_scroll(page)

    def test_phone_width_sheet_fits(self):
        page = self.open("/clear-tracker/#th08", width=375, height=812)
        page.locator(".cell").first.click()
        box = page.get_by_role("dialog").bounding_box()
        self.assertIsNotNone(box)
        self.assertLessEqual(box["x"] + box["width"], 375)
        expect(page.get_by_role("button", name="完了")).to_be_in_viewport()


if __name__ == "__main__":
    unittest.main(verbosity=2)
