// Horoscope chat: talks only to this site (/horoskop/*), which forwards to the astrolog service.
(function () {
  "use strict";
  var root = document.querySelector("[data-horo]");
  if (!root) return;
  var csrf = root.getAttribute("data-csrf");
  var consent = root.querySelector("[data-horo-consent]");
  var chat = root.querySelector("[data-horo-chat]");
  var log = root.querySelector("[data-horo-log]");
  var form = root.querySelector("[data-horo-form]");
  var input = root.querySelector("[data-horo-text]");
  var busyEl = root.querySelector("[data-horo-busy]");
  var errEl = root.querySelector("[data-horo-error]");
  var lastId = 0, timer = null, waiting = false, mine = [];
  var KEY = "felix-horoskop-mine";

  try { mine = JSON.parse(localStorage.getItem(KEY) || "[]"); } catch (e) { mine = []; }

  function post(url, body) {
    return fetch(url, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF": csrf }, body: JSON.stringify(body) });
  }
  function showError(text) { errEl.textContent = text || ""; errEl.hidden = !text; }
  function linkify(li, text) {
    // Text is inserted as text nodes; only https links become anchors.
    text.split(/(https:\/\/[^\s<>"]+)/g).forEach(function (part) {
      if (/^https:\/\//.test(part)) {
        var a = document.createElement("a");
        a.href = part; a.textContent = /^https:\/\/checkout\.stripe\.com\//.test(part) ? "💳 checkout.stripe.com →" : part;
        a.rel = "noopener"; li.appendChild(a);
      } else if (part) { li.appendChild(document.createTextNode(part)); }
    });
  }
  function add(kind, text, id) {
    var li = document.createElement("li");
    li.className = "horo-msg " + (kind === "me" ? "me" : "bot");
    if (kind === "document") {
      if (text) { linkify(li, text); li.appendChild(document.createElement("br")); }
      var a = document.createElement("a");
      a.className = "button primary"; a.href = "/horoskop/datei/" + id; a.textContent = "⬇ PDF";
      li.appendChild(a);
    } else { linkify(li, text); }
    log.appendChild(li);
    li.scrollIntoView({ block: "nearest" });
  }
  function flushMine(upTo) {
    mine.forEach(function (m) { if (!m.shown && m.after <= upTo) { add("me", m.text); m.shown = true; } });
  }
  function schedule(ms) { clearTimeout(timer); timer = setTimeout(poll, ms); }
  function poll() {
    if (document.hidden) { schedule(4000); return; }
    fetch("/horoskop/nachrichten?after=" + lastId, { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
      .then(function (data) {
        showError("");
        data.messages.forEach(function (m) {
          flushMine(m.id - 1);
          add(m.kind, m.text, m.id);
          lastId = Math.max(lastId, m.id);
        });
        flushMine(lastId);
        if (data.messages.length) waiting = false;
        busyEl.hidden = !(data.busy || waiting);
        schedule(data.busy || waiting ? 2000 : 6000);
      })
      .catch(function () { schedule(10000); });
  }
  function start() {
    consent.hidden = true; chat.hidden = false;
    mine.forEach(function (m) { m.shown = false; });
    poll();
  }

  consent.addEventListener("submit", function (ev) {
    ev.preventDefault();
    post("/horoskop/start", { zustimmung: root.querySelector("[data-horo-agree]").checked,
                              widerruf: root.querySelector("[data-horo-widerruf]").checked })
      .then(function (r) { if (!r.ok) throw new Error(); start(); input.focus(); })
      .catch(function () { showError("Das hat nicht geklappt. Bitte die Seite neu laden."); });
  });

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    post("/horoskop/nachricht", { text: text }).then(function (r) {
      if (!r.ok) return r.json().then(function (d) { throw new Error(d.detail || ""); }, function () { throw new Error(""); });
      var m = { after: lastId, text: text, shown: true };
      mine.push(m); mine = mine.slice(-100);
      try { localStorage.setItem(KEY, JSON.stringify(mine.map(function (x) { return { after: x.after, text: x.text }; }))); } catch (e) {}
      add("me", text); input.value = ""; waiting = true; busyEl.hidden = false; showError(""); schedule(1500);
    }).catch(function (e) { showError(e.message || "Senden fehlgeschlagen. Bitte noch einmal."); });
  });
  input.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); form.requestSubmit(); }
  });

  if (root.getAttribute("data-started") === "1") start();
})();
