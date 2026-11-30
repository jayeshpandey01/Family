import type { AudioStreamPlayer } from "./audioPlayer";
import type { Portrait2DPlayer } from "./portraitPlayer";

export type AllowlistedAction =
  | {
      action_type: "expression";
      mood: "neutral" | "happy" | "warm" | "empathetic" | "curious" | "thoughtful" | "sad";
      intensity: number;
      duration_ms: number;
    }
  | {
      action_type: "look_at";
      target: "camera" | "user" | "object";
      object_id?: string | null;
    }
  | {
      action_type: "animation";
      clip: "idle" | "nod" | "head_shake" | "wave" | "thinking";
      loop: boolean;
    }
  | {
      action_type: "focus_object";
      object_id: string;
    };

export interface CitationItem {
  memory_id: string;
  media_asset_id?: string | null;
  start_ms?: number | null;
  end_ms?: number | null;
  quote?: string | null;
  verification_status: string;
}

export type WsEvent =
  | { event: "transcript.partial"; text: string; language?: string }
  | { event: "transcript.final"; text: string; language?: string }
  | { event: "agent.text_chunk"; text: string }
  | { event: "agent.audio_chunk"; format: "pcm" | "opus"; data_b64: string }
  | { event: "agent.action"; action: AllowlistedAction }
  | { event: "agent.citations"; citations: CitationItem[] }
  | {
      event: "voice.metrics";
      turn_id: string;
      language: string;
      provider: string;
      codec: string;
      tts_first_chunk_ms: number;
      tts_rtf: number;
      audio_duration_ms: number;
    }
  | { event: "turn.cancelled"; turn_id: string }
  | {
      event: "turn.complete";
      turn_id: string;
      citations?: CitationItem[];
      unknown_acknowledged?: boolean;
    }
  | { event: "system.error"; code: string; message: string };

function uuidBytesToString(bytes: Uint8Array): string {
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20, 32)}`;
}

export class ConversationSocket {
  private socket: WebSocket | null = null;
  private audioPlayer: AudioStreamPlayer | null = null;
  private portraitPlayer: Portrait2DPlayer | null = null;

  public attachAudioPlayer(player: AudioStreamPlayer): void {
    this.audioPlayer = player;
    this.portraitPlayer?.attachAudioPlayer(player);
  }

  public attachPortraitPlayer(player: Portrait2DPlayer | null): void {
    this.portraitPlayer = player;
    this.portraitPlayer?.attachAudioPlayer(this.audioPlayer);
  }

  public connect(url: string, onEvent: (event: WsEvent) => void): void {
    this.disconnect();
    this.socket = new WebSocket(url);
    this.socket.binaryType = "arraybuffer";

    this.socket.onmessage = (msg) => {
      if (msg.data instanceof ArrayBuffer) {
        if (msg.data.byteLength <= 21) return;
        const view = new DataView(msg.data);
        const turnId = uuidBytesToString(new Uint8Array(msg.data, 0, 16));
        const _seqNum = view.getUint32(16, false);
        const codecId = view.getUint8(20);
        void _seqNum;
        if (codecId === 0x03 || codecId === 0x04) {
          if (msg.data.byteLength <= 25) return;
          const ptsMs = view.getUint32(21, false);
          const payload = new Uint8Array(msg.data, 25);
          this.portraitPlayer?.pushBinaryFrame(turnId, codecId, ptsMs, payload);
          return;
        }
        const payload = new Uint8Array(msg.data, 21);
        this.audioPlayer?.pushBinaryFrame(turnId, codecId, payload);
        return;
      }

      try {
        const parsed = JSON.parse(String(msg.data)) as WsEvent;
        if (parsed.event === "turn.cancelled") {
          this.audioPlayer?.markTurnCancelled();
        } else if (parsed.event === "turn.complete") {
          this.audioPlayer?.markTurnComplete();
        }
        onEvent(parsed);
      } catch {
        onEvent({
          event: "system.error",
          code: "INVALID_PAYLOAD",
          message: "Failed to parse WebSocket event",
        });
      }
    };
  }

  public cancelTurn(turnId: string): void {
    this.audioPlayer?.flushBargeIn();
    this.portraitPlayer?.flushBargeIn();
    this.sendJson({ type: "turn.cancel", turn_id: turnId });
  }

  public sendJson(payload: Record<string, unknown>): void {
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify(payload));
    }
  }

  public disconnect(): void {
    if (this.socket) {
      this.socket.close();
      this.socket = null;
    }
  }
}
