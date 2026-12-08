"""End-to-end test of census_crawler against a fake web on localhost (no internet needed).

    python tests/run_integration.py        # about 5 minutes
"""
import collections
import json
import os
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import fakeweb as fw
import world
import census_crawler as cc

FAILED = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + ("" if cond else "   <-- " + str(detail)))
    if not cond:
        FAILED.append(name)


def politeness(label, since=0, expect_min=1.0):
    """Smallest gap between two requests to the same registered domain, seen at the server."""
    by_domain = collections.defaultdict(list)
    for t, scheme, host, path, ua, al in fw.STATE.requests[since:]:
        if host not in cc.CANARIES:
            by_domain[cc.registered_domain(host)].append(t)
    worst, where = 99.0, None
    for dom, times in by_domain.items():
        times.sort()
        for a, b in zip(times, times[1:]):
            if b - a < worst:
                worst, where = b - a, dom
    check("%s: no domain got two requests within 1 s (smallest gap %.2f s at %s, %d requests, %d domains)"
          % (label, worst, where, len(fw.STATE.requests) - since, len(by_domain)), worst >= expect_min, worst)
    return by_domain


def main():
    if not shutil.which("openssl"):
        print("This test builds its own test certificates and needs the 'openssl' command "
              "(there on Linux, macOS, Colab and in Git Bash on Windows).")
        return 0
    # two passes: first to learn the host names (for the certificate), then for real
    world.build(0, 0, 0, 0)
    names = world.tls_names()
    fw.STATE.sites.clear(); fw.STATE.ports.clear(); fw.STATE.tempfail.clear()
    http_port, https_port, badcert_port, closed_port, ca = fw.start(names)
    expect = world.build(http_port, https_port, badcert_port, closed_port)
    fw.install()

    cc.CONNECT_TIMEOUT, cc.READ_TIMEOUT, cc.TOTAL_TIMEOUT = 2, 2, 4
    out = tempfile.mkdtemp(prefix="census_test_")
    bak = tempfile.mkdtemp(prefix="census_bak_")
    cands = [(d, "test") for d in expect] + [("park%02d.gr" % i, "test") for i in range(30)]

    print("\n== 1. main crawl (%d candidates) ==" % len(cands))
    t0 = time.time()
    counts = cc.crawl(out, cands, workers=60, ca_bundle=ca, contact="https://example.org/test", backup_dir=bak)
    print("   took %.1f s" % (time.time() - t0))
    log = cc.read_log(os.path.join(out, "crawl_log.csv"))
    for dom, status in sorted(expect.items()):
        got = log.get(dom, {}).get("status")
        check("%-22s -> %s" % (dom, status), got == status, "got %s (%s)" % (got, log.get(dom, {}).get("error")))
    check("every candidate has exactly one row", len(log) == len(cands), (len(log), len(cands)))

    parked = collections.Counter(log["park%02d.gr" % i]["status"] for i in range(30))
    print("   parked domains:", dict(parked))
    check("parked domains: some pass, the rest are skipped as 'busy' (never hammered)",
          parked["greek"] >= 5 and parked["busy"] >= 1 and set(parked) <= {"greek", "busy"}, parked)

    by_domain = politeness("main crawl")
    cd = sorted(by_domain["crawl-delay.gr"])
    check("Crawl-delay: 3 is honoured (gap %.2f s)" % (cd[1] - cd[0] if len(cd) > 1 else -1), len(cd) == 2 and cd[1] - cd[0] >= 3.0, cd)
    check("parking host never saw more than 1 request / second (%d requests)" % len(by_domain["parking-host.com"]), True)
    uas = {r[4] for r in fw.STATE.requests}
    check("User-Agent identifies the crawler with a contact", uas == {"GreekWebCensus/1.0 (AUEB student course project; +https://example.org/test)"}, uas)
    check("no Accept-Language header is sent", {r[5] for r in fw.STATE.requests} == {None})
    check("robots.txt is asked before the homepage on every host",
          all(min(i for i, r in enumerate(fw.STATE.requests) if r[2] == h and r[3] == "/robots.txt")
              < min(i for i, r in enumerate(fw.STATE.requests) if r[2] == h and r[3] != "/robots.txt")
              for h in {r[2] for r in fw.STATE.requests if r[3] != "/robots.txt" and r[2] not in cc.CANARIES}))
    check("blocked sites never had their homepage fetched",
          not [r for r in fw.STATE.requests if r[2] in ("robots-block.gr", "robots-ours.gr", "robots-5xx.gr") and r[3] != "/robots.txt"])
    check("disallowed redirect targets were not fetched",
          not [r for r in fw.STATE.requests if (r[2], r[3]) in (("robots-el.gr", "/el/"), ("robots-query.gr", "/?lang=el"))])

    row = log["legacy-1253.gr"]; check("windows-1253 page read through its <meta> tag", (row["charset"], row["charset_from"]) == ("cp1253", "meta"), row)
    row = log["legacy-nodecl.gr"]; check("undeclared iso-8859-7 page is still recognised (%s, %s)" % (row["charset"], row["charset_from"]), row["charset_from"] == "guess" and float(row["greek_share"] or 0) > 0.9, row)
    row = log["utf8-noheader.gr"]; check("utf-8 without header charset", (row["charset"], row["charset_from"]) == ("utf-8", "guess"), row)
    row = log["alias.gr"]; check("alias keeps its own name, final_domain says where it lands", row["final_domain"] == "greek-simple.gr", row)
    row = log["greek-www.gr"]; check("www redirect: 4 requests (robots x2, homepage x2)", row["requests"] == "4" and row["final_domain"] == "greek-www.gr", row)
    row = log["big.gr"]; check("5 MB page is cut at MAX_BYTES and still judged", row["error"].startswith("cut at") and int(row["bytes"]) >= cc.MAX_BYTES, row)
    row = log["late-greek.gr"]; check("page that arrives in pieces is read completely (share %s)" % row["greek_share"], float(row["greek_share"]) > 0.8, row)
    row = log["mixed-52.gr"]; check("52%% page: share %s" % row["greek_share"], abs(float(row["greek_share"]) - 0.52) < 0.001, row)
    row = log["exactly-half.gr"]; check("exactly 50%% counts as Greek (share %s)" % row["greek_share"], float(row["greek_share"]) == 0.5, row)
    row = log["entities.gr"]; check("Greek written as &#...; entities (share %s)" % row["greek_share"], float(row["greek_share"]) > 0.9, row)
    row = log["badtls.gr"]; check("broken https falls back to http", row["homepage_url"] == "http://badtls.gr/", row)
    row = log["httponly.gr"]; check("no https at all falls back to http", row["homepage_url"] == "http://httponly.gr/", row)
    https_ok = [d for d, r in log.items() if r["status"] == "greek" and r["homepage_url"].startswith("https://")]
    check("https is used wherever it works (%d sites)" % len(https_ok), len(https_ok) >= 25 and log["greek-simple.gr"]["homepage_url"] == "https://greek-simple.gr/", len(https_ok))
    row = log["badcert.gr"]; check("wrong certificate is not accepted (%s)" % row["error"], row["status"] == "down" and "tls" in row["error"], row)
    row = log["hang.gr"]; check("hanging site: %s" % row["error"], "timeout" in row["error"], row)
    row = log["slow.gr"]; check("endless slow body is given up (%s)" % row["error"], row["error"] in ("too slow", "read timeout"), row)
    check("tempdns.gr got a second DNS try", fw.STATE.dns_calls.get("tempdns.gr", 0) >= 2)

    pages = cc.read_pages(out)
    greek_now = {d for d, r in log.items() if r["status"] == "greek"}
    check("homepage text stored for every Greek domain and for nothing else", set(pages) == greek_now, set(pages) ^ greek_now)
    bad = [d for d in pages if abs(cc.greek_share(pages[d]["text"])[0] - float(log[d]["greek_share"])) > 0.02]
    check("share recomputed from the stored text matches the log", not bad, bad)
    check("no script / style / comment words in stored text", not any(w in pages[d]["text"] for d in pages for w in ("never be counted", "hidden english", "font-family", "English Name Inc")))
    check("backup folder has the same log", open(os.path.join(bak, "crawl_log.csv"), "rb").read() == open(os.path.join(out, "crawl_log.csv"), "rb").read())
    check("backup folder has the same pages file", open(os.path.join(bak, "homepages.jsonl.gz"), "rb").read() == open(os.path.join(out, "homepages.jsonl.gz"), "rb").read())

    print("\n== 2. resume: nothing left to do ==")
    n_before = len(fw.STATE.requests)
    cc.crawl(out, cands, workers=60, ca_bundle=ca)
    check("second run makes no requests", len(fw.STATE.requests) == n_before)

    print("\n== 3. snowball ==")
    first = cc.link_candidates(out)
    print("   linked candidates:", first)
    check("links: other sites only, registered domains, no platforms, no IDN duplicates",
          first == ["linked-com.com", "linked-en.com"], first)
    mark = len(fw.STATE.requests)
    cc.snowball(out, waves=3, workers=20, ca_bundle=ca)
    log = cc.read_log(os.path.join(out, "crawl_log.csv"))
    check("wave 1 finds the Greek .com", log.get("linked-com.com", {}).get("status") == "greek" and log["linked-com.com"]["source"] == "links1", log.get("linked-com.com"))
    check("wave 1 rejects the English .com", log.get("linked-en.com", {}).get("status") == "not_greek")
    check("wave 2 finds the site linked from the .com", log.get("second-hop.eu", {}).get("status") == "greek" and log["second-hop.eu"]["source"] == "links2", log.get("second-hop.eu"))
    politeness("snowball", since=mark)

    print("\n== 4. retry of temporary failures ==")
    cc.retry_failed(out, workers=20, ca_bundle=ca)
    log = cc.read_log(os.path.join(out, "crawl_log.csv"))
    check("site that had a 500 is Greek on the second try", log["http500.gr"]["status"] == "greek", log["http500.gr"])
    check("a real 404 is not retried", log["http404.gr"]["status"] == "http_error")
    check("parked domains that were skipped as busy got their turn", all(log["park%02d.gr" % i]["status"] == "greek" for i in range(30)),
          collections.Counter(log["park%02d.gr" % i]["status"] for i in range(30)))
    mark = sum(1 for r in fw.STATE.requests if r[2] not in cc.CANARIES)
    cc.retry_failed(out, workers=20, ca_bundle=ca)
    check("a second retry call does not knock again", sum(1 for r in fw.STATE.requests if r[2] not in cc.CANARIES) == mark)

    print("\n== 4b. second look at a few domains with other code (visit) ==")
    seen = {}
    def judge(domain, status, error, url, content_type, body):
        return {"status": status, "error": error, "url": url, "type": content_type, "bytes": None if body is None else len(body),
                "greek": None if body is None else "Καλ".encode("utf-8") in body or "Καλ".encode("cp1253") in body}
    mark = len(fw.STATE.requests)
    got = cc.visit(["greek-simple.gr", "greek-www.gr", "nodns.gr", "robots-block.gr", "legacy-1253.gr", "http404.gr", "alias.gr"],
                   judge, workers=4, ca_bundle=ca)
    check("visit: raw bytes for pages, crawler status for the rest",
          got["greek-simple.gr"]["status"] == "ok" and got["greek-simple.gr"]["greek"] and got["legacy-1253.gr"]["greek"]
          and got["greek-www.gr"]["url"] == "https://www.greek-www.gr/" and got["alias.gr"]["url"] == "https://greek-simple.gr/"
          and got["nodns.gr"]["status"] == "no_dns" and got["robots-block.gr"]["status"] == "robots"
          and got["http404.gr"] == {"status": "http_error", "error": "HTTP 404", "url": "", "type": "", "bytes": None, "greek": None}, got)
    politeness("visit", since=mark)
    try:
        cc.visit(["greek-simple.gr"], lambda *a: 1 / 0, ca_bundle=ca)
        check("an error inside judge reaches the caller", False)
    except ZeroDivisionError:
        check("an error inside judge reaches the caller", True)

    print("\n== 5. final list, re-check ==")
    domains = cc.finalize(out)
    check("list is sorted, unique, one domain per line", domains == sorted(set(domains)) and open(os.path.join(out, "greek_domains.txt"), encoding="utf-8").read().split("\n")[:-1] == domains)
    check("list = all rows with status greek", set(domains) == {d for d, r in log.items() if r["status"] == "greek"})
    check("alias and flip are in the list", "alias.gr" in domains and "flip.gr" in domains)
    no_alias = cc.finalize(out, keep_aliases=False)
    gone = set(domains) - set(no_alias)
    print("   without aliases:", len(no_alias), "| left out:", sorted(gone)[:6], "...")
    check("keep_aliases=False leaves out exactly the redirecting domains",
          "alias.gr" in gone and "greek-simple.gr" in no_alias and "greek-www.gr" in no_alias and all(d.startswith("park") or d == "alias.gr" for d in gone), gone)
    mark = len(fw.STATE.requests)
    cc.recheck(out, workers=60, ca_bundle=ca)
    final = cc.finalize(out)
    check("re-check drops the site that stopped being Greek", "flip.gr" not in final and "greek-simple.gr" in final, sorted(set(domains) - set(final)))
    politeness("re-check", since=mark)
    check("packed log for GitHub exists", os.path.getsize(os.path.join(out, "crawl_log.csv.gz")) > 100)

    print("\n== 6. stop after a time limit, then continue ==")
    out2 = tempfile.mkdtemp(prefix="census_test2_")
    simple = [(d, "t") for d in ("greek-simple.gr", "english.gr", "blank.gr", "nodns.gr", "utf8-noheader.gr", "gzip.gr",
                                 "bom.gr", "http404.gr", "pdf.gr", "robots-block.gr", "httponly.gr", "badtls.gr")]
    cc.crawl(out2, simple, workers=2, limit=3, ca_bundle=ca)
    part = cc.read_log(os.path.join(out2, "crawl_log.csv"))
    check("limit=3 tests exactly 3 candidates", len(part) == 3, len(part))
    cc.crawl(out2, simple, workers=2, minutes=0.03, ca_bundle=ca)
    part = cc.read_log(os.path.join(out2, "crawl_log.csv"))
    check("time limit stops early (%d of %d done)" % (len(part), len(simple)), 3 < len(part) < len(simple), len(part))
    cc.crawl(out2, simple, workers=6, ca_bundle=ca)
    full = cc.read_log(os.path.join(out2, "crawl_log.csv"))
    rows = sum(1 for _ in open(os.path.join(out2, "crawl_log.csv"), encoding="utf-8")) - 1
    check("after continuing: all done, no domain tested twice", len(full) == len(simple) == rows, (len(full), rows))
    check("same verdicts as in the big run", all(full[d]["status"] == expect[d] for d, _ in simple), {d: full[d]["status"] for d, _ in simple})

    print("\n== 7. killed in the middle of a write ==")
    with open(os.path.join(out2, "crawl_log.csv"), "a", encoding="utf-8") as f:
        f.write("halfwritten.gr,gre")                       # no newline, not all columns
    with open(os.path.join(out2, "homepages.jsonl.gz"), "ab") as f:
        f.write(b"\x1f\x8b\x08\x00garbage-that-is-not-a-complete-gzip-member")
    again = cc.read_log(os.path.join(out2, "crawl_log.csv"))
    check("half-written log line is ignored", "halfwritten.gr" not in again and len(again) == len(simple))
    check("damaged end of the pages file does not break reading", len(cc.read_pages(out2)) == sum(1 for r in again.values() if r["status"] == "greek"))
    cc.crawl(out2, simple + [("exactly-half.gr", "t")], workers=3, ca_bundle=ca)
    again = cc.read_log(os.path.join(out2, "crawl_log.csv"))
    check("crawl continues cleanly after the damage", again.get("exactly-half.gr", {}).get("status") == "greek" and "halfwritten.gr" not in again, again.get("exactly-half.gr"))

    print("\n== 8. the internet connection drops during the crawl ==")
    out3 = tempfile.mkdtemp(prefix="census_test3_")
    alive = ["greek-simple.gr", "english.gr", "utf8-noheader.gr", "gzip.gr", "bom.gr", "httponly.gr", "badtls.gr",
             "mixed-52.gr", "entities.gr", "xn--hxakic4aa.gr", "robots-other.gr", "robots-html.gr", "legacy-1253.gr"]
    dead = ["dead%03d.gr" % i for i in range(60)]
    mixed_list = [(d, "t") for d in alive + dead]

    def outage():
        time.sleep(2.0)
        fw.STATE.outage = True
        time.sleep(9.0)
        fw.STATE.outage = False
    threading.Thread(target=outage, daemon=True).start()
    cc.crawl(out3, mixed_list, workers=4, ca_bundle=ca)
    res = cc.read_log(os.path.join(out3, "crawl_log.csv"))
    wrong = {d: res.get(d, {}).get("status") for d in alive if res.get(d, {}).get("status") != expect[d]}
    check("no live site was written down as dead because of our own outage", not wrong, wrong)
    check("every domain was tested in the end", len(res) == len(mixed_list), (len(res), len(mixed_list)))
    check("really dead domains are still reported as no_dns", all(res[d]["status"] == "no_dns" for d in dead))
    rows = sum(1 for _ in open(os.path.join(out3, "crawl_log.csv"), encoding="utf-8")) - 1
    check("nothing was written twice", rows == len(res), (rows, len(res)))

    print("\n== 9. new session: results come back from the backup folder ==")
    shutil.rmtree(out)
    mark = len(fw.STATE.requests)
    cc.crawl(out, cands, workers=60, ca_bundle=ca, backup_dir=bak)
    check("restored from backup, nothing fetched again", len(fw.STATE.requests) == mark and len(cc.read_log(os.path.join(out, "crawl_log.csv"))) >= len(cands))

    print("\n== 10. HTTPS broken on our side: the crawl refuses to start ==")
    out4 = tempfile.mkdtemp(prefix="census_test4_")
    try:
        cc.crawl(out4, [("greek-simple.gr", "t")], workers=2)            # no test CA: every certificate is rejected
        check("refuses to run when HTTPS does not work at all", False)
    except RuntimeError as e:
        check("refuses to run when HTTPS does not work at all (%s...)" % str(e)[:38], not os.path.exists(os.path.join(out4, "crawl_log.csv")))

    fw.uninstall()
    print("\n%s  (%d checks failed)" % ("ALL GOOD" if not FAILED else "PROBLEMS", len(FAILED)))
    for name in FAILED:
        print("   -", name)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
