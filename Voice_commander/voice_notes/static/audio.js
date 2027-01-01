(function (global) {
  "use strict";

  const TARGET_RATE = 16000;
  const FRAME_MS = 30;
  const FRAME_SAMPLES = (TARGET_RATE * FRAME_MS) / 1000;

  class Resampler {
    constructor(inRate, outRate) {
      this.step = inRate / outRate;
      this.nextOut = 0;
      this.streamPos = 0;
      this.prevSample = 0;
    }

    process(input) {
      const out = [];
      const startPos = this.streamPos;
      const endPos = startPos + input.length - 1;
      while (this.nextOut <= endPos) {
        const pos = this.nextOut;
        const i = Math.floor(pos - startPos);
        const frac = pos - startPos - i;
        let s0;
        let s1;
        if (i < 0) {
          s0 = this.prevSample;
          s1 = input[0];
        } else {
          s0 = input[i];
          s1 = i + 1 < input.length ? input[i + 1] : input[i];
        }
        out.push(s0 * (1 - frac) + s1 * frac);
        this.nextOut += this.step;
      }
      this.prevSample = input[input.length - 1];
      this.streamPos += input.length;
      return Float32Array.from(out);
    }
  }

  class BrowserVAD {
    constructor() {
      this.noiseRatio = 2.5;
      this.minThreshold = 0.012;
      this.silenceFrames = Math.round(700 / FRAME_MS);
      this.minSpeechFrames = Math.round(250 / FRAME_MS);
      this.maxSegmentFrames = Math.round(15000 / FRAME_MS);
      this.preRollFrames = Math.round(300 / FRAME_MS);
      this.reset();
    }

    reset() {
      this.noiseFloor = 0.003;
      this.preRoll = [];
      this.frames = [];
      this.inSpeech = false;
      this.silenceRun = 0;
      this.speechFrames = 0;
    }

    rms(frame) {
      let sum = 0;
      for (let i = 0; i < frame.length; i += 1) {
        sum += frame[i] * frame[i];
      }
      return Math.sqrt(sum / frame.length);
    }

    feed(frame) {
      const rms = this.rms(frame);
      const threshold = Math.max(this.minThreshold, this.noiseFloor * this.noiseRatio);
      const isSpeech = rms > threshold;

      if (!this.inSpeech) {
        if (isSpeech) {
          this.inSpeech = true;
          this.frames = this.preRoll.slice();
          this.frames.push(frame);
          this.speechFrames = 1;
          this.silenceRun = 0;
        } else {
          this.preRoll.push(frame);
          if (this.preRoll.length > this.preRollFrames) {
            this.preRoll.shift();
          }
          this.noiseFloor = 0.98 * this.noiseFloor + 0.02 * Math.min(rms, 0.05);
        }
        return null;
      }

      this.frames.push(frame);
      if (isSpeech) {
        this.speechFrames += 1;
        this.silenceRun = 0;
      } else {
        this.silenceRun += 1;
      }

      if (
        this.silenceRun >= this.silenceFrames ||
        this.frames.length >= this.maxSegmentFrames
      ) {
        return this.finish();
      }
      return null;
    }

    finish() {
      const frames = this.frames;
      const speechFrames = this.speechFrames;
      const trailing = this.silenceRun;
      this.frames = [];
      this.inSpeech = false;
      this.silenceRun = 0;
      this.speechFrames = 0;
      this.preRoll = [];
      if (speechFrames < this.minSpeechFrames) {
        return null;
      }
      let kept = frames;
      if (trailing > 5) {
        kept = frames.slice(0, frames.length - (trailing - 5));
      }
      let total = 0;
      for (const frame of kept) {
        total += frame.length;
      }
      const out = new Float32Array(total);
      let offset = 0;
      for (const frame of kept) {
        out.set(frame, offset);
        offset += frame.length;
      }
      return out;
    }
  }

  function floatToPcm16(samples) {
    const buffer = new ArrayBuffer(samples.length * 2);
    const view = new DataView(buffer);
    for (let i = 0; i < samples.length; i += 1) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return buffer;
  }

  const api = {
    TARGET_RATE,
    FRAME_MS,
    FRAME_SAMPLES,
    Resampler,
    BrowserVAD,
    floatToPcm16,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else {
    global.VoiceAudio = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
