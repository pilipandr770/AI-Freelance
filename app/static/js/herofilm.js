// Hero film: the poster is always there first. Without "reduce motion" the intro plays once (muted),
// then a calm ping-pong loop takes over, and the picture tilts slightly with the pointer or the phone.
(() => {
  const hero = document.querySelector(".hero");
  const intro = document.querySelector("[data-hero-intro]");
  const idle = document.querySelector("[data-hero-idle]");
  if (!hero || !intro || !idle) return;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  if (navigator.connection && (navigator.connection.saveData || /(^|-)2g$/.test(navigator.connection.effectiveType || ""))) return;

  const small = matchMedia("(max-width: 700px)").matches;
  const pick = (v) => (small ? v.dataset.srcM : v.dataset.src);
  intro.src = pick(intro);
  idle.src = pick(idle);

  const bg = hero.querySelector(".hero-bg");
  intro.addEventListener("playing", () => hero.classList.add("clip-on"), { once: true });
  intro.addEventListener("ended", () => {
    idle.play().then(() => hero.classList.add("idle-on")).catch(() => {});
  });
  intro.play().catch(() => {});
  document.addEventListener("visibilitychange", () => {
    const v = hero.classList.contains("idle-on") ? idle : intro;
    if (document.hidden) v.pause(); else v.play().catch(() => {});
  });

  // Tilt: only the film layer moves, text and buttons stay put.
  const layer = hero.querySelector(".hero-film");
  const tilt = (x, y) => {
    layer.style.transform = `perspective(1200px) rotateY(${x * 3}deg) rotateX(${-y * 2}deg) scale(1.04) translate(${-x * 8}px, ${-y * 5}px)`;
  };
  let raf = 0;
  const queue = (x, y) => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => tilt(x, y)); };
  addEventListener("pointermove", (e) => queue(e.clientX / innerWidth - 0.5, e.clientY / innerHeight - 0.5), { passive: true });
  addEventListener("deviceorientation", (e) => {
    if (e.gamma == null) return;
    queue(Math.max(-0.5, Math.min(0.5, e.gamma / 60)), Math.max(-0.5, Math.min(0.5, (e.beta - 50) / 80)));
  }, { passive: true });
})();
