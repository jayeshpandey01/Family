import { useEffect, useRef, useState } from "react";
import { createConversation, reportClientVoiceMetrics } from "../lib/api";
import { AudioStreamPlayer } from "../lib/audioPlayer";
import type { Portrait2DPlayer } from "../lib/portraitPlayer";
import { ConversationSocket, type CitationItem, type WsEvent } from "../lib/ws";

interface ConversationPanelProps {
  userId: string;
  workspaceId: string;
  agentId: string;
  portraitPlayer?: Portrait2DPlayer;
  fallback2d?: boolean;
}

interface ChatTurn {
  id: string;
  role: "user" | "agent";
  text: string;
  citations?: CitationItem[];
  unknownAcknowledged?: boolean;
}

export function ConversationPanel({
  userId,
  workspaceId,
  agentId,
  portraitPlayer,
  fallback2d = false,
}: ConversationPanelProps) {
  const [conversationId, setConversationId] = useState("");
  const [connected, setConnected] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [audioEnabled, setAudioEnabled] = useState(true);
  const [language, setLanguage] = useState("en");
  const [input, setInput] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [activeTurnId, setActiveTurnId] = useState("");
  const [activeCitations, setActiveCitations] = useState<CitationItem[]>([]);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  const socketRef = useRef<ConversationSocket | null>(null);
  const playerRef = useRef<AudioStreamPlayer | null>(null);

  const ready = Boolean(userId && workspaceId && agentId);

  useEffect(() => {
    return () => {
      socketRef.current?.disconnect();
      void playerRef.current?.close();
    };
  }, []);

  const handleStartSession = async () => {
    if (!ready) return;
    setError("");
    setStatus("Creating conversation...");
    try {
      const conv = await createConversation(userId, workspaceId, agentId, "Studio Live Chat");
      setConversationId(conv.id);

      const player = new AudioStreamPlayer();
      await player.init();
      playerRef.current = player;

      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const wsUrl = `${proto}//${window.location.host}/api/v1/conversations/${conv.id}/stream?user_id=${encodeURIComponent(userId)}&workspace_id=${encodeURIComponent(workspaceId)}`;

      const sock = new ConversationSocket();
      sock.attachAudioPlayer(player);
      sock.attachPortraitPlayer(portraitPlayer ?? null);
      sock.connect(wsUrl, (ev: WsEvent) => {
        if (ev.event === "agent.text_chunk") {
          setTurns((prev) => {
            const last = prev[prev.length - 1];
            if (last && last.role === "agent") {
              return [...prev.slice(0, -1), { ...last, text: last.text + ev.text }];
            }
            return [...prev, { id: `${Date.now()}`, role: "agent", text: ev.text }];
          });
        } else if (ev.event === "agent.citations") {
          setActiveCitations(ev.citations);
        } else if (ev.event === "turn.complete") {
          setStreaming(false);
          setActiveTurnId(ev.turn_id);
          const telemetry = player.getTelemetry();
          if (telemetry.ttfa_ms !== null) {
            void reportClientVoiceMetrics(userId, workspaceId, {
              agent_id: agentId,
              conversation_id: conv.id,
              turn_id: ev.turn_id,
              language,
              client_ttfa_ms: telemetry.ttfa_ms,
              chunk_interarrival_p95_ms: telemetry.chunk_interarrival_p95_ms,
              underrun_count: telemetry.underrun_count,
            }).catch(() => {});
          }
          setTurns((prev) => {
            const last = prev[prev.length - 1];
            if (last && last.role === "agent") {
              return [
                ...prev.slice(0, -1),
                {
                  ...last,
                  citations: ev.citations ?? activeCitations,
                  unknownAcknowledged: ev.unknown_acknowledged,
                },
              ];
            }
            return prev;
          });
        } else if (ev.event === "turn.cancelled") {
          setStreaming(false);
          setStatus("Turn cancelled (barge-in).");
        } else if (ev.event === "voice.metrics") {
          setActiveTurnId(ev.turn_id);
          setStatus(
            `Voice (${ev.provider}/${ev.codec}): TTFA ${ev.tts_first_chunk_ms} ms, RTF ${ev.tts_rtf}`
          );
        } else if (ev.event === "system.error") {
          setStreaming(false);
          setError(`${ev.code}: ${ev.message}`);
        }
      });

      socketRef.current = sock;
      setConnected(true);
      setStatus(`Connected (${conv.id.slice(0, 8)})`);
    } catch (err) {
      setStatus("");
      setError(err instanceof Error ? err.message : "Failed to start conversation");
    }
  };

  const handleSend = () => {
    const text = input.trim();
    if (!text || !socketRef.current || !connected) return;
    setError("");
    setActiveCitations([]);
    setTurns((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", text }]);
    setInput("");
    setStreaming(true);
    socketRef.current.sendJson({
      type: "user.message",
      content: text,
      audio: {
        enabled: audioEnabled,
        codec: "pcm",
        transport: "binary",
        language,
      },
      ...(fallback2d
        ? {
            video: {
              enabled: true,
              mode: "fallback_2d",
              fps: 24,
              codec: "webp",
            },
          }
        : {}),
    });
  };

  const handleBargeIn = () => {
    if (!socketRef.current) return;
    socketRef.current.cancelTurn(activeTurnId || "active");
    setStreaming(false);
  };

  if (!ready) {
    return <p className="muted">Select User, Workspace, and Agent first.</p>;
  }

  return (
    <div className="panel-stack">
      <div className="panel-row">
        <button type="button" onClick={handleStartSession}>
          {connected ? "Reconnect Session" : "Start Chat & Voice Session"}
        </button>
        <label>
          <input
            type="checkbox"
            checked={audioEnabled}
            onChange={(e) => setAudioEnabled(e.target.checked)}
          />
          Audio
        </label>
        <select value={language} onChange={(e) => setLanguage(e.target.value)}>
          <option value="en">en</option>
          <option value="hi">hi</option>
          <option value="mr">mr</option>
        </select>
      </div>

      {conversationId && <p className="muted">Session: {conversationId.slice(0, 8)}</p>}
      {status && <p className="status-ok">{status}</p>}
      {error && <p className="status-err">{error}</p>}

      <div className="chat-log">
        {turns.map((t) => (
          <div key={t.id} className={`chat-turn ${t.role}`}>
            <strong>{t.role === "user" ? "You" : "Agent"}:</strong> {t.text}
            {t.unknownAcknowledged && <span className="badge-unknown"> [Unknown Acknowledged]</span>}
            {t.citations && t.citations.length > 0 && (
              <details>
                <summary>Citations ({t.citations.length})</summary>
                <ul>
                  {t.citations.map((c, idx) => (
                    <li key={`${c.memory_id}-${idx}`}>
                      <code>[mem:{c.memory_id.slice(0, 8)}]</code>{" "}
                      {c.quote ? `"${c.quote}"` : c.verification_status}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        ))}
      </div>

      <div className="panel-row">
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") handleSend();
          }}
          placeholder="Ask a grounded question..."
          disabled={!connected}
        />
        <button type="button" onClick={handleSend} disabled={!connected || !input.trim()}>
          Send
        </button>
        <button type="button" onClick={handleBargeIn} disabled={!connected || !streaming}>
          Barge-In
        </button>
      </div>
    </div>
  );
}
