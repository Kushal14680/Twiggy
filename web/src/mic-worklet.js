class TwiggyMicrophone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Int16Array(480);
    this.written = 0;
    this.phase = 0;
    this.sum = 0;
    this.count = 0;
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input) return true;
    for (const sample of input) {
      this.sum += sample;
      this.count += 1;
      this.phase += 16000;
      if (this.phase >= sampleRate) {
        this.phase -= sampleRate;
        const average = Math.max(-1, Math.min(1, this.sum / this.count));
        this.frame[this.written++] = average * (average < 0 ? 32768 : 32767);
        this.sum = 0;
        this.count = 0;
        if (this.written === this.frame.length) {
          this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
          this.frame = new Int16Array(480);
          this.written = 0;
        }
      }
    }
    return true;
  }
}

registerProcessor('twiggy-microphone', TwiggyMicrophone);
