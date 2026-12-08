"""Unit tests for the pieces of census_crawler that need no network.

    python -m pytest tests/test_units.py
"""
import gzip
import http.server
import os
import random
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import census_crawler as cc


# ---------------------------------------------------------------- Section 1
def share(text):
    return cc.greek_share(text)[0]


def test_examples_from_the_rule():
    assert cc.greek_share("Καλημέρα Αθήνα") == (1.0, 2, 2)
    assert cc.greek_share("Hello world") == (0.0, 2, 0)
    assert cc.greek_share("Αθήνα hello") == (0.5, 2, 1)
    assert cc.greek_share("ἀρχή καλή") == (1.0, 2, 2)                 # polytonic block U+1F00-1FFF
    assert cc.greek_share("123 !!! 2026 €") == (None, 0, 0)           # blank
    assert cc.greek_share("Τηλ: 210-1234567, e-mail") == (1 / 3, 3, 1)   # numbers and punctuation ignored
    assert cc.greek_share("ΕΛΛΑΔΑ2026") == (1.0, 1, 1)                # digits split nothing Greek away
    assert cc.greek_share("Aθήνα") == (0.0, 1, 0)                     # Latin A inside a Greek word: not a Greek word
    assert cc.greek_share("Привет мир 你好") == (0.0, 3, 0)            # other alphabets are words, not Greek


def test_visible_text_drops_what_is_not_visible():
    page = ("<html><head><title>Τίτλος</title><style>p > a {color:red}</style>"
            "<script>if (a<b && c>d) document.write('<p>nope</p>');</script></head>"
            "<body><!-- σχόλιο <b>comment</b> --><p class=\"x\">Καλή <b>μέρα</b></p>"
            "<img alt=\"a > b\" src=x><a title='2 > 1' href=#>σύνδεσμος</a>"
            "<SCRIPT type=\"text/javascript\">\nvar s = \"</p>\";\n</SCRIPT>τέλος</body></html>")
    assert cc.visible_text(page) == "Τίτλος Καλή μέρα σύνδεσμος τέλος"


def test_visible_text_edge_cases():
    assert cc.visible_text("a &lt; b &amp; γ &#945;&#x3b2; &nbsp; &Alpha;") == "a < b & γ αβ Α"
    assert cc.visible_text("τιμή < 5 και > 3 <b>ναι</b>") == "τιμή < 5 και > 3 ναι"       # a lone '<' is text
    assert cc.visible_text("<p>πριν<script>var x = 1;") == "πριν"                         # unclosed script: rest is code
    assert cc.visible_text("<p>πριν<!-- never closed <p>κρυφό</p>") == "πριν"
    assert cc.visible_text("<!DOCTYPE html><?xml version='1.0'?><p>ναι</p>") == "ναι"
    assert cc.visible_text("<script>a</script>ένα<style>b</style>δύο<script src=x></script>τρία") == "ένα δύο τρία"
    assert cc.visible_text("<script>/* <!-- */ var a;</script>μετά το script") == "μετά το script"
    assert cc.visible_text("<!-- <script> -->ορατό<script>x</script>") == "ορατό"
    assert cc.visible_text("<a href=\"x>σπασμένο</a> κείμενο") != ""                      # broken quote must not hang
    assert cc.visible_text("") == ""


def test_same_answer_as_beautifulsoup_on_ordinary_pages():
    rnd = random.Random(7)
    greek = "Καλώς ήρθατε στην ιστοσελίδα μας προσφορές υπηρεσίες επικοινωνία".split()
    latin = "welcome home page offers services contact about news".split()
    for _ in range(200):
        parts = []
        for _ in range(rnd.randint(1, 60)):
            w = " ".join(rnd.choice(greek if rnd.random() < 0.6 else latin) for _ in range(rnd.randint(1, 8)))
            tag = rnd.choice(["p", "div", "span", "h2", "li", "a", "td", "strong", "noscript", "option", "button"])
            attr = rnd.choice(["", ' class="c"', " data-x='1 > 0'", ' title="πληροφορίες & more"', ' style="color:red"'])
            parts.append("<%s%s>%s</%s>" % (tag, attr, w, tag))
            if rnd.random() < 0.2:
                parts.append("<script>var t = '%s';</script>" % rnd.choice(latin))
            if rnd.random() < 0.1:
                parts.append("<!-- %s -->" % rnd.choice(latin))
            if rnd.random() < 0.1:
                parts.append("<style>.a{b:c}</style><br/><img src='i.png' alt='εικόνα'>")
        page = "<html><head><title>Τίτλος page</title></head><body>%s</body></html>" % "".join(parts)
        ours, soup = cc.greek_share(cc.visible_text(page)), cc.greek_share(cc.soup_text(page))
        assert ours == soup, page


# ---------------------------------------------------------------- encodings
G = "<html><body><p>Καλημέρα σας, αυτή είναι μια ελληνική σελίδα</p></body></html>"


def test_decode_order_like_a_browser():
    assert cc.decode_page(G.encode("utf-8"), "text/html; charset=UTF-8")[1:] == ("utf-8", "header")
    assert cc.decode_page(G.encode("cp1253"), "text/html; charset=windows-1253")[0] == G
    meta = G.replace("<body>", '<head><meta http-equiv="Content-Type" content="text/html; charset=iso-8859-7"></head><body>')
    text, enc, where = cc.decode_page(meta.encode("iso8859-7"), "text/html")
    assert (text, enc, where) == (meta, "iso8859-7", "meta")
    meta5 = G.replace("<body>", "<head><meta charset='windows-1253'></head><body>")
    assert cc.decode_page(meta5.encode("cp1253"), "")[1:] == ("cp1253", "meta")
    assert cc.decode_page(G.encode("utf-8"), "text/html")[1:] == ("utf-8", "guess")
    assert cc.decode_page(b"\xef\xbb\xbf" + G.encode("utf-8"), "text/html; charset=iso-8859-7")[1:] == ("utf-8", "bom")
    assert cc.decode_page(G.encode("utf-8"), "text/html; charset=utf8")[0] == G
    assert cc.decode_page(G.encode("utf-8"), "text/html; charset=no-such-thing")[0] == G        # unknown label: go on
    # header wins over meta, like in a browser
    assert cc.decode_page(meta.encode("iso8859-7"), "text/html; charset=utf-8")[2] == "header"
    assert cc.decode_page(b"", "text/html")[0] == ""


def test_undeclared_legacy_greek_is_still_greek():
    body = ("<html><body>" + "<p>Καλώς ήρθατε στην ιστοσελίδα μας. Προσφέρουμε υπηρεσίες υψηλής ποιότητας.</p>" * 5 + "</body></html>")
    for codec in ("iso8859-7", "cp1253"):
        text, enc, where = cc.decode_page(body.encode(codec), "text/html")
        assert where == "guess"
        assert cc.greek_share(cc.visible_text(text))[0] > 0.9, (codec, enc)


# ---------------------------------------------------------------- robots.txt
def allowed(robots, path):
    return cc.Robots(robots).allowed(path)


def test_robots_basics():
    assert allowed("", "/")
    assert allowed("User-agent: *\nDisallow:\n", "/")
    assert not allowed("User-agent: *\nDisallow: /\n", "/")
    assert not allowed("user-agent: *\ndisallow: /   # everything\n", "/el/")
    assert allowed("User-agent: *\nDisallow: /admin\n", "/")
    assert not allowed("User-agent: *\nDisallow: /admin\n", "/admin/login")
    assert allowed("User-agent: BadBot\nDisallow: /\n", "/")
    assert not allowed("User-agent: BadBot\nUser-agent: *\nDisallow: /\n", "/")           # two agents, one group
    assert not allowed("User-agent: *\nAllow: /\n\nUser-agent: greekwebcensus\nDisallow: /\n", "/")
    assert allowed("User-agent: *\nDisallow: /\n\nUser-agent: GreekWebCensus\nAllow: /\n", "/")
    assert allowed("<html><body>User agent: nothing here</body></html>", "/")              # soft 404 page


def test_robots_wildcards_and_longest_match():
    r = "User-agent: *\nAllow: /$\nDisallow: /\n"
    assert allowed(r, "/") and not allowed(r, "/el/") and not allowed(r, "/index.html")
    r = "User-agent: *\nDisallow: /*?\n"
    assert allowed(r, "/") and not allowed(r, "/?lang=el") and not allowed(r, "/el/?x=1")
    r = "User-agent: *\nDisallow: /*.php$\n"
    assert not allowed(r, "/index.php") and allowed(r, "/index.php?a=1") and allowed(r, "/")
    r = "User-agent: *\nDisallow: /el\nAllow: /el/\n"                                    # longer rule wins
    assert allowed(r, "/el/") and not allowed(r, "/elections")
    r = "User-agent: *\nDisallow: /el/\nAllow: /el/\n"                                   # tie: allow wins
    assert allowed(r, "/el/")
    r = "User-agent: *\nDisallow: /a*b*c\n"
    assert not allowed(r, "/a1b2c3") and allowed(r, "/a1c2b3") and allowed(r, "/abx")
    assert cc.Robots("User-agent: *\nCrawl-delay: 7\nDisallow: /x\n").delay == 7
    assert cc.Robots("User-agent: *\nCrawl-delay: soon\n").delay is None


# ---------------------------------------------------------------- domains and links
def test_registered_domain():
    rd = cc.registered_domain
    assert rd("www.news.gr") == rd("blog.news.gr") == rd("NEWS.GR.") == "news.gr"
    assert rd("shop.example.com.gr") == "example.com.gr"
    assert rd("ελλάδα.gr") == "xn--hxakic4aa.gr"
    assert rd("192.168.1.1") is None and rd("") is None and rd(None) is None and rd("gr") is None
    assert rd("bad_host.gr") is None and rd("a" * 300 + ".gr") is None


def test_greek_idn_detection():
    assert cc.has_greek_label(["xn--hxakic4aa"])                 # ελλάδα
    assert not cc.has_greek_label(["xn--mnchen-3ya"])            # münchen
    assert not cc.has_greek_label(["xn--80aswg"])                # сайт (Cyrillic)
    assert not cc.has_greek_label(["news", "xn--"])


def test_linked_domains():
    page = ('<a href="https://www.other.gr/x">1</a><A HREF=\'http://shop.other.gr\'>2</A><a href=//third.com/a>3</a>'
            '<a href="/local">4</a><a href="mailto:a@b.gr">5</a><a href="https://me.gr/page">6</a>'
            '<a class="b" href = "https://sub.fourth.com.gr/?q=1&amp;r=2">7</a><a href="javascript:void(0)">8</a>'
            '<a href="https://[bad">9</a><link href="https://not-a-link.gr/style.css">')
    assert cc.linked_domains(page, "me.gr") == ["fourth.com.gr", "other.gr", "third.com"]


# ---------------------------------------------------------------- Common Crawl graph reader
class _GraphServer(http.server.BaseHTTPRequestHandler):
    data = b""
    drops = 0            # how many times to cut the connection in the middle
    ranges = True
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        cls = type(self)
        start = 0
        rng = self.headers.get("Range")
        cls.seen.append(rng)
        if rng and cls.ranges:
            start = int(rng.split("=")[1].split("-")[0])
            self.send_response(206)
        else:
            self.send_response(200)
        body = cls.data[start:]
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "application/octet-stream")
        self.end_headers()
        if cls.drops > 0:
            cls.drops -= 1
            self.wfile.write(body[: len(body) // 3])
            self.wfile.flush()
            self.connection.close()
            return
        self.wfile.write(body)


def _serve(data, drops=0, ranges=True):
    _GraphServer.data, _GraphServer.drops, _GraphServer.ranges, _GraphServer.seen = data, drops, ranges, []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _GraphServer)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d/graph.txt.gz" % srv.server_address[1]


def _fake_graph(n=300_000):
    rnd = random.Random(3)
    lines, expect = [], {}
    for i in range(n):
        r = rnd.random()
        name = "site%d" % i
        if r < 0.010:
            rev, dom, src = "gr." + name, name + ".gr", "cc_gr"
        elif r < 0.013:
            rev, dom, src = "gr.com." + name, name + ".com.gr", "cc_gr"
        elif r < 0.015:
            rev, dom, src = "cy.com." + name, name + ".com.cy", "cc_cy"
        elif r < 0.016:
            rev, dom, src = "xn--qxam." + name, name + ".xn--qxam", "cc_el"
        elif r < 0.017:
            rev, dom, src = "com.xn--hxakic4aa" + str(i), None, None            # not valid punycode -> ignored
        elif r < 0.018:
            rev, dom, src = "eu.xn--hxakic4aa", "xn--hxakic4aa.eu", "cc_idn"      # ελλάδα.eu
        elif r < 0.0185:
            rev, dom, src = "com.ελλάδα", "xn--hxakic4aa.com", "cc_idn"           # the same kind of name, not punycoded
        elif r < 0.019:
            rev, dom, src = "ελ.ονομα%d" % i, None, None                          # filled in below
        elif r < 0.020:
            rev, dom, src = "de.xn--mnchen-3ya", None, None                      # German IDN: not ours
        elif r < 0.021:
            rev, dom, src = "com.grammar" + str(i), None, None                   # 'gr' only as a prefix of a name
        else:
            rev, dom, src = rnd.choice(["com.", "org.", "de.", "net.", "io."]) + name, None, None
        if rev.startswith("ελ."):
            dom, src = cc.registered_domain(rev[3:] + ".ελ"), "cc_el"
        lines.append("%d\t%s\t%d" % (i, rev, rnd.randint(1, 9)))
        if dom:
            expect[dom] = src
    return ("\n".join(lines)).encode(), expect            # note: no newline after the last line


def _collect(url):
    old = cc.time.sleep
    cc.time.sleep = lambda s: None                       # do not really wait between retries
    try:
        found = {}
        for d, s in cc.cc_graph_domains(url=url):
            found.setdefault(d, s)
        return found
    finally:
        cc.time.sleep = old


def test_graph_reader_plain(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    raw, expect = _fake_graph()
    srv, url = _serve(gzip.compress(raw))
    assert _collect(url) == expect
    srv.shutdown()


def test_graph_reader_last_line_and_members(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    part1 = b"1\tcom.a\t1\n2\tgr.one\t1\n"
    part2 = b"3\tgr.two\t2\n4\tgr.com.three\t1"                 # second gzip member, last line without newline
    srv, url = _serve(gzip.compress(part1) + gzip.compress(part2))
    assert _collect(url) == {"one.gr": "cc_gr", "two.gr": "cc_gr", "three.com.gr": "cc_gr"}
    srv.shutdown()


def test_graph_reader_survives_dropped_connections(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    raw, expect = _fake_graph()
    srv, url = _serve(gzip.compress(raw), drops=3)
    assert _collect(url) == expect
    assert [r for r in _GraphServer.seen if r], "the download should have continued with Range requests"
    srv.shutdown()


def test_graph_reader_when_server_ignores_range(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    raw, expect = _fake_graph(60_000)
    srv, url = _serve(gzip.compress(raw), drops=1, ranges=False)
    assert _collect(url) == expect
    srv.shutdown()


def test_candidates_file(tmp_path, monkeypatch):
    extra = tmp_path / "our_list.txt"
    extra.write_text("News.GR\nhttps://www.shop.gr/path?x=1\n# comment\n\nfacebook.com\nbad_host\nblog.news.gr\nextra.com,123\n", encoding="utf-8")
    out = tmp_path / "out"
    cands = cc.build_candidates(str(out), extra=[str(extra)], use_graph=False)
    assert cands == [("extra.com", "list:our_list"), ("news.gr", "list:our_list"), ("shop.gr", "list:our_list")]
    assert cc.read_candidates(str(out)) == cands
    assert cc.build_candidates(str(out), use_graph=False) == cands             # second call reuses the file


# ---------------------------------------------------------------- politeness and bookkeeping
def test_throttle_spacing_and_queue_limit():
    import time
    th = cc.Throttle(delay=0.2)
    stamps = []

    def hit():
        if th.acquire("x.gr"):
            stamps.append(time.monotonic())
            time.sleep(0.05)
            th.release("x.gr")

    threads = [threading.Thread(target=hit) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stamps.sort()
    assert len(stamps) == 6
    assert min(b - a for a, b in zip(stamps, stamps[1:])) >= 0.2 + 0.05 - 0.005     # pause counts from the END of a request

    slow = cc.Throttle(delay=5)
    assert slow.acquire("y.gr")                                  # holder
    refused = []
    waiters = [threading.Thread(target=lambda: refused.append(slow.acquire("y.gr")), daemon=True) for _ in range(8)]
    for t in waiters:
        t.start()
    time.sleep(0.5)
    assert refused.count(False) == 4, refused                    # 20 s limit / 5 s delay: holder + 4 may queue, 4 are refused


def test_pulse_judgement():
    p = cc.Pulse.__new__(cc.Pulse)
    p.lock = threading.Lock()
    p.times, p.oks = [0, 5, 10, 15, 20, 25], [True, True, False, False, True, True]
    assert p.trusts(1, 4) is True               # good pulse before (0) and after (5)
    assert p.trusts(6, 8) is False              # next pulse (10) was bad
    assert p.trusts(11, 14) is False            # in the middle of the outage
    assert p.trusts(16, 19) is False            # started while we were down
    assert p.trusts(21, 24) is True
    assert p.trusts(3, 22) is False             # long check that spans the outage
    assert p.trusts(26, 27) is None             # no pulse after it yet
    assert p.trusts(12, 30) is False            # already known to be bad, no need to wait
