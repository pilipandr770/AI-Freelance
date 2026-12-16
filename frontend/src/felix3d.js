// Felix, built from primitives: a cobalt "screen head" with signal-yellow eyes,
// an antenna and a few documents orbiting him (his work). One intro sequence on load;
// after that he only moves in answer to the pointer. Reduced motion: a single still frame.
import {
  ACESFilmicToneMapping, CapsuleGeometry, Color, DirectionalLight, Group, MathUtils, Mesh,
  MeshBasicMaterial, MeshPhysicalMaterial, MeshStandardMaterial, PMREMGenerator, PerspectiveCamera,
  PlaneGeometry, Scene, SphereGeometry, SRGBColorSpace, TorusGeometry, WebGLRenderer, CylinderGeometry,
} from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";

const COBALT = 0x2b50e8;
const NAVY = 0x14203a;
const SIGNAL = 0xffc93c;
const PAPER = 0xf7f9fc;

function supportsWebGL() {
  try {
    const c = document.createElement("canvas");
    return !!(window.WebGLRenderingContext && (c.getContext("webgl2") || c.getContext("webgl")));
  } catch {
    return false;
  }
}

function buildFelix() {
  const felix = new Group();

  const shell = new Mesh(
    new RoundedBoxGeometry(2.4, 2.0, 1.5, 8, 0.45),
    new MeshPhysicalMaterial({ color: COBALT, roughness: 0.25, metalness: 0.1, clearcoat: 1, clearcoatRoughness: 0.15,
      iridescence: 0.15, iridescenceIOR: 1.3 }),
  );
  felix.add(shell);

  const screen = new Mesh(
    new RoundedBoxGeometry(1.9, 1.45, 0.1, 6, 0.3),
    new MeshPhysicalMaterial({ color: NAVY, roughness: 0.08, metalness: 0.2, clearcoat: 1 }),
  );
  screen.position.z = 0.73;
  felix.add(screen);

  const eyeMat = new MeshBasicMaterial({ color: SIGNAL, toneMapped: false });
  const eyes = new Group();
  for (const x of [-0.42, 0.42]) {
    const eye = new Mesh(new CapsuleGeometry(0.13, 0.28, 8, 16), eyeMat);
    eye.position.set(x, 0.08, 0.8);
    eyes.add(eye);
  }
  felix.add(eyes);

  const mouth = new Mesh(new TorusGeometry(0.2, 0.04, 12, 32, Math.PI), eyeMat);
  mouth.rotation.z = Math.PI;
  mouth.position.set(0, -0.32, 0.8);
  felix.add(mouth);

  const stalk = new Mesh(new CylinderGeometry(0.05, 0.05, 0.5, 12),
    new MeshStandardMaterial({ color: NAVY, roughness: 0.4 }));
  stalk.position.y = 1.2;
  felix.add(stalk);
  const bulb = new Mesh(new SphereGeometry(0.16, 24, 24), new MeshBasicMaterial({ color: SIGNAL, toneMapped: false }));
  bulb.position.y = 1.5;
  felix.add(bulb);

  for (const x of [-1.32, 1.32]) {
    const ear = new Mesh(new CapsuleGeometry(0.16, 0.5, 8, 16),
      new MeshStandardMaterial({ color: NAVY, roughness: 0.35 }));
    ear.position.x = x;
    felix.add(ear);
  }
  return { felix, eyes, bulb };
}

function buildDocuments() {
  const docs = new Group();
  const paper = new MeshPhysicalMaterial({ color: PAPER, roughness: 0.5, clearcoat: 0.3 });
  const line = new MeshBasicMaterial({ color: 0xc7d0e0 });
  const check = new MeshBasicMaterial({ color: 0x3ccb9f, toneMapped: false });
  const items = [];
  for (let i = 0; i < 3; i++) {
    const doc = new Group();
    doc.add(new Mesh(new RoundedBoxGeometry(0.7, 0.9, 0.04, 3, 0.05), paper));
    for (let r = 0; r < 4; r++) {
      const bar = new Mesh(new PlaneGeometry(r === 0 ? 0.32 : 0.48, 0.05), line);
      bar.position.set(r === 0 ? -0.08 : 0, 0.28 - r * 0.14, 0.025);
      doc.add(bar);
    }
    const tick = new Mesh(new SphereGeometry(0.08, 16, 16), check);
    tick.position.set(0.2, -0.3, 0.04);
    doc.add(tick);
    docs.add(doc);
    items.push({ doc, phase: (i / 3) * Math.PI * 2, radius: 2.55 + i * 0.12, tilt: 0.25 - i * 0.2 });
  }
  return { docs, items };
}

function easeOutBack(t) {
  const c1 = 1.70158, c3 = c1 + 1;
  return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
}

export function mount(host) {
  if (!host || !supportsWebGL()) return;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const renderer = new WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.outputColorSpace = SRGBColorSpace;
  renderer.toneMapping = ACESFilmicToneMapping;
  renderer.toneMappingExposure = 0.85;
  renderer.domElement.setAttribute("aria-hidden", "true");

  const scene = new Scene();
  const pmrem = new PMREMGenerator(renderer);
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  const key = new DirectionalLight(new Color(0xffffff), 1.2);
  key.position.set(3, 4, 5);
  scene.add(key);

  const camera = new PerspectiveCamera(35, 1, 0.1, 100);
  camera.position.set(0, 0.2, 9);

  const { felix, eyes, bulb } = buildFelix();
  const { docs, items } = buildDocuments();
  const rig = new Group();
  rig.add(felix, docs);
  scene.add(rig);

  function resize() {
    const { clientWidth: w, clientHeight: h } = host;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.position.z = w / h < 0.9 ? 10 : 8;
    camera.updateProjectionMatrix();
  }

  const pointer = { x: 0, y: 0 };
  window.addEventListener("pointermove", (e) => {
    pointer.x = (e.clientX / window.innerWidth) * 2 - 1;
    pointer.y = (e.clientY / window.innerHeight) * 2 - 1;
  }, { passive: true });

  function placeDocs(t) {
    for (const it of items) {
      const a = it.phase + t * 0.35;
      it.doc.position.set(Math.cos(a) * it.radius, Math.sin(a * 2) * 0.25 + it.tilt, Math.sin(a) * it.radius * 0.6);
      it.doc.rotation.set(0.1, -a + Math.PI / 2, 0.08);
    }
  }

  host.appendChild(renderer.domElement);
  host.classList.add("is-3d");
  resize();
  new ResizeObserver(resize).observe(host);

  if (reduced) {
    placeDocs(0.6);
    renderer.render(scene, camera);
    return;
  }

  let visible = true;
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(host);

  const start = performance.now();
  let nextBlink = 2.6;
  function frame(now) {
    requestAnimationFrame(frame);
    if (!visible || document.hidden) return;
    const t = (now - start) / 1000;

    // intro: Felix pops in, documents fan out, then he blinks hello
    const intro = Math.min(t / 1.1, 1);
    felix.scale.setScalar(Math.max(easeOutBack(intro), 0.001));
    docs.scale.setScalar(MathUtils.smoothstep(t, 0.6, 1.6));

    // blink
    let open = 1;
    if (t > nextBlink) {
      const k = (t - nextBlink) / 0.18;
      open = k < 1 ? Math.abs(1 - 2 * k) : 1;
      if (k >= 1) nextBlink = t + 2.5 + Math.random() * 3;
    }
    eyes.scale.y = Math.max(open, 0.08);

    // look at the pointer
    felix.rotation.y = MathUtils.lerp(felix.rotation.y, pointer.x * 0.45, 0.06);
    felix.rotation.x = MathUtils.lerp(felix.rotation.x, pointer.y * 0.25, 0.06);
    eyes.position.x = MathUtils.lerp(eyes.position.x, pointer.x * 0.08, 0.1);
    eyes.position.y = MathUtils.lerp(eyes.position.y, -pointer.y * 0.06, 0.1);

    felix.position.y = Math.sin(t * 1.2) * 0.06;
    bulb.material.color.setHSL(0.12, 1, 0.55 + Math.sin(t * 3) * 0.08);
    placeDocs(t);
    renderer.render(scene, camera);
  }
  requestAnimationFrame(frame);
}

mount(document.querySelector("[data-felix-3d]"));
