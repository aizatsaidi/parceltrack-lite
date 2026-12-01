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

Task 26 adds "Scan with camera": a rider or the Admin takes a photo of the label in
the website, the server reads the code and opens the parcel. The photo is checked like
a delivery photo and never saved, and only a tracking number is taken from the code.
"""
import io
import re
from urllib.parse import urlsplit

import barcode
import segno
import zxingcpp
from barcode.writer import SVGWriter
from flask import (Response, abort, current_app, flash, redirect, render_template, request,
                   url_for)
from flask_login import current_user
from PIL import Image, ImageOps

from .. import db, limiter
from ..models import Parcel
from ..security import role_required
from .routes import delivery_bp
from .uploads import MAX_PIXELS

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
    parcel = find_parcel(tracking_no)
    page = own_page_for(current_user, parcel)
    if page:
        return redirect(page)
    if parcel is not None and current_user.is_authenticated:
        # Task 26: tell a logged-in rider or seller why they only see the public status.
        # It says nothing /track doesn't already show (the parcel exists and its status).
        flash("This parcel isn't assigned to you, so only its public status is shown.", "info")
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
    if not tracking_no:
        return redirect(_scanner_home())
    return _open_scanned(tracking_no)


def _scanner_home():
    return url_for("delivery.admin_parcels" if current_user.role == "admin" else "delivery.rider_parcels")


def _open_scanned(tracking_no):
    """Open the parcel for a rider or the Admin, or go back with a message."""
    page = own_page_for(current_user, find_parcel(tracking_no))
    if page:
        return redirect(page)
    # Same message for "doesn't exist" and "not yours", so a rider can't probe numbers
    flash("No parcel matches that tracking number." if current_user.role == "admin"
          else "None of your deliveries has that tracking number.", "warning")
    return redirect(_scanner_home())


# ---------- Task 26: "Scan with camera" (take a photo of the label) ----------

SCAN_FORMATS = (zxingcpp.BarcodeFormat.QRCode, zxingcpp.BarcodeFormat.Code128)
SMART_LINK_PATH = re.compile(r"/p/(RX-[A-Z0-9]{10})")


class ScanRejected(Exception):
    """The photo or the code in it was not accepted. The message is for the log only."""


def read_scan_photo(file):
    """Check the photo like a delivery photo (real image, not huge) and read the codes in it.
    The photo is only kept in memory and never saved."""
    if file is None or not file.filename:
        raise ScanRejected("no file attached")
    data = file.read()
    if not data:
        raise ScanRejected("empty file")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        image = Image.open(io.BytesIO(data))
        if image.format not in ("JPEG", "PNG"):
            raise ScanRejected(f"content is {image.format}")
        if image.width * image.height > MAX_PIXELS:
            raise ScanRejected(f"too many pixels ({image.width}x{image.height})")
        image = ImageOps.exif_transpose(image).convert("L")
        image.thumbnail((2000, 2000))
    except ScanRejected:
        raise
    except Exception as error:
        raise ScanRejected(f"not a valid image ({type(error).__name__})")
    return [result.text for result in zxingcpp.read_barcodes(image, formats=SCAN_FORMATS)]


def tracking_number_from_code(text):
    """Take ONLY a tracking number out of what the code says.
    - barcode: the tracking number itself
    - QR code: must be our own smart link (this site, path /p/RX-...)
    We never send anyone to an address found in a QR code: a fake sticker could point
    to a look-alike login page (quishing) or be used as an open redirect.
    Returns the tracking number, or raises ScanRejected."""
    text = (text or "").strip()
    if TRACKING_FORMAT.fullmatch(clean_tracking_number(text)) and len(text) <= 20:
        return clean_tracking_number(text)
    url = urlsplit(text)
    if url.scheme in ("http", "https") and url.netloc:
        if url.netloc.lower() != request.host.lower():
            raise ScanRejected("QR code points to another website")
        match = SMART_LINK_PATH.fullmatch(url.path)
        if match:
            return match.group(1)
    raise ScanRejected("code is not a ParcelTrack label")


@delivery_bp.route("/scan/photo", methods=["POST"])
@role_required("rider", "admin")
@limiter.limit("20 per minute", exempt_when=_limit_exempt)
def scan_photo():
    """Read-only like the scan box: it only decides which page to open."""
    try:
        codes = read_scan_photo(request.files.get("photo"))
    except ScanRejected as reason:
        current_app.logger.warning("Rejected scan photo from user %s: %s", current_user.id, reason)
        flash("Please take a JPG or PNG photo of the label, under 5 MB.", "warning")
        return redirect(_scanner_home())
    if not codes:
        flash("Couldn't read a code in that photo. Hold the phone steady, fill the screen "
              "with the QR code or barcode, and try again, or type the number.", "warning")
        return redirect(_scanner_home())
    reasons = []
    for text in codes:
        try:
            return _open_scanned(tracking_number_from_code(text))
        except ScanRejected as reason:
            reasons.append(str(reason))
    current_app.logger.warning("Scan photo from user %s had no ParcelTrack code: %s",
                               current_user.id, "; ".join(reasons))
    if any("another website" in r for r in reasons):
        flash("That QR code is not from this site, so it was not opened. "
              "Check the label hasn't been covered with a fake sticker.", "danger")
    else:
        flash("That code isn't a ParcelTrack label. Scan the QR code or barcode on the parcel label.",
              "warning")
    return redirect(_scanner_home())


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
