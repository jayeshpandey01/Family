class PcmRingProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    // 3 seconds at 24 kHz mono = 72,000 samples
    this.capacity = 72000;
    this.buffer = new Float32Array(this.capacity);
    this.writeIndex = 0;
    this.readIndex = 0;
    this.available = 0;
    this.prebufferSamples = 1440; // 3 frames * 480 samples (60 ms jitter buffer)
    this.started = false;
    this.activeTurn = false;
    this.underrunCount = 0;
    this.samplesConsumed = 0;
    this.clockEmitCounter = 0;

    this.port.onmessage = (event) => {
      const msg = event.data;
      if (msg && msg.type === "push" && msg.samples instanceof Float32Array) {
        this.pushSamples(msg.samples);
        this.activeTurn = true;
      } else if (msg && msg.type === "flush") {
        this.writeIndex = 0;
        this.readIndex = 0;
        this.available = 0;
        this.started = false;
        this.activeTurn = false;
        this.samplesConsumed = 0;
        this.clockEmitCounter = 0;
        this.port.postMessage({ type: "clock", playedMs: 0 });
      } else if (msg && msg.type === "turn_end") {
        this.activeTurn = false;
      }
    };
  }

  pushSamples(samples) {
    for (let i = 0; i < samples.length; i++) {
      this.buffer[this.writeIndex] = samples[i];
      this.writeIndex = (this.writeIndex + 1) % this.capacity;
      if (this.available < this.capacity) {
        this.available++;
      } else {
        // Overwrite oldest sample if ring overflows
        this.readIndex = (this.readIndex + 1) % this.capacity;
      }
    }
  }

  process(_inputs, outputs) {
    const output = outputs[0];
    if (!output || output.length === 0) return true;
    const channel = output[0];

    if (!this.started) {
      if (this.available < this.prebufferSamples) {
        channel.fill(0);
        return true;
      }
      this.started = true;
    }

    for (let i = 0; i < channel.length; i++) {
      if (this.available > 0) {
        channel[i] = this.buffer[this.readIndex];
        this.readIndex = (this.readIndex + 1) % this.capacity;
        this.available--;
        this.samplesConsumed++;
      } else {
        channel[i] = 0;
        if (this.activeTurn && i === 0) {
          this.underrunCount++;
          this.port.postMessage({ type: "underrun", count: this.underrunCount });
        }
      }
    }

    this.clockEmitCounter++;
    if (this.clockEmitCounter >= 4) {
      this.clockEmitCounter = 0;
      this.port.postMessage({ type: "clock", playedMs: this.samplesConsumed / 24 });
    }
    return true;
  }
}

registerProcessor("pcm-ring-processor", PcmRingProcessor);
