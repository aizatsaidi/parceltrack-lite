"""
Security headers on every response (group fix for the OWASP ZAP findings, P4)

ZAP's scan of the live site reported these headers as missing. Each one tells
the browser to switch on a protection:

  Content-Security-Policy   Only run scripts from our own site, plus the two small
                            inline scripts in base.html that carry this page's
                            random "nonce". An injected <script> has no nonce,
                            so the browser refuses to run it (extra layer against XSS).
  X-Frame-Options and       Nobody can show our pages inside a frame on another
  frame-ancestors 'none'    website (stops clickjacking).
  X-Content-Type-Options    The browser must trust our Content-Type and never
                            "guess" that a file is a script.
  Strict-Transport-Security Once a browser has visited over HTTPS, it only uses
                            HTTPS for a year. Sent only on HTTPS requests.
  Referrer-Policy           Other sites never see our full page addresses.
  Permissions-Policy        The site never asks for camera, microphone or location.
  Cache-Control: no-store   Pages for logged-in users are not kept in the browser
                            cache, so "Back" after logout can't show personal data.

style-src allows 'unsafe-inline' because a few templates set sizes and colours
with style="..." (for example the dashboard bars). Styles cannot run code, and
scripts stay strict.
"""
import secrets

from flask import g, request, session

ONE_YEAR = 365 * 24 * 60 * 60


def csp_nonce():
    """The random nonce for this response; templates use {{ csp_nonce() }}."""
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce


def init_security_headers(app):
    app.jinja_env.globals["csp_nonce"] = csp_nonce

    @app.after_request
    def add_security_headers(response):
        policy = "; ".join([
            "default-src 'self'",
            f"script-src 'self' 'nonce-{csp_nonce()}'",
            "style-src 'self' 'unsafe-inline'",
            # blob: = a photo the user just took, shrunk in the browser before upload (Task 26)
            "img-src 'self' data: blob:",
            "font-src 'self'",
            "connect-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ])
        headers = response.headers
        headers.setdefault("Content-Security-Policy", policy)
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        if request.is_secure:            # behind Nginx, ProxyFix tells Flask the visit used HTTPS
            headers.setdefault("Strict-Transport-Security", f"max-age={ONE_YEAR}; includeSubDomains")
        # "_user_id" is in the session only while someone is logged in. Reading the session
        # (not current_user) avoids running the login lookup again at the end of the request.
        if response.mimetype == "text/html" and "_user_id" in session:
            headers["Cache-Control"] = "no-store"
        return response
