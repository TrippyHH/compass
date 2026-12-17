import { useEffect, useRef, useState } from "react";
export default function SpatialFlow({ step, labels }) {
  const ref = useRef(null),
    [failed, setFailed] = useState(false);
  useEffect(() => {
    let gone = false,
      renderer,
      controls,
      observer,
      scene;
    Promise.all([
      import("three"),
      import("three/addons/controls/OrbitControls.js"),
    ])
      .then(([T, { OrbitControls }]) => {
        if (gone) return;
        const host = ref.current,
          css = getComputedStyle(document.documentElement);
        scene = new T.Scene();
        scene.background = new T.Color(css.getPropertyValue("--card").trim());
        const camera = new T.PerspectiveCamera(35, 1, 0.1, 100);
        camera.position.set(7, 7, 10);
        camera.lookAt(0, 0, 0);
        renderer = new T.WebGLRenderer({ antialias: true });
        renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
        host.appendChild(renderer.domElement);
        scene.add(new T.HemisphereLight(0xffffff, 0x777777, 3));
        const light = new T.DirectionalLight(0xffffff, 3);
        light.position.set(4, 8, 5);
        scene.add(light);
        for (let i = 0; i < 5; i++) {
          const box = new T.Mesh(
            new T.BoxGeometry(1.5, 0.25, 1.5),
            new T.MeshStandardMaterial({
              color: css
                .getPropertyValue(i === step ? "--primary" : "--muted")
                .trim(),
              roughness: 0.6,
            }),
          );
          box.position.set((i - 2) * 1.7, i === step ? 0.3 : 0, 0);
          scene.add(box);
        }
        controls = new OrbitControls(camera, renderer.domElement);
        controls.enablePan = false;
        controls.enableZoom = false;
        controls.minPolarAngle = 0.35;
        controls.maxPolarAngle = 1.4;
        const render = () => renderer.render(scene, camera);
        controls.addEventListener("change", render);
        observer = new ResizeObserver(() => {
          camera.aspect = host.clientWidth / 260;
          camera.updateProjectionMatrix();
          renderer.setSize(host.clientWidth, 260);
          render();
        });
        observer.observe(host);
        render();
      })
      .catch(() => setFailed(true));
    return () => {
      gone = true;
      observer?.disconnect();
      controls?.dispose();
      scene?.traverse((o) => {
        o.geometry?.dispose();
        o.material?.dispose();
      });
      renderer?.dispose();
      renderer?.domElement.remove();
    };
  }, [step]);
  return (
    <div>
      <div
        className="spatial-flow"
        ref={ref}
        role="img"
        aria-label={`五步处理流程，当前为${labels[step]}`}
      >
        {failed && <p>空间视图不可用，请使用上方分步导航。</p>}
      </div>
      <p className="subtle">{labels.join(" → ")}</p>
    </div>
  );
}
