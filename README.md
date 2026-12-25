# No JavaScript page check

Many AI crawlers don't run JavaScript. If your prices load with a script, those crawlers never see them. This tool shows you what's missing: the text, links, headings and prices that only appear after scripts run.

![Report showing a page that keeps 27 percent of its words without JavaScript](examples/report.png)

[Vercel and MERJ studied this in December 2024](https://vercel.com/blog/the-rise-of-the-ai-crawler). They found that the crawlers from OpenAI, Anthropic and Perplexity didn't run JavaScript, and that Gemini did, because it uses Google's crawler. That can change, so check for newer tests.

## Run it

You need Python 3.9 or newer, and Chrome, Chromium, Edge or Brave. There's nothing else to install.

```bash
python3 check.py https://example.com/ --out report
```

Give it as many pages as you like. You get `report.html` and `missing.csv`.

To try the sample page, start a small server in one terminal:

```bash
python3 -m http.server 8765 --bind 127.0.0.1 --directory examples
```

And run the check in another:

```bash
python3 check.py http://127.0.0.1:8765/pricing.html --out report
```

```
 27% of words kept, 2 links, 3 headings and 2 prices missing: http://127.0.0.1:8765/pricing.html
```

No browser, or a page behind a login? Save the page source and the finished page as two files:

```bash
python3 check.py --raw source.html --rendered finished.html
```

## What it checks

- Words, headings, links and prices that are missing from the source.
- Title, description, canonical, robots and schema types that a script changes.
- Whether missing text is still in the page's script data. A crawler may pick that up, but don't count on it.

Add `--fail-under 90` to make it exit with an error when a page keeps less than 90% of its words. That's useful in an automatic check before each release.

## What was tested

- 10 automatic tests. One of them opens the sample page in a real browser.
- Two live pages: my own site and react.dev. Both kept every word.
- Used on a Mac with Chrome. Not tested on Windows or Linux, or with Edge, Brave or Chromium.

Run the tests yourself with `python3 -m unittest discover -s tests`.

## Limits

- Text that only shows after a click or a scroll isn't found, because the tool doesn't click or scroll.
- It counts text that's in the page but hidden by styles. Parts marked `aria-hidden`, like icons, are skipped.
- Some sites block automatic visits or show them something else. If the result looks odd, save the two files yourself.
- It shows what a crawler without JavaScript can read. It doesn't show what an AI tool does with it.

## Who made this

Built by [Umer Daraz Khan](https://umerdarazkha-debug.github.io/), an SEO and AI search consultant. If you'd like this kind of work done on your site, see the [AI Search Visibility Audit](https://umerdarazkha-debug.github.io/#audit).

## License

MIT. See [LICENSE](LICENSE).
