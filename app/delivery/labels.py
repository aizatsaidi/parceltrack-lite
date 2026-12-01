"""
Task 25 - Parcel labels: QR code, barcode and scan-to-open  (owner: Aizat)

Tracking numbers are hard to type, so each parcel gets a printable label:
  - a QR code that any phone camera can open, containing a link to /p/<tracking number>
  - a Code 128 barcode of the tracking number, for handheld scanners
  - the tracking number in large text, and the site address in plain text

Security design (P1, P3):
  - The QR code and barcode contain ONLY the tracking link / number. No names,
    phones or addresses, and the printed label has none either (P3).
  - /p/<tracking number> is a "smart link": the SERVER decides where it goes.
    The owning seller, the assigned rider and the Admin go to their own page for the
    parcel; everyone else (visitors, other sellers, other riders) only gets the public
    status page, exactly as if they had typed the number on /track (P1).
  - Opening a link or scanning NEVER changes a status. Status changes stay POST-only
    with a CSRF token and the existing checks in routes.py (opening a link can be done
    by link previews in chat apps, or by an attacker tricking a user into clicking).
  - QR and barcode images are made on our own server (no outside QR website sees the
    tracking numbers) and are only served to people allowed to print the label.
  - Lookups are rate limited like /track, so the link can't be used to guess numbers.
"""
import io
import re

import barcode
import segno
from barcode.writer import SVGWriter
from flask import (Response, abort, current_app, flash, redirect, render_template, request,
                   url_for)
from flask_login import current_user

from .. import db, limiter
from ..models import Parcel
from ..security import role_required
from .routes import delivery_bp

# Real format of every tracking number: RX- and 10 capital letters or digits
TRACKING_FORMAT = re.compile(r"RX-[A-Z0-9]{10}")


def _limit_exempt():
    # Same rule as /track: tests share one IP address, so only the rate-limit test opts in.
    return current_app.testing and not current_app.config.get("RATELIMIT_TEST_ENABLED", False)


def clean_tracking_number(value):
    """Tidy what was scanned or typed: trim, capital letters, at most 20 characters."""
    return (value or "").strip().upper()[:20]


def find_parcel(tracking_no):
    """Look a parcel up only if the text really looks like a tracking number."""
    if not TRACKING_FORMAT.fullmatch(tracking_no):
        return None
    return Parcel.query.filter_by(tracking_no=tracking_no).first()


def own_page_for(user, parcel):
    """The page this user may open for this parcel, or None (P1: need-to-know)."""
    if parcel is None or not user.is_authenticated:
        return None
    if user.role == "admin":
        return url_for("delivery.admin_parcel_detail", parcel_id=parcel.id)
    if user.role == "rider" and parcel.assigned_rider_id == user.id:
        return url_for("delivery.rider_parcel_detail", parcel_id=parcel.id)
    if user.role == "seller" and parcel.seller_id == user.id:
        return url_for("parcels.parcel_detail", parcel_id=parcel.id)
    return None


def label_parcel_or_403(parcel_id):
    """Labels and their images: only the owning seller, the assigned rider and the Admin."""
    parcel = db.session.get(Parcel, parcel_id)
    if own_page_for(current_user, parcel) is None:
        current_app.logger.warning("Blocked label access: user %s (%s) tried parcel %s",
                                   current_user.id, current_user.role, parcel_id)
        abort(403)
    return parcel


def scan_link_url(parcel):
    """The address inside the QR code, e.g. https://parceltrack-demo.duckdns.org/p/RX-..."""
    return url_for("delivery.scan_link", code=parcel.tracking_no, _external=True)


# ---------- the smart link inside the QR code ----------

@delivery_bp.route("/p/<code>")
@limiter.limit("20 per minute", exempt_when=_limit_exempt)
def scan_link(code):
    """Opened by a phone camera. Read-only: it only decides which page to show."""
    tracking_no = clean_tracking_number(code)
    page = own_page_for(current_user, find_parcel(tracking_no))
    if page:
        return redirect(page)
    # Everyone else gets the same public, status-only page as typing the number on /track
    public = tracking_no if TRACKING_FORMAT.fullmatch(tracking_no) else ""
    return redirect(url_for("parcels.track", tracking_no=public) if public
                    else url_for("parcels.track"))


# ---------- "Scan or type" box for riders and the Admin ----------

@delivery_bp.route("/scan")
@role_required("rider", "admin")
@limiter.limit("20 per minute", exempt_when=_limit_exempt)
def scan_box():
    """A handheld scanner 'types' the tracking number and presses Enter. Read-only."""
    tracking_no = clean_tracking_number(request.args.get("tracking_no"))
    back = url_for("delivery.admin_parcels" if current_user.role == "admin" else "delivery.rider_parcels")
    if not tracking_no:
        return redirect(back)
    page = own_page_for(current_user, find_parcel(tracking_no))
    if page:
        return redirect(page)
    # Same message for "doesn't exist" and "not yours", so a rider can't probe numbers
    flash("No parcel matches that tracking number." if current_user.role == "admin"
          else "None of your deliveries has that tracking number.", "warning")
    return redirect(back)


# ---------- printable label and its images ----------

@delivery_bp.route("/parcels/<int:parcel_id>/label")
@role_required("seller", "rider", "admin")
def parcel_label(parcel_id):
    parcel = label_parcel_or_403(parcel_id)
    return render_template("delivery/label.html", parcel=parcel, scan_url=scan_link_url(parcel),
                           back=own_page_for(current_user, parcel))


def _svg_response(svg_text):
    response = Response(svg_text, mimetype="image/svg+xml")
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@delivery_bp.route("/parcels/<int:parcel_id>/qr.svg")
@role_required("seller", "rider", "admin")
def parcel_qr(parcel_id):
    parcel = label_parcel_or_403(parcel_id)
    out = io.BytesIO()
    segno.make(scan_link_url(parcel), error="m").save(
        out, kind="svg", scale=8, border=2, dark="#0f172a", light="#ffffff", xmldecl=False)
    return _svg_response(out.getvalue().decode("utf-8"))


@delivery_bp.route("/parcels/<int:parcel_id>/barcode.svg")
@role_required("seller", "rider", "admin")
def parcel_barcode(parcel_id):
    parcel = label_parcel_or_403(parcel_id)
    out = io.BytesIO()
    barcode.get("code128", parcel.tracking_no, writer=SVGWriter()).write(
        out, options={"write_text": False, "module_width": 0.33, "module_height": 15,
                      "quiet_zone": 4, "foreground": "#0f172a", "background": "#ffffff"})
    svg = out.getvalue().decode("utf-8")
    svg = svg[svg.index("<svg"):]          # drop the XML header and the external DTD line
    return _svg_response(svg)
