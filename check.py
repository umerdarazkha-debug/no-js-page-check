#!/usr/bin/env python3
"""See what disappears from a page when a crawler doesn't run JavaScript.

  python3 check.py https://example.com/pricing https://example.com/ --out report
  python3 check.py --raw page-source.html --rendered page-in-browser.html

Python 3.9 or newer. Live pages also need Chrome, Chromium, Edge or Brave on this computer.
"""
import argparse
import csv
import html
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

AGENT = "Mozilla/5.0 (compatible; no-js-page-check/1.0)"
BLOCKS = set("address article aside blockquote body br button caption dd details div dl dt fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr label legend li main nav ol option p pre section summary table tbody td th thead tr ul".split())
HIDDEN = {"script", "style", "template", "svg", "head"}
VOID = set("area base br col embed hr img input link meta source track wbr".split())
PRICE = re.compile(r"(?:[$€£₹¥]|\b(?:USD|EUR|GBP|PKR|Rs\.?)\s?)\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?(?:€|USD|EUR|GBP|PKR)\b", re.I)
BROWSERS = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]


class Page(HTMLParser):
    def __init__(self, source, base="", noscript=False):
        super().__init__(convert_charrefs=True)
        self.base, self.noscript = base, noscript
        self.blocks, self.links, self.headings, self.scripts = [], {}, [], []
        self.title = self.description = self.canonical = self.robots = ""
        self.schema = set()
        self._text, self._skip, self._heading, self._link, self._script, self._title, self._quiet = [], [], None, None, None, False, None
        self.feed(source)
        self.close()
        self._flush()

    def _flush(self):
        text = " ".join("".join(self._text).split())
        self._text = []
        if text:
            self.blocks.append(text)
            if self._heading:
                self.headings.append((self._heading, text))

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "title" and "svg" not in self._skip:
            self._title = True
        elif tag == "meta":
            kind = a.get("name", "").lower()
            if kind == "description":
                self.description = a.get("content", "").strip()
            elif kind == "robots":
                self.robots = a.get("content", "").strip().lower()
        elif tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.canonical = urljoin(self.base, a.get("href", ""))
        elif tag == "base" and a.get("href"):
            self.base = urljoin(self.base, a["href"])
        if tag == "body":
            self._skip = []
        if tag in HIDDEN or (tag == "noscript" and not self.noscript):
            self._skip.append(tag)
            if tag == "script":
                self._script = [a.get("type", "").lower(), []]
            return
        if self._skip or tag in VOID - {"br", "hr"}:
            return
        if self._quiet:  # inside something marked aria-hidden: icons, moving counters, copies made for an animation
            self._quiet[1] += tag == self._quiet[0]
            return
        if a.get("aria-hidden", "").lower() == "true" and tag not in VOID:
            self._quiet = [tag, 1]
            return
        if tag in BLOCKS:
            self._flush()
        if re.fullmatch("h[1-6]", tag):
            self._heading = tag
        if tag == "a" and a.get("href"):
            url = urldefrag(urljoin(self.base, a["href"].strip()))[0]
            if urlparse(url).scheme in ("http", "https", "file"):
                self._link = url
                self.links.setdefault(url, "")

    def handle_endtag(self, tag):
        if tag == "title":
            self._title = False
        if tag == "script" and self._script:
            kind, text = self._script[0], "".join(self._script[1])
            self._script = None
            self.scripts.append(text)
            if kind == "application/ld+json":
                try:
                    self._types(json.loads(text))
                except ValueError:
                    pass
        if self._skip:
            if tag in self._skip:
                while self._skip.pop() != tag:
                    pass
            return
        if self._quiet:
            self._quiet[1] -= tag == self._quiet[0]
            if not self._quiet[1]:
                self._quiet = None
            return
        if tag in BLOCKS:
            self._flush()
        if tag == self._heading:
            self._heading = None
        if tag == "a":
            self._link = None

    def _types(self, node):
        if isinstance(node, list):
            for n in node:
                self._types(n)
        elif isinstance(node, dict):
            t = node.get("@type")
            self.schema.update([t] if isinstance(t, str) else [x for x in t or [] if isinstance(x, str)])
            for v in node.values():
                self._types(v)

    def handle_data(self, data):
        if self._script:
            self._script[1].append(data)
        elif self._title:
            self.title = (self.title + data).strip()
        elif not self._skip and not self._quiet:
            self._text.append(data)
            if self._link:
                self.links[self._link] = " ".join((self.links[self._link] + " " + data).split())


def words(text):
    return re.findall(r"\w+(?:[.,']\w+)*", text.lower())


def compare(raw_html, rendered_html, url=""):
    raw, full = Page(raw_html, url, noscript=True), Page(rendered_html, url)
    have = " " + " ".join(words(" ".join(raw.blocks))) + " "
    data = " ".join(raw.scripts)
    data = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), data)
    data = " " + " ".join(words(re.sub(r"<[^>]+>|\\[nrt]|\\", " ", html.unescape(data)))) + " "
    total = missing = 0
    gone = []
    for block in full.blocks:
        w = words(block)
        if not w:
            continue
        total += len(w)
        if f" {' '.join(w)} " in have:
            continue
        # part of a block can be there: count the words in runs of three that the source doesn't have
        runs = [f" {' '.join(w[i:i + 3])} " in have for i in range(max(1, len(w) - 2))]
        covered = set()
        for i, ok in enumerate(runs):
            if ok:
                covered.update(range(i, min(i + 3, len(w))))
        lost = len(w) - len(covered)
        missing += lost
        gone.append({"text": block, "words": lost, "in_scripts": f" {' '.join(w)} " in data})
    prices = lambda p: {re.sub(r"\s", "", x) for x in PRICE.findall(" ".join(p.blocks))}
    fields = {}
    for name in ("title", "description", "canonical", "robots"):
        a, b = getattr(raw, name), getattr(full, name)
        if a != b:
            fields[name] = (a, b)
    if raw.schema != full.schema:
        fields["schema types"] = (", ".join(sorted(raw.schema)), ", ".join(sorted(full.schema)))
    return {"url": url, "words": total, "missing_words": missing, "share": round(100 * (total - missing) / total) if total else 100,
            "missing": gone, "links": len(full.links), "missing_links": [(u, t) for u, t in full.links.items() if u not in raw.links],
            "missing_headings": [h for h in full.headings if f" {' '.join(words(h[1]))} " not in have],
            "missing_prices": sorted(prices(full) - prices(raw)), "fields": fields}


# ---------- live pages ----------

def find_browser(given=None):
    for b in [given] if given else BROWSERS:
        path = b if os.path.isfile(b) else shutil.which(b)
        if path:
            return path
    raise SystemExit("Error: no Chrome, Chromium, Edge or Brave found. Give its path with --browser, or save both versions and use --raw and --rendered")


def fetch(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=timeout) as r:
        kind = r.headers.get_content_type()
        if kind not in ("text/html", "application/xhtml+xml"):
            raise ValueError(f"not a web page ({kind})")
        return r.read(8_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace"), r.geturl()


def render(url, browser, wait=8, timeout=40):
    """The page after scripts have run, from a throwaway browser profile"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if os.sys.version_info >= (3, 10) else tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "page.html"
        with open(out, "wb") as f:
            p = subprocess.Popen([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", f"--user-data-dir={tmp}/profile",
                                  f"--virtual-time-budget={wait * 1000}", "--dump-dom", url], stdout=f, stderr=subprocess.DEVNULL, start_new_session=True)
            end = time.time() + timeout
            # some Chrome versions print the page and then don't quit, so watch the file as well
            while p.poll() is None and time.time() < end and not out.read_bytes().rstrip().endswith(b"</html>"):
                time.sleep(.2)
            if p.poll() is None:
                (os.killpg(p.pid, signal.SIGTERM) if hasattr(os, "killpg") else p.terminate())
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
        time.sleep(.3)
        page = out.read_text(encoding="utf-8", errors="replace")
    if "</html>" not in page:
        raise ValueError("the browser didn't return the page in time")
    return page


# ---------- report ----------

CSS = """*{box-sizing:border-box}body{margin:0;background:#F6F7F9;color:#16181D;font:16px/1.55 Inter,system-ui,sans-serif}
main{max-width:980px;margin:0 auto;padding:48px 24px 80px}h1{font-size:34px;line-height:1.15;margin:0 0 10px;letter-spacing:-.02em}
h2{font-size:21px;margin:52px 0 6px;overflow-wrap:anywhere}h3{font-size:16px;margin:24px 0 8px}p{max-width:70ch;margin:0 0 12px}
.box{background:#fff;border:1px solid #DFE3EA;border-radius:12px;overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:11px 16px;border-bottom:1px solid #E9ECF1;vertical-align:top;overflow-wrap:anywhere}tr:last-child td{border-bottom:0}
th{font-size:13px;color:#5B6270}.n{font-variant-numeric:tabular-nums;white-space:nowrap}.bad{color:#B3261E;font-weight:650}.ok{color:#0B7A43;font-weight:650}
@media(max-width:640px){main{padding:28px 14px}h1{font-size:27px}th,td{padding:9px 10px}}"""


def table(head, rows):
    return "<div class=box><table><tr>" + "".join(f"<th>{h}" for h in head) + "</tr>" + "".join(
        "<tr>" + "".join(f"<td>{c}" for c in r) + "</tr>" for r in rows) + "</table></div>"


def write(results, errors, out):
    out, e = Path(out), html.escape
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "missing.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["page", "type", "what", "detail"])
        for r in results:
            w.writerows([r["url"], "text", m["text"], "in script data" if m["in_scripts"] else ""] for m in r["missing"])
            w.writerows([r["url"], "link", u, t] for u, t in r["missing_links"])
            w.writerows([r["url"], "price", p, ""] for p in r["missing_prices"])
            w.writerows([r["url"], k, f"source: {a}", f"browser: {b}"] for k, (a, b) in r["fields"].items())
    worst = min((r["share"] for r in results), default=100)
    title = "Every word is there without JavaScript" if worst == 100 else f"The worst page keeps {worst}% of its words without JavaScript"
    mark = lambda n: f"<span class='n {'bad' if n else 'ok'}'>{n}</span>"
    body = [f"<h1>{title}</h1><p>Each page was read twice: the source as it arrives, and the page after a browser has run its scripts.</p>",
            table(["Page", "Words kept", "Links missing", "Headings missing", "Prices missing"],
                  [[e(r["url"]), f"<span class='n {'ok' if r['share'] >= 95 else 'bad'}'>{r['share']}%</span>", mark(len(r["missing_links"])),
                    mark(len(r["missing_headings"])), mark(len(r["missing_prices"]))] for r in results])]
    for r in results:
        body.append(f"<h2>{e(r['url'])}</h2><p>{r['words'] - r['missing_words']:,} of {r['words']:,} words are in the source.</p>")
        if r["fields"]:
            body += ["<h3>Changed by scripts</h3>", table(["What", "In the source", "In the browser"], [[e(k), e(a) or "nothing", e(b) or "nothing"] for k, (a, b) in r["fields"].items()])]
        if r["missing"]:
            top = sorted(r["missing"], key=lambda m: -m["words"])[:25]
            body += [f"<h3>Text that needs JavaScript{' (the 25 longest)' if len(r['missing']) > 25 else ''}</h3>",
                     table(["Text", "Words", "Also in script data"], [[e(m["text"][:300]), m["words"], "yes" if m["in_scripts"] else "no"] for m in top])]
        if r["missing_links"]:
            body += [f"<h3>Links that need JavaScript{' (first 25)' if len(r['missing_links']) > 25 else ''}</h3>",
                     table(["Link", "Text"], [[e(u), e(t)] for u, t in r["missing_links"][:25]])]
        if not (r["fields"] or r["missing"] or r["missing_links"]):
            body.append("<p>Nothing is missing.</p>")
    if errors:
        body += ["<h2>Pages that couldn't be read</h2>", table(["Page", "Why"], [[e(u), e(w)] for u, w in errors])]
    (out / "report.html").write_text("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                                     f"<title>No JavaScript page check</title><style>{CSS}</style><main>{''.join(body)}</main></html>", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="What disappears from a page without JavaScript")
    ap.add_argument("urls", nargs="*")
    ap.add_argument("--raw", help="saved page source, instead of a live page")
    ap.add_argument("--rendered", help="saved page after scripts ran")
    ap.add_argument("--browser", help="path to Chrome or a similar browser")
    ap.add_argument("--wait", type=int, default=8, help="seconds of page time the scripts get")
    ap.add_argument("--fail-under", type=int, help="exit with code 1 if a page keeps less than this percent of its words")
    ap.add_argument("--out", default="report")
    a = ap.parse_args(argv)
    if bool(a.raw) != bool(a.rendered) or bool(a.urls) == bool(a.raw):
        ap.error("give one or more URLs, or both --raw and --rendered")
    results, errors = [], []
    if a.raw:
        read = lambda p: Path(p).read_text(encoding="utf-8", errors="replace")
        results.append(compare(read(a.raw), read(a.rendered), Path(a.raw).name))
    else:
        browser = find_browser(a.browser)
        for url in a.urls:
            if urlparse(url).scheme not in ("http", "https"):
                errors.append((url, "the address must start with http or https"))
                continue
            try:
                source, final = fetch(url)
                results.append(compare(source, render(final, browser, a.wait), final))
            except (urllib.error.URLError, ValueError, OSError) as err:
                errors.append((url, str(err)))
    write(results, errors, a.out)
    for r in results:
        print(f"{r['share']:3d}% of words kept, {len(r['missing_links'])} links, {len(r['missing_headings'])} headings and {len(r['missing_prices'])} prices missing: {r['url']}")
    for u, why in errors:
        print(f"Couldn't read {u}: {why}")
    print(f"Wrote {Path(a.out) / 'report.html'} and missing.csv")
    return 1 if errors or (a.fail_under and any(r["share"] < a.fail_under for r in results)) else 0


if __name__ == "__main__":
    raise SystemExit(main())
