"""
build_site.py

Turns every crawled page in data/pages/*.json into a small static HTML
file under public/pages/. These files are never meant to be pretty --
their only job is to hand Pagefind (a static-site search tool) some real
HTML to index. Pagefind then builds a search index that runs entirely in
the visitor's browser, so we never need a search server.

Run it like: python scripts/build_site.py
(Afterwards, the GitHub Actions workflow runs the `pagefind` command
itself, which scans everything under public/ and builds public/pagefind/.)
"""

import html
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "data")
PAGES_DIR = os.path.join(DATA_DIR, "pages")
PUBLIC_DIR = os.path.join(HERE, "..", "public")
PUBLIC_PAGES_DIR = os.path.join(PUBLIC_DIR, "pages")

PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<meta data-pagefind-filter="tld[content]" content="{tld}">
<meta name="robots" content="noindex">
</head>
<body>
<div data-pagefind-body>
<h1>{title}</h1>
<p><a href="{url}" rel="nofollow noopener" target="_blank">{domain}</a> &middot; .{tld}</p>
<article>{text}</article>
</div>
</body>
</html>
"""

INDEX_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenNIC Search</title>
<link href="/pagefind/pagefind-ui.css" rel="stylesheet">
<style>
  :root { color-scheme: light dark; }
  body { font-family: system-ui, sans-serif; max-width: 700px; margin: 3rem auto; padding: 0 1rem; }
  h1 { font-size: 1.4rem; }
  footer { margin-top: 3rem; font-size: 0.85rem; opacity: 0.7; }
</style>
</head>
<body>
<h1>OpenNIC Search</h1>
<p>A search engine for domains on the OpenNIC alternative DNS network ({count} pages indexed).</p>
<div id="search"></div>
<script src="/pagefind/pagefind-ui.js"></script>
<script>
window.addEventListener('DOMContentLoaded', () => {
  new PagefindUI({ element: "#search", showSubResults: true });
});
</script>
<footer>Data pulled directly from OpenNIC's own DNS servers on a schedule. Not affiliated with the OpenNIC Project.</footer>
</body>
</html>
"""


def safe_filename(domain):
    return re.sub(r"[^a-zA-Z0-9.-]", "_", domain) + ".html"


def main():
    os.makedirs(PUBLIC_PAGES_DIR, exist_ok=True)

    if not os.path.isdir(PAGES_DIR):
        print("No crawled pages found yet (data/pages/ doesn't exist). Run crawl.py first.")
        pages = []
    else:
        pages = sorted(f for f in os.listdir(PAGES_DIR) if f.endswith(".json"))

    count = 0
    for filename in pages:
        with open(os.path.join(PAGES_DIR, filename), "r", encoding="utf-8") as f:
            page = json.load(f)

        out_path = os.path.join(PUBLIC_PAGES_DIR, safe_filename(page["domain"]))
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(
                PAGE_TEMPLATE.format(
                    title=html.escape(page["title"]),
                    tld=html.escape(page["tld"]),
                    url=html.escape(page["url"]),
                    domain=html.escape(page["domain"]),
                    text=html.escape(page["text"]),
                )
            )
        count += 1

    with open(os.path.join(PUBLIC_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(INDEX_TEMPLATE.replace("{count}", str(count)))

    print(f"Wrote {count} static pages to public/pages/, plus public/index.html")


if __name__ == "__main__":
    main()
