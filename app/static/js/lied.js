// Shows the questions of the chosen occasion only. Without JavaScript all questions stay visible (the server reads
// only the chosen occasion's fields).
(function () {
  var select = document.getElementById("occasion");
  if (!select) return;
  function apply() {
    document.querySelectorAll("fieldset[data-occasion]").forEach(function (box) {
      var on = box.getAttribute("data-occasion") === select.value;
      box.hidden = !on;
      box.querySelectorAll("input, textarea").forEach(function (el) {
        el.disabled = !on;
        if (el.hasAttribute("data-required")) el.required = on;
      });
    });
  }
  function video() {
    var on = document.querySelector('input[name="package"][value="video"]');
    document.querySelectorAll("[data-video]").forEach(function (box) {
      box.hidden = !(on && on.checked);
    });
  }
  document.querySelectorAll('input[name="package"]').forEach(function (r) { r.addEventListener("change", video); });
  function hero() {
    var on = document.querySelector('input[name="singer"][value="hero"]');
    document.querySelectorAll("[data-hero]").forEach(function (box) { box.hidden = !(on && on.checked); });
  }
  document.querySelectorAll('input[name="singer"]').forEach(function (r) { r.addEventListener("change", hero); });
  video();
  hero();
  select.addEventListener("change", apply);
  apply();
})();
