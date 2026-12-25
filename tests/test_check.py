import functools, http.server, sys, tempfile, threading, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import check

try:
    BROWSER = check.find_browser()
except SystemExit:
    BROWSER = None


class Compare(unittest.TestCase):
    def test_same_page_loses_nothing(self):
        p = "<html><title>T</title><body><h1>Hi there</h1><p>Some words <b>in bold</b>.</p><a href='/x'>x</a></body></html>"
        r = check.compare(p, p, "https://example.com/")
        self.assertEqual((r["share"], r["missing"], r["missing_links"], r["fields"]), (100, [], [], {}))

    def test_counts_by_hand(self):
        raw = "<body><p>one two three four</p><div id=a></div></body>"
        full = "<body><p>one two three four</p><div id=a><h2>five six</h2><p>costs $49 today</p><a href='/buy'>buy</a></div></body>"
        r = check.compare(raw, full, "https://example.com/")
        # 4 words kept of 10: five six / costs 49 today / buy are the 6 that go
        self.assertEqual((r["words"], r["missing_words"], r["share"]), (10, 6, 40))
        self.assertEqual(r["missing_headings"], [("h2", "five six")])
        self.assertEqual(r["missing_prices"], ["$49"])
        self.assertEqual(r["missing_links"], [("https://example.com/buy", "buy")])

    def test_part_of_a_block(self):
        r = check.compare("<p>alpha beta gamma delta</p>", "<p>alpha beta gamma delta epsilon zeta</p>")
        self.assertEqual(r["missing_words"], 2)

    def test_noscript_counts_for_a_crawler(self):
        r = check.compare("<body><noscript><p>plain words here</p></noscript></body>", "<body><p>plain words here</p><noscript>x</noscript></body>")
        self.assertEqual(r["share"], 100)

    def test_text_found_in_script_data(self):
        r = check.compare('<script>var d={"t":"Fast\\u0020calendar for teams"}</script>', "<p>Fast calendar for teams</p><p>Not in there</p>")
        self.assertEqual([m["in_scripts"] for m in r["missing"]], [True, False])

    def test_head_changes(self):
        r = check.compare("<title>A</title><meta name=robots content=noindex>",
                          "<title>B</title><script type='application/ld+json'>{\"@graph\":[{\"@type\":[\"Product\"]}]}</script>")
        self.assertEqual(r["fields"], {"title": ("A", "B"), "robots": ("noindex", ""), "schema types": ("", "Product")})

    def test_svg_and_style_are_not_text(self):
        self.assertEqual(check.Page("<style>p{}</style><svg><title>icon</title><text>no</text></svg><p>yes</p>").blocks, ["yes"])

    def test_aria_hidden_is_not_text(self):
        p = check.Page("<p>$<span aria-hidden=true><span>0</span><span>1</span></span>49 now</p><p>after</p>")
        self.assertEqual(p.blocks, ["$49 now", "after"])

    def test_report_escapes_html(self):
        with tempfile.TemporaryDirectory() as t:
            check.write([check.compare("", "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>", "u")], [], t)
            self.assertNotIn("<script>", (Path(t) / "report.html").read_text())


@unittest.skipUnless(BROWSER, "no browser on this computer")
class Live(unittest.TestCase):
    def test_sample_page_in_a_real_browser(self):
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "examples")))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/pricing.html"
            r = check.compare(check.fetch(url)[0], check.render(url, BROWSER), url)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(r["missing_prices"], ["$12", "$29"])
        self.assertEqual(len(r["missing_links"]), 2)
        self.assertEqual(r["fields"]["title"], ("Loading", "Tidebook pricing: Solo and Team plans"))
        self.assertTrue(any(m["in_scripts"] for m in r["missing"]) and any(not m["in_scripts"] for m in r["missing"]))


if __name__ == "__main__":
    unittest.main()
