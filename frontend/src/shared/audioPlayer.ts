import type { SpeechEnqueuePayload } from './protocol';

export interface AudioAnalyzerTap {
  analyser: AnalyserNode;
  timeDomain: Uint8Array<ArrayBuffer>;
  freqData: Uint8Array<ArrayBuffer>;
  sampleRate: number;
  fftSize: number;
  isPlaying: boolean;
}

export interface StageAudioEvents {
  onStarted?: (item: SpeechEnqueuePayload) => void;
  onFinished?: (item: SpeechEnqueuePayload) => void;
  onAutoplayBlocked?: (item: SpeechEnqueuePayload) => void;
  onError?: (item: SpeechEnqueuePayload, reason: string) => void;
}

/**
 * Web Audio API playback queue with live AnalyserNode tap for five-vowel lip-sync.
 * Uses AudioBufferSourceNode decoded via Web Audio so OBS & modern browsers get
 * exact FFT/RMS data without CORS/media-element quirks.
 */
export class StageAudioPlayer {
  private audioCtx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private gainNode: GainNode | null = null;
  private timeDomain: Uint8Array<ArrayBuffer> = new Uint8Array(new ArrayBuffer(1024));
  private freqData: Uint8Array<ArrayBuffer> = new Uint8Array(new ArrayBuffer(512));

  private queue: SpeechEnqueuePayload[] = [];
  private activeItem: SpeechEnqueuePayload | null = null;
  private activeSource: AudioBufferSourceNode | null = null;
  private pendingBlockedItem: SpeechEnqueuePayload | null = null;
  private playing = false;
  private events: StageAudioEvents;

  constructor(events: StageAudioEvents = {}) {
    this.events = events;
  }

  public ensureContext(): AudioContext {
    if (!this.audioCtx) {
      const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      this.audioCtx = new Ctx();
      this.analyser = this.audioCtx.createAnalyser();
      this.analyser.fftSize = 1024;
      this.analyser.smoothingTimeConstant = 0.55;
      this.gainNode = this.audioCtx.createGain();
      this.gainNode.gain.value = 1.0;

      this.analyser.connect(this.gainNode);
      this.gainNode.connect(this.audioCtx.destination);

      this.timeDomain = new Uint8Array(new ArrayBuffer(this.analyser.fftSize));
      this.freqData = new Uint8Array(new ArrayBuffer(this.analyser.frequencyBinCount));
    }
    return this.audioCtx;
  }

  public async unlock(): Promise<boolean> {
    const ctx = this.ensureContext();
    if (ctx.state === 'suspended') {
      try {
        await ctx.resume();
      } catch {
        return false;
      }
    }
    const unlocked = ctx.state === 'running';
    if (unlocked && this.pendingBlockedItem) {
      const retry = this.pendingBlockedItem;
      this.pendingBlockedItem = null;
      this.queue.unshift(retry);
      void this.pumpQueue();
    }
    return unlocked;
  }

  public isSuspended(): boolean {
    return this.audioCtx !== null && this.audioCtx.state === 'suspended';
  }

  public enqueue(item: SpeechEnqueuePayload): void {
    this.queue.push(item);
    void this.pumpQueue();
  }

  public interrupt(): void {
    this.queue = [];
    this.pendingBlockedItem = null;
    const prev = this.activeItem;
    this.activeItem = null;
    this.playing = false;
    if (this.activeSource) {
      try {
        this.activeSource.onended = null;
        this.activeSource.stop();
        this.activeSource.disconnect();
      } catch {
        // Already stopped
      }
      this.activeSource = null;
    }
    if (prev) {
      this.events.onFinished?.(prev);
    }
  }

  public getAnalyzerTap(): AudioAnalyzerTap | null {
    if (!this.audioCtx || !this.analyser) return null;
    return {
      analyser: this.analyser,
      timeDomain: this.timeDomain,
      freqData: this.freqData,
      sampleRate: this.audioCtx.sampleRate,
      fftSize: this.analyser.fftSize,
      isPlaying: this.playing,
    };
  }

  public isPlaying(): boolean {
    return this.playing;
  }

  public dispose(): void {
    this.interrupt();
    if (this.audioCtx) {
      void this.audioCtx.close();
      this.audioCtx = null;
      this.analyser = null;
      this.gainNode = null;
    }
  }

  private async pumpQueue(): Promise<void> {
    if (this.activeItem || this.queue.length === 0) return;

    const item = this.queue.shift()!;
    this.activeItem = item;

    try {
      const ctx = this.ensureContext();
      if (ctx.state === 'suspended') {
        try {
          await ctx.resume();
        } catch {
          // Will check state below
        }
      }

      if (ctx.state !== 'running') {
        this.activeItem = null;
        this.pendingBlockedItem = item;
        this.events.onAutoplayBlocked?.(item);
        return;
      }

      const response = await fetch(item.audio_url);
      if (!response.ok) {
        throw new Error(`HTTP ${response.status} fetching ${item.audio_url}`);
      }
      const arrayBuffer = await response.arrayBuffer();
      const audioBuffer = await ctx.decodeAudioData(arrayBuffer);

      // Guard if interrupted while fetching/decoding
      if (this.activeItem?.utterance_id !== item.utterance_id) {
        return;
      }

      const source = ctx.createBufferSource();
      source.buffer = audioBuffer;
      source.connect(this.analyser!);
      this.activeSource = source;
      this.playing = true;
      this.events.onStarted?.(item);

      source.onended = () => {
        if (this.activeSource === source) {
          this.activeSource = null;
        }
        this.playing = false;
        const finished = this.activeItem;
        this.activeItem = null;
        if (finished) {
          this.events.onFinished?.(finished);
        }
        void this.pumpQueue();
      };

      source.start(0);
    } catch (err) {
      this.playing = false;
      this.activeSource = null;
      this.activeItem = null;
      const reason = err instanceof Error ? err.message : String(err);
      this.events.onError?.(item, reason);
      this.events.onFinished?.(item);
      void this.pumpQueue();
    }
  }
}
