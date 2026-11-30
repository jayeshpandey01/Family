export interface AudioPlayerTelemetry {
  ttfa_ms: number | null;
  chunk_interarrival_p95_ms: number;
  underrun_count: number;
  barge_in_cancel_latency_ms: number | null;
}

export class AudioStreamPlayer {
  private ctx: AudioContext | null = null;
  private workletNode: AudioWorkletNode | null = null;
  private activeTurnId: string | null = null;
  private turnStartTimeMs = 0;
  private firstChunkTimeMs: number | null = null;
  private lastChunkTimeMs: number | null = null;
  private interarrivalsMs: number[] = [];
  private underrunCount = 0;
  private playedMs = 0;
  private bargeInLatencyMs: number | null = null;
  private cancelRequestedAtMs: number | null = null;

  public async init(): Promise<void> {
    if (this.ctx) return;
    this.ctx = new AudioContext({ sampleRate: 24000 });
    await this.ctx.audioWorklet.addModule("/worklets/pcm-ring-processor.js");
    this.workletNode = new AudioWorkletNode(this.ctx, "pcm-ring-processor");
    this.workletNode.port.onmessage = (ev) => {
      if (ev.data?.type === "underrun") {
        this.underrunCount = Number(ev.data.count || 0);
      } else if (ev.data?.type === "clock") {
        this.playedMs = Number(ev.data.playedMs || 0);
      }
    };
    this.workletNode.connect(this.ctx.destination);
  }

  public startTurn(turnId: string): void {
    this.activeTurnId = turnId;
    this.turnStartTimeMs = performance.now();
    this.firstChunkTimeMs = null;
    this.lastChunkTimeMs = null;
    this.interarrivalsMs = [];
    this.underrunCount = 0;
  }

  public pushBinaryFrame(turnId: string, codecId: number, payload: Uint8Array): void {
    if (this.activeTurnId && turnId !== this.activeTurnId) {
      // Drop stale frames after barge-in
      return;
    }
    if (!this.activeTurnId) {
      this.startTurn(turnId);
    }

    const now = performance.now();
    if (this.firstChunkTimeMs === null) {
      this.firstChunkTimeMs = now - this.turnStartTimeMs;
    }
    if (this.lastChunkTimeMs !== null) {
      this.interarrivalsMs.push(now - this.lastChunkTimeMs);
    }
    this.lastChunkTimeMs = now;

    if (codecId === 0x01) {
      const floatSamples = this.pcm16ToFloat32(payload);
      this.workletNode?.port.postMessage(
        { type: "push", samples: floatSamples },
        [floatSamples.buffer]
      );
    } else if (codecId === 0x02) {
      void this.decodeOpusAndPush(payload);
    }
  }

  private pcm16ToFloat32(pcmBytes: Uint8Array): Float32Array {
    const view = new DataView(pcmBytes.buffer, pcmBytes.byteOffset, pcmBytes.byteLength);
    const numSamples = Math.floor(pcmBytes.byteLength / 2);
    const out = new Float32Array(numSamples);
    for (let i = 0; i < numSamples; i++) {
      out[i] = view.getInt16(i * 2, true) / 32768.0;
    }
    return out;
  }

  private async decodeOpusAndPush(packet: Uint8Array): Promise<void> {
    if (typeof AudioDecoder !== "undefined") {
      try {
        const support = await AudioDecoder.isConfigSupported({
          codec: "opus",
          sampleRate: 24000,
          numberOfChannels: 1,
        });
        if (support.supported) {
          const decoder = new AudioDecoder({
            output: (audioData) => {
              const buf = new Float32Array(audioData.numberOfFrames);
              audioData.copyTo(buf, { planeIndex: 0 });
              audioData.close();
              this.workletNode?.port.postMessage({ type: "push", samples: buf }, [buf.buffer]);
            },
            error: () => {},
          });
          decoder.configure({ codec: "opus", sampleRate: 24000, numberOfChannels: 1 });
          decoder.decode(
            new EncodedAudioChunk({ type: "key", timestamp: 0, data: packet })
          );
          await decoder.flush();
          decoder.close();
        }
      } catch {
        // Fallback path reserved for opus-decoder WASM worker when WebCodecs Opus is unavailable
      }
    }
  }

  public getPlayedMs(): number {
    return this.playedMs;
  }

  public flushBargeIn(): void {
    this.cancelRequestedAtMs = performance.now();
    this.activeTurnId = null;
    this.playedMs = 0;
    this.workletNode?.port.postMessage({ type: "flush" });
  }

  public markTurnCancelled(): void {
    if (this.cancelRequestedAtMs !== null) {
      this.bargeInLatencyMs = Math.round((performance.now() - this.cancelRequestedAtMs) * 100) / 100;
      this.cancelRequestedAtMs = null;
    }
    this.workletNode?.port.postMessage({ type: "turn_end" });
  }

  public markTurnComplete(): void {
    this.workletNode?.port.postMessage({ type: "turn_end" });
  }

  public getTelemetry(): AudioPlayerTelemetry {
    let p95 = 0;
    if (this.interarrivalsMs.length > 0) {
      const sorted = [...this.interarrivalsMs].sort((a, b) => a - b);
      const idx = Math.min(Math.floor(0.95 * (sorted.length - 1)), sorted.length - 1);
      p95 = Math.round(sorted[idx] * 100) / 100;
    }
    return {
      ttfa_ms: this.firstChunkTimeMs !== null ? Math.round(this.firstChunkTimeMs * 100) / 100 : null,
      chunk_interarrival_p95_ms: p95,
      underrun_count: this.underrunCount,
      barge_in_cancel_latency_ms: this.bargeInLatencyMs,
    };
  }

  public async close(): Promise<void> {
    if (this.ctx) {
      await this.ctx.close();
      this.ctx = null;
      this.workletNode = null;
    }
  }
}
