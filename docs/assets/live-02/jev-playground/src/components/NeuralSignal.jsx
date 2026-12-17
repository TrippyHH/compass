import { useEffect, useRef, useState } from "react";
import { Button } from "./ui/button";

// Decorative network, not a representation of Jev's proprietary architecture.
const counts = [3, 7, 12, 17, 21, 17, 12, 7, 3];
export const layers = counts.map((count, layer) =>
  Array.from({ length: count }, (_, i) => {
    const angle = (i / count) * Math.PI * 2 + layer * 0.23;
    const radius = 0.28 + Math.sin((layer / 8) * Math.PI) * 1.7;
    return {
      x: (layer - 4) * 1.15,
      y: Math.cos(angle) * radius,
      z: Math.sin(angle) * radius,
      layer,
      i,
    };
  }),
);
export const connections = layers.slice(0, -1).flatMap((layer, l) =>
  layer.flatMap((from, i) => {
    const next = layers[l + 1];
    return [-1, 0, 1].map((offset) => ({
      from,
      to: next[
        (Math.round((i / layer.length) * next.length) + offset + next.length) %
          next.length
      ],
    }));
  }),
);
const project = (p) => [500 + p.x * 83 + p.z * 20, 210 + p.y * 75 - p.z * 18];
function StillNetwork() {
  return (
    <svg className="neural-still" viewBox="0 0 1000 420" aria-hidden="true">
      <g className="neural-still-lines">
        {connections.map(({ from, to }, i) => {
          const a = project(from),
            b = project(to);
          return <line key={i} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} />;
        })}
      </g>
      {layers.flat().map((p, i) => (
        <circle
          key={i}
          cx={project(p)[0]}
          cy={project(p)[1]}
          r={p.layer === 4 ? 2.8 : 2}
          className={
            p.layer === 4 ? "neural-still-active" : "neural-still-node"
          }
        />
      ))}
    </svg>
  );
}
export function NeuralSignal() {
  const host = useRef(null),
    engine = useRef(null);
  const [ready, setReady] = useState(false),
    [paused, setPaused] = useState(false),
    [reduced, setReduced] = useState(false);
  useEffect(() => {
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    let disposed = false;
    const updateMotion = () => {
      setReduced(motion.matches);
      engine.current?.motion(motion.matches);
    };
    updateMotion();
    motion.addEventListener("change", updateMotion);
    import("./neural-renderer.js")
      .then(async ({ mountNetwork }) => {
        const instance = await mountNetwork(host.current, layers, connections);
        if (disposed) {
          instance.dispose();
          return;
        }
        engine.current = instance;
        instance.motion(motion.matches);
        setReady(true);
      })
      .catch(() => {
        /* Static server-rendered artwork remains available. */
      });
    return () => {
      disposed = true;
      motion.removeEventListener("change", updateMotion);
      engine.current?.dispose();
      engine.current = null;
    };
  }, []);
  return (
    <div
      className="neural-visual"
      data-ready={ready}
      data-motion={reduced ? "reduced" : paused ? "paused" : "running"}
    >
      <div
        className="neural-art"
        role="img"
        aria-label="神经网络信号流动示意：信号沿连接逐层传递，最终汇聚。"
      >
        <StillNetwork />
        <div ref={host} className="neural-canvas" aria-hidden="true" />
      </div>
      {ready && !reduced && (
        <Button
          className="neural-pause"
          variant="ghost"
          size="sm"
          aria-label={paused ? "播放神经网络动画" : "暂停神经网络动画"}
          onClick={() => {
            const next = !paused;
            setPaused(next);
            engine.current?.pause(next);
          }}
        >
          {paused ? "播放动画" : "暂停动画"}
        </Button>
      )}
    </div>
  );
}
