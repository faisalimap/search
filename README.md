# OpenNIC Search

A small, self-updating search engine for domains on the OpenNIC alternative
DNS network (.geek, .libre, .pirate, and the other OpenNIC TLDs).

**There is no server to run.** A scheduled GitHub Actions job does everything:

1. `scripts/fetch_zones.py` -- asks OpenNIC's own DNS servers which TLDs
   and domains currently exist (a live zone transfer, not a downloaded
   dataset), and saves the result to `data/domains.json`.
2. `scripts/crawl.py` -- visits a batch of those domains, grabs the
   homepage, and saves the extracted title/text to `data/pages/`.
3. `scripts/build_site.py` -- turns the crawled pages into small static
   HTML files under `public/`.
4. Pagefind (a static-site search tool) builds a search index from those
   files, and GitHub Pages hosts the result. Searching happens entirely
   in the visitor's browser -- there's no backend to query.

All four steps are run automatically, on a schedule, by
`.github/workflows/refresh.yml`.

## Settings you might want to change

- **How often it runs**: edit the `cron` line near the top of
  `.github/workflows/refresh.yml`. `0 */6 * * *` means every 6 hours.
- **How many domains it crawls per run**: edit `CRAWL_BATCH_SIZE` in the
  same workflow file (under the "Crawl a batch of domains" step). Bigger
  = faster coverage, but a longer-running job.
- **Which servers to fall back to**: if `scripts/opennic_common.py` can't
  reach OpenNIC's official server-list API for some reason, you can add a
  known-good IP address to `FALLBACK_SERVER_IPS` in that file. Find one by
  checking https://servers.opennicproject.org/ in a browser.

## Running it yourself locally (optional)

You don't need to do this -- GitHub Actions does it for you -- but if you
want to try it on your own computer first:

```
pip install -r requirements.txt
python scripts/fetch_zones.py
python scripts/crawl.py
python scripts/build_site.py
npx pagefind --site public
```

Then open `public/index.html` in a browser (or run `python -m http.server`
inside `public/` and visit `http://localhost:8000`).

## Being a good citizen

OpenNIC's infrastructure is run by volunteers on modest hardware. This
project deliberately crawls in small batches with short timeouts and a
small delay between requests, rather than all at once. Please don't lower
the delay or dramatically raise the batch size without thinking about the
load that puts on other people's small servers.

## Not affiliated with the OpenNIC Project

This is an independent hobby project that happens to use OpenNIC's public
DNS data. It isn't an official OpenNIC service.
