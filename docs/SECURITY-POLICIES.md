# How ParcelTrack Lite meets the RapidExpress security policies

RapidExpress set five organisational security policies for ParcelTrack Lite (case study, section 9).
This page shows, for each policy, **what the rule is, how the system enforces it, where in the code,
and which tests prove it**. Test IDs (M1-xx, M2-xx, M3-xx, P3-xx) refer to
[`security-test-cases.md`](security-test-cases.md); all 161 automated tests run on every push
(GitHub Actions, "Security tests" badge in the README).

Some parts of a policy are rules for **people** (for example "report a breach within 1 hour"). Software
cannot force those, so they are marked **Organisational** below, with the system feature that supports them.

## Overview

| Policy | Module 1 · Aqil (Login and users) | Module 2 · Syabil (Parcels and tracking) | Module 3 · Aizat (Delivery and dashboard) | Group (shared) |
|---|---|---|---|---|
| **P1** Access control | Roles, disabled riders, session checks | Sellers see only their own parcels | Riders see only their own parcels; Admin-only pages; protected photos | `role_required` in `app/security.py` |
| **P2** Passwords | Argon2 hashing, 10+ characters, lockout | – | – | – |
| **P3** Personal data | – | Public tracking hides recipient data | Dashboard shows counts only; photos protected | Nightly anonymisation after 12 months |
| **P4** Secure development | Generic login error | Generic validation messages | Generic upload and status messages | `.env` secrets, fake data, error pages, security headers |
| **P5** Logging | Logins, failures, lockouts, logouts | – | Every status change, blocked attempts | Log file, no passwords or addresses |

---

## P1: Access Control

> Access is granted on a least-privilege, need-to-know basis. Accounts must not be shared, and users
> must not access parcels they are not responsible for. Rider accounts are disabled on the day a rider leaves.

| What the policy asks | How the system meets it | Where | Proof |
|---|---|---|---|
| Least privilege | Four roles with only the pages they need: the public can only track; Sellers register and view their own parcels; Riders update their own deliveries; only the Admin assigns riders and sees all parcels. Checked **on the server for every request** by `role_required`, not by hiding menu items. | `app/security.py`, every route | M1-05, M3-13, M3-14 |
| No access to other people's parcels | A Seller's parcel query always includes `seller_id = current user`. A Rider's parcel must have `assigned_rider_id = current user` (`own_parcel_or_403`). Changing the ID in the URL gives **403**, and a non-existent ID gives the same 403, so IDs can't be guessed. | `app/parcels/routes.py`, `app/delivery/routes.py` | M2-04, M3-11, M3-12 |
| Need-to-know for photos | A delivery photo (it can show a face or front door) opens only for the rider who delivered it, the Admin and the seller who sent it, through `/photos/<id>`. Files are stored outside the public folder. | `can_view_photo` in `app/delivery/routes.py` | M3-07, M3-19, M3-20 |
| Need-to-know on the dashboard | The Admin dashboard and parcel list show counts and tracking numbers only. Recipient details appear only when the Admin opens one parcel. | `app/templates/delivery/` | M3-22 |
| Rider disabled the day they leave | The Admin can disable a rider in **Manage riders**. A disabled rider cannot log in, and is logged out at once on their next click, because every request re-checks the account. | `app/auth/routes.py`, `load_user` in `app/__init__.py` | M1-06 |
| Sessions can't be reused | Sessions expire after 30 minutes. After logout, a copied session cookie is refused, because the server checks the login event that created it. Cookies are `HttpOnly`, `SameSite=Lax` and, on the server, `Secure`. | `app/__init__.py` | M1-07 |
| Forms can't be sent from other sites | Every form carries a CSRF token; a form without one is refused (400). | Flask-WTF, all templates | M3-17 |
| Accounts must not be shared | **Organisational.** Each person gets their own account and role; the login log records who did what, so sharing would be visible. | `login_events` table | – |

**Show in the demo:** as Rider Ali, change the URL to `/rider/parcels/4` (Siti's parcel) and get **403**.

---

## P2: Password and Authentication

> Passwords must be at least 10 characters and unique to ParcelTrack Lite. Suspected account
> compromise must be reported immediately.

| What the policy asks | How the system meets it | Where | Proof |
|---|---|---|---|
| At least 10 characters | Enforced on the server at registration, password change and when the Admin sets a temporary password. | `MIN_PASSWORD_LENGTH = 10` in `app/auth/routes.py` | M1-02 |
| Stored safely | Passwords are hashed with **Argon2** (a slow, salted algorithm designed for passwords); the real password is never stored. | `app/auth/passwords.py` | `test_SR1_1_password_is_hashed` |
| Resist guessing | After **5** wrong passwords the account is locked for **15 minutes**, even if the next password is right. The error is always "Invalid email or password." so attackers can't tell which emails exist. | `MAX_FAILED_LOGINS`, `LOCK_MINUTES` in `app/auth/routes.py` | M1-01, M1-03 |
| Users can change a weak or leaked password | **Change password** page: needs the current password, checks the 10-character rule, starts a fresh session, and signs out sessions on other devices. The change is logged (`password_changed`). | `app/auth/routes.py`, `app/__init__.py` | M1-02, Task 22 |
| Unique to ParcelTrack Lite; report compromise immediately | **Organisational.** Software can't know whether a password is reused elsewhere. The system supports reporting: the user can change their password at once, and the Admin can disable the account (see P5). | – | – |

**Show in the demo:** enter a wrong password 5 times, then the right one: still refused (locked).

---

## P3: Personal Data Protection

> Recipient data is collected only to deliver parcels, in line with the Personal Data Protection Act
> 2010. It must not be copied, exported or shared outside the system, and is deleted or anonymised
> 12 months after delivery.

| What the policy asks | How the system meets it | Where | Proof |
|---|---|---|---|
| Collected only to deliver | The parcel form asks only for what delivery needs: recipient name, phone, address and weight. The footer of the public pages states that recipient details are only used to deliver parcels. | `app/parcels/routes.py`, `base.html` | M2-03 |
| Not shared outside the system | The public tracking page shows **only status, date and time**, never name, phone or address. Tracking numbers are random (`secrets`), so they can't be guessed, and lookups are limited to **20 per minute** per visitor. | `track()` in `app/parcels/routes.py` | M2-05, M2-06, M2-07, `test_SR2_4_public_tracking_hides_personal_data` |
| Not copied or exported | There is **no export or download feature**. The dashboard and parcel list show counts and tracking numbers only. Pages for logged-in users are sent with `Cache-Control: no-store`, so the browser doesn't keep copies. | `app/delivery/`, `app/security_headers.py` | M3-22, `test_logged_in_pages_are_not_cached` |
| Photos protected | Delivery photos are re-saved without hidden location data (EXIF), stored outside the public folder under random names, and shown only to the people in P1. | `app/delivery/uploads.py` | M3-06, M3-07, M3-19 |
| Anonymised 12 months after delivery | A nightly job (cron, 02:15) replaces the recipient's name, phone and address with `[removed]` and deletes the photo, 12 months after a parcel is **Delivered or Failed**. Tracking number, status and history stay, so reports still add up. Run by hand with `--dry-run` to check safely. | `app/maintenance.py`, `docs/DEPLOYMENT.md` section 2 | P3-01 to P3-06 |
| Kept safe from attackers | Covered by P1 (access control) and P4 (injection and XSS protection). | – | M2-01, M2-02, M3-18 |

**Show in the demo:** run `flask --app app anonymise-old-parcels --dry-run --as-of 2028-01-01`, then
without `--dry-run`, and open the parcel as Admin: the recipient now shows `[removed]`.

---

## P4: Secure Development

> Passwords and keys must never be written in source code, and real recipient data must not be used
> for testing. Error messages shown to users must be generic; technical details such as stack traces
> or SQL errors are written to logs only.

| What the policy asks | How the system meets it | Where | Proof |
|---|---|---|---|
| No passwords or keys in code | `SECRET_KEY` and the database password are read from a `.env` file on the server. `.env`, the database, logs and uploads are in `.gitignore`, so they never reach GitHub. `.env.example` shows the format with placeholders only. | `app/__init__.py`, `.gitignore`, `.env.example` | `git log` contains no secrets |
| No real recipient data in tests | All demo and test data is fake: `Test Recipient A`, `012-0000001`, `Jalan Contoh`, `@rapidexpress.test` emails. Test photos are generated in memory. | `app/seed.py`, `tests/` | Every test file |
| Generic error messages | Users only see short messages such as "Invalid email or password.", "That status change isn't allowed for this parcel." or "Please upload a JPG or PNG photo under 5 MB." Styled error pages for 400, 403, 404, 413, 429 and 500 never show technical detail. | `app/__init__.py` error handlers, `error.html` | M1-01, M3-01, M3-09, M3-17 |
| Technical details to logs only | Flask debug mode is always off (`debug=False`), so no stack traces reach users. Technical details go to `parceltrack.log`. | `run.py`, `app/__init__.py` | – |
| Secure coding (case study section 9) | Database access only through the SQLAlchemy ORM (no SQL strings), so SQL injection fails. Jinja escapes all output, so scripts typed into forms are shown as text (XSS). Uploads are checked by real content, not file name. | All modules | M1-01, M2-01, M1-04, M2-02, M3-18, M3-01 to M3-06 |
| Tested with security tools before release | 161 automated tests on every push; Burp Suite tampering and an OWASP ZAP scan of the live site. ZAP's missing-header findings were fixed with security headers (Content-Security-Policy, anti-clickjacking, HSTS, `nosniff`) and the nginx version is hidden. | `.github/workflows/tests.yml`, `app/security_headers.py`, `deploy/` | ZAP-01, Burp section, `tests/test_headers.py` |

**Show in the demo:** upload `shell.php.jpg` as a delivery photo: only the short message appears;
the reason is in the log.

---

## P5: Logging and Incident Response

> Logins, failed logins and status changes are logged, without passwords or full addresses. Any
> suspected breach must be reported to the admin within 1 hour, and the affected accounts locked.

| What the policy asks | How the system meets it | Where | Proof |
|---|---|---|---|
| Logins and failed logins logged | The `login_events` table records `login`, `failed_login`, `failed_login_unknown_email`, `account_locked`, `login_while_locked`, `logout`, `password_changed` and `account_disabled` / `account_enabled`, with user, IP address and time. | `log_event` in `app/auth/routes.py` | M1-03, M1-06, M1-07 |
| Status changes logged | Every assignment and status change is written to `status_history` with **who** and **when**. The Admin sees it on the parcel page and in **Recent activity**. | `record_status_change` in `app/models.py` | M3-23 |
| Blocked attempts logged | Rejected status values, blocked parcel and photo access, rejected uploads, oversized uploads and forms without a CSRF token are written to `parceltrack.log` with user and parcel ID. | `app/delivery/routes.py`, `app/__init__.py` | M3-09, M3-11, M3-17, M3-19 |
| No passwords or full addresses in logs | Logs contain IDs, statuses, event names and times only. Tests check that recipient names, phones and addresses never appear in log messages. | All logging calls | P3-06, `test_P5_blocked_access_is_logged` |
| Affected accounts locked | Automatic: 5 failed logins lock the account for 15 minutes. Manual: the Admin can **disable** any rider account, which logs them out at once on every device. | `app/auth/routes.py` | M1-03, M1-06 |
| Report a suspected breach to the admin within 1 hour | **Organisational.** The logs above give the Admin the evidence to act on a report, and the disable button lets them lock the affected account immediately. | – | – |

**Show in the demo:** after a blocked attempt, show the matching line in `parceltrack.log`, or the
status change in the Admin's parcel history with the rider's name and time.
