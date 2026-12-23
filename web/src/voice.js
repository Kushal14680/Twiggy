import { useEffect, useRef, useState } from 'react';
import worklet from './mic-worklet.js?url';

export function useVoice(onEvent, onTurn) {
  const [held, setHeld] = useState(false);
  const [caption, setCaption] = useState('');
  const callbacks = useRef({ onEvent, onTurn });
  callbacks.current = { onEvent, onTurn };
  const audio = useRef({
    socket: null, context: null, sources: new Set(), seq: 0, recording: null,
    pressed: false, cursor: 0, measurement: null, stopTimer: null,
  });

  function stopPlayback() {
    const state = audio.current;
    for (const source of state.sources) {
      source.stop();
    }
    state.sources.clear();
    state.cursor = 0;
  }

  function reportTiming(measurement) {
    if (measurement?.audibleAt == null || measurement?.endedAt == null || measurement?.modelDoneAt == null) return;
    if (measurement.reported) return;
    measurement.reported = true;
    const result = {
      speech_to_audio_ms: Math.round(measurement.audibleAt - measurement.endedAt),
      audio_before_model_done: measurement.audibleAt < measurement.modelDoneAt,
      release_to_first_text_ms: Math.round(measurement.firstDeltaAt - measurement.endedAt),
      release_to_last_text_ms: Math.round(measurement.modelDoneAt - measurement.endedAt),
    };
    window.dispatchEvent(new CustomEvent('twiggy:voice-timing', { detail: result }));
  }

  function play(data) {
    const state = audio.current;
    const view = new DataView(data);
    if (view.byteLength < 6 || view.getUint32(0) !== state.seq || state.pressed) return;
    const samples = (view.byteLength - 4) >> 1;
    const context = state.context;
    const buffer = context.createBuffer(1, samples, 24000);
    const output = buffer.getChannelData(0);
    for (let index = 0; index < samples; index++) {
      output[index] = view.getInt16(4 + index * 2, true) / 32768;
    }
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    const start = Math.max(context.currentTime + 0.015, state.cursor);
    source.start(start);
    state.sources.add(source);
    source.onended = () => state.sources.delete(source);
    state.cursor = start + buffer.duration;
    const measurement = state.measurement;
    if (measurement && measurement.audibleAt == null) {
      const stamp = context.getOutputTimestamp?.();
      measurement.audibleAt = stamp?.performanceTime
        ? stamp.performanceTime + (start - stamp.contextTime) * 1000
        : performance.now() + (start - context.currentTime + (context.outputLatency || context.baseLatency || 0)) * 1000;
      reportTiming(measurement);
    }
  }

  function getSocket() {
    const state = audio.current;
    if (state.socket?.readyState === WebSocket.OPEN) return Promise.resolve(state.socket);
    if (state.connecting) return state.connecting;
    const url = new URL('/api/genie/voice', window.location.href);
    url.protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(url);
    state.socket = socket;
    socket.binaryType = 'arraybuffer';
    socket.onmessage = (event) => {
      if (typeof event.data !== 'string') return play(event.data);
      const frame = JSON.parse(event.data);
      if (frame.seq && frame.seq !== state.seq) return;
      if (frame.type === 'caption') return setCaption(frame.data);
      if (frame.type === 'transcript') return setCaption(frame.data);
      if (frame.type === 'delta' && state.measurement) {
        state.measurement.lastDeltaAt = performance.now();
        state.measurement.firstDeltaAt ??= state.measurement.lastDeltaAt;
      }
      if (frame.type === 'done' && state.measurement) {
        state.measurement.modelDoneAt = state.measurement.lastDeltaAt ?? performance.now();
        reportTiming(state.measurement);
      }
      if (frame.type === 'error' && state.pressed) release();
      if (frame.type !== 'voice_end') callbacks.current.onEvent(frame.type, frame.data);
    };
    state.connecting = new Promise((resolve, reject) => {
      const timeout = window.setTimeout(() => socket.close(), 5000);
      socket.onopen = () => {
        window.clearTimeout(timeout);
        state.connecting = null;
        resolve(socket);
      };
      socket.onclose = () => {
        window.clearTimeout(timeout);
        state.connecting = null;
        reject(new Error('Voice connection closed. Try again.'));
      };
      socket.onerror = () => reject(new Error('Couldn’t connect to voice.'));
    });
    return state.connecting;
  }

  async function press(presentedId) {
    const state = audio.current;
    if (state.pressed) return;
    state.pressed = true;
    const seq = ++state.seq;
    stopPlayback();
    setCaption('Starting microphone…');
    setHeld(true);
    state.measurement = {};
    if (state.socket?.readyState === WebSocket.OPEN) {
      state.socket.send(JSON.stringify({ type: 'interrupt' }));
    }
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error('Microphone access requires localhost or HTTPS.');
      state.context ??= new AudioContext();
      await state.context.resume();
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      if (!state.pressed || state.seq !== seq) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      const recording = { stream, seq, frames: [] };
      state.recording = recording;
      state.worklet ??= state.context.audioWorklet.addModule(worklet);
      await state.worklet;
      if (!state.pressed || state.seq !== seq) return;
      const input = state.context.createMediaStreamSource(stream);
      const processor = new AudioWorkletNode(state.context, 'twiggy-microphone');
      const silence = state.context.createGain();
      silence.gain.value = 0;
      input.connect(processor).connect(silence).connect(state.context.destination);
      Object.assign(recording, { input, processor, silence });
      processor.port.onmessage = ({ data }) => {
        if (state.recording !== recording) return;
        if (!recording.socket) recording.frames.push(data);
        else if (recording.socket.readyState === WebSocket.OPEN) recording.socket.send(data);
      };
      setCaption('');
      callbacks.current.onTurn();
      state.stopTimer = window.setTimeout(release, 34000);

      const socket = await getSocket();
      if (state.seq !== seq) return;
      recording.socket = socket;
      socket.send(JSON.stringify({ type: 'start', seq, presented_id: presentedId }));
      for (const frame of recording.frames) socket.send(frame);
      recording.frames.length = 0;
      if (state.recording !== recording) socket.send(JSON.stringify({ type: 'end', seq }));
    } catch (error) {
      if (state.seq !== seq) return;
      release();
      callbacks.current.onEvent('error', error.message);
    }
  }

  function release() {
    const state = audio.current;
    if (!state.pressed) return;
    state.pressed = false;
    setHeld(false);
    window.clearTimeout(state.stopTimer);
    const recording = state.recording;
    state.recording = null;
    if (!recording?.processor) setCaption('');
    if (!recording) return;
    recording.stream.getTracks().forEach((track) => track.stop());
    recording.input?.disconnect();
    recording.processor?.disconnect();
    recording.silence?.disconnect();
    if (recording.processor) {
      state.measurement.endedAt = performance.now();
      if (recording.socket?.readyState === WebSocket.OPEN) {
        recording.socket.send(JSON.stringify({ type: 'end', seq: recording.seq }));
      }
    }
  }

  useEffect(() => () => {
    release();
    stopPlayback();
    audio.current.socket?.close();
    audio.current.context?.close();
  }, []);

  return { press, release, stopPlayback, held, caption };
}
