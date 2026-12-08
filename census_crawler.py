"""
Greek web census  -  Assignment 2, Part A

The usual way to find Greek websites is to start from a few seed pages and follow links.
Here the starting point is different: take (nearly) every .gr / .cy / .ελ domain name that
Common Crawl has ever seen, and test the homepage of each one, once, with the rule of
Section 1. Links found on the Greek homepages then lead to Greek sites on other endings
(.com, .eu, ...).

    1. candidates   domain names from the Common Crawl domain graph (+ any lists we already have)
    2. crawl        robots.txt -> homepage -> Greek share       (1 request / second / domain)
    3. snowball     the same check for domains that Greek homepages link to
    4. finalize     greek_domains.txt, one domain per line

All output is append-only, so a run can be stopped (Ctrl+C, or the stop button of the
notebook) and continued later with the same command.

Terminal:
    python census_crawler.py candidates
    python census_crawler.py crawl --minutes 120       # run it again to continue
    python census_crawler.py snowball --waves 2
    python census_crawler.py finalize

Notebook:
    import census_crawler as cc
    cc.build_candidates("census_out")
    cc.crawl("census_out", minutes=120)

Needs:  pip install requests tldextract beautifulsoup4
"""

import argparse
import bisect
import codecs
import collections
import csv
import functools
import gzip
import html as html_lib
import http.client
import json
import os
import queue
import random
import re
import shutil
import socket
import sys
import threading
import time
import zlib
from urllib.parse import urljoin, urlsplit

import requests
import requests.adapters
import tldextract
import urllib3

try:                                     # only needed for pages close to the 50% line
    from bs4 import BeautifulSoup
    from bs4.dammit import UnicodeDammit
except ImportError:
    BeautifulSoup = UnicodeDammit = None


# ----------------------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------------------
# Newest Common Crawl domain graph (see commoncrawl.org/web-graphs for later releases).
CC_GRAPH = "cc-main-2026-sep-oct-nov"
CC_VERTICES = "https://data.commoncrawl.org/projects/hyperlinkgraph/{g}/domain/{g}-domain-vertices.txt.gz"

# Endings where a Greek homepage is likely:  .gr  .cy  .ελ  .ευ
GREEK_TLDS = {"gr": "cc_gr", "cy": "cc_cy", "xn--qxam": "cc_el", "xn--qxa6a": "cc_el"}

USER_AGENT = "GreekWebCensus/1.0 (AUEB student course project{contact})"
ROBOTS_NAME = "greekwebcensus"       # the name a robots.txt would use for this crawler

ACCEPT = 0.5             # Section 1: Greek if the Greek share is 0.5 or more
DELAY = 1.05             # seconds to wait after a request before the next one to the same domain
MAX_CRAWL_DELAY = 10     # a Crawl-delay in robots.txt is honoured up to this many seconds
MAX_QUEUE = 20           # skip a domain if our own queue for it is longer than this (seconds)
CONNECT_TIMEOUT = 6
READ_TIMEOUT = 10
TOTAL_TIMEOUT = 25       # one response, headers and body together
MAX_BYTES = 3_000_000    # larger pages are cut off here
MAX_REDIRECTS = 5
MAX_TEXT_CHARS = 400_000  # longest homepage text that is stored
BORDERLINE = (0.35, 0.65)  # pages in this band are measured a second time with BeautifulSoup
PULSE = 5                # every so many seconds we check that our own connection still works
MAX_TRIES = 4            # a domain whose check keeps falling into our own outages is left for the next run
CANARIES = ("www.google.com", "www.cloudflare.com", "www.wikipedia.org")

# Big platforms. Lots of small sites link or redirect to them; their homepage is not a Greek
# website of its own and its language depends on who is asking.
PLATFORMS = {
    "facebook.com", "fb.com", "fb.me", "messenger.com", "instagram.com", "threads.net",
    "twitter.com", "x.com", "t.co", "youtube.com", "youtu.be", "google.com", "goo.gl",
    "googleusercontent.com", "googletagmanager.com", "googleapis.com", "gstatic.com",
    "doubleclick.net", "g.page", "linkedin.com", "tiktok.com", "pinterest.com", "apple.com",
    "microsoft.com", "live.com", "office.com", "amazon.com", "t.me", "telegram.org",
    "whatsapp.com", "wa.me", "viber.com", "skype.com", "spotify.com", "soundcloud.com",
    "vimeo.com", "flickr.com", "tumblr.com", "reddit.com", "wikipedia.org", "wikimedia.org",
    "wikidata.org", "archive.org", "github.com", "wordpress.org", "wordpress.com", "wix.com",
    "blogger.com", "blogspot.com", "w3.org", "schema.org", "creativecommons.org", "adobe.com",
    "mozilla.org", "cloudflare.com", "bit.ly", "tinyurl.com", "ow.ly", "addtoany.com",
    "paypal.com", "tripadvisor.com", "booking.com", "airbnb.com", "sedoparking.com", "sedo.com",
}

LOG_FIELDS = ["domain", "status", "greek_share", "words", "homepage_url", "requests", "error",
              "time", "source", "greek_words", "final_domain", "http_status", "charset",
              "charset_from", "bytes", "seconds"]

# statuses that mean "nothing answered" - they only count if our own connection was fine
# at that moment (see Pulse)
DEAD = ("no_dns", "down")


def say(*parts):
    print(*parts, flush=True)


# ----------------------------------------------------------------------------------------
# The Greek check of Section 1
# ----------------------------------------------------------------------------------------
GREEK_LETTERS = "\u0370-\u03ff\u1f00-\u1fff"
WORD = re.compile(r"[^\W\d_]+")                       # a run of letters, any alphabet
GREEK_WORD = re.compile("[" + GREEK_LETTERS + "]+")
HAS_GREEK = re.compile("[" + GREEK_LETTERS + "]")

# Everything that is not visible text. The order matters: whatever starts first wins, so a
# "<script>" inside a comment stays a comment and a "<!--" inside a script stays script.
# Inside a tag a quote only opens a value right after "=", as in a browser. That way a '>'
# inside a quoted value does not end the tag (data-x="a > b"), and a stray quote
# (alt="TV 55" Smart") does not swallow the text that follows. At every position exactly one
# of the alternatives can match, so there is no expensive backtracking on broken pages.
_NOT_TEXT = re.compile(
    r"<!--.*?(?:-->|\Z)"
    r"|<script\b[^>]*>.*?(?:</script\s*>|\Z)"
    r"|<style\b[^>]*>.*?(?:</style\s*>|\Z)"
    r"|</?[a-zA-Z](?:"
    r"[^>\"'=]"                                     # an ordinary character
    r"|=\s*\"[^\"]{0,20000}\""                      # ="value"
    r"|=\s*'[^']{0,20000}'"                         # ='value'
    r"|=(?!\s*[\"'])"                               # = with a bare value
    r"|=\s*\"(?![^\"]{0,20000}\")"                  # =" that never closes: plain characters
    r"|=\s*'(?![^']{0,20000}')"
    r"|[\"']"                                       # a quote that does not follow '='
    r")*>"
    r"|<[/!?a-zA-Z][^>]*>",                         # whatever else looks like a tag
    re.S | re.I)


def visible_text(page):
    """Step 1: remove <script>, <style> and all HTML tags. What is left is the visible text.
    (The extra '>' closes a tag that is cut off at the very end of the page; a browser drops
    such a tag as well, and without it a broken page could keep the regex busy for minutes.)"""
    return " ".join(html_lib.unescape(_NOT_TEXT.sub(" ", page + ">")).split()).rstrip("> ")


def greek_share(text):
    """Steps 2-4. A word is a run of letters; a Greek word has all its letters in
    U+0370-03FF / U+1F00-1FFF. Returns (share, words, greek_words); share is None for a
    page without words (blank page)."""
    words = WORD.findall(text)
    if not words:
        return None, 0, 0
    greek = sum(1 for w in words if GREEK_WORD.fullmatch(w))
    return greek / len(words), len(words), greek


def soup_text(page):
    """The same step 1 done by a real HTML parser (BeautifulSoup), for pages near 50%."""
    soup = BeautifulSoup(page, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return soup.get_text(" ", strip=True)


# ----------------------------------------------------------------------------------------
# Domains
# ----------------------------------------------------------------------------------------
_extract = tldextract.TLDExtract(suffix_list_urls=())      # bundled suffix list, no download
_extract("example.gr")                                     # load the list now, not inside a thread
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


@functools.lru_cache(maxsize=300_000)
def registered_domain(host):
    """'www.news.gr', 'blog.news.gr' -> 'news.gr'.  None if this is not a normal host name."""
    host = (host or "").strip().strip(".").lower()
    if not host or len(host) > 253:
        return None
    if not host.isascii():                              # ελλάδα.gr -> xn--hxakic4aa.gr
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return None
    if not _HOST.match(host):
        return None
    ext = _extract(host)
    if not ext.domain or not ext.suffix:                # IP address, bare TLD, unknown ending
        return None
    return ext.domain + "." + ext.suffix


def host_of(url):
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def has_greek_label(labels):
    """True if one of the punycode labels (xn--...) decodes to something with Greek letters."""
    for label in labels:
        if label.startswith("xn--"):
            try:
                if HAS_GREEK.search(label[4:].encode("ascii").decode("punycode")):
                    return True
            except (UnicodeError, ValueError):
                pass
    return False


# ----------------------------------------------------------------------------------------
# Candidates
# ----------------------------------------------------------------------------------------
def cc_graph_domains(graph=CC_GRAPH, url=None):
    """Reads the node list of the Common Crawl domain graph and yields (domain, source) for
    every .gr / .cy / .ελ / .ευ name, and for Greek-script names on any other ending.

    The file is one gzip of about 1 GB with ~146 million lines:  id <tab> gr.example <tab> hosts
    It is read as a stream and never stored. If the connection drops, the download continues
    from the byte where it stopped."""
    url = url or CC_VERTICES.format(g=graph)
    # Lines worth a closer look contain a Greek ending right after the tab, a punycode label,
    # or Greek letters (UTF-8 bytes CE / CF). bytes.find is far faster here than a regex.
    marks = [b"\t" + tld.encode() + b"." for tld in GREEK_TLDS] + [b"xn--", b"\xce", b"\xcf"]
    offset, total, failures, last_report = 0, 0, 0, time.time()
    unzip, rest, kept = zlib.decompressobj(31), b"", 0

    def names(data, end):
        """Second column of every line of data[:end] that contains one of the marks."""
        starts = set()
        for mark in marks:
            pos = data.find(mark, 0, end)
            while pos != -1:
                starts.add(data.rfind(b"\n", 0, pos) + 1)
                pos = data.find(mark, data.find(b"\n", pos, end) + 1, end)      # go on after this line
        for start in sorted(starts):
            columns = data[start:data.find(b"\n", start, end)].split(b"\t")
            if len(columns) > 1:
                yield columns[1]

    def pick(rev):
        labels = rev.decode("utf-8", "ignore").lower().split(".")
        if labels[0] not in GREEK_TLDS and rev.isascii() and not has_greek_label(labels[1:]):
            return None                                 # a foreign IDN (münchen.de): the usual case
        domain = registered_domain(".".join(reversed(labels)))          # also turns Greek letters into xn--
        if not domain:
            return None
        labels = domain.split(".")
        source = GREEK_TLDS.get(labels[-1]) or ("cc_idn" if has_greek_label(labels[:-1]) else None)
        return (domain, source) if source else None

    while True:
        try:
            headers = {"Range": "bytes=%d-" % offset} if offset else {}
            with requests.get(url, headers=headers, stream=True, timeout=(20, 90)) as r:
                r.raise_for_status()
                if offset and r.status_code != 206:      # server ignored the Range: start over
                    offset, unzip, rest = 0, zlib.decompressobj(31), b""
                if not offset:
                    total = int(r.headers.get("Content-Length") or 0)
                for chunk in r.raw.stream(1 << 20, decode_content=False):
                    offset += len(chunk)
                    data = unzip.decompress(chunk)
                    while unzip.eof and unzip.unused_data:          # gzip made of several members
                        more = unzip.unused_data
                        unzip = zlib.decompressobj(31)
                        data += unzip.decompress(more)
                    data = rest + data
                    cut = data.rfind(b"\n") + 1
                    rest = data[cut:]
                    for name in names(data, cut):
                        hit = pick(name)
                        if hit:
                            kept += 1
                            yield hit
                    failures = 0
                    if time.time() - last_report > 20:
                        last_report = time.time()
                        say("  graph: %5d / %d MB read, %d names kept" % (offset >> 20, total >> 20, kept))
            if total and offset < total:
                raise IOError("download ended early")
            break
        except (requests.RequestException, urllib3.exceptions.HTTPError, OSError, zlib.error) as e:
            failures += 1
            if failures > 8:
                raise
            say("  graph: %s, retry %d from %d MB" % (type(e).__name__, failures, offset >> 20))
            time.sleep(min(60, 5 * failures))
    for name in names(rest + b"\n", len(rest) + 1):       # a last line without newline
        if pick(name):
            yield pick(name)


def read_domain_file(path):
    """One domain (or URL) per line; a tab-separated second column is ignored."""
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            item = line.split("\t")[0].split(",")[0].strip()
            if not item or item.startswith("#"):
                continue
            domain = registered_domain(host_of(item) if "://" in item else item.split("/")[0])
            if domain:
                out.append(domain)
    return out


def build_candidates(out_dir="census_out", extra=(), use_graph=True, graph=CC_GRAPH, refresh=False):
    """Writes candidates.tsv (domain <tab> source). `extra` are text files with domains we
    already know (seeds, lists of other crawlers): they are tested with the same rules."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "candidates.tsv")
    if os.path.exists(path) and not refresh:
        cands = read_candidates(out_dir)
        say("candidates.tsv already there: %d domains (refresh=True builds it again)" % len(cands))
        return cands
    found = {}
    if use_graph:
        say("Reading the Common Crawl domain graph %s (about 1 GB, a few minutes) ..." % graph)
        try:
            for domain, source in cc_graph_domains(graph):
                found.setdefault(domain, source)
        except Exception as e:
            say("  !! could not read the graph completely (%s: %s)" % (type(e).__name__, e))
            say("  !! continuing with what was read so far; run again with refresh=True to retry")
    for file in extra:
        tag = "list:" + os.path.splitext(os.path.basename(file))[0]
        for domain in read_domain_file(file):
            found.setdefault(domain, tag)
    for domain in list(found):
        if domain in PLATFORMS:
            del found[domain]
    if not found:
        raise RuntimeError("no candidates: the graph could not be read and no extra list was given")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for domain in sorted(found):
            f.write(domain + "\t" + found[domain] + "\n")
    os.replace(tmp, path)
    counts = collections.Counter(found.values())
    say("candidates: %d domains  %s" % (len(found), dict(counts.most_common())))
    return sorted(found.items())


def read_candidates(out_dir):
    out = []
    with open(os.path.join(out_dir, "candidates.tsv"), encoding="utf-8") as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if parts[0]:
                out.append((parts[0], parts[1] if len(parts) > 1 else ""))
    return out


# ----------------------------------------------------------------------------------------
# robots.txt  (the part of RFC 9309 that matters for fetching one page)
# ----------------------------------------------------------------------------------------
class Robots:
    """Groups by User-agent, Allow / Disallow with '*' and '$', longest match wins and Allow
    wins a tie. Our own group is used if there is one, otherwise the '*' group."""

    def __init__(self, text="", name=ROBOTS_NAME):
        groups, delays, agents, in_header = {}, {}, [], False
        for raw in text.splitlines():
            key, colon, value = raw.split("#", 1)[0].partition(":")
            if not colon:
                continue
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if not in_header:
                    agents = []
                in_header = True
                agents.append(value.lower())
                groups.setdefault(value.lower(), [])
            elif key in ("allow", "disallow"):
                in_header = False
                if value:                               # an empty Disallow forbids nothing
                    for agent in agents:
                        groups[agent].append((key == "allow", value))
            elif key == "crawl-delay":
                in_header = False
                try:
                    for agent in agents:
                        delays[agent] = float(value)
                except ValueError:
                    pass
        mine = [a for a in groups if a and a != "*" and a in name]
        group = max(mine, key=len) if mine else "*"
        self.rules = groups.get(group, [])
        self.delay = delays.get(group)

    def allowed(self, path):
        best, verdict = -1, True
        for allow, pattern in self.rules:
            if _robots_match(pattern, path) and (len(pattern) > best or (len(pattern) == best and allow)):
                best, verdict = len(pattern), allow
        return verdict


def _robots_match(pattern, path):
    """'*' stands for any characters, a '$' at the end means the path must end there."""
    to_end = pattern.endswith("$")
    pieces = (pattern[:-1] if to_end else pattern).split("*")
    if not path.startswith(pieces[0]):
        return False
    pos = len(pieces[0])
    for i, piece in enumerate(pieces[1:], 1):
        if to_end and i == len(pieces) - 1:
            return path.endswith(piece) and len(path) - len(piece) >= pos
        pos = path.find(piece, pos)
        if pos < 0:
            return False
        pos += len(piece)
    return pos == len(path) if to_end else True


# ----------------------------------------------------------------------------------------
# Politeness: one request at a time per domain, and a pause after each one
# ----------------------------------------------------------------------------------------
class Throttle:
    """acquire(domain) waits until nobody else is talking to that domain AND at least DELAY
    seconds have passed since the previous request to it FINISHED; release(domain) starts the
    pause. This is stricter than "1 request per second": two requests to the same registered
    domain never overlap and are always more than a second apart, also across threads, for
    robots.txt, redirects and redirect targets."""

    def __init__(self, delay=DELAY):
        self.delay = delay
        self.custom = {}            # domain -> longer delay asked for in robots.txt
        self.slots = {}             # domain -> [lock, free_at, waiting]
        self.guard = threading.Lock()
        self.calls = 0

    def set_delay(self, domain, seconds):
        with self.guard:
            delay = self.custom[domain] = max(self.delay, min(seconds, MAX_CRAWL_DELAY))
            if domain in self.slots:                    # the pause after robots.txt has already started
                self.slots[domain][1] = max(self.slots[domain][1], time.monotonic() + delay)

    def acquire(self, domain):
        with self.guard:
            slot = self.slots.get(domain)
            if slot is None:
                slot = self.slots[domain] = [threading.Lock(), 0.0, 0]
            if slot[2] * self.custom.get(domain, self.delay) > MAX_QUEUE:
                return False                            # too many of us already wait for this domain
            slot[2] += 1
            self.calls += 1
            if self.calls % 20000 == 0:                 # forget domains nobody is using
                now = time.monotonic()
                for d in [d for d, s in self.slots.items() if s[2] == 0 and s[1] < now]:
                    del self.slots[d]
        if not slot[0].acquire(timeout=6 * MAX_QUEUE):
            with self.guard:
                slot[2] -= 1
            return False
        pause = slot[1] - time.monotonic()
        if pause > 0:
            time.sleep(pause)
        return True

    def release(self, domain):
        with self.guard:
            slot = self.slots[domain]
            slot[1] = time.monotonic() + self.custom.get(domain, self.delay)
            slot[2] -= 1
        slot[0].release()


# ----------------------------------------------------------------------------------------
# Fetching
# ----------------------------------------------------------------------------------------
class Net(Exception):
    """nothing usable came back: DNS, connect, TLS, timeout or a broken transfer"""


class Busy(Exception):
    """too many of our own requests already queue for that domain"""


class Aborted(Exception):
    """we are stopping, or the problem is on our side: the domain is tested again later"""


class OneContextAdapter(requests.adapters.HTTPAdapter):
    """requests builds a new TLS context and re-reads the whole CA bundle for every new host
    (about 8 ms each time), which would be most of our CPU time. This adapter makes all
    connections share one context. Certificates are verified exactly as before."""

    def __init__(self, context, **kwargs):
        self.context = context
        super().__init__(**kwargs)

    def init_poolmanager(self, *args, **kwargs):
        if self.context is not None:
            kwargs["ssl_context"] = self.context
        return super().init_poolmanager(*args, **kwargs)

    def cert_verify(self, conn, url, verify, cert):
        super().cert_verify(conn, url, verify, cert)
        if self.context is not None and verify is True:
            conn.ca_certs = conn.ca_cert_dir = None       # the shared context has them already


def shared_tls_context():
    try:
        from urllib3.util.ssl_ import create_urllib3_context
        context = create_urllib3_context()
        context.load_verify_locations(cafile=requests.certs.where())
        return context
    except Exception:
        return None                           # fall back to what requests does by itself


class Env:
    """What the worker threads share."""

    def __init__(self, contact="", ca_bundle=None):
        self.user_agent = USER_AGENT.format(contact="; +" + contact if contact else "")
        self.verify = ca_bundle or True       # ca_bundle is only for the tests
        self.tls = shared_tls_context()
        self.throttle = Throttle()
        self.stop = threading.Event()
        self.pause = threading.Event()
        self.robots = {}                      # "https://host" -> Robots, shared by all threads
        self.robots_lock = threading.Lock()
        self._local = threading.local()

    def session(self):
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()
            s.trust_env = False               # no proxy / .netrc lookups
            s.headers["User-Agent"] = self.user_agent
            # No Accept-Language on purpose: we want the page a default visitor (and the
            # verification) gets, not the page a Greek browser gets.
            adapter = OneContextAdapter(self.tls, pool_connections=4, pool_maxsize=1)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            self._local.session = s
        return s

    def forget(self):
        """After a domain is done: drop its idle connections and its cookies."""
        s = self.session()
        s.close()
        s.cookies.clear()

    def https_works(self):
        """One request to a very well known site. If this fails, nothing else can be trusted."""
        for host in CANARIES:
            try:
                self.session().get("https://%s/" % host, stream=True, allow_redirects=False, verify=self.verify,
                                   timeout=(CONNECT_TIMEOUT, READ_TIMEOUT)).close()
                return True
            except _TRANSFER_ERRORS:
                pass
            finally:
                self.forget()
        return False


_OUR_SIDE = ("Too many open files", "[Errno 24]", "No buffer space available")


def _as_error(e):
    text = str(e)
    if any(mark in text for mark in _OUR_SIDE):
        return Aborted("out of sockets - use fewer workers")
    if isinstance(e, requests.exceptions.SSLError):
        return Net("tls")
    if isinstance(e, requests.exceptions.ConnectTimeout):
        return Net("connect timeout")
    if isinstance(e, requests.exceptions.ReadTimeout):
        return Net("read timeout")
    if isinstance(e, requests.exceptions.ConnectionError):
        return Net("connection failed")
    return Net(type(e).__name__)


_TRANSFER_ERRORS = (requests.RequestException, OSError, ValueError, http.client.HTTPException, zlib.error)


def http_get(env, url, max_bytes):
    """One GET. Redirects are not followed here. -> (status, headers, body, was_cut)"""
    started = time.monotonic()
    try:
        r = env.session().get(url, stream=True, allow_redirects=False, verify=env.verify,
                              timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    except _TRANSFER_ERRORS as e:
        raise _as_error(e)
    try:
        chunks, size, cut = [], 0, False
        if not 300 <= r.status_code < 400:
            for chunk in r.iter_content(65536):
                chunks.append(chunk)
                size += len(chunk)
                if size >= max_bytes:
                    cut = True
                    break
                if time.monotonic() - started > TOTAL_TIMEOUT:
                    raise Net("too slow")
        return r.status_code, r.headers, b"".join(chunks), cut
    except _TRANSFER_ERRORS as e:
        raise _as_error(e)
    finally:
        r.close()


def polite_get(env, res, url, max_bytes=MAX_BYTES):
    """The only function that talks to web servers: every request waits for its turn here."""
    if env.stop.is_set():
        raise Aborted("stopping")
    domain = registered_domain(host_of(url))
    if domain is None:
        raise Net("bad host name")
    if not env.throttle.acquire(domain):
        raise Busy(domain)
    try:
        res["requests"] += 1
        return http_get(env, url, max_bytes)
    finally:
        env.throttle.release(domain)


def redirect_target(url, headers):
    where = headers.get("Location")
    if not where:
        return None
    try:                                      # requests hands us header bytes as latin-1
        where = where.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    try:
        return urljoin(url, where.strip()).split("#")[0]
    except ValueError:
        return None


def robots_for(env, res, base):
    """Rules for 'https://host'. None means robots.txt answered with a server error, which
    RFC 9309 treats as "do not crawl". Raises Net when the host cannot be reached at all."""
    with env.robots_lock:
        if base in env.robots:
            return env.robots[base]
    url, rules, known = base + "/robots.txt", Robots(), [base]
    for _ in range(MAX_REDIRECTS + 1):
        status, headers, body, _cut = polite_get(env, res, url, 500_000)
        if 300 <= status < 400:
            url = redirect_target(url, headers)
            if url and url.startswith(("http://", "https://")):
                continue
            break                                         # redirect to nowhere: no rules
        if 200 <= status < 300:
            rules = Robots(body.decode("utf-8", "replace"))
        elif status >= 500 or status == 429:
            rules = None
        parts = urlsplit(url)                             # 4xx: no robots.txt, nothing forbidden
        if parts.path == "/robots.txt" and not parts.query:
            known.append(parts.scheme + "://" + parts.netloc)     # example.gr -> www.example.gr
        break
    with env.robots_lock:
        if len(env.robots) > 20_000:
            env.robots.clear()
        for b in known:
            env.robots[b] = rules
    if rules and rules.delay:
        env.throttle.set_delay(registered_domain(host_of(base)), rules.delay)
    return rules


_META_CHARSET = re.compile(rb"<meta[^>]{0,300}?charset\s*=\s*[\"']?\s*([a-zA-Z0-9_.:-]+)", re.I)
_XML_CHARSET = re.compile(rb"^\s*<\?xml[^>]{0,100}?encoding\s*=\s*[\"']([a-zA-Z0-9_.:-]+)", re.I)
_HEADER_CHARSET = re.compile(r"charset\s*=\s*[\"']?\s*([a-zA-Z0-9_.:-]+)", re.I)
# browsers read these labels as windows-1252 / utf-8 (WHATWG encoding standard)
_LABELS = {"iso-8859-1": "cp1252", "iso8859-1": "cp1252", "latin1": "cp1252", "ascii": "cp1252",
           "us-ascii": "cp1252", "utf8": "utf-8", "unicode": "utf-8",
           "utf-16": "utf-8", "utf-16le": "utf-8", "utf-16be": "utf-8"}


def _codec(label):
    label = label.strip().lower()
    try:
        return codecs.lookup(_LABELS.get(label, label)).name
    except LookupError:
        return None


def decode_page(raw, content_type=""):
    """bytes -> (text, encoding, where the encoding came from).
    Same order as a browser: byte-order mark, HTTP header, <meta> tag, then guessing.
    Old Greek sites still use iso-8859-7 / windows-1253, often without saying so in the header."""
    if raw.startswith(codecs.BOM_UTF8):
        return raw[3:].decode("utf-8", "replace"), "utf-8", "bom"
    if raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return raw.decode("utf-16", "replace"), "utf-16", "bom"
    declared = []
    m = _HEADER_CHARSET.search(content_type or "")
    if m:
        declared.append((m.group(1), "header"))
    m = _META_CHARSET.search(raw[:8192]) or _XML_CHARSET.search(raw[:200])
    if m:
        declared.append((m.group(1).decode("ascii", "replace"), "meta"))
    for label, where in declared:
        codec = _codec(label)
        if codec:
            return raw.decode(codec, "replace"), codec, where
    try:
        return raw.decode("utf-8"), "utf-8", "guess"
    except UnicodeDecodeError:
        pass
    if UnicodeDammit is not None:             # what BeautifulSoup itself would do with these bytes
        guess = UnicodeDammit(raw[:200_000]).original_encoding
        codec = _codec(guess) if guess else None
        if codec:
            return raw.decode(codec, "replace"), codec, "guess"
    return raw.decode("cp1252", "replace"), "cp1252", "guess"


_HREF = re.compile(r"<a\b[^>]*?\bhref\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I)


def linked_domains(page, own_domain, limit=400):
    """Registered domains of the other websites this page links to."""
    found = set()
    for m in _HREF.finditer(page):
        href = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if href.startswith("//"):
            href = "http:" + href
        if not href.startswith(("http://", "https://")):
            continue                           # relative links stay on the same site
        domain = registered_domain(host_of(href))
        if domain and domain != own_domain:
            found.add(domain)
            if len(found) >= limit:
                break
    return sorted(found)


# ----------------------------------------------------------------------------------------
# Checking one domain  (runs in a worker thread)
# ----------------------------------------------------------------------------------------
_DNS_RETRY = {getattr(socket, "EAI_AGAIN", -3), 11002}      # "try again" answers (Linux/macOS, Windows)


def resolves(host):
    """Does the name have an address?  -> (status, error);  status "" means yes.
    "No such name" is final (no_dns). "Try again later" is the resolver's problem, not the
    site's, so after one more try it is filed as 'down', which retry_failed() tests again."""
    for attempt in (1, 2):
        try:
            socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            return "", ""
        except socket.gaierror as e:
            if e.errno not in _DNS_RETRY:
                return "no_dns", "dns %s" % e.errno
            if attempt == 2:
                return "down", "dns temporary failure"
            time.sleep(1.0)
        except (OSError, UnicodeError) as e:
            if any(mark in str(e) for mark in _OUR_SIDE):
                raise Aborted("out of sockets - use fewer workers")
            return "no_dns", "dns " + type(e).__name__


def get_homepage(env, res, domain, start_url):
    """Follows the homepage through its redirects, asking robots.txt before every request.
    -> ("page", (url, headers, body, cut))      a 200 response
       ("final", (status, error))                the site answered, but there is no page for us
       ("unreachable", error)                    could not even connect: try the other scheme"""
    url, hops = start_url, 0
    while True:
        parts = urlsplit(url)
        host_domain = registered_domain(parts.hostname)
        if parts.scheme not in ("http", "https") or host_domain is None:
            return "final", ("down", "redirect to a bad address")
        if host_domain != domain and host_domain in PLATFORMS:
            return "final", ("redirect_platform", "-> " + host_domain)
        base = parts.scheme + "://" + parts.netloc
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        try:
            rules = robots_for(env, res, base)
            if rules is None:
                return "final", ("robots", "robots.txt answered with a server error")
            if not rules.allowed(path):
                return "final", ("robots", "disallowed " + path[:60])
            status, headers, body, cut = polite_get(env, res, url)
        except Busy as e:
            return "final", ("busy", "queue for %s" % e)
        except Net as e:
            if hops == 0:
                return "unreachable", str(e)
            return "final", ("down", "%s at %s" % (e, parts.netloc[:60]))
        res["http_status"] = status
        if 300 <= status < 400:
            hops += 1
            url = redirect_target(url, headers)
            if not url:
                return "final", ("http_error", "HTTP %d without Location" % status)
            if hops > MAX_REDIRECTS:
                return "final", ("down", "too many redirects")
            continue
        if status != 200:
            return "final", ("http_error", "HTTP %d" % status)
        kind = headers.get("Content-Type", "").lower()
        if kind and "html" not in kind and not kind.startswith("text/"):
            return "final", ("not_html", kind[:40])
        return "page", (url, headers, body, cut)


def load_homepage(env, res, domain):
    """DNS, then https://domain/, then http://domain/. Only the bare domain is tried (no
    "www." guess): the list holds bare domains, so that is what has to answer.
    -> (url, headers, body, cut), or None with the reason in res["status"] / res["error"]."""
    dns_status, why = resolves(domain)
    if dns_status:
        res.update(status=dns_status, error=why)
        return None
    outcome, payload = "unreachable", "nothing tried"
    for scheme in ("https", "http"):
        outcome, payload = get_homepage(env, res, domain, "%s://%s/" % (scheme, domain))
        if outcome != "unreachable":
            break
    if outcome == "unreachable":
        res.update(status="down", error=payload)
    elif outcome == "final":
        res.update(status=payload[0], error=payload[1])
    else:
        return payload
    return None


def check_domain(env, domain, source=""):
    """Tests one domain. -> (log row, homepage text or None, linked domains)
    status: greek | not_greek | blank | no_dns | down | http_error | not_html | robots |
            redirect_platform | busy"""
    res = dict.fromkeys(LOG_FIELDS, "")
    res.update(domain=domain, source=source, status="down", requests=0, words=0)
    started = time.time()
    text, links = None, []
    try:
        loaded = load_homepage(env, res, domain)
        if loaded:
            url, headers, body, cut = loaded
            page, encoding, where = decode_page(body, headers.get("Content-Type", ""))
            text = visible_text(page)
            share, words, greek = greek_share(text)
            if share is not None and BeautifulSoup and BORDERLINE[0] <= share <= BORDERLINE[1]:
                try:                                   # close call: let a real parser decide
                    second = soup_text(page)
                    text, (share, words, greek) = second, greek_share(second)
                except Exception:
                    pass
            res.update(homepage_url=url[:300], final_domain=registered_domain(host_of(url)) or "",
                       charset=encoding, charset_from=where, bytes=len(body),
                       words=words, greek_words=greek, error="cut at %d bytes" % len(body) if cut else "")
            if share is None:
                res["status"] = "blank"
            else:
                res["greek_share"] = round(share, 5)
                res["status"] = "greek" if share >= ACCEPT else "not_greek"
            if res["status"] == "greek":
                links = linked_domains(page, domain)
                text = text[:MAX_TEXT_CHARS]
            else:
                text = None
    finally:
        env.forget()
    res["seconds"] = round(time.time() - started, 2)
    res["time"] = round(time.time(), 1)
    return res, text, links


def visit(domains, judge, contact="", workers=20, ca_bundle=None):
    """A second, independent look at a few domains (the sample). Every homepage is fetched
    with the same politeness as in the crawl, and the raw bytes go to `judge`, a function of
    the caller, so the Greek check can be done by other code than the crawler's:

        judge(domain, status, error, url, content_type, body)  ->  anything

    status is "ok" when a page came back (body = its bytes); otherwise it is the crawler
    status (no_dns, down, http_error, ...) and body is None.
    Returns {domain: what judge returned}."""
    env = Env(contact, ca_bundle)
    todo, out, lock = queue.Queue(), {}, threading.Lock()
    for domain in domains:
        todo.put(domain)

    def work():
        while True:
            try:
                domain = todo.get_nowait()
            except queue.Empty:
                return
            res = dict.fromkeys(LOG_FIELDS, "")
            res.update(domain=domain, requests=0)
            try:
                try:
                    loaded = load_homepage(env, res, domain)
                except Exception as e:
                    loaded = None
                    res.update(status="down", error="%s: %s" % (type(e).__name__, str(e)[:80]))
                finally:
                    env.forget()
                if loaded:
                    result = judge(domain, "ok", "", loaded[0], loaded[1].get("Content-Type", ""), loaded[2])
                else:
                    result = judge(domain, res["status"], res["error"], "", "", None)
            except Exception as e:                  # an error inside judge: show it to the caller
                result = e
            with lock:
                out[domain] = result

    threads = [threading.Thread(target=work, daemon=True) for _ in range(max(1, min(workers, todo.qsize())))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for result in out.values():
        if isinstance(result, Exception):
            raise result
    return out


# ----------------------------------------------------------------------------------------
# Files
# ----------------------------------------------------------------------------------------
def read_log(path):
    """domain -> last row written for it."""
    rows = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            for row in csv.DictReader(f):
                if None in row or None in row.values():      # half-written line of a killed run
                    continue
                if row.get("domain") and row.get("status"):
                    rows[row["domain"]] = row
    return rows


def gz_lines(path):
    """Lines of a .gz file; tolerates a file that was cut in the middle of a write."""
    if not os.path.exists(path):
        return
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        try:
            for line in f:
                yield line
        except (EOFError, OSError, zlib.error):
            return


_PAGE_DOMAIN = re.compile(r'\{"domain": "([^"]+)"')


def read_pages(out_dir, only=None):
    """domain -> stored homepage record ({domain, url, greek_share, words, text}).
    `only` = a set of domains: the other lines are skipped without being parsed."""
    pages = {}
    for line in gz_lines(os.path.join(out_dir, "homepages.jsonl.gz")):
        if only is not None:
            m = _PAGE_DOMAIN.match(line)
            if m and m.group(1) not in only:
                continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if only is None or rec.get("domain") in only:
            pages[rec["domain"]] = rec
    return pages


class Store:
    """The three append-only output files of a crawl."""

    def __init__(self, out_dir, log_name, save_pages):
        self.log_path = os.path.join(out_dir, log_name)
        new = not os.path.exists(self.log_path) or os.path.getsize(self.log_path) == 0
        if not new:                            # a killed run may have left half a line
            with open(self.log_path, "rb+") as f:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    f.write(b"\n")
        self.log_file = open(self.log_path, "a", newline="", encoding="utf-8")
        self.log = csv.DictWriter(self.log_file, fieldnames=LOG_FIELDS, extrasaction="ignore")
        if new:
            self.log.writeheader()
        self.pages = self.links = None
        if save_pages:
            self.pages = gzip.open(os.path.join(out_dir, "homepages.jsonl.gz"), "at",
                                   encoding="utf-8", newline="\n", compresslevel=6)
            self.links = gzip.open(os.path.join(out_dir, "outlinks.tsv.gz"), "at",
                                   encoding="utf-8", newline="\n", compresslevel=6)

    def write(self, res, text, links):
        if self.pages is not None and text is not None:
            self.pages.write(json.dumps({"domain": res["domain"], "url": res["homepage_url"],
                                         "greek_share": res["greek_share"], "words": res["words"],
                                         "text": text}, ensure_ascii=False) + "\n")
            if links:
                self.links.write(res["domain"] + "\t" + " ".join(links) + "\n")
        self.log.writerow(res)

    def flush(self):
        for f in (self.pages, self.links, self.log_file):      # the log last
            if f is not None:
                f.flush()

    def close(self):
        for f in (self.pages, self.links, self.log_file):
            if f is not None:
                f.close()


BACKUP_FILES = ("candidates.tsv", "crawl_log.csv", "homepages.jsonl.gz", "outlinks.tsv.gz",
                "recheck_log.csv", "greek_domains.txt")


def backup(out_dir, backup_dir):
    """Copies what is new to backup_dir (for example a Google Drive folder). The files only
    grow, so only the new bytes at the end are copied."""
    if not backup_dir:
        return
    os.makedirs(backup_dir, exist_ok=True)
    for name in BACKUP_FILES:
        src, dst = os.path.join(out_dir, name), os.path.join(backup_dir, name)
        if not os.path.exists(src):
            continue
        have = os.path.getsize(dst) if os.path.exists(dst) else 0
        size = os.path.getsize(src)
        if have > size or not name.endswith((".csv", ".gz")):
            shutil.copyfile(src, dst)                      # small or rewritten file: copy it whole
        elif have < size:
            with open(src, "rb") as a, open(dst, "ab") as b:
                a.seek(have)
                shutil.copyfileobj(a, b, 1 << 20)


def restore(out_dir, backup_dir):
    """Brings files back from backup_dir when the working folder is empty (new Colab session)."""
    if not backup_dir or not os.path.isdir(backup_dir):
        return
    os.makedirs(out_dir, exist_ok=True)
    for name in BACKUP_FILES:
        src, dst = os.path.join(backup_dir, name), os.path.join(out_dir, name)
        if os.path.exists(src) and not os.path.exists(dst):
            shutil.copyfile(src, dst)
            say("restored %s from the backup folder" % name)


# ----------------------------------------------------------------------------------------
# The crawl
# ----------------------------------------------------------------------------------------
def network_ok():
    """Can we reach at least one very well known site right now?"""
    for host in CANARIES:
        try:
            socket.create_connection((host, 443), timeout=6).close()
            return True
        except OSError:
            pass
    return False


class Pulse:
    """A site that does not answer and a laptop that lost its Wi-Fi look exactly the same.
    So a background thread checks every few seconds that our own connection works, and a
    'dead' verdict is only believed if the connection was fine before AND after that check."""

    def __init__(self, every=PULSE):
        self.times, self.oks = [], []
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.every = every
        if not self.check():
            raise RuntimeError("cannot reach %s - is the internet connection up?" % ", ".join(CANARIES))
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while not self.stop.wait(self.every):
            self.check()

    def check(self):
        started = time.monotonic()
        ok = network_ok()
        with self.lock:
            self.times.append(started)
            self.oks.append(ok)
        return ok

    def up(self):
        with self.lock:
            return self.oks[-1]

    def trusts(self, started, finished):
        """Was our connection fine during [started, finished]?
        True / False, or None while the check that follows `finished` has not happened yet."""
        with self.lock:
            first = max(bisect.bisect_right(self.times, started) - 1, 0)
            last = bisect.bisect_left(self.times, finished)
            if not all(self.oks[first:last]):
                return False
            return self.oks[last] if last < len(self.oks) else None


def _worker(env, tasks, results):
    while not env.stop.is_set():
        if env.pause.is_set():
            time.sleep(0.5)
            continue
        try:
            domain, source = tasks.get(timeout=0.5)
        except queue.Empty:
            continue
        started = time.monotonic()
        try:
            res, text, links = check_domain(env, domain, source)
        except Aborted as e:
            res, text, links = {"domain": domain, "source": source, "status": "aborted", "error": str(e)}, None, []
        except Exception as e:                 # a bug of ours must not look like a dead site
            res, text, links = {"domain": domain, "source": source, "status": "error",
                                "error": "%s: %s" % (type(e).__name__, str(e)[:100])}, None, []
        results.put((res, text, links, started, time.monotonic()))


def crawl(out_dir="census_out", candidates=None, workers=100, minutes=None, limit=None, contact="",
          backup_dir=None, log_name="crawl_log.csv", save_pages=True, redo=False,
          shuffle_seed=1, ca_bundle=None):
    """Tests every candidate that is not in the log yet and appends the results.

    candidates : list of (domain, source); default = candidates.tsv
    workers    : how many domains are tested at the same time (each one politely)
    minutes    : stop after this long (run again to continue); None = until everything is done
    limit      : test at most this many candidates in this call (for a short trial run)
    contact    : URL or e-mail shown in the User-Agent, so site owners know who is asking
    backup_dir : second folder that receives a copy every few minutes (Google Drive on Colab)
    redo       : test the given candidates even if they are already in the log
    """
    os.makedirs(out_dir, exist_ok=True)
    restore(out_dir, backup_dir)
    if candidates is None:
        candidates = read_candidates(out_dir)
    log_path = os.path.join(out_dir, log_name)
    done = {} if redo else read_log(log_path)
    fresh = sorted({d: s for d, s in candidates if d not in done}.items())
    # Random order: a hosting company with thousands of customers gets our requests spread
    # over the whole run, and a run that is stopped early has tested an unbiased part.
    todo = collections.deque(random.Random(shuffle_seed).sample(fresh, len(fresh))[:limit])
    total = len(todo)
    say("%d candidates, %d already tested, %d to do%s" % (len(candidates), len(candidates) - len(fresh), total,
                                                         " (limit)" if total < len(fresh) else ""))
    if not total:
        return collections.Counter()
    _raise_file_limit()

    pulse = Pulse()
    env = Env(contact, ca_bundle)
    if not env.https_works():
        env.tls = None                          # try the way requests does it by itself
        env._local = threading.local()
        if not env.https_works():
            raise RuntimeError("HTTPS requests fail on this machine (old certificates? a proxy?) - "
                               "the crawl would call every site dead, so it does not start")
        say("  note: shared TLS context does not work here, using the slower default")
    store = Store(out_dir, log_name, save_pages)
    tasks, results = queue.Queue(), queue.Queue()
    threads = [threading.Thread(target=_worker, args=(env, tasks, results), daemon=True)
               for _ in range(min(workers, total))]
    for t in threads:
        t.start()

    counts = collections.Counter()
    tries = collections.Counter()
    pending = []                 # dead-looking results that wait for the next pulse
    flying = 0                   # handed to the workers, result not back yet
    untested = 0
    started = last_say = last_save = time.time()
    deadline = started + minutes * 60 if minutes else None
    out_of_time = False

    def commit(out):
        store.write(out[0], out[1], out[2])
        counts[out[0]["status"]] += 1

    def give_back(out):
        nonlocal untested
        domain = out[0]["domain"]
        tries[domain] += 1
        if tries[domain] < MAX_TRIES:
            todo.append((domain, out[0].get("source", "")))
        else:
            untested += 1                       # not written: the next run tests it again

    def settle():
        """Decide the dead-looking results whose time window has been covered by a pulse."""
        waiting = []
        for out in pending:
            verdict = pulse.trusts(out[3], out[4])
            if verdict is None:
                waiting.append(out)
            elif verdict:
                commit(out)
            else:
                give_back(out)                  # our own outage: says nothing about the site
        pending[:] = waiting

    seen_before = collections.Counter()

    def report(final=False):
        tested = sum(counts.values())
        recent = counts - seen_before
        seen_before.clear()
        seen_before.update(counts)
        if not final and sum(recent.values()) >= 200 and recent["down"] > 0.4 * sum(recent.values()):
            say("  note: %d%% of the last sites did not answer. If this goes on, the connection (router, DNS) "
                "is probably overloaded: stop, and run again with fewer workers." % (100 * recent["down"] / sum(recent.values())))
        rate = tested / max(time.time() - started, 1)
        left = (len(todo) + flying) / rate / 60 if rate > 0 else 0
        say("%s%6.1f min | tested %7d / %d | greek %6d | %5.1f/s | about %4.0f min left | %s"
            % ("== " if final else "", (time.time() - started) / 60, tested, total, counts["greek"], rate, left,
               " ".join("%s %d" % kv for kv in counts.most_common() if kv[0] != "greek")))

    try:
        while True:
            if deadline and time.time() > deadline and not out_of_time:
                out_of_time = True
                say("time is up - finishing the checks that are running")
            online = pulse.up()
            if online == env.pause.is_set():
                say("  connection is back - continuing" if online else "  !! no internet connection - pausing")
                env.pause.clear() if online else env.pause.set()
            while online and not out_of_time and todo and flying < 2 * len(threads):
                tasks.put(todo.popleft())
                flying += 1
            settle()
            if not flying and not pending and (not todo or out_of_time):
                break
            try:
                out = results.get(timeout=1.0)
            except queue.Empty:
                continue
            flying -= 1
            status = out[0]["status"]
            if status == "aborted":
                give_back(out)
                if "sockets" in out[0].get("error", ""):
                    say("  !! " + out[0]["error"])
                    time.sleep(2)
            elif status in DEAD:
                pending.append(out)
            else:
                commit(out)
            now = time.time()
            if now - last_say > 30:
                last_say = now
                report()
            if now - last_save > 120:
                last_save = now
                store.flush()
                backup(out_dir, backup_dir)
    except KeyboardInterrupt:
        say("\nstopped by hand - what is finished is saved, run the same command to continue")
    finally:
        env.stop.set()
        pulse.stop.set()
        pulse.check()                           # one last pulse so that everything can be decided
        settle()
        store.flush()
        store.close()
        backup(out_dir, backup_dir)
    report(final=True)
    if untested or pending:
        say("  note: %d domains could not be tested reliably (connection problems on our side); "
            "run the same command again" % (untested + len(pending)))
    if counts["error"]:
        say("  note: %d domains ended with status 'error' (see the error column of the log)" % counts["error"])
    return counts


def _raise_file_limit():
    """macOS allows only 256 open files by default, which is not enough for 100 workers."""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = 8192 if hard == resource.RLIM_INFINITY else min(8192, hard)
        if soft < want:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
    except Exception:
        pass                                    # Windows has no such limit


# ----------------------------------------------------------------------------------------
# Snowball, retry, re-check, final list
# ----------------------------------------------------------------------------------------
def link_candidates(out_dir, min_links=1, limit=None):
    """Domains that Greek homepages link to and that were never tested. Greek endings come
    first, then the most linked ones, so that `limit` keeps the most promising part."""
    done = read_log(os.path.join(out_dir, "crawl_log.csv"))
    counts = collections.Counter()
    for line in gz_lines(os.path.join(out_dir, "outlinks.tsv.gz")):
        src, _, targets = line.rstrip("\n").partition("\t")
        if done.get(src, {}).get("status") == "greek":
            counts.update(set(targets.split()))
    fresh = [d for d, n in counts.items() if n >= min_links and d not in done and d not in PLATFORMS]
    fresh.sort(key=lambda d: (d.rsplit(".", 1)[-1] not in GREEK_TLDS, -counts[d], d))
    return fresh[:limit]


def snowball(out_dir="census_out", waves=2, min_links=1, limit=None, **crawl_options):
    """Wave k tests the domains linked from the Greek homepages found so far."""
    started = time.time()
    minutes = crawl_options.pop("minutes", None)
    for wave in range(1, waves + 1):
        log = read_log(os.path.join(out_dir, "crawl_log.csv"))
        number = 1 + max([int(r["source"][5:]) for r in log.values()
                          if r["source"].startswith("links") and r["source"][5:].isdigit()] or [0])
        cands = link_candidates(out_dir, min_links, limit)
        if not cands:
            say("snowball: no new linked domains")
            break
        left = None if minutes is None else minutes - (time.time() - started) / 60
        if left is not None and left <= 0:
            break
        say("snowball wave %d: %d linked domains" % (wave, len(cands)))
        crawl(out_dir, [(d, "links%d" % number) for d in cands], minutes=left, **crawl_options)


def temporary(row):
    """Did this check fail for a reason that may be gone a little later?"""
    if row["status"] == "http_error":
        return row["error"][5:6] == "5" or row["error"] == "HTTP 429"
    if row["status"] == "robots":
        return "server error" in row["error"]
    return row["status"] in ("down", "busy", "error")


def retry_failed(out_dir="census_out", log_name="crawl_log.csv", **crawl_options):
    """Second chance, later in time, for sites that timed out, were busy or had a server
    error. Each domain gets one such second chance; calling this again changes nothing."""
    path = os.path.join(out_dir, log_name)
    if not os.path.exists(path):
        return collections.Counter()
    log = read_log(path)
    seen = collections.Counter()
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.reader(f):
            if row:
                seen[row[0]] += 1
    again = [(d, r["source"]) for d, r in log.items() if temporary(r) and seen[d] < 2]
    say("retry: %d domains" % len(again))
    if log_name != "crawl_log.csv":
        crawl_options["save_pages"] = False
    return crawl(out_dir, again, log_name=log_name, redo=True, **crawl_options)


def recheck(out_dir="census_out", **crawl_options):
    """Visits every domain of the list once more (do this close to the deadline); a site that
    does not answer gets a second try a little later. finalize() then drops what failed."""
    log = read_log(os.path.join(out_dir, "crawl_log.csv"))
    listed = [(d, r["source"]) for d, r in log.items() if r["status"] == "greek"]
    if not crawl_options.pop("resume", False):             # a new re-check starts from zero
        for folder in (out_dir, crawl_options.get("backup_dir")):
            old = os.path.join(folder, "recheck_log.csv") if folder else ""
            if old and os.path.exists(old):
                os.replace(old, old + ".old")
    crawl(out_dir, listed, log_name="recheck_log.csv", save_pages=False, **crawl_options)
    crawl_options.pop("minutes", None)
    return retry_failed(out_dir, log_name="recheck_log.csv", **crawl_options)


def finalize(out_dir="census_out", keep_aliases=True, use_recheck=True, backup_dir=None):
    """Writes greek_domains.txt (the list, N) and crawl_log.csv.gz (small enough for GitHub).

    keep_aliases : keep domains whose homepage redirects to another domain. Their homepage is
                   Greek for every visitor, but two such domains can show the same site.
    use_recheck  : if recheck() was run, drop the domains that failed it."""
    log = read_log(os.path.join(out_dir, "crawl_log.csv"))
    second = read_log(os.path.join(out_dir, "recheck_log.csv")) if use_recheck else {}
    greek = [d for d, r in log.items() if r["status"] == "greek"]
    aliases = [d for d in greek if log[d]["final_domain"] not in ("", d)]
    # dropped only on evidence: 'busy' / 'error' mean that WE did not manage to look
    dropped = [d for d in greek if d in second and second[d]["status"] not in ("greek", "busy", "error")]
    keep = set(greek) - set(dropped)
    if not keep_aliases:
        keep -= set(aliases)
    domains = sorted(keep)
    with open(os.path.join(out_dir, "greek_domains.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(domains) + ("\n" if domains else ""))
    with open(os.path.join(out_dir, "crawl_log.csv"), "rb") as a, \
            gzip.open(os.path.join(out_dir, "crawl_log.csv.gz"), "wb", compresslevel=6) as b:
        shutil.copyfileobj(a, b, 1 << 20)
    backup(out_dir, backup_dir)
    if backup_dir:
        shutil.copyfile(os.path.join(out_dir, "crawl_log.csv.gz"), os.path.join(backup_dir, "crawl_log.csv.gz"))
    say("tested %d domains: %s" % (len(log), dict(collections.Counter(r["status"] for r in log.values()).most_common())))
    say("Greek homepages: %d  (of these, %d redirect to another domain - %s)"
        % (len(greek), len(aliases), "kept" if keep_aliases else "left out"))
    if second:
        say("re-check: %d of %d visited again, %d dropped" % (len(second), len(greek), len(dropped)))
    say("N = %d  ->  %s" % (len(domains), os.path.join(out_dir, "greek_domains.txt")))
    return domains


# ----------------------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="Greek web census")
    p.add_argument("step", choices=["candidates", "crawl", "snowball", "retry", "recheck", "finalize", "all"])
    p.add_argument("--out", default="census_out")
    p.add_argument("--extra", nargs="*", default=[], help="text files with domains we already know")
    p.add_argument("--no-graph", action="store_true", help="skip the Common Crawl graph")
    p.add_argument("--workers", type=int, default=100)
    p.add_argument("--minutes", type=float, default=None)
    p.add_argument("--limit", type=int, default=None, help="test at most this many candidates (trial run)")
    p.add_argument("--waves", type=int, default=2)
    p.add_argument("--contact", default="", help="URL or e-mail for the User-Agent")
    p.add_argument("--backup", default=None)
    p.add_argument("--no-aliases", action="store_true")
    a = p.parse_args()
    opts = dict(workers=a.workers, minutes=a.minutes, contact=a.contact, backup_dir=a.backup)
    if a.step in ("candidates", "all"):
        build_candidates(a.out, a.extra, use_graph=not a.no_graph)
    if a.step in ("crawl", "all"):
        crawl(a.out, limit=a.limit, **opts)
    if a.step in ("snowball", "all"):
        snowball(a.out, waves=a.waves, **opts)
    if a.step == "retry":
        retry_failed(a.out, **opts)
    if a.step == "recheck":
        recheck(a.out, **opts)
    if a.step in ("finalize", "all"):
        finalize(a.out, keep_aliases=not a.no_aliases, backup_dir=a.backup)


if __name__ == "__main__" and "ipykernel" not in sys.modules:
    main()
