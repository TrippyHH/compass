import * as T from "three";

export async function mountNetwork(host, layers, connections) {
  if (!host?.isConnected) throw new Error("Unmounted");
  const css = getComputedStyle(document.documentElement);
  const color = (key) => new T.Color(css.getPropertyValue(key).trim());
  const nodeColor = color("--neural-node"),
    signalColor = color("--neural-signal");
  const renderer = new T.WebGLRenderer({
    alpha: true,
    antialias: true,
    powerPreference: "low-power",
  });
  renderer.setPixelRatio(
    Math.min(devicePixelRatio, innerWidth < 640 ? 1.5 : 2),
  );
  renderer.setClearColor(0, 0);
  const scene = new T.Scene(),
    group = new T.Group();
  scene.add(group);
  const camera = new T.PerspectiveCamera(34, 1, 0.1, 100);
  camera.position.set(0, 0.7, 14);
  camera.lookAt(0, 0, 0);
  const geometry = new T.SphereGeometry(0.038, 12, 8);
  const material = new T.MeshStandardMaterial({
    roughness: 0.3,
    metalness: 0.35,
  });
  const nodes = layers.flat(),
    dots = new T.InstancedMesh(geometry, material, nodes.length);
  const matrix = new T.Matrix4(),
    tinted = new T.Color();
  nodes.forEach((p, i) => {
    dots.setMatrixAt(i, matrix.makeTranslation(p.x, p.y, p.z));
    dots.setColorAt(i, nodeColor);
  });
  group.add(dots);
  scene.add(new T.HemisphereLight(0xffffff, 0x8d98a2, 2.7));
  const light = new T.DirectionalLight(0xffffff, 3);
  light.position.set(-3, 6, 8);
  scene.add(light);
  const lines = new T.BufferGeometry().setFromPoints(
    connections.flatMap(({ from, to }) => [
      new T.Vector3(from.x, from.y, from.z),
      new T.Vector3(to.x, to.y, to.z),
    ]),
  );
  const lineMaterial = new T.LineBasicMaterial({
    color: color("--neural-line"),
    transparent: true,
    opacity: 0.22,
    depthWrite: false,
  });
  group.add(new T.LineSegments(lines, lineMaterial));
  // Each signal follows actual network edges, with a short, fading trail.
  const paths = Array.from({ length: 24 }, (_, i) => {
    let current = layers[0][i % 3];
    const path = [current];
    for (let l = 0; l < 8; l++) {
      const edges = connections.filter((e) => e.from === current);
      current = edges[(i + l * 2) % edges.length].to;
      path.push(current);
    }
    return path;
  });
  const trails = 9,
    positions = new Float32Array(paths.length * trails * 3),
    colors = new Float32Array(positions.length);
  const pulseGeometry = new T.BufferGeometry();
  pulseGeometry.setAttribute(
    "position",
    new T.BufferAttribute(positions, 3).setUsage(T.DynamicDrawUsage),
  );
  pulseGeometry.setAttribute("color", new T.BufferAttribute(colors, 3));
  const textureCanvas = document.createElement("canvas");
  textureCanvas.width = textureCanvas.height = 64;
  const ctx = textureCanvas.getContext("2d"),
    glow = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
  glow.addColorStop(0, "rgba(255,255,255,1)");
  glow.addColorStop(0.23, "rgba(255,255,255,.95)");
  glow.addColorStop(0.5, "rgba(255,255,255,.22)");
  glow.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, 64, 64);
  const texture = new T.CanvasTexture(textureCanvas);
  const pulseMaterial = new T.PointsMaterial({
    size: 0.17,
    map: texture,
    vertexColors: true,
    transparent: true,
    depthWrite: false,
    opacity: 0.95,
  });
  const pulses = new T.Points(pulseGeometry, pulseMaterial);
  pulses.frustumCulled = false;
  group.add(pulses);
  paths.forEach((_, p) => {
    for (let j = 0; j < trails; j++) {
      // Trail fades into the page color, avoiding a second decorative glow layer.
      tinted.copy(signalColor).lerp(color("--background"), (j / trails) * 0.85);
      tinted.toArray(colors, (p * trails + j) * 3);
    }
  });
  let compact = host.clientWidth < 600;
  let time = 2.6,
    frame = 0,
    previous = 0,
    paused = false,
    reduced = false,
    visible = true,
    disposed = false;
  let pointerX = 0,
    pointerY = 0,
    currentX = 0,
    currentY = 0;
  const draw = () => {
    const wave = (time % 8) / 8;
    group.rotation.set(
      -0.12 + currentY * 0.08,
      -0.15 + currentX * 0.12,
      compact ? -0.55 : -0.08,
    );
    paths.forEach((path, p) => {
      for (let j = 0; j < trails; j++) {
        const progress = (wave * 10 - (p % 6) * 0.12 - j * 0.035 + 10) % 10;
        const index = Math.min(7, Math.floor(progress));
        const a = path[index],
          b = path[index + 1],
          t = progress - index;
        const offset = (p * trails + j) * 3;
        if (progress > 8) {
          positions[offset] = 100;
          positions[offset + 1] = 100;
          positions[offset + 2] = 100;
          continue;
        }
        positions[offset] = a.x + (b.x - a.x) * t;
        positions[offset + 1] = a.y + (b.y - a.y) * t;
        positions[offset + 2] = a.z + (b.z - a.z) * t;
      }
    });
    nodes.forEach((p, i) => {
      const distance = Math.abs(p.layer / 8 - wave * 1.25 + 0.045);
      const activation = Math.max(0, 1 - distance / 0.1);
      dots.setColorAt(i, tinted.copy(nodeColor).lerp(signalColor, activation));
    });
    dots.instanceColor.needsUpdate = true;
    pulseGeometry.attributes.position.needsUpdate = true;
    renderer.render(scene, camera);
  };
  const active = () =>
    !disposed && visible && !document.hidden && !paused && !reduced;
  const tick = (stamp) => {
    frame = 0;
    if (!active()) return;
    const delta = previous ? Math.min((stamp - previous) / 1000, 0.05) : 0;
    previous = stamp;
    time += delta;
    currentX += (pointerX - currentX) * 0.035;
    currentY += (pointerY - currentY) * 0.035;
    draw();
    frame = requestAnimationFrame(tick);
  };
  const sync = () => {
    cancelAnimationFrame(frame);
    frame = 0;
    previous = 0;
    if (active()) frame = requestAnimationFrame(tick);
  };
  const resize = () => {
    const w = host.clientWidth,
      h = host.clientHeight;
    if (!w || !h) return;
    compact = w < 600;
    renderer.setSize(w, h);
    camera.aspect = w / h;
    camera.position.z = Math.max(
      7.8,
      (compact ? 5.2 : 6.1) / (Math.tan((17 * Math.PI) / 180) * camera.aspect),
    );
    camera.updateProjectionMatrix();
    draw();
  };
  const onPointer = (e) => {
    if (reduced || paused) return;
    const rect = host.getBoundingClientRect();
    pointerX = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    pointerY = ((e.clientY - rect.top) / rect.height) * 2 - 1;
  };
  const leave = () => {
    pointerX = pointerY = 0;
  };
  const contextLost = (e) => {
    e.preventDefault();
    visible = false;
    sync();
    host.style.opacity = "0";
    host.closest(".neural-visual")?.setAttribute("data-ready", "false");
  };
  host.appendChild(renderer.domElement);
  const observer = new ResizeObserver(resize);
  observer.observe(host);
  const intersection = new IntersectionObserver(
    (entries) => {
      visible =
        entries[0].isIntersecting && entries[0].intersectionRatio >= 0.25;
      sync();
    },
    { threshold: 0.25 },
  );
  intersection.observe(host);
  document.addEventListener("visibilitychange", sync);
  host.addEventListener("pointermove", onPointer);
  host.addEventListener("pointerleave", leave);
  renderer.domElement.addEventListener("webglcontextlost", contextLost);
  resize();
  sync();
  return {
    pause(value) {
      paused = value;
      sync();
    },
    motion(value) {
      reduced = value;
      if (reduced) {
        currentX = currentY = 0;
        time = 3.2;
        draw();
      }
      sync();
    },
    dispose() {
      disposed = true;
      sync();
      observer.disconnect();
      intersection.disconnect();
      document.removeEventListener("visibilitychange", sync);
      host.removeEventListener("pointermove", onPointer);
      host.removeEventListener("pointerleave", leave);
      renderer.domElement.removeEventListener("webglcontextlost", contextLost);
      geometry.dispose();
      material.dispose();
      lines.dispose();
      lineMaterial.dispose();
      pulseGeometry.dispose();
      pulseMaterial.dispose();
      texture.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}
