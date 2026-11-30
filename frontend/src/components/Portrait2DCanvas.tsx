import { useEffect, useRef } from "react";
import type { Portrait2DPlayer } from "../lib/portraitPlayer";

interface Portrait2DCanvasProps {
  player: Portrait2DPlayer;
}

export function Portrait2DCanvas({ player }: Portrait2DCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    player.attachCanvas(canvasRef.current);
    player.startLoop();
    return () => {
      player.stopLoop();
      player.attachCanvas(null);
    };
  }, [player]);

  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        background: "#0b1120",
      }}
    >
      <canvas
        ref={canvasRef}
        width={512}
        height={512}
        style={{
          maxWidth: "min(78vw, 512px)",
          maxHeight: "min(78vh, 512px)",
          borderRadius: "16px",
          boxShadow: "0 20px 50px rgba(0, 0, 0, 0.55)",
        }}
      />
    </div>
  );
}
