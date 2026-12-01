"""
Task 25: parcel labels with a QR code and barcode, smart scan link and "Scan or type" box.
Run with:   python -m pytest tests -v

Demo parcels (fake data from app/seed.py): RX-DEMO9HN3QX is id 3, owned by the demo seller and
assigned to Rider Ali; RX-DEMOB6R2VK is id 4, assigned to Rider Siti.
"""
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

ADMIN = ("admin@rapidexpress.test", "AdminDemo#2026")
SELLER = ("seller@shop.test", "SellerDemo#2026")
ALI = ("ali@rapidexpress.test", "RiderAliDemo#2026")
SITI = ("siti@rapidexpress.test", "RiderSitiDemo#2026")
OTHER_SELLER = ("other.seller@shop.test", "OtherSellerDemo#2026")
ALIS = "RX-DEMO9HN3QX"
PERSONAL = [b"Test Recipient", b"012-000000", b"Jalan Contoh"]


@pytest.fixture
def app():
    db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db_file.close()
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = "sqlite:///" + db_file.name
    from app import create_app, db
    from app.auth.passwords import hash_password
    from app.models import User
    from app.seed import seed
    application = create_app()
    application.config.update(TESTING=True, WTF_CSRF_ENABLED=False, RATELIMIT_TEST_ENABLED=False)
    with application.app_context():
        seed()
        db.session.add(User(name="Other Seller", email=OTHER_SELLER[0], role="seller",
                            password_hash=hash_password(OTHER_SELLER[1])))
        db.session.commit()
    try:
        yield application
    finally:
        with application.app_context():
            db.session.remove()
            db.engine.dispose()
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        os.unlink(db_file.name)


def browser(app, who=None):
    """A fresh browser session, logged in as `who` (or a visitor)."""
    c = app.test_client()
    if who:
        assert c.post("/login", data={"email": who[0], "password": who[1]}).status_code == 302
    return c


def parcel_id(app, tracking_no):
    from app.models import Parcel
    with app.app_context():
        return Parcel.query.filter_by(tracking_no=tracking_no).first().id


def state(app, tracking_no):
    """Status and number of history rows, to prove scanning changes nothing."""
    from app.models import Parcel, StatusHistory
    with app.app_context():
        p = Parcel.query.filter_by(tracking_no=tracking_no).first()
        return p.status, StatusHistory.query.filter_by(parcel_id=p.id).count()


# ---------- smart link /p/<tracking number> (the QR code) ----------

@pytest.mark.parametrize("who,expected", [
    (None, "/track?tracking_no=" + ALIS),             # customer with a phone camera
    (SELLER, "/seller/parcels/3"),                    # the seller who sent it
    (ALI, "/rider/parcels/3"),                        # the rider delivering it
    (ADMIN, "/admin/parcels/3"),
    (SITI, "/track?tracking_no=" + ALIS),             # another rider: public status only
    (OTHER_SELLER, "/track?tracking_no=" + ALIS),     # another seller: public status only
], ids=["visitor", "owning seller", "assigned rider", "admin", "other rider", "other seller"])
def test_P1_smart_link_sends_each_person_to_the_right_page(app, who, expected):
    r = browser(app, who).get("/p/" + ALIS)
    assert r.status_code == 302
    assert r.headers["Location"].endswith(expected)


def test_smart_link_accepts_lowercase_and_spaces(app):
    r = browser(app, ALI).get("/p/%20rx-demo9hn3qx%20")
    assert r.headers["Location"].endswith("/rider/parcels/3")


def test_unknown_number_gets_the_public_not_found_page(app):
    c = browser(app, ALI)
    r = c.get("/p/RX-ZZZZZZZZZZ", follow_redirects=True)
    assert r.status_code == 200
    assert b"No parcel" in r.data


@pytest.mark.parametrize("code", ["<script>alert(1)<", "' OR '1'='1", "RX-DEMO9HN3QX'--", "..%2f..%2fetc", "x" * 300])
def test_malformed_numbers_are_handled_safely(app, code):
    for who in (None, ALI, ADMIN):
        r = browser(app, who).get("/p/" + code, follow_redirects=True)
        assert r.status_code in (200, 404)
        assert b"<script>alert(1)" not in r.data
        for value in PERSONAL:
            assert value not in r.data


def test_P1_public_result_has_no_personal_data(app):
    r = browser(app).get("/p/" + ALIS, follow_redirects=True)
    assert r.status_code == 200 and b"Assigned" in r.data
    for value in PERSONAL:
        assert value not in r.data


def test_scanning_never_changes_a_status(app):
    """Opening a link (phone camera, chat-app preview, a trick link) must not change data."""
    before = state(app, ALIS)
    c = browser(app, ALI)
    for url in ("/p/" + ALIS, "/scan?tracking_no=" + ALIS, f"/parcels/3/label",
                f"/p/{ALIS}?new_status=Delivered", f"/scan?tracking_no={ALIS}&new_status=Delivered"):
        c.get(url)
    assert state(app, ALIS) == before


def test_status_change_still_needs_post(app):
    assert browser(app, ALI).get("/rider/parcels/3/status?new_status=Out%20for%20Delivery").status_code == 405
    assert state(app, ALIS)[0] == "Assigned"


def test_smart_link_is_rate_limited(app):
    app.config["RATELIMIT_TEST_ENABLED"] = True
    c = browser(app)
    codes = [c.get("/p/RX-UNKNOWN0001").status_code for _ in range(22)]
    assert codes[:20] == [302] * 20
    assert codes[20] == 429


# ---------- "Scan or type" box ----------

def test_rider_scan_box_opens_own_parcel(app):
    r = browser(app, ALI).get("/scan", query_string={"tracking_no": ALIS})
    assert r.headers["Location"].endswith("/rider/parcels/3")


@pytest.mark.parametrize("number", ["RX-DEMOB6R2VK", "RX-ZZZZZZZZZZ", "not-a-number"],
                         ids=["Siti's parcel", "unknown", "malformed"])
def test_rider_scan_box_same_message_for_other_and_unknown(app, number):
    """Same answer for "not yours" and "doesn't exist", so riders can't probe numbers."""
    r = browser(app, ALI).get("/scan", query_string={"tracking_no": number}, follow_redirects=True)
    assert r.request.path == "/rider/parcels"
    assert b"None of your deliveries has that tracking number." in r.data
    assert b"Test Recipient" not in r.data.split(b"job-list")[0]   # nothing about Siti's parcel


def test_admin_scan_box_opens_any_parcel(app):
    r = browser(app, ADMIN).get("/scan", query_string={"tracking_no": "rx-demob6r2vk"})
    assert r.headers["Location"].endswith("/admin/parcels/4")


def test_P1_scan_box_is_for_riders_and_admin_only(app):
    assert browser(app, SELLER).get("/scan?tracking_no=" + ALIS).status_code == 403
    r = browser(app).get("/scan?tracking_no=" + ALIS)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_scan_boxes_are_on_rider_and_admin_lists(app):
    assert b'action="/scan"' in browser(app, ALI).get("/rider/parcels").data
    assert b'action="/scan"' in browser(app, ADMIN).get("/admin/parcels").data


# ---------- printable label and images ----------

@pytest.mark.parametrize("who", [SELLER, ALI, ADMIN], ids=["owning seller", "assigned rider", "admin"])
def test_label_for_allowed_people_has_no_personal_data(app, who):
    r = browser(app, who).get("/parcels/3/label")
    assert r.status_code == 200
    assert ALIS.encode() in r.data
    assert b'src="/parcels/3/qr.svg"' in r.data and b'src="/parcels/3/barcode.svg"' in r.data
    for value in PERSONAL:
        assert value not in r.data                                     # P3: no recipient details


@pytest.mark.parametrize("url", ["/parcels/3/label", "/parcels/3/qr.svg", "/parcels/3/barcode.svg", "/parcels/999/label"])
@pytest.mark.parametrize("who", [SITI, OTHER_SELLER], ids=["other rider", "other seller"])
def test_P1_label_and_images_blocked_for_others(app, url, who):
    assert browser(app, who).get(url).status_code == 403


@pytest.mark.parametrize("url", ["/parcels/3/label", "/parcels/3/qr.svg"])
def test_P1_label_needs_login(app, url):
    r = browser(app).get(url)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_P5_blocked_label_access_is_logged(app, caplog):
    with caplog.at_level("WARNING"):
        browser(app, SITI).get("/parcels/3/label")
    assert any("Blocked label access" in m and "parcel 3" in m for m in caplog.messages)


def test_qr_contains_only_the_smart_link(app):
    from app.delivery.labels import scan_link_url
    from app.models import Parcel
    with app.test_request_context(base_url="https://parceltrack-demo.duckdns.org"):
        p = Parcel.query.filter_by(tracking_no=ALIS).first()
        assert scan_link_url(p) == "https://parceltrack-demo.duckdns.org/p/" + ALIS


@pytest.mark.parametrize("image", ["qr.svg", "barcode.svg"])
def test_images_are_safe_svg(app, image):
    r = browser(app, SELLER).get("/parcels/3/" + image)
    assert r.status_code == 200 and r.mimetype == "image/svg+xml"
    body = r.data.decode()
    assert body.lstrip().startswith("<svg")
    assert "<script" not in body and "DOCTYPE" not in body and "http://www.w3.org/Graphics" not in body
    for value in PERSONAL:
        assert value.decode() not in body


def test_label_card_on_seller_rider_and_admin_pages(app):
    assert b"Print label" in browser(app, SELLER).get("/seller/parcels/3").data
    assert b"Print label" in browser(app, ALI).get("/rider/parcels/3").data
    assert b"Print label" in browser(app, ADMIN).get("/admin/parcels/3").data


def test_label_page_has_no_inline_script(app):
    page = browser(app, ADMIN).get("/parcels/3/label").data.decode()
    assert "data-print" in page and "onclick" not in page
    assert "<script>" not in page.replace(" defer", "")
