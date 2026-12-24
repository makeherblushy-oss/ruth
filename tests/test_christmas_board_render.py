import io, unittest
from PIL import Image
from bot.utils.christmas_board_render import render_board, render_polaroid

class RenderBoardTest(unittest.TestCase):
    def entry(self,caption="a little memory"):
        out=io.BytesIO()
        Image.new("RGB",(900,600),"#365749").save(out,"JPEG")
        return {"display_name":"<IC>","kind":"together","caption":caption,"photo":out.getvalue()}
    def test_embedded_and_escaped(self):
        html=render_board([self.entry('</p><script>alert(1)</script>& __ROOM__')]).decode()
        self.assertIn("&lt;IC&gt;",html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;",html)
        self.assertIn("__ROOM__",html)
        self.assertIn("data:image/jpeg;base64,",html)
        self.assertIn("Present Mode",html)
        self.assertIn("Together",html)
        self.assertNotIn('<script>alert(1)</script>',html)
    def test_native_preview(self):
        im=Image.open(io.BytesIO(render_polaroid(self.entry("hello "*19))))
        self.assertEqual(im.width,720)
        self.assertGreater(im.height,650)
    def test_board_empty_preview(self):
        self.assertIn("Belum ada polaroid",render_board([]).decode())
        self.assertIn("PREVIEW PRIBADI",render_board([self.entry()],preview=True).decode())

    def test_event_copy_and_emboss(self):
        result=render_board([self.entry()]).decode()
        self.assertIn('class="paper-stamp" aria-label="Ruthless">RUTHLESS</span>',result)
        self.assertIn("First<br>Christmas.",result)
        self.assertNotIn("24–25 DECEMBER",result)
        self.assertNotIn("RUTHLESS / 26",result)

    def test_shelf_has_individual_objects(self):
        result=render_board([self.entry()]).decode()
        self.assertIn('class="miniature-arrangement" alt="" src="data:image/webp;base64,',result)
        self.assertNotIn("__MANTEL__",result)
        self.assertIn('border-bottom-width:13px',result)

    def test_full_board_stays_inside_telegram_html_limit(self):
        entry=self.entry("A small memory")
        entry["photo"]=entry["photo"].ljust(160000,b"\x00")
        self.assertLess(len(render_board([entry]*100)),24_000_000)

    def test_miniatures_are_inside_board(self):
        result=render_board([self.entry()]).decode()
        self.assertIn('class="custom-garland"',result)
        self.assertRegex(result,r'(?s)<section class="board".*<div class="mantel-display".*</div></section></div>\n</main>')
