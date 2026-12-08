"""Every number of the report about our crawl and our sample, computed from the files in census_out/.

    python report/report_numbers.py              # the numbers
    python report/report_numbers.py --examples   # also lists the sampled casino and notice pages

Nothing is typed in by hand here. The numbers of the report that do not come from this repository
are the ones about our first crawler (5,461 seeds, 6,716 sites, k/n = 0.963; they are in its own
repository, https://github.com/stamatikibastianou/greek-domains-crawler) and the size of the Common
Crawl domain graph (145.6 million names, from the release announcement of cc-main-2026-sep-oct-nov).
"""
import collections
import csv
import gzip
import io
import json
import math
import os
import re
import sys

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "census_out")
csv.field_size_limit(10 ** 9)


def wilson(k, n, z=1.959964):
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


def score_of(N, a):
    return (0.75 * N + 0.25 * N * a) * a


def load():
    F = {}
    candidates = {}
    with open(os.path.join(OUT, "candidates.tsv"), encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            candidates[parts[0]] = parts[1] if len(parts) > 1 else ""

    with gzip.open(os.path.join(OUT, "crawl_log.csv.gz")) as raw:
        rows = list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline="")))
    first, last = {}, {}                      # a retried domain has two rows; the last one counts
    for r in rows:
        first.setdefault(r["domain"], r)
        last[r["domain"]] = r
    F["rows"] = rows
    F["last"] = last
    F["tested"] = len(last)
    F["status"] = collections.Counter(r["status"] for r in last.values())
    F["candidates"] = len(candidates)

    # where the name came from: the Common Crawl list, or a link on a Greek homepage
    def group(domain):
        source = candidates.get(domain)
        if source == "cc_gr":
            return "cc_gr"
        if source == "cc_cy":
            return "cc_cy"
        if source:
            return "cc_greek_script"
        return "links_gr" if domain.endswith(".gr") else "links_other"
    groups = collections.defaultdict(collections.Counter)
    for domain, r in last.items():
        groups[group(domain)][r["status"]] += 1
    F["groups"] = {g: {"tested": sum(c.values()), "greek": c["greek"], "not_greek": c["not_greek"], "no_dns": c["no_dns"]}
                   for g, c in groups.items()}

    with open(os.path.join(OUT, "greek_domains.txt"), encoding="utf-8") as f:
        domains = [line.strip() for line in f if line.strip()]
    F["N"] = len(domains)
    assert set(domains) == {d for d, r in last.items() if r["status"] == "greek"}, "the list and the log disagree"
    F["tld"] = collections.Counter(d.rsplit(".", 1)[-1] for d in domains)

    greek = [r for r in last.values() if r["status"] == "greek"]
    F["aliases"] = sum(1 for r in greek if r["final_domain"] and r["final_domain"] != r["domain"])
    F["charset_in_header"] = sum(1 for r in greek if r["charset_from"] == "header")

    shares = [float(r["greek_share"]) for r in last.values() if r["greek_share"] != ""]
    F["shares"] = shares
    F["pages_with_words"] = len(shares)
    F["share_04_06"] = sum(1 for x in shares if 0.4 <= x <= 0.6)
    F["share_zero"] = sum(1 for x in shares if x == 0)

    F["http_403"] = sum(1 for r in last.values() if r["status"] == "http_error" and r["http_status"] == "403")
    retried = [d for d in last if first[d] is not last[d]]
    F["retried"] = len(retried)
    F["retried_now_greek"] = sum(1 for d in retried if last[d]["status"] == "greek")

    # time spent crawling: from the first to the last log row, without the pauses of more than five minutes
    times = sorted(float(r["time"]) for r in rows)
    F["crawl_minutes"] = sum(b - a for a, b in zip(times, times[1:]) if b - a <= 300) / 60

    with open(os.path.join(OUT, "sample_check.csv"), encoding="utf-8", newline="") as f:
        sample = list(csv.DictReader(f))
    F["sample"] = sample
    F["n"] = len(sample)
    F["k"] = sum(1 for r in sample if r["passes"] == "True")
    F["k_stored"] = sum(1 for r in sample if r["stored_share"] and float(r["stored_share"]) >= 0.5)
    F["k_like_response_text"] = sum(1 for r in sample if r["naive_share"] and float(r["naive_share"]) >= 0.5)
    F["sample_status"] = collections.Counter(r["live_status"] for r in sample)
    F["sample_measurable"] = sum(1 for r in sample if r["live_share"] != "")
    F["sample_below_half"] = sum(1 for r in sample if r["live_share"] != "" and float(r["live_share"]) < 0.5)

    # what kind of pages the sampled homepages are (text the crawler stored)
    casino, notice = [], []
    with open(os.path.join(OUT, "sample_homepages.jsonl"), encoding="utf-8") as f:
        for line in f:
            page = json.loads(line)
            text = page.get("stored_text") or ""
            words = len(re.findall(r"[^\W\d_]+", text))
            if re.search(r"καζίν|casino", text[:120], flags=re.I):
                casino.append((page["domain"], text[:70]))
            if words < 150 and re.search(r"πωλείται το domain|domain πωλείται|domain προς πώληση|is for sale|προς πώληση"
                                         r"|υπό κατασκευή|under construction", text, flags=re.I):
                notice.append((page["domain"], text[:70]))
    F["sample_casino_pages"] = casino
    F["sample_notice_pages"] = notice
    F["sample_casino_in_title"] = len(casino)
    F["sample_short_notice_pages"] = len(notice)

    with open(os.path.join(OUT, "score.csv"), encoding="utf-8") as f:
        F["score_csv"] = list(csv.DictReader(f))[0]
    a = F["k"] / F["n"]
    F["accuracy"] = a
    F["P"] = F["N"] * a
    F["Score"] = score_of(F["N"], a)
    F["interval"] = wilson(F["k"], F["n"])
    F["score_interval"] = tuple(score_of(F["N"], x) for x in F["interval"])
    assert round(F["Score"]) == int(F["score_csv"]["Score"]) and F["N"] == int(F["score_csv"]["N"]), "score.csv disagrees"
    return F


def main():
    F = load()
    N, n, k, st, g = F["N"], F["n"], F["k"], F["status"], F["groups"]
    pct = lambda a, b: "%.1f%%" % (100 * a / b)
    print("RESULT")
    print("  seed %s   N %s   n %s   k %s   k/n %.3f   P %s   Score %s" % (
        F["score_csv"]["seed"], format(N, ","), format(n, ","), k, F["accuracy"], format(round(F["P"]), ","), format(round(F["Score"]), ",")))
    print("  95%% interval for k/n: %.3f - %.3f   ->  Score between %s and %s" % (
        F["interval"] + tuple(format(round(x), ",") for x in F["score_interval"])))
    print("\nCRAWL")
    print("  domains tested: %s   (rows in the log: %s)" % (format(F["tested"], ","), format(len(F["rows"]), ",")))
    for status, count in st.most_common():
        print("    %-18s %8s  %s" % (status, format(count, ","), pct(count, F["tested"])))
    print("  candidate names from Common Crawl: %s   found through links: %s" % (
        format(F["candidates"], ","), format(g["links_gr"]["tested"] + g["links_other"]["tested"], ",")))
    for name in ("cc_gr", "cc_cy", "cc_greek_script", "links_gr", "links_other"):
        print("    %-16s tested %8s   Greek %8s  (%s)" % (name, format(g[name]["tested"], ","), format(g[name]["greek"], ","), pct(g[name]["greek"], g[name]["tested"])))
    for name, label in (("cc_gr", ".gr"), ("cc_cy", ".cy")):
        words = g[name]["greek"] + g[name]["not_greek"]
        print("  %s names from Common Crawl: %s homepages with words, %s of them not Greek" % (label, format(words, ","), pct(g[name]["not_greek"], words)))
    cc_no_dns = sum(g[x]["no_dns"] for x in ("cc_gr", "cc_cy", "cc_greek_script"))
    print("  Common Crawl names that do not resolve: %s (%s)" % (format(cc_no_dns, ","), pct(cc_no_dns, F["candidates"])))
    print("  retried at the end: %s domains, %s of them Greek on the second try" % (format(F["retried"], ","), F["retried_now_greek"]))
    print("  HTTP 403: %s domains" % format(F["http_403"], ","))
    print("  time spent crawling: about %.0f minutes" % F["crawl_minutes"])
    print("\nTHE LIST")
    print("  endings:", ", ".join("%s %s" % (t, format(c, ",")) for t, c in F["tld"].most_common(6)))
    print("  redirect to another domain: %s (%s)" % (format(F["aliases"], ","), pct(F["aliases"], N)))
    print("  HTTP header names the charset: %s   does not: %s" % (pct(F["charset_in_header"], N), pct(N - F["charset_in_header"], N)))
    print("  homepages with words: %s   Greek share between 0.4 and 0.6: %s   no Greek word at all: %s" % (
        format(F["pages_with_words"], ","), pct(F["share_04_06"], F["pages_with_words"]), format(F["share_zero"], ",")))
    print("\nTHE SAMPLE (second visit)")
    print("  measurable Greek share on the second visit: %d   not measurable: %d %s" % (
        F["sample_measurable"], n - F["sample_measurable"], dict((s, c) for s, c in F["sample_status"].items() if s != "ok")))
    print("  measurable but below 0.5: %d   ->  k = %d" % (F["sample_below_half"], k))
    print("  pass on the stored text: %d   would pass if decoded like response.text: %d" % (F["k_stored"], F["k_like_response_text"]))
    print("  'casino' in the first 120 characters: %d   short for-sale / under-construction notices: %d" % (
        F["sample_casino_in_title"], F["sample_short_notice_pages"]))
    if "--examples" in sys.argv:
        for title, pages in (("casino in the first 120 characters", F["sample_casino_pages"]),
                             ("short for-sale / under-construction notices", F["sample_notice_pages"])):
            print("\n  %s:" % title)
            for domain, start in pages:
                print("    %-34s %s" % (domain, " ".join(start.split())))


if __name__ == "__main__":
    main()
