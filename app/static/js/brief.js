// Assistant on /entwickler: the conversation lives only in this page; the answers fill in the form next to it.
(() => {
  const box = document.querySelector("[data-assistant]");
  const brief = document.querySelector("[data-brief]");
  if (!box || !brief) return;
  box.hidden = false; // without JavaScript the form is there alone
  const log = box.querySelector("[data-log]"), form = box.querySelector("[data-chat]");
  const input = form.querySelector("textarea"), button = form.querySelector("button");
  const state = box.querySelector("[data-state]");
  const messages = [];
  const SKIP = ["csrf", "website_hp", "name", "email", "company", "phone"];
  let busy = false;

  const show = (text, who) => {
    const p = document.createElement("p");
    p.className = `msg ${who}`;
    p.textContent = text;
    log.append(p);
    // a long answer is read from its beginning
    log.scrollTop = who === "felix" ? p.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop - 12 : log.scrollHeight;
    return p;
  };

  const values = () => {
    const out = {};
    for (const [k, v] of new FormData(brief)) if (!SKIP.includes(k) && String(v).trim()) out[k] = v;
    return out;
  };

  const fill = (fields) => {
    let n = 0;
    for (const [k, v] of Object.entries(fields)) {
      const el = SKIP.includes(k) ? null : brief.elements[k];
      if (!el || el.value === v) continue;
      el.value = v;
      el.classList.remove("filled");
      void el.offsetWidth; // restart the highlight
      el.classList.add("filled");
      n += 1;
    }
    return n;
  };

  const send = async () => {
    const text = input.value.trim();
    if (busy || !text) return;
    busy = button.disabled = true;
    messages.push({ role: "user", text });
    const mine = show(text, "you");
    input.value = "";
    state.textContent = "Felix schreibt …";
    const before = values();
    try {
      const r = await fetch("/entwickler/assistent", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ csrf: box.dataset.csrf, messages: messages.slice(-24), brief: before }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !data.reply) {
        throw new Error(data.error || (r.status === 400
          ? "Die Seite war zu lange offen. Bitte Ihre Texte kopieren und die Seite neu laden."
          : "Das hat gerade nicht geklappt. Bitte noch einmal senden."));
      }
      messages.push({ role: "felix", text: data.reply });
      show(data.reply, "felix");
      // typed into the form while Felix was writing? Then what the person typed wins.
      const now = values(), fields = { ...data.brief };
      for (const k of Object.keys(fields)) if ((now[k] || "") !== (before[k] || "")) delete fields[k];
      const n = fill(fields);
      state.textContent = n ? (n === 1 ? "1 Feld im Formular ergänzt." : `${n} Felder im Formular ergänzt.`) : "";
      if (data.done && !box.querySelector("[data-go]")) {
        const go = document.createElement("button");
        go.type = "button"; go.dataset.go = ""; go.textContent = "Formular prüfen";
        go.addEventListener("click", () => {
          brief.scrollIntoView({ block: "start" });
          brief.elements.ziel.focus({ preventScroll: true });
        });
        form.after(go);
      }
    } catch (e) {
      messages.pop(); // not answered: the person can send it again
      mine.remove();
      input.value = input.value || text;
      state.textContent = e instanceof TypeError ? "Keine Verbindung. Bitte noch einmal senden." : e.message;
    }
    busy = button.disabled = false;
    input.focus({ preventScroll: true });
  };

  form.addEventListener("submit", (e) => { e.preventDefault(); send(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
})();
