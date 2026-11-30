import type { AudioStreamPlayer } from "./audioPlayer";

interface QueuedFrame {
  ptsMs: number;
  bitmap: ImageBitmap;
}

export class Portrait2DPlayer {
  private canvas: HTMLCanvasElement | null = null;
  private ctx: CanvasRenderingContext2D | null = null;
  private queue: QueuedFrame[] = [];
  private activeTurnId: string | null = null;
  private rafId: number | null = null;
  private audioPlayer: AudioStreamPlayer | null = null;

  public attachCanvas(canvas: HTMLCanvasElement | null): void {
    this.canvas = canvas;
    this.ctx = canvas ? canvas.getContext("2d") : null;
  }

  public attachAudioPlayer(player: AudioStreamPlayer | null): void {
    this.audioPlayer = player;
  }

  public startLoop(): void {
    if (this.rafId !== null) return;
    const tick = () => {
      this.drawFrame();
      this.rafId = requestAnimationFrame(tick);
    };
    this.rafId = requestAnimationFrame(tick);
  }

  public stopLoop(): void {
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  public pushBinaryFrame(turnId: string, codecId: number, ptsMs: number, payload: Uint8Array): void {
    if (this.activeTurnId && turnId !== this.activeTurnId) {
      return;
    }
    if (!this.activeTurnId) {
      this.activeTurnId = turnId;
    }
    if (typeof createImageBitmap === "undefined") {
      return;
    }
    const mime = codecId === 0x03 ? "image/webp" : "image/jpeg";
    const copy = new Uint8Array(payload);
    const blob = new Blob([copy.buffer], { type: mime });
    void createImageBitmap(blob)
      .then((bitmap) => {
        if (this.activeTurnId && turnId !== this.activeTurnId) {
          bitmap.close();
          return;
        }
        this.queue.push({ ptsMs, bitmap });
        this.queue.sort((a, b) => a.ptsMs - b.ptsMs);
      })
      .catch(() => {});
  }

  private drawFrame(): void {
    if (!this.ctx || !this.canvas || this.queue.length === 0) return;
    const playedMs = this.audioPlayer ? this.audioPlayer.getPlayedMs() : Infinity;

    let latest: QueuedFrame | null = null;
    while (this.queue.length > 0 && this.queue[0].ptsMs <= playedMs) {
      const next = this.queue.shift()!;
      if (latest) {
        latest.bitmap.close();
      }
      latest = next;
    }

    if (latest) {
      this.ctx.drawImage(latest.bitmap, 0, 0, this.canvas.width, this.canvas.height);
      latest.bitmap.close();
    }
  }

  public flushBargeIn(): void {
    this.activeTurnId = null;
    for (const item of this.queue) {
      item.bitmap.close();
    }
    this.queue = [];
  }

  public dispose(): void {
    this.stopLoop();
    this.flushBargeIn();
    this.canvas = null;
    this.ctx = null;
  }
}
