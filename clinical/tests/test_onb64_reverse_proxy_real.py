"""
ONB-64, locally testable reverse-proxy scenarios, over REAL sockets: uvicorn (the same dependency the tenant application installs) behind a REAL nginx.
The scenarios are the ones a hospital proxy produces. Skipped when nginx is not installed (set CLINICAL_REQUIRE_PROXY_TESTS=1 to make that an error).
Not covered here, and so stated in docs/security/ONB64_ORIGIN_GUARD_PROXY_VERIFICATION.md: the hospital's own proxy (product, configuration, TLS, SSO headers).
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import textwrap
import threading
import time

import pytest

NGINX = shutil.which("nginx") or ("/usr/sbin/nginx" if os.path.exists("/usr/sbin/nginx") else None)
if NGINX is None and os.environ.get("CLINICAL_REQUIRE_PROXY_TESTS") == "1":  # pragma: no cover
    raise RuntimeError("nginx required")
pytestmark = pytest.mark.skipif(NGINX is None, reason="nginx is not installed")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def upstream():
    import uvicorn
    from fastapi import Depends, FastAPI

    from clinical.origin_guard import require_same_origin

    app = FastAPI(dependencies=[Depends(require_same_origin)])

    @app.post("/write")
    def write() -> dict:
        return {"ok": True}

    @app.get("/read")
    def read() -> dict:
        return {"ok": True}

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield port
    server.should_exit = True
    thread.join(timeout=5)


def _conf(upstream_port: int, listen: int, host_directive: str, tls: bool, extra: str = "") -> str:
    ssl = "ssl_certificate {d}/c.pem; ssl_certificate_key {d}/k.pem;" if tls else ""
    return textwrap.dedent(
        f"""
        daemon off; pid {{d}}/nginx.pid; error_log {{d}}/err.log; worker_processes 1;
        events {{ worker_connections 64; }}
        http {{
          access_log off; client_body_temp_path {{d}}/b; proxy_temp_path {{d}}/p; fastcgi_temp_path {{d}}/f; uwsgi_temp_path {{d}}/u; scgi_temp_path {{d}}/s;
          server {{
            listen 127.0.0.1:{listen}{' ssl' if tls else ''};
            server_name _;
            {ssl}
            location / {{
              {host_directive}
              {extra}
              proxy_pass http://127.0.0.1:{upstream_port};
            }}
          }}
        }}
        """
    )


class Proxy:
    def __init__(self, upstream_port, host_directive, tls=False, extra=""):
        self.dir = tempfile.mkdtemp(prefix="onb64nginx")
        self.port = _free_port()
        self.tls = tls
        if tls:
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{self.dir}/k.pem", "-out", f"{self.dir}/c.pem", "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"],
                check=True, capture_output=True,
            )
        conf = _conf(upstream_port, self.port, host_directive, tls, extra).replace("{d}", self.dir)
        with open(f"{self.dir}/nginx.conf", "w") as fh:
            fh.write(conf)
        self.proc = subprocess.Popen([NGINX, "-c", f"{self.dir}/nginx.conf", "-p", self.dir], stderr=subprocess.PIPE)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.05)

    def request(self, method, path, headers=None):
        import httpx

        scheme = "https" if self.tls else "http"
        with httpx.Client(verify=f"{self.dir}/c.pem" if self.tls else True, timeout=10) as c:
            return c.request(method, f"{scheme}://127.0.0.1:{self.port}{path}", headers=headers or {})

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)
        shutil.rmtree(self.dir, ignore_errors=True)


@pytest.fixture()
def make_proxy(upstream):
    made = []

    def make(host_directive, tls=False, extra=""):
        proxy = Proxy(upstream, host_directive, tls, extra)
        made.append(proxy)
        return proxy

    yield make
    for p in made:
        p.close()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("CLINICAL_ALLOWED_ORIGINS", raising=False)


def _browser(origin, site="same-origin"):
    return {"Origin": origin, "Sec-Fetch-Site": site}


def test_a_proxy_that_preserves_host_with_port_needs_no_configuration(make_proxy):
    p = make_proxy("proxy_set_header Host $http_host;")
    origin = f"http://127.0.0.1:{p.port}"
    assert p.request("POST", "/write", _browser(origin)).status_code == 200


def test_a_tls_terminating_proxy_that_preserves_host_passes_because_the_scheme_is_not_compared(make_proxy):
    p = make_proxy("proxy_set_header Host $http_host;", tls=True)
    assert p.request("POST", "/write", _browser(f"https://127.0.0.1:{p.port}")).status_code == 200


def test_a_proxy_that_rewrites_host_refuses_every_browser_write_until_the_public_origin_is_listed(make_proxy, monkeypatch):
    p = make_proxy("proxy_set_header Host internal.example;")
    origin = f"http://127.0.0.1:{p.port}"
    assert p.request("POST", "/write", _browser(origin)).status_code == 403
    monkeypatch.setenv("CLINICAL_ALLOWED_ORIGINS", origin)
    assert p.request("POST", "/write", _browser(origin, "same-site")).status_code == 200


def test_the_nginx_host_variable_drops_the_port_which_a_nonstandard_port_deployment_must_avoid(make_proxy, monkeypatch):
    """`$host` is the name WITHOUT the port: a public origin on a non-default port then mismatches. Documented gotcha: use `$http_host`."""
    p = make_proxy("proxy_set_header Host $host;")
    origin = f"http://127.0.0.1:{p.port}"
    assert p.request("POST", "/write", _browser(origin)).status_code == 403
    monkeypatch.setenv("CLINICAL_ALLOWED_ORIGINS", origin)
    assert p.request("POST", "/write", _browser(origin)).status_code == 200


def test_x_forwarded_host_from_a_client_is_never_trusted(make_proxy):
    p = make_proxy("proxy_set_header Host $http_host;")
    evil = {"Origin": "https://evil.example", "X-Forwarded-Host": "evil.example", "Forwarded": "host=evil.example", "Sec-Fetch-Site": "same-origin"}
    assert p.request("POST", "/write", evil).status_code == 403


def test_a_cross_site_browser_request_is_refused_through_the_proxy_even_with_a_matching_origin(make_proxy):
    p = make_proxy("proxy_set_header Host $http_host;")
    assert p.request("POST", "/write", _browser(f"http://127.0.0.1:{p.port}", "cross-site")).status_code == 403
    assert p.request("POST", "/write", _browser(f"http://127.0.0.1:{p.port}", "same-site")).status_code == 403


def test_a_proxy_that_strips_the_browser_headers_does_not_lock_out_nor_open_anything_the_cookie_did_not(make_proxy):
    p = make_proxy("proxy_set_header Host $http_host; proxy_set_header Origin \"\"; proxy_set_header Sec-Fetch-Site \"\";")
    # the guard then sees a non-browser request: allowed by the rule, still subject to the session cookie (SameSite=Strict) in the real application
    assert p.request("POST", "/write", _browser("https://evil.example", "cross-site")).status_code == 200


def test_safe_methods_and_non_browser_clients_pass_through_the_proxy(make_proxy):
    p = make_proxy("proxy_set_header Host $http_host;")
    assert p.request("GET", "/read", _browser("https://evil.example", "cross-site")).status_code == 200
    assert p.request("POST", "/write").status_code == 200


def test_an_origin_of_null_and_a_mismatched_port_are_refused_through_the_proxy(make_proxy):
    p = make_proxy("proxy_set_header Host $http_host;")
    assert p.request("POST", "/write", {"Origin": "null"}).status_code == 403
    assert p.request("POST", "/write", {"Origin": f"http://127.0.0.1:{p.port + 1}"}).status_code == 403
