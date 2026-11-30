export interface AudioCaptureOptions {
  sampleRate?: number;
  echoCancellation?: boolean;
  noiseSuppression?: boolean;
  autoGainControl?: boolean;
  useTauriNativeBridge?: boolean;
}

export type AudioChunkHandler = (pcmOrBlob: Float32Array) => void;

export class AudioCaptureController {
  private stream: MediaStream | null = null;
  private audioContext: AudioContext | null = null;
  private processor: ScriptProcessorNode | null = null;
  private isCapturing = false;

  public async start(
    onAudioFrame: AudioChunkHandler,
    options: AudioCaptureOptions = {}
  ): Promise<void> {
    if (this.isCapturing) {
      return;
    }

    const {
      sampleRate = 16000,
      echoCancellation = true,
      noiseSuppression = true,
      autoGainControl = true,
      useTauriNativeBridge = false,
    } = options;

    if (useTauriNativeBridge && typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
      // Reserved for native Tauri v2 meeting-aec-helper / push-to-talk command bridge
      this.isCapturing = true;
      return;
    }

    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      throw new Error("getUserMedia is not available in this environment");
    }

    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation,
        noiseSuppression,
        autoGainControl,
        sampleRate,
        channelCount: 1,
      },
    });

    this.audioContext = new AudioContext({ sampleRate });
    const source = this.audioContext.createMediaStreamSource(this.stream);
    this.processor = this.audioContext.createScriptProcessor(4096, 1, 1);
    this.processor.onaudioprocess = (event) => {
      const channelData = event.inputBuffer.getChannelData(0);
      onAudioFrame(new Float32Array(channelData));
    };

    source.connect(this.processor);
    this.processor.connect(this.audioContext.destination);
    this.isCapturing = true;
  }

  public async stop(): Promise<void> {
    this.isCapturing = false;
    if (this.processor) {
      this.processor.disconnect();
      this.processor = null;
    }
    if (this.audioContext) {
      await this.audioContext.close();
      this.audioContext = null;
    }
    if (this.stream) {
      for (const track of this.stream.getTracks()) {
        track.stop();
      }
      this.stream = null;
    }
  }

  public getActive(): boolean {
    return this.isCapturing;
  }
}
