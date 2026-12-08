"""The fake sites and what the crawler is expected to say about each of them."""
import threading
import time

import fakeweb as fw
from fakeweb import GREEK, ENGLISH, page

G = page("<h1>Καλημέρα</h1><p>" + GREEK * 5 + "</p>")
E = page("<h1>Hello</h1><p>" + ENGLISH * 5 + "</p>", title="Home page", lang="en")


class Site:
    def __init__(self, home, robots=None, extra=None):
        self.home, self.robots, self.extra = home, robots, extra or {}
        self.hits = 0
        self.lock = threading.Lock()

    def __call__(self, req):
        path = req.path
        if path == "/robots.txt":
            if self.robots is None:
                return req.reply(404, b"not found", "text/plain")
            if isinstance(self.robots, int):
                return req.reply(self.robots, b"error", "text/plain")
            if callable(self.robots):
                return self.robots(req)
            return req.reply(200, self.robots, "text/plain")
        if path in self.extra:
            return self.extra[path](req)
        if path == "/":
            with self.lock:
                self.hits += 1
            return self.home(req)
        return req.reply(404, b"not found", "text/plain")


def html(body, **kw):
    return lambda req: req.reply(200, body, **kw)


def to(where, status=301):
    return lambda req: req.redirect(where, status)


def build(http_port, https_port, badcert_port, closed_port):
    """Fills fw.STATE with sites. Returns {domain: expected status}."""
    S, P = fw.STATE.sites, fw.STATE.ports
    both = {443: https_port, 80: http_port}
    expect = {}

    def add(host, site, ports=None, status=None):
        S[host] = site
        P[host] = ports or both
        if status:
            expect[host] = status

    links = ('<a href="https://www.linked-com.com/page?x=1">Συνεργάτες</a> <a href=\'http://linked-en.com\'>partner</a> '
             '<a href="https://facebook.com/somepage">fb</a> <a href=//greek-www.gr/contact>επικοινωνία</a> '
             '<a href="/local">τοπικό</a> <a href="mailto:info@greek-simple.gr">mail</a> '
             '<a href="https://blog.linked-com.com/">blog</a> <a href="https://ελλάδα.gr/">idn</a>')
    add("greek-simple.gr", Site(html(page("<p>" + GREEK * 4 + "</p>" + links))), status="greek")

    add("greek-www.gr", Site(to("https://www.greek-www.gr/"), robots=to("https://www.greek-www.gr/robots.txt")), status="greek")
    add("www.greek-www.gr", Site(html(G), robots="User-agent: *\nDisallow: /admin/\n"))

    add("english.gr", Site(html(E)), status="not_greek")
    add("blank.gr", Site(html("<html><head><script>var a = 'only script words';</script></head><body><img src=x.png> 123 !!! </body></html>")), status="blank")
    add("emptybody.gr", Site(html("")), status="blank")
    add("metarefresh.gr", Site(html('<html><head><meta http-equiv="refresh" content="0; url=/el/"></head><body></body></html>')), status="blank")
    expect["nodns.gr"] = "no_dns"
    add("down.gr", Site(html(G)), ports={443: closed_port, 80: closed_port}, status="down")
    add("httponly.gr", Site(html(G)), ports={443: closed_port, 80: http_port}, status="greek")
    add("badtls.gr", Site(html(G)), ports={443: http_port, 80: http_port}, status="greek")
    add("badcert.gr", Site(to("https://badcert.gr/")), ports={443: badcert_port, 80: http_port}, status="down")

    add("robots-block.gr", Site(html(G), robots="User-agent: *\nDisallow: /\n"), status="robots")
    add("robots-5xx.gr", Site(html(G), robots=503), status="robots")
    add("robots-allowhome.gr", Site(html(G), robots="User-agent: *\nAllow: /$\nDisallow: /\n"), status="greek")
    add("robots-ours.gr", Site(html(G), robots="User-agent: *\nDisallow:\n\nUser-agent: GreekWebCensus\nDisallow: /\n"), status="robots")
    add("robots-other.gr", Site(html(G), robots="User-agent: BadBot\nDisallow: /\n\nUser-agent: *\nDisallow: /private\n"), status="greek")
    add("robots-html.gr", Site(html(G), robots=html(E)), status="greek")          # soft 404: a web page instead of robots.txt
    add("crawl-delay.gr", Site(html(G), robots="User-agent: *\nCrawl-delay: 3\nDisallow: /tmp\n"), status="greek")

    greek_1253 = page("<p>" + GREEK * 4 + "</p>", head='<meta http-equiv="Content-Type" content="text/html; charset=windows-1253">')
    add("legacy-1253.gr", Site(html(greek_1253.encode("cp1253"), ctype="text/html")), status="greek")
    add("legacy-nodecl.gr", Site(html(page("<p>" + GREEK * 6 + "</p>").encode("iso8859-7"), ctype="text/html")), status="greek")
    add("utf8-noheader.gr", Site(html(G, ctype="text/html")), status="greek")
    add("no-content-type.gr", Site(html(G, ctype=None)), status="greek")
    add("header-latin1.gr", Site(html(G, ctype="text/html; charset=ISO-8859-1")), status="not_greek")   # header wins, like in a browser
    add("bom.gr", Site(html(b"\xef\xbb\xbf" + G.encode("utf-8"), ctype="text/html")), status="greek")

    def mixed(n_greek, n_english):
        return page("<p>" + "λέξη " * n_greek + "word " * n_english + "</p>", title="x")
    add("mixed-52.gr", Site(html(mixed(52, 48 - 1))), status="greek")       # title adds one latin word
    add("mixed-48.gr", Site(html(mixed(48, 52 - 1))), status="not_greek")
    add("exactly-half.gr", Site(html(mixed(50, 50 - 1))), status="greek")

    add("alias.gr", Site(to("https://greek-simple.gr/")), status="greek")
    add("to-facebook.gr", Site(to("https://www.facebook.com/somepage", 302)), status="redirect_platform")
    add("loop.gr", Site(to("https://loop.gr/")), status="down")
    add("http404.gr", Site(lambda req: req.reply(404, G)), status="http_error")
    add("pdf.gr", Site(html(b"%PDF-1.4 ...", ctype="application/pdf")), status="not_html")
    add("slow.gr", Site(lambda req: req.chunked(["<p>" + GREEK + "</p>"] * 12, pause=0.6)), status="down")
    add("hang.gr", Site(lambda req: (time.sleep(6), req.reply(200, G))), status="down")
    add("big.gr", Site(html(page("<p>" + GREEK * 30000 + "</p>"))), status="greek")
    # Greek text arrives late and in pieces: a crawler that reads only the first piece sees English
    add("late-greek.gr", Site(lambda req: req.chunked(
        ["<html><head><title>Welcome home page</title></head><body><p>" + ENGLISH + "</p>"] +
        ["<p>" + GREEK * 3 + "</p>"] * 4 + ["</body></html>"], pause=0.15)), status="greek")
    add("gzip.gr", Site(html(G, encoding="gzip")), status="greek")
    add("entities.gr", Site(html(page("<p>" + "".join("&#%d;" % ord(c) if ord(c) > 127 else c for c in GREEK * 3)
                                      + " &Alpha;&theta;&eta;&nu;&alpha; &amp; &lt;b&gt;</p>", title="&Kappa;&alpha;&lambda;&#972;"))), status="greek")
    add("xn--hxakic4aa.gr", Site(html(G)), status="greek")
    add("relredirect.gr", Site(to("/el/", 302), robots="User-agent: *\nDisallow: /en/\n", extra={"/el/": html(G)}), status="greek")
    add("robots-el.gr", Site(to("/el/", 302), robots="User-agent: *\nDisallow: /el/\n", extra={"/el/": html(G)}), status="robots")
    add("robots-query.gr", Site(to("/?lang=el", 302), robots="User-agent: *\nDisallow: /*?\n", extra={"/?lang=el": html(G)}), status="robots")
    fw.STATE.tempfail.add("tempdns.gr")
    add("tempdns.gr", Site(html(G)), status="greek")

    # first visit: server error, later visits: fine  (for retry_failed)
    def flaky(req, state={"n": 0}):
        state["n"] += 1
        return req.reply(500, b"oops") if state["n"] == 1 else req.reply(200, G)
    add("http500.gr", Site(flaky), status="http_error")

    # Greek on the first visit, English afterwards  (for recheck)
    def flip(req, state={"n": 0}):
        state["n"] += 1
        return req.reply(200, G if state["n"] == 1 else E)
    add("flip.gr", Site(flip), status="greek")

    # found only through links
    add("linked-com.com", Site(to("https://www.linked-com.com/")))
    add("www.linked-com.com", Site(html(page("<p>" + GREEK * 3 + '</p><a href="https://second-hop.eu/">άλλο</a>'))))
    add("linked-en.com", Site(html(E)))
    add("second-hop.eu", Site(html(G)))

    # 30 parked domains that all redirect to the same parking host
    add("parking-host.com", Site(html(page("<p>Το όνομα χώρου έχει κατοχυρωθεί. " + GREEK + "</p>")),
                                 extra={"/parked": html(page("<p>Το όνομα χώρου έχει κατοχυρωθεί. " + GREEK + "</p>"))}))
    for i in range(30):
        add("park%02d.gr" % i, Site(to("https://parking-host.com/parked", 302)))

    for canary in ("www.google.com", "www.cloudflare.com", "www.wikipedia.org"):     # "is my connection alive"
        add(canary, Site(html(E)))
    return expect


def tls_names():
    names = set(fw.STATE.sites)
    for extra in ("badcert.gr",):
        names.discard(extra)
    return sorted(names)
