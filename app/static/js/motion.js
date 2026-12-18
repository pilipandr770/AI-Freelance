// Felix landing page motion: section reveals, the work steps drawing in, and the intro film.
// Everything is visible without JavaScript; with "reduce motion" nothing moves by itself.
(() => {
  const root = document.documentElement;
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

  // Reveal blocks as they enter the view (first paint stays visible for the hero).
  if (!calm.matches && "IntersectionObserver" in window) {
    root.classList.add("motion");
    const seen = new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (e.isIntersecting) { e.target.classList.add("in"); seen.unobserve(e.target); }
      }
    }, { rootMargin: "0px 0px -12% 0px", threshold: 0.12 });
    document.querySelectorAll("[data-reveal]").forEach((el) => seen.observe(el));
  }

  // Intro film: plays muted while visible, pauses off-screen; with reduce motion it waits for a click.
  const video = document.querySelector("[data-film]");
  const toggle = document.querySelector("[data-film-toggle]");
  if (!video || !toggle) return;
  toggle.hidden = false;
  const label = () => {
    const paused = video.paused;
    toggle.textContent = paused ? "Abspielen" : "Pause";
    toggle.setAttribute("aria-pressed", String(!paused));
  };
  let userPaused = calm.matches;
  toggle.addEventListener("click", () => {
    if (video.paused) { userPaused = false; video.play().catch(() => {}); }
    else { userPaused = true; video.pause(); }
  });
  video.addEventListener("play", label);
  video.addEventListener("pause", label);
  label();
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(([e]) => {
      if (e.isIntersecting && !userPaused) video.play().catch(() => {});
      else if (!e.isIntersecting) video.pause();
    }, { threshold: 0.35 }).observe(video);
  }
})();
