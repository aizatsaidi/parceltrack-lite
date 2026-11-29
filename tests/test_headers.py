"""
Security headers (group fix for the OWASP ZAP findings).
Run with:   python -m pytest tests -v
"""
import os
import re
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

TEMPLATES = os.path.join(os.path.dirname(__file__), "..", "app", "templates")


@pytest.fixture
def app():
    db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db_file.close()
    os.environ["DATABASE_URL"] = "sqlite:///" + db_file.name
    from app import create_app, db
    from app.seed import seed
    application = create_app()
    application.config["TESTING"] = True
    application.config["WTF_CSRF_ENABLED"] = False
    with application.app_context():
        seed()
    yield application
    with application.app_context():
        db.session.remove()
        db.engine.dispose()
    os.environ.pop("DATABASE_URL", None)
    os.unlink(db_file.name)


def csp(response):
    return response.headers["Content-Security-Policy"]


@pytest.mark.parametrize("url", ["/", "/login", "/track", "/no-such-page"])
def test_ZAP_headers_on_every_page(app, url):
    r = app.test_client().get(url)
    policy = csp(r)
    assert "default-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy                      # anti-clickjacking (CSP)
    assert "object-src 'none'" in policy
    assert "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0]   # scripts stay strict
    assert r.headers["X-Frame-Options"] == "DENY"                  # anti-clickjacking (older browsers)
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in r.headers["Permissions-Policy"]


def test_ZAP_hsts_only_over_https(app):
    c = app.test_client()
    assert "Strict-Transport-Security" not in c.get("/login").headers           # plain http on a laptop
    r = c.get("/login", base_url="https://localhost")
    assert r.headers["Strict-Transport-Security"].startswith("max-age=31536000")


def test_ZAP_hsts_behind_nginx_proxy(app):
    """On the server, Nginx says the visit used HTTPS; ProxyFix (deploy/proxy.py) passes that on."""
    from deploy.proxy import trust_local_nginx
    app.wsgi_app = trust_local_nginx(app.wsgi_app)
    r = app.test_client().get("/login", headers={"X-Forwarded-Proto": "https"})
    assert "max-age=31536000" in r.headers["Strict-Transport-Security"]


def test_CSP_inline_scripts_carry_this_pages_nonce(app):
    c = app.test_client()
    r = c.get("/login")
    nonce = re.search(r"'nonce-([^']+)'", csp(r)).group(1)
    page = r.data.decode()
    inline = re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>", page)
    assert inline, "base.html should have its theme script"
    assert all(f'nonce="{nonce}"' in attrs for attrs in inline)


def test_CSP_nonce_changes_every_time(app):
    c = app.test_client()
    nonces = {re.search(r"'nonce-([^']+)'", csp(c.get("/login"))).group(1) for _ in range(5)}
    assert len(nonces) == 5                                        # never reused, so it can't be guessed


def test_CSP_no_inline_event_handlers_in_templates():
    """onclick=, onload= and javascript: links would be blocked by the CSP, so none may exist."""
    bad = []
    for folder, _, files in os.walk(TEMPLATES):
        for name in files:
            text = open(os.path.join(folder, name), encoding="utf-8").read()
            if re.search(r"\son[a-z]+\s*=|javascript:", text, re.I):
                bad.append(name)
            for attrs in re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>", text):
                if "csp_nonce()" not in attrs:
                    bad.append(name + " (inline script without nonce)")
    assert bad == []


def test_logged_in_pages_are_not_cached(app):
    c = app.test_client()
    assert "no-store" not in c.get("/login").headers.get("Cache-Control", "")   # public page
    c.post("/login", data={"email": "seller@shop.test", "password": "SellerDemo#2026"})
    assert c.get("/seller/parcels").headers["Cache-Control"] == "no-store"


def test_nginx_hides_its_version():
    folder = os.path.join(os.path.dirname(__file__), "..", "deploy")
    for name in ("nginx-parceltrack.conf", "nginx-bootstrap.conf"):
        text = open(os.path.join(folder, name), encoding="utf-8").read()
        assert text.count("server_tokens off;") == text.count("server {")
