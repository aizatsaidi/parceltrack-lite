/* ParcelTrack Lite: small interface helpers. The only network call is the notification
   check (Task 26), which asks our own server for two numbers. */
(function () {
  "use strict";
  var root = document.documentElement;
  root.classList.add("js");

  // Light / dark mode switch, remembered in this browser only.
  document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("pt-theme", next); } catch (e) {}
    });
  });

  // Sidebar drawer on phones.
  var app = document.querySelector("[data-app]");
  if (app) {
    var openBtn = document.querySelector("[data-nav-open]");
    var close = function () { app.classList.remove("nav-open"); if (openBtn) openBtn.setAttribute("aria-expanded", "false"); };
    if (openBtn) openBtn.addEventListener("click", function () { app.classList.add("nav-open"); openBtn.setAttribute("aria-expanded", "true"); });
    document.querySelectorAll("[data-nav-close]").forEach(function (el) { el.addEventListener("click", close); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
  }

  // Greeting and date in the top bar, using the viewer's own clock.
  var g = document.querySelector("[data-greeting]");
  if (g) {
    var h = new Date().getHours();
    var part = h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
    g.textContent = part + ", " + (g.getAttribute("data-name") || "");
  }
  var d = document.querySelector("[data-today]");
  if (d) d.textContent = new Date().toLocaleDateString("en-MY", { weekday: "long", day: "numeric", month: "long", year: "numeric" });

  // "Print label" button on the parcel label page (Task 25).
  document.querySelectorAll("[data-print]").forEach(function (btn) {
    btn.addEventListener("click", function () { window.print(); });
  });

  // Show / hide button on every password box. Added here (not inline in the
  // templates) so it works with the Content-Security-Policy. Before any form is
  // sent, passwords are switched back to hidden, so the browser never stores
  // them as plain text in its form history.
  var EYE = '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.06 12.35a1 1 0 0 1 0-.7 10.75 10.75 0 0 1 19.88 0 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-19.88 0"/><circle cx="12" cy="12" r="3"/></svg>';
  var EYE_OFF = '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.73 5.08a10.74 10.74 0 0 1 11.2 6.57 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-1.44 2.49"/><path d="M14.08 14.16a3 3 0 0 1-4.24-4.24"/><path d="M17.48 17.5a10.75 10.75 0 0 1-15.42-5.15 1 1 0 0 1 0-.7 10.75 10.75 0 0 1 4.45-5.14"/><path d="m2 2 20 20"/></svg>';
  document.querySelectorAll('input[type="password"]').forEach(function (input) {
    var wrap = document.createElement("span");
    wrap.className = "pw-field";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pw-toggle";
    if (input.id) btn.setAttribute("aria-controls", input.id);
    var show = function (visible) {
      input.type = visible ? "text" : "password";
      btn.innerHTML = visible ? EYE_OFF : EYE;
      btn.setAttribute("aria-label", visible ? "Hide password" : "Show password");
      btn.setAttribute("aria-pressed", visible ? "true" : "false");
      btn.title = visible ? "Hide password" : "Show password";
    };
    show(false);
    btn.addEventListener("click", function () { show(input.type === "password"); });
    wrap.appendChild(btn);
    input.setAttribute("data-password", "");
    if (input.form && !input.form.hasAttribute("data-hide-passwords")) {
      input.form.setAttribute("data-hide-passwords", "");
      input.form.addEventListener("submit", function (e) {
        e.target.querySelectorAll("[data-password]").forEach(function (el) { el.type = "password"; });
      });
    }
  });
  // Task 26: notification bell for the Admin and sellers. Every 15 seconds we ask
  // /notifications/count for two numbers: how many unread rider updates, and the newest
  // update id. This check does not renew the login, so the 30-minute idle logout still works.
  var bell = document.querySelector("[data-bell]");
  if (bell) {
    var badge = bell.querySelector("[data-bell-count]");
    var pageLatest = parseInt(bell.getAttribute("data-latest"), 10) || 0;
    var live = document.querySelector("[data-live-refresh]");
    var lastUnread = badge && !badge.hidden ? parseInt(badge.textContent, 10) || 0 : 0;
    var editing = false;   // someone has started filling in a form: never reload under them
    document.addEventListener("input", function (e) { if (e.target.form) editing = true; });
    document.addEventListener("change", function (e) { if (e.target.form) editing = true; });
    var timer = null;

    var show = function (unread) {
      badge.textContent = unread > 99 ? "99+" : String(unread);
      badge.hidden = unread === 0;
      bell.setAttribute("aria-label", "Notifications, " + unread + " unread");
      if (unread > lastUnread) {
        bell.classList.remove("bell-ring");
        void bell.offsetWidth;            // restart the animation
        bell.classList.add("bell-ring");
      }
      lastUnread = unread;
    };

    var check = function () {
      if (document.hidden) return;        // no checks while the tab is in the background
      fetch(bell.getAttribute("data-count-url"), { credentials: "same-origin", cache: "no-store",
                                                   headers: { "Accept": "application/json" } })
        .then(function (r) {
          if (!r.ok) { clearInterval(timer); return null; }   // logged out or not allowed: stop
          return r.json();
        })
        .then(function (data) {
          if (!data) return;
          show(data.unread);
          var typing = document.activeElement && document.activeElement.form;
          if (live && data.latest > pageLatest && !editing && !typing) {
            location.reload();             // a rider changed something on this page's data
          }
        })
        .catch(function () { /* offline for a moment: try again next time */ });
    };
    timer = setInterval(check, 15000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) check(); });
  }

  // Task 26: "Scan with camera". As soon as a photo is taken, shrink it (phone photos can be
  // over the 5 MB limit) and send the form. The server reads the code; the photo isn't saved.
  document.querySelectorAll("[data-scan-camera]").forEach(function (form) {
    var input = form.querySelector('input[type="file"]');
    var busy = form.querySelector("[data-scan-busy]");
    var send = function () {
      if (busy) busy.hidden = false;
      form.submit();
    };
    input.addEventListener("change", function () {
      var file = input.files && input.files[0];
      if (!file) return;
      if (!window.DataTransfer || !window.URL || !/^image\//.test(file.type)) { send(); return; }
      var img = new Image();
      var url = URL.createObjectURL(file);
      img.onload = function () {
        var scale = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
        var canvas = document.createElement("canvas");
        canvas.width = Math.round(img.naturalWidth * scale);
        canvas.height = Math.round(img.naturalHeight * scale);
        canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
        URL.revokeObjectURL(url);
        canvas.toBlob(function (blob) {
          try {
            var dt = new DataTransfer();
            dt.items.add(new File([blob], "scan.jpg", { type: "image/jpeg" }));
            input.files = dt.files;
          } catch (e) { /* older browser: send the original photo */ }
          send();
        }, "image/jpeg", 0.88);
      };
      img.onerror = function () { URL.revokeObjectURL(url); send(); };
      img.src = url;
    });
  });
})();
