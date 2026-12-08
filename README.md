# Greek web census

Assignment 2, Part A (Greek Website Crawl).
Team: Aikaterini Armata, Matina Bastianou, Millo Janssen.

The crawler starts from **every `.gr`, `.cy`, `.ελ` and `.ευ` domain name that Common Crawl
has seen**, tests the homepage of each one once with the rule of Section 1, and then follows
the links of the Greek homepages to reach Greek sites on `.com`, `.eu` and so on.

## Result

Crawl in the night of 5 to 6 December 2026 (22:17 to 02:16 UTC): 353,884 domains tested.

| Seed | N | n | k | k / n | P | Score |
|---|---|---|---|---|---|---|
| 2026 | 150,971 | 1,000 | 990 | 0.990 | 149,461 | 149,088 |

The list is `census_out/greek_domains.txt`, the sample with its homepage texts is in
`census_out/sample_*`, and `greek_census.ipynb` shows every number above.

k / n is the share of our list that passed the second check. It does not say how much of the
Greek web the list covers: the candidates are the names that Common Crawl knows, plus the
domains their homepages link to, and that is not every Greek site.

| File | What it is |
|---|---|
| `census_crawler.py` | The crawler: candidates, polite fetching, the Greek check, snowball, final list. |
| `greek_census.ipynb` | Runs the crawl, draws the sample (with seed), shows **N, n, k, P, Score**, saves the sample and makes the figures. |
| `report/` | `report_numbers.py` recomputes the numbers of the report from `census_out/`, `report_figures.py` redraws its four figures (`figure1.png` … `figure4.png`). |
| `tests/` | Unit tests and an offline end-to-end test on a fake web (no internet needed). |
| `requirements.txt` | `pip install -r requirements.txt` |

## Why this approach

**The score is mostly N.** With accuracy `a = k/n` and `P = N·a`:

    Score = (0.75·N + 0.25·P)·a = N·a·(0.75 + 0.25·a)

At `a = 0.95` every domain in the list is worth about 0.94 points, so the list size decides
almost everything. A crawl that starts from ~5,000 seeds and follows homepage links finds a
few thousand sites. Common Crawl, on the other hand, fetches pages from roughly 150,000
registered `.gr` domains in a single monthly crawl
([crawl statistics](https://commoncrawl.github.io/cc-crawl-statistics/plots/tld/latestcrawl.html)),
and its domain graph lists every domain that the last three crawls fetched or saw in a link.
So the candidates are already there; what is left is to test them properly.

**How sure does a domain have to be?** Write `G = N·a` for the number of domains that really
pass. Then `Score = 0.75·G + 0.25·G²/N`. Adding one more domain that passes verification with
probability `p` changes the score by

    ΔScore ≈ 0.75·p + 0.5·a·p − 0.25·a²   > 0   ⇔   p > a² / (3 + 2a)

That threshold is 0.18 at `a = 0.95` and never above 0.20. In words: a domain is worth
listing as soon as it has more than a one-in-five chance to pass. So safety margins on top of
the rule (a 0.55 threshold, a minimum number of words) lower the score: they throw away
domains that pass today and would very probably pass again. We therefore accept exactly what
Section 1 accepts, share ≥ 0.5 and at least one word, and put the effort into making sure
that the crawler sees the same page that a plain verification script will see.

**Our first crawler.** Before this one we built a crawler that starts from 5,461 seeds (the
`.gr` and `.cy` names of the Tranco, Majestic and Umbrella top lists, plus links from the
Greek Wikipedia) and follows links for five waves. It found 6,716 sites and has its own
repository: https://github.com/stamatikibastianou/greek-domains-crawler. The User-Agent of
this crawl still gives that address as its contact.

## How to run

1. `pip install -r requirements.txt`
2. Put `census_crawler.py` next to `greek_census.ipynb`, open the notebook, *Run all*.
   The first run is a **trial** (`TRIAL = 3000` candidates, a few minutes) that goes through
   every step and shows numbers and figures. Then set `TRIAL = None` and run again: the full
   crawl continues from where the trial stopped.
3. The crawl can be stopped at any moment (stop button / Ctrl+C). Running the cell again
   continues; finished work is never repeated.

On Colab the first cell asks for `census_crawler.py` and keeps a copy of the results on
Google Drive, so a lost session loses nothing. If possible, run from a connection in Greece:
some sites answer differently (or not at all) to foreign data-centre addresses, and the
verification will most likely come from a Greek address too.

The full crawl takes a few hours; the progress line prints an estimate every 30 seconds.
`WORKERS = 100` is a safe value for a home router, 200–300 is fine on Colab.

Without the notebook:

    python census_crawler.py candidates
    python census_crawler.py crawl --contact https://github.com/<our-repo>   # run again to continue
    python census_crawler.py snowball --waves 2
    python census_crawler.py retry
    python census_crawler.py finalize

Other lists of domain names can be added as candidates (`EXTRA_LISTS` in the notebook,
`--extra` on the command line). They go through the same test, so the final list follows one
set of rules.

## Checking our numbers

Everything needed is in this repository; nothing has to be crawled again.

    git clone https://github.com/katerinaarmata-art/greek-web-census
    cd greek-web-census
    pip install -r requirements.txt
    python report/report_numbers.py      # N, n, k, P, Score and the other numbers of the report
    python report/report_figures.py      # the four figures of the report -> report/figure1.png ... figure4.png

Both scripts only read the files in `census_out/` (a few seconds, no internet).

To repeat the sampling and the second visit, open `greek_census.ipynb`. It needs
`census_crawler.py` in the same folder, as it is here. Set `RUN_CRAWL = False` in the first
cell and *Run all*: Part 1 is skipped, Part 2 draws the same 1,000 domains (seed 2026) from
`census_out/greek_domains.txt` and visits them again. This needs an internet connection and
takes a few minutes. k will not be exactly 990 then, because sites go down, come back and
change. With `RUN_CRAWL = True` the notebook would start the whole crawl again (about four
hours).

The sample can also be drawn again without the notebook:

    import random
    with open("census_out/greek_domains.txt", encoding="utf-8") as f:
        domains = sorted({line.strip() for line in f if line.strip()})
    random.seed(2026)
    sample = random.sample(domains, 1000)   # the 1,000 domains of census_out/sample_domains.txt, in the same order

Four things to know when the notebook is compared with the report (the last cell of the
notebook says the same):

- **Figures.** The report's figures are drawn by `report/report_figures.py` at the size they
  have on the page. Figures 1, 2 and 4 show the same numbers as the notebook's figures
  (`census_out/fig1…fig4.png`). Figure 3 is grouped differently. The report groups the tested
  domains by where the name comes from: in the Common Crawl list, or found only through links.
  The notebook groups them by the step of the crawl that tested them first. During the trial
  run, 3,343 names of the Common Crawl list were reached through links before the main pass got
  to them, so the notebook shows 277,700 tested `.gr` names from Common Crawl and the report
  280,982.
- **Requests.** The notebook's line "requests made in total 837,866" adds up the last log row
  of every domain. With the first tries of the 13,663 retried domains the log holds 874,675
  requests.
- **Figure 4.** The notebook's caption says that 7 sampled domains "did not return a page" on
  the second visit. Exactly: 4 did not answer, 1 no longer resolved, 1 had a `robots.txt` that
  answered with a server error, and 1 returned a page without words (the table under 2.4 in
  the notebook lists them). The report says "no measurable Greek-word share" for these seven.
- **Retry step.** While the failed domains get their second try, the notebook prints many
  lines "note: …% of the last sites did not answer". That warning is meant for the main pass.
  In the retry step every domain is one that failed before, so most of them fail again.

## What the crawler does

**Candidates.** The node list of the Common Crawl domain graph (`cc-main-2026-sep-oct-nov`,
145.6 million registered domains, a 1 GB gzip) is read as a stream and never stored. Kept:
names ending in `.gr`, `.cy`, `.ελ`, `.ευ`, and Greek-script names (IDN) on any other ending.
Everything is normalised with `tldextract` to the registered domain.

**One domain.** DNS → `robots.txt` → `https://domain/` (if nothing answers there:
`http://domain/`). Redirects are followed by hand, one request at a time, and `robots.txt` is
asked again for every new host. Only the bare domain is tried, no `www.` guess: the list
holds bare domains, so the bare domain is what has to answer. Pages are read completely (up
to 3 MB) and only a `200` with an HTML or text content type counts.

**The Greek check.** Section 1, literally: comments, `<script>…</script>`,
`<style>…</style>` and all tags are removed, entities are decoded, words are runs of letters,
a Greek word has all letters in U+0370–03FF or U+1F00–1FFF, Greek if share ≥ 0.5, and a page
with no words is `blank` (not in the list). The tag stripping is a regular expression that
follows the quoting rules of HTML (a `>` inside a quoted attribute does not end the tag, a
stray quote does not swallow the text after it); it is more than ten times faster than an
HTML parser, which matters for a few hundred thousand pages. Pages with a share between 0.35 and
0.65 are measured a second time with BeautifulSoup, and that result decides.

**Encodings.** Byte-order mark, then the HTTP header, then the `<meta>` tag, then UTF-8 if
the bytes are valid UTF-8, then a guess. Old Greek sites still use `windows-1253` /
`iso-8859-7`, often without declaring it in the header; read as UTF-8 they would lose all
their Greek letters.

**What a visitor gets.** No `Accept-Language` header and normal certificate checking. The
crawler should see what a plain `requests.get` sees, not what a Greek browser sees:
multilingual sites answer in Greek to a Greek browser and in English to everyone else.

**Politeness.**
- One request at a time per registered domain, and the next one starts at least 1.05 s after
  the previous one *finished*. This holds across threads and includes `robots.txt`, redirects
  and redirect targets.
- `robots.txt` as in RFC 9309: own group or `*`, `Allow`/`Disallow` with `*` and `$`, longest
  match wins; a 4xx means no restrictions, a 5xx means stay away. `Crawl-delay` is honoured
  up to 10 s.
- The User-Agent names the project and a contact address.
- Candidates are tested in random order, so the customers of one hosting company are spread
  over the whole run.
- When many parked domains redirect to the same parking host, only as many as fit in a
  20-second queue are followed; the others are marked `busy` and get one more try later.

**Not fooled by our own connection.** A site that does not answer and a laptop that lost its
Wi-Fi look the same. A background thread checks every 5 s that three well-known sites are
reachable, and a "dead" verdict is only written if the connection was fine before and after
that check. Otherwise the domain goes back into the queue. Before the crawl starts, one HTTPS
request makes sure that certificates work on this machine at all.

**Snowball, retry, re-check.** Greek homepages give the links for the next wave (Greek
endings first, then the most linked domains). Sites that timed out or answered 5xx get one
second chance. `recheck()` visits the whole list once more, for use close to the deadline;
`finalize()` then drops what failed twice or is not Greek any more.

## Output files (in `census_out/`)

| File | Content |
|---|---|
| `greek_domains.txt` | **The list**, one domain per line → N. |
| `crawl_log.csv` (`.gz` for the repository) | One row per tested domain: status, Greek share, words, final URL, requests made, source, encoding, error. |
| `homepages.jsonl.gz` | Homepage text of every accepted domain, as the crawler saw it. Not in the repository (423 MB). |
| `outlinks.tsv.gz` | Which other domains each Greek homepage links to. Not in the repository. |
| `candidates.tsv` | The candidate names from Common Crawl and their source. |
| `sample_domains.txt`, `sample_check.csv`, `sample_homepages.jsonl`, `score.csv` | The sample: the n domains, both judgements, both texts, the numbers. |
| `fig1…fig4.png` | The figures the notebook draws. The report uses the versions in `report/` (see *Checking our numbers*). |

A domain that got a second chance has two rows in the log, and the last one counts.

## Sample and score

`random.sample` on the sorted list with a fixed seed. Each sampled domain is judged twice:
on the text the crawler stored, and on a **second visit**, where the raw bytes are judged by
a separate implementation of the rule (BeautifulSoup, which also works out the encoding on
its own). **k counts the second visit**: that is what a verification after the deadline
measures, and it catches both sites that changed and mistakes in the crawler's own check.

The checking is automatic, so n = 1000 costs nothing extra. For k/n around 0.96 it gives a
margin of about ±1.2 percentage points, instead of ±2.7 at n = 200. The notebook prints the 95% interval for
k/n and what it means for P and the score. It also prints how many sampled domains would
still pass if the checker decoded pages the way `response.text` does (encoding from the HTTP
header only), which is the one thing about the verification we cannot know.

## Choices worth knowing about

- **Redirecting domains.** `old-name.gr` → `new-name.gr` has a Greek homepage for every
  visitor and passes verification, so it is in the list by default. Two such domains can show
  the same site, though. `KEEP_ALIASES = False` leaves them out; the notebook reports how many
  there are (8,186 in this crawl), so both numbers can be given.
- **Parked domains.** A registrar's "this domain is registered" page in Greek is a Greek
  homepage by the rule, so those domains are in.
- **What kind of pages.** The rule looks at the language of the homepage, nothing else. In our
  sample of 1,000 domains, 53 homepages are online-casino adverts and 15 are short for-sale or
  under-construction notices (`python report/report_numbers.py --examples` lists them). They
  pass the rule, so they are in the list.
- **Not followed:** `<meta http-equiv="refresh">` and JavaScript redirects. A plain script
  does not follow them either; such a page usually has no words and ends up as `blank`.
- **Size limit.** A page larger than 3 MB is judged on its first 3 MB.

## Tests

    python -m pytest tests/test_units.py        # a few seconds
    python tests/run_integration.py              # about 5 minutes; needs the openssl command (Linux, macOS, Colab)

The unit tests cover the Greek check (including a comparison with BeautifulSoup on 200 random
pages), encodings, `robots.txt` matching, the reader of the Common Crawl file (dropped
connections, a server that ignores `Range`), the per-domain throttle and the connection
check. The integration test starts a small fake web on localhost, about 80 sites with
redirects, old encodings, `robots.txt` rules, broken certificates, time-outs, a 5 MB page and
30 parked domains on one parking host, and runs the real crawler against it. Among other
things it measures, on the server side, that no registered domain ever receives two requests
less than a second apart, and it cuts the "internet connection" in the middle of a crawl to
check that no live site is written down as dead.
