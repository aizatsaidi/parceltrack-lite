"""
Task 26: notifications for rider updates, "not assigned to you" note, scan with camera.
Run with:   python -m pytest tests -v

Demo data (fake, app/seed.py): parcel 3 RX-DEMO9HN3QX is assigned to Rider Ali,
parcel 4 RX-DEMOB6R2VK to Rider Siti, all owned by the demo seller. The seed already
contains 3 rider updates (parcel 5 Out for Delivery; parcel 6 Out for Delivery, Delivered).
"""
import io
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
SITIS = "RX-DEMOB6R2VK"
SEEDED_UPDATES = 3
PERSONAL = [b"Test Recipient", b"012-000000", b"Jalan Contoh"]


@pytest.fixture
def app():
    db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db_file.close()
    upload_dir = tempfile.mkdtemp()
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = "sqlite:///" + db_file.name
    from app import create_app, db
    from app.auth.passwords import hash_password
    from app.models import User
    from app.seed import seed
    application = create_app()
    application.config.update(TESTING=True, WTF_CSRF_ENABLED=False, RATELIMIT_TEST_ENABLED=False,
                              UPLOAD_FOLDER=upload_dir)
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
    c = app.test_client()
    if who:
        assert c.post("/login", data={"email": who[0], "password": who[1]}).status_code == 302
    return c


def count(client):
    r = client.get("/notifications/count")
    assert r.status_code == 200
    return r.get_json()


def png(width=40, height=40):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, "PNG")
    return out.getvalue()


def ali_goes_out_for_delivery(app):
    r = browser(app, ALI).post("/rider/parcels/3/status", data={"new_status": "Out for Delivery"})
    assert r.status_code == 302


# ---------- who gets notifications (P1) ----------

def test_admin_and_owning_seller_get_rider_updates(app):
    admin, seller = browser(app, ADMIN), browser(app, SELLER)
    assert count(admin)["unread"] == SEEDED_UPDATES
    assert count(seller)["unread"] == SEEDED_UPDATES
    ali_goes_out_for_delivery(app)
    assert count(admin)["unread"] == SEEDED_UPDATES + 1
    assert count(seller)["unread"] == SEEDED_UPDATES + 1


def test_P1_other_seller_gets_nothing(app):
    other = browser(app, OTHER_SELLER)
    ali_goes_out_for_delivery(app)
    assert count(other) == {"unread": 0, "latest": 0}
    page = other.get("/notifications").data
    assert ALIS.encode() not in page and b"No rider updates yet." in page


def test_registration_and_assignment_are_not_notifications(app):
    admin = browser(app, ADMIN)
    before = count(admin)
    seller = browser(app, SELLER)
    seller.post("/seller/parcels/new", data={"recipient_name": "Test Recipient G", "recipient_phone": "012-0000007",
                                             "recipient_address": "7 Jalan Contoh, 06010 Sintok, Kedah",
                                             "weight_kg": "1.0"})
    admin.post("/admin/assign", data={"parcel_id": 1, "rider_id": 3})
    assert count(admin) == before


@pytest.mark.parametrize("who", [ALI, SITI], ids=["rider Ali", "rider Siti"])
def test_P1_riders_have_no_notifications(app, who):
    c = browser(app, who)
    assert c.get("/notifications").status_code == 403
    assert c.get("/notifications/count").status_code == 403
    assert c.post("/notifications/read", data={"up_to": 99}).status_code == 403
    assert b"data-bell" not in c.get("/rider/parcels").data


def test_P1_visitors_must_log_in(app):
    c = browser(app)
    assert "/login" in c.get("/notifications").headers["Location"]
    assert c.get("/notifications/count").status_code == 401
    assert "/login" in c.post("/notifications/read").headers["Location"]


def test_P5_blocked_notification_check_is_logged(app, caplog):
    with caplog.at_level("WARNING"):
        browser(app, ALI).get("/notifications/count")
    assert any("Blocked notification check" in m for m in caplog.messages)


# ---------- what a notification shows (P3) ----------

def test_P3_list_shows_no_recipient_details(app):
    ali_goes_out_for_delivery(app)
    for who in (ADMIN, SELLER):
        page = browser(app, who).get("/notifications").data
        assert ALIS.encode() in page and b"Rider Ali" in page and b"Out for Delivery" in page
        for value in PERSONAL:
            assert value not in page


def test_P3_count_check_returns_numbers_only(app):
    ali_goes_out_for_delivery(app)
    r = browser(app, ADMIN).get("/notifications/count")
    assert set(r.get_json()) == {"unread", "latest"}
    assert all(isinstance(v, int) for v in r.get_json().values())
    assert r.headers["Cache-Control"] == "no-store"


def newest_id(client):
    return count(client)["latest"]


def test_tapping_a_notification_opens_each_persons_own_page(app):
    ali_goes_out_for_delivery(app)
    admin, seller = browser(app, ADMIN), browser(app, SELLER)
    n = newest_id(admin)
    assert admin.post(f"/notifications/{n}/open").headers["Location"].endswith("/admin/parcels/3")
    assert seller.post(f"/notifications/{n}/open").headers["Location"].endswith("/seller/parcels/3")


def test_tapping_a_notification_marks_only_that_one_as_read(app):
    ali_goes_out_for_delivery(app)
    admin, seller = browser(app, ADMIN), browser(app, SELLER)
    n = newest_id(admin)
    admin.post(f"/notifications/{n}/open")
    assert count(admin)["unread"] == SEEDED_UPDATES            # the other 3 are still unread
    assert count(seller)["unread"] == SEEDED_UPDATES + 1       # each person reads for themselves
    admin.post(f"/notifications/{n}/open")                     # tapping again (or a double tap) is fine
    assert count(admin)["unread"] == SEEDED_UPDATES
    page = admin.get("/notifications").data.decode()
    assert page.count('class="latest-tag">New') == SEEDED_UPDATES


def test_P1_cannot_open_someone_elses_notification(app):
    ali_goes_out_for_delivery(app)
    n = newest_id(browser(app, ADMIN))
    other = browser(app, OTHER_SELLER)
    assert other.post(f"/notifications/{n}/open").status_code == 404     # another seller's parcel
    assert other.post("/notifications/999999/open").status_code == 404   # doesn't exist: same answer
    assert browser(app, ADMIN).post("/notifications/1/open").status_code == 404   # a registration row
    assert browser(app, ALI).post(f"/notifications/{n}/open").status_code == 403


def test_P5_blocked_notification_open_is_logged(app, caplog):
    with caplog.at_level("WARNING"):
        browser(app, OTHER_SELLER).post("/notifications/999999/open")
    assert any("Blocked notification open" in m for m in caplog.messages)


def test_opening_a_notification_is_post_only(app):
    admin = browser(app, ADMIN)
    n = newest_id(admin)
    assert admin.get(f"/notifications/{n}/open").status_code == 405
    assert count(admin)["unread"] == SEEDED_UPDATES


def test_opening_a_notification_needs_csrf_token(app):
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        c = app.test_client()
        token = c.get("/login").data.decode().split('name="csrf_token" value="')[1].split('"')[0]
        c.post("/login", data={"email": ADMIN[0], "password": ADMIN[1], "csrf_token": token})
        assert c.post(f"/notifications/{newest_id(c)}/open").status_code == 400
        assert count(c)["unread"] == SEEDED_UPDATES
    finally:
        app.config["WTF_CSRF_ENABLED"] = False


def test_list_uses_forms_not_links_to_mark_read(app):
    page = browser(app, ADMIN).get("/notifications").data.decode()
    assert page.count('/open"') == SEEDED_UPDATES
    assert page.count('name="csrf_token"') >= SEEDED_UPDATES


def test_newest_first(app):
    ali_goes_out_for_delivery(app)
    page = browser(app, ADMIN).get("/notifications").data
    assert page.index(ALIS.encode()) < page.index(b"RX-DEMOH2Y6RF")


# ---------- read / unread ----------

def test_opening_the_list_does_not_mark_as_read(app):
    admin = browser(app, ADMIN)
    admin.get("/notifications")
    assert count(admin)["unread"] == SEEDED_UPDATES


def test_mark_all_as_read(app):
    admin, seller = browser(app, ADMIN), browser(app, SELLER)
    latest = count(admin)["latest"]
    r = admin.post("/notifications/read", data={"up_to": latest})
    assert r.status_code == 302
    assert count(admin)["unread"] == 0
    assert count(seller)["unread"] == SEEDED_UPDATES        # each person has their own read marker
    ali_goes_out_for_delivery(app)
    assert count(admin)["unread"] == 1


def test_updates_arriving_after_the_page_was_opened_stay_unread(app):
    admin = browser(app, ADMIN)
    seen = count(admin)["latest"]
    ali_goes_out_for_delivery(app)                          # arrives while the page is open
    admin.post("/notifications/read", data={"up_to": seen})
    assert count(admin)["unread"] == 1


@pytest.mark.parametrize("up_to", ["999999", "-5", "abc", ""])
def test_mark_read_ignores_odd_values(app, up_to):
    seller = browser(app, OTHER_SELLER)
    seller.post("/notifications/read", data={"up_to": up_to})
    from app.models import NotificationRead
    with app.app_context():
        assert NotificationRead.query.count() == 0           # nothing they can't see is marked
    admin = browser(app, ADMIN)
    admin.post("/notifications/read", data={"up_to": up_to})
    assert count(admin)["unread"] == (0 if up_to == "999999" else SEEDED_UPDATES)


def test_mark_read_needs_csrf_token(app):
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        c = app.test_client()
        page = c.get("/login").data.decode()
        token = page.split('name="csrf_token" value="')[1].split('"')[0]
        c.post("/login", data={"email": ADMIN[0], "password": ADMIN[1], "csrf_token": token})
        assert c.post("/notifications/read", data={"up_to": 99}).status_code == 400
        assert count(c)["unread"] == SEEDED_UPDATES
    finally:
        app.config["WTF_CSRF_ENABLED"] = False


def test_mark_read_is_post_only(app):
    assert browser(app, ADMIN).get("/notifications/read").status_code == 405


# ---------- bell and live refresh ----------

def test_bell_shows_unread_count(app):
    c = browser(app, ADMIN)
    page = c.get("/", follow_redirects=True).data.decode()
    assert "data-bell" in page and f"Notifications, {SEEDED_UPDATES} unread" in page


@pytest.mark.parametrize("who,url,live", [
    (ADMIN, "/admin/parcels", True), (ADMIN, "/admin/parcels/3", True), (SELLER, "/seller/parcels", True),
    (SELLER, "/seller/parcels/3", True), (SELLER, "/seller/parcels/new", False), (ADMIN, "/account/password", False),
])
def test_live_refresh_only_on_view_pages(app, who, url, live):
    page = browser(app, who).get(url).data
    assert (b"data-live-refresh" in page) is live


def test_P1_background_check_does_not_renew_login(app):
    """The 15-second check must not keep an idle person logged in forever."""
    c = browser(app, ADMIN)
    r = c.get("/notifications/count")
    assert r.status_code == 200
    assert "Set-Cookie" not in r.headers
    assert "Set-Cookie" in c.get("/admin/parcels").headers   # normal pages still renew it


# ---------- "not assigned to you" note ----------

@pytest.mark.parametrize("who", [SITI, OTHER_SELLER], ids=["other rider", "other seller"])
def test_not_assigned_note_for_logged_in_people(app, who):
    r = browser(app, who).get("/p/" + ALIS, follow_redirects=True)
    assert b"isn&#39;t assigned to you" in r.data or b"isn't assigned to you" in r.data
    for value in PERSONAL:
        assert value not in r.data


def test_no_note_for_visitors_or_unknown_numbers(app):
    assert b"assigned to you" not in browser(app).get("/p/" + ALIS, follow_redirects=True).data
    assert b"assigned to you" not in browser(app, SITI).get("/p/RX-ZZZZZZZZZZ", follow_redirects=True).data


# ---------- scan with camera ----------

def qr_photo(text, scale=10, angle=0):
    import segno
    from PIL import Image
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="png", scale=scale, border=4)
    image = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    # Put the code on a grey "table" and tilt it a little, like a real photo
    photo = Image.new("RGB", (image.width + 300, image.height + 300), (150, 150, 140))
    photo.paste(image.rotate(angle, expand=True, fillcolor=(150, 150, 140)), (120, 140))
    out = io.BytesIO()
    photo.save(out, "JPEG", quality=85)
    return out.getvalue()


def barcode_photo(text):
    import barcode
    from barcode.writer import ImageWriter
    out = io.BytesIO()
    barcode.get("code128", text, writer=ImageWriter()).write(out, options={"write_text": False, "format": "JPEG"})
    return out.getvalue()


def scan(client, data, name="scan.jpg"):
    return client.post("/scan/photo", data={"photo": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


def test_scan_photo_of_qr_opens_own_parcel(app):
    r = scan(browser(app, ALI), qr_photo("http://localhost/p/" + ALIS, angle=8))
    assert r.status_code == 302 and r.headers["Location"].endswith("/rider/parcels/3")


def test_scan_photo_of_barcode_opens_own_parcel(app):
    r = scan(browser(app, ADMIN), barcode_photo(SITIS))
    assert r.headers["Location"].endswith("/admin/parcels/4")


def test_P1_scan_photo_of_another_riders_parcel_gets_the_same_message(app):
    r = scan(browser(app, ALI), barcode_photo(SITIS))
    assert r.headers["Location"].endswith("/rider/parcels")
    page = browser(app, ALI)
    r = scan(page, qr_photo("http://localhost/p/" + SITIS))
    assert b"None of your deliveries has that tracking number." in page.get("/rider/parcels").data


def test_scan_never_follows_a_foreign_web_address(app):
    """A fake sticker with a look-alike site must not be opened (quishing / open redirect)."""
    c = browser(app, ALI)
    r = scan(c, qr_photo("https://parceltrack-login.example.com/p/" + ALIS))
    assert r.headers["Location"].endswith("/rider/parcels")
    assert "example.com" not in r.headers["Location"]
    assert b"not from this site" in c.get("/rider/parcels").data


@pytest.mark.parametrize("text", ["hello", "http://localhost/admin/parcels", "http://localhost/p/../admin",
                                  "javascript:alert(1)", "RX-DEMO9HN3QX<script>"])
def test_scan_ignores_codes_that_are_not_labels(app, text):
    c = browser(app, ALI)
    r = scan(c, qr_photo(text))
    assert r.headers["Location"].endswith("/rider/parcels")
    assert b"isn&#39;t a ParcelTrack label" in c.get("/rider/parcels").data


def test_scan_photo_without_a_code(app):
    c = browser(app, ALI)
    r = scan(c, png(), "blank.png")
    assert r.headers["Location"].endswith("/rider/parcels")
    assert b"Couldn&#39;t read a code" in c.get("/rider/parcels").data


@pytest.mark.parametrize("data,name", [(b"<?php system($_GET['c']); ?>", "shell.php.jpg"), (b"", "empty.jpg"),
                                       (b"GIF89a" + b"\0" * 50, "x.gif")])
def test_scan_rejects_files_that_are_not_photos(app, data, name):
    c = browser(app, ALI)
    r = scan(c, data, name)
    assert r.headers["Location"].endswith("/rider/parcels")
    assert b"Please take a JPG or PNG photo" in c.get("/rider/parcels").data


def test_scan_photo_over_5mb_is_refused(app):
    assert scan(browser(app, ALI), b"x" * (5 * 1024 * 1024 + 10)).status_code == 413


def test_scan_photo_is_never_saved(app):
    before = set(os.listdir(app.config["UPLOAD_FOLDER"]))
    scan(browser(app, ALI), qr_photo("http://localhost/p/" + ALIS))
    assert set(os.listdir(app.config["UPLOAD_FOLDER"])) == before


def test_scan_photo_never_changes_a_status(app):
    from app.models import Parcel
    scan(browser(app, ALI), qr_photo("http://localhost/p/" + ALIS))
    with app.app_context():
        assert Parcel.query.filter_by(tracking_no=ALIS).first().status == "Assigned"


def test_P1_scan_photo_for_riders_and_admin_only(app):
    assert scan(browser(app, SELLER), barcode_photo(ALIS)).status_code == 403
    assert "/login" in scan(browser(app), barcode_photo(ALIS)).headers["Location"]


def test_scan_photo_needs_csrf_token(app):
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        c = app.test_client()
        token = c.get("/login").data.decode().split('name="csrf_token" value="')[1].split('"')[0]
        c.post("/login", data={"email": ALI[0], "password": ALI[1], "csrf_token": token})
        assert scan(c, barcode_photo(ALIS)).status_code == 400
    finally:
        app.config["WTF_CSRF_ENABLED"] = False


def test_camera_button_on_scan_boxes(app):
    page = browser(app, ALI).get("/rider/parcels").data
    assert b'action="/scan/photo"' in page and b'capture="environment"' in page
    assert b'enctype="multipart/form-data"' in page
