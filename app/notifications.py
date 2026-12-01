"""
Task 26 - Notifications for rider updates  (owner: Aizat)

When a rider marks a parcel Out for Delivery, Delivered or Failed, the Admin and the
seller who sent the parcel see a bell with the number of unread updates.

Where the notifications come from:
  Nothing new is stored. Every rider update is already written to status_history
  (the audit log, P5). A notification is simply a status_history row with one of the
  three rider statuses. The only new table, notification_reads, remembers which of
  those rows each person has read.

Security design:
  - P1 need-to-know: the Admin sees every parcel; a seller only sees updates for
    parcels they registered (filtered in the database query, not in the page).
    Riders and visitors have no notifications (403 / log in).
  - P3: a notification shows the tracking number, the new status, the rider's name
    and the time. Never the recipient's name, phone or address.
  - Opening the list never changes anything. Tapping one notification marks it as read
    and opens the parcel; that tap is a small form (POST with the CSRF token), like every
    other change in the app, so a link alone can never change data. "Mark all as read"
    works the same way. The parcel page it opens is chosen by the server (no open redirect),
    and a notification the person isn't allowed to see gives 404 (P1).
  - The bell is updated by a small background check every 15 seconds
    (GET /notifications/count). That check must not keep someone logged in forever,
    so it does NOT renew the login cookie: the 30-minute idle logout (P1) still
    happens if the person stops using the site.
"""
from flask import (Blueprint, abort, current_app, g, jsonify, redirect, render_template, request,
                   url_for)
from flask.sessions import SecureCookieSessionInterface
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from . import db
from .models import NotificationRead, Parcel, StatusHistory, User
from .security import role_required

notifications_bp = Blueprint("notifications", __name__)

RIDER_UPDATES = ("Out for Delivery", "Delivered", "Failed")
WHO_GETS_NOTIFICATIONS = ("admin", "seller")
LIST_LIMIT = 50


# ---------- the background check must not renew the login cookie ----------

class IdleSafeSessionInterface(SecureCookieSessionInterface):
    """Normal Flask cookie sessions, except requests marked as background checks
    never send a fresh cookie, so they can't stop the idle timeout."""

    def should_set_cookie(self, app, session):
        if g.get("background_check"):
            return False
        return super().should_set_cookie(app, session)


# ---------- queries ----------

def visible_updates(user):
    """Rider updates this user may see (P1). Admin: all parcels. Seller: own parcels."""
    query = StatusHistory.query.filter(StatusHistory.new_status.in_(RIDER_UPDATES))
    if user.role == "seller":
        query = query.join(Parcel, Parcel.id == StatusHistory.parcel_id).filter(
            Parcel.seller_id == user.id)
    elif user.role != "admin":
        query = query.filter(db.false())
    return query


def read_ids(user):
    """Subquery: ids of the updates this person has already read."""
    return db.session.query(NotificationRead.history_id).filter(NotificationRead.user_id == user.id)


def unread_updates(user):
    return visible_updates(user).filter(~StatusHistory.id.in_(read_ids(user)))


def summary(user):
    """Unread count and the newest update id (the page uses it to know when to refresh)."""
    latest = visible_updates(user).with_entities(func.max(StatusHistory.id)).scalar() or 0
    return {"unread": unread_updates(user).count(), "latest": latest}


def own_link(user, parcel):
    if user.role == "admin":
        return url_for("delivery.admin_parcel_detail", parcel_id=parcel.id)
    return url_for("parcels.parcel_detail", parcel_id=parcel.id)


def init_notifications(app):
    app.session_interface = IdleSafeSessionInterface()
    app.register_blueprint(notifications_bp)

    @app.context_processor
    def bell():
        # Only for the people who get notifications; one small query per page.
        if current_user.is_authenticated and current_user.role in WHO_GETS_NOTIFICATIONS:
            return {"notif": summary(current_user)}
        return {"notif": None}


# ---------- pages ----------

@notifications_bp.route("/notifications")
@role_required(*WHO_GETS_NOTIFICATIONS)
def notification_list():
    """Newest first. Opening this page does not mark anything as read."""
    rows = (visible_updates(current_user)
            .join(User, User.id == StatusHistory.changed_by)
            .with_entities(StatusHistory, User.name)
            .order_by(StatusHistory.id.desc())
            .limit(LIST_LIMIT).all())
    already_read = {i for (i,) in read_ids(current_user).filter(
        NotificationRead.history_id.in_([entry.id for entry, _ in rows]))}
    items = [{"id": entry.id, "tracking_no": entry.parcel.tracking_no, "status": entry.new_status,
              "rider": rider_name, "when": entry.changed_at, "unread": entry.id not in already_read}
             for entry, rider_name in rows]
    newest = items[0]["id"] if items else 0
    return render_template("notifications.html", items=items, newest=newest,
                           unread=unread_updates(current_user).count())


def _mark(user, history_ids):
    for history_id in history_ids:
        db.session.add(NotificationRead(user_id=user.id, history_id=history_id))
    try:
        db.session.commit()
    except IntegrityError:          # already marked (e.g. a double tap): nothing to do
        db.session.rollback()


@notifications_bp.route("/notifications/<int:history_id>/open", methods=["POST"])
@role_required(*WHO_GETS_NOTIFICATIONS)
def open_notification(history_id):
    """Tapping a notification: mark that one as read, then open the parcel."""
    entry = visible_updates(current_user).filter(StatusHistory.id == history_id).first()
    if entry is None:
        # Not a rider update, or another seller's parcel: same answer as "doesn't exist" (P1)
        current_app.logger.warning("Blocked notification open: user %s (%s) tried update %s",
                                   current_user.id, current_user.role, history_id)
        abort(404)
    if db.session.get(NotificationRead, (current_user.id, entry.id)) is None:
        _mark(current_user, [entry.id])
    return redirect(own_link(current_user, entry.parcel))


@notifications_bp.route("/notifications/read", methods=["POST"])
@role_required(*WHO_GETS_NOTIFICATIONS)
def mark_read():
    """Mark all as read, up to the newest update the person actually saw on the page.
    Updates that arrive while the page is open stay unread."""
    try:
        up_to = int(request.form.get("up_to", 0))
    except ValueError:
        up_to = 0
    ids = [i for (i,) in unread_updates(current_user)
           .filter(StatusHistory.id <= up_to).with_entities(StatusHistory.id)]
    _mark(current_user, ids)
    return redirect(url_for("notifications.notification_list"))


@notifications_bp.route("/notifications/count")
def unread_count():
    """Background check used by the bell. Numbers only: no tracking numbers, no names."""
    g.background_check = True
    if not current_user.is_authenticated:
        return jsonify(error="login"), 401
    if current_user.role not in WHO_GETS_NOTIFICATIONS:
        current_app.logger.warning("Blocked notification check: user %s (%s)",
                                   current_user.id, current_user.role)
        return jsonify(error="forbidden"), 403
    response = jsonify(summary(current_user))
    response.headers["Cache-Control"] = "no-store"
    return response
