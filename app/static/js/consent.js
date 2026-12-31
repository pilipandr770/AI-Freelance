/* Cookie banner + Meta Pixel. The pixel is loaded ONLY after the visitor clicks "Akzeptieren". */
(function () {
  var banner = document.getElementById("cookie-banner");
  if (!banner) return;
  var KEY = "felix-consent-meta";
  var id = banner.getAttribute("data-pixel");
  var loaded = false;

  function load() {
    if (loaded || !/^\d+$/.test(id)) return;
    loaded = true;
    var n = (window.fbq = function () { n.callMethod ? n.callMethod.apply(n, arguments) : n.queue.push(arguments); });
    if (!window._fbq) window._fbq = n;
    n.push = n; n.loaded = true; n.version = "2.0"; n.queue = [];
    var s = document.createElement("script");
    s.async = true;
    s.src = "https://connect.facebook.net/en_US/fbevents.js";
    document.head.appendChild(s);
    n("init", id);
    n("track", "PageView");
    purchase();
  }

  /* Purchase event: only after consent (this runs from load()) and only once per order. */
  function purchase() {
    var el = document.getElementById("fb-purchase");
    if (!el || !window.fbq) return;
    var key = "felix-purchase-" + el.getAttribute("data-order");
    try { if (localStorage.getItem(key)) return; localStorage.setItem(key, "1"); } catch (e) {}
    var value = parseFloat(el.getAttribute("data-value"));
    if (!(value > 0)) return;
    window.fbq("track", "Purchase", { value: value, currency: "EUR", content_name: "Horoskop" },
               { eventID: "horoskop-" + el.getAttribute("data-order") });
  }

  function show() { banner.hidden = false; var b = banner.querySelector("button"); if (b) b.focus(); }
  function decide(v) {
    try { localStorage.setItem(KEY, v); } catch (e) {}
    banner.hidden = true;
    if (v === "yes") { load(); }
    else if (loaded) { location.reload(); } /* withdrawal: stop the already running pixel */
  }

  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  if (saved === "yes") load(); else if (saved !== "no") show();

  banner.addEventListener("click", function (e) {
    var v = e.target.getAttribute && e.target.getAttribute("data-consent");
    if (v) decide(v);
  });
  document.addEventListener("click", function (e) {
    if (e.target.closest && e.target.closest("[data-consent-open]")) { e.preventDefault(); show(); }
  });
})();
