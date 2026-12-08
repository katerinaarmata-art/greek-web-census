"""A fake little web on localhost for testing the crawler offline.

Every fake domain is routed to local servers by replacing socket.getaddrinfo, so the crawler
itself runs unchanged (real requests, real TLS, real redirects).
"""
import gzip
import http.server
import os
import socket
import ssl
import subprocess
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CERTS = os.path.join(HERE, "certs")

GREEK = ("Καλώς ήρθατε στην ιστοσελίδα μας. Προσφέρουμε υπηρεσίες υψηλής ποιότητας σε όλη την Ελλάδα. "
         "Επικοινωνήστε μαζί μας για περισσότερες πληροφορίες και προσφορές. ")
ENGLISH = ("Welcome to our website. We offer high quality services all over the country. "
           "Contact us for more information and special offers today. ")


def page(body, title="Αρχική σελίδα", head="", lang="el"):
    return ("<!DOCTYPE html><html lang=\"%s\"><head><title>%s</title>%s"
            "<style>body{font-family:Arial} .x>p{color:red}</style>"
            "<script>var words = 'these english words must never be counted'; if (1<2) { console.log(\"<p>fake</p>\"); }</script>"
            "</head><body><!-- hidden english comment words --><div class=\"main\">%s</div>"
            "<script type=\"application/ld+json\">{\"name\": \"English Name Inc\"}</script></body></html>"
            % (lang, title, head, body))


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests = []          # (monotonic, scheme, host, path, user_agent)
        self.outage = False
        self.dns_calls = {}
        self.sites = {}             # host -> handler function(req) -> response tuple
        self.ports = {}             # host -> {443: port, 80: port}
        self.tempfail = set()       # hosts whose first DNS lookup says "try again"


STATE = State()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    scheme = "http"

    def log_message(self, *args):
        pass

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        with STATE.lock:
            STATE.requests.append((time.monotonic(), self.scheme, host, self.path,
                                   self.headers.get("User-Agent", ""),
                                   self.headers.get("Accept-Language")))
        site = STATE.sites.get(host)
        if site is None:
            return self.reply(404, b"no such site", "text/plain")
        try:
            site(self)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # helpers ------------------------------------------------------------------
    def reply(self, status, body=b"", ctype="text/html; charset=utf-8", headers=None, encoding=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        if encoding == "gzip":
            body = gzip.compress(body)
        self.send_response(status)
        if ctype is not None:
            self.send_header("Content-Type", ctype)
        if encoding:
            self.send_header("Content-Encoding", encoding)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, where, status=301):
        self.send_response(status)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def chunked(self, pieces, pause=0.2, ctype="text/html; charset=utf-8"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for piece in pieces:
            data = piece.encode("utf-8") if isinstance(piece, str) else piece
            self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
            self.wfile.flush()
            time.sleep(pause)
        self.wfile.write(b"0\r\n\r\n")


class TLSHandler(Handler):
    scheme = "https"


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 512

    def handle_error(self, request, client_address):
        pass


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def make_certs(names, wrong_name="unrelated.example.com"):
    """A private CA, one certificate that is valid for all fake hosts and one that is not.
    (Python 3.13+ verifies strictly, so the CA and the leaves carry the usual extensions.)"""
    os.makedirs(CERTS, exist_ok=True)
    run = lambda *a: subprocess.run(a, check=True, capture_output=True, cwd=CERTS)
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3", "-subj", "/CN=Test CA",
        "-keyout", "ca.key", "-out", "ca.pem",
        "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-addext", "subjectKeyIdentifier=hash")
    for label, sans in (("good", names), ("bad", [wrong_name])):
        with open(os.path.join(CERTS, label + ".cnf"), "w") as f:
            f.write("[ext]\nsubjectAltName=" + ",".join("DNS:" + n for n in sans) + "\n"
                    "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                    "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n")
        run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", label + ".key", "-out", label + ".csr",
            "-subj", "/CN=fake")
        run("openssl", "x509", "-req", "-in", label + ".csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-CAcreateserial", "-days", "3", "-out", label + ".pem", "-extfile", label + ".cnf", "-extensions", "ext")
    return os.path.join(CERTS, "ca.pem")


def start(names):
    """Starts the servers. Returns (http_port, https_port, wrong-certificate port, closed port, CA file)."""
    ca = make_certs(names)
    http_srv = Server(("127.0.0.1", 0), Handler)
    servers = [http_srv]
    ports = [http_srv.server_address[1]]
    for label in ("good", "bad"):
        srv = Server(("127.0.0.1", 0), TLSHandler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.path.join(CERTS, label + ".pem"), os.path.join(CERTS, label + ".key"))
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        servers.append(srv)
        ports.append(srv.server_address[1])
    for srv in servers:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    return ports[0], ports[1], ports[2], free_port(), ca


_real_getaddrinfo = socket.getaddrinfo


def _fake_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    name = host.decode() if isinstance(host, bytes) else str(host)
    name = name.lower().rstrip(".")
    if name in ("127.0.0.1", "localhost", "::1"):
        return _real_getaddrinfo(host, port, family, type, proto, flags)
    with STATE.lock:
        STATE.dns_calls[name] = STATE.dns_calls.get(name, 0) + 1
        calls = STATE.dns_calls[name]
        outage, ports = STATE.outage, STATE.ports.get(name)
    if outage:
        raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
    if name in STATE.tempfail and calls == 1:
        raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
    if ports is None:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    target = ports.get(int(port or 0), ports.get(443))
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", target))]


def install():
    socket.getaddrinfo = _fake_getaddrinfo


def uninstall():
    socket.getaddrinfo = _real_getaddrinfo
