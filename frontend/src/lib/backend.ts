// Client for the BhashaDrive backend (../backend, FastAPI). The backend owns the
// voice NLU for its whitelisted domain (climate, fan, volume, media, navigation):
// negation, confirmations, personal shortcuts and parameter validation. The local
// parser handles everything else, and everything when the backend is unreachable.
// Sentences neither can read with confidence go to the backend's command LLM (`interpret`).

import type { Intent, ProfileId, RouteFailure, RouteInfo } from '../types';

const rawApi = (import.meta.env?.VITE_API_URL as string | undefined)?.trim(); // env is undefined in node tests
export const API = rawApi ? rawApi.replace(/\/+$/, '') : '/api';
const TIMEOUT_MS = 4000;
const TRANSCRIBE_TIMEOUT_MS = 30000; // CPU speech recognition takes a few seconds per utterance
const INTERPRET_TIMEOUT_MS = 8000; // the command LLM: ~0.3-1 s on a laptop CPU
const WIND_TEST_TIMEOUT_MS = 90000; // the wind test performs three ASR passes

export interface BackendHealth {
  nlu: string;
  asr: string | null;
  asr_ready: boolean;
  /** The command LLM (fallback interpreter) is loaded. */
  llm_ready?: boolean;
  /** MYRA car architecture: the car LLM on this computer's GPU reads every transcript. */
  car_llm?: string | null;
  car_llm_ready?: boolean;
  car_llm_error?: string | null;
  /** In-car speech recognition: Sarvam in the cloud, or on-device only. */
  asr_mode?: 'cloud' | 'local' | null;
  /** The backend has a Sarvam key, so cloud recognition can be picked. */
  cloud_asr?: boolean;
  vehicle: string;
  mock: boolean;
}

type Amount = 'small' | 'medium' | 'large';

export interface BackendResult {
  transcript: string;
  intent: string | null;
  decision: 'execute' | 'ask_confirmation' | 'clarify' | 'reject' | 'saved';
  reason_code: string;
  response_text: string;
  source: string;
  negated: boolean;
  action: {
    intent: string;
    parameters: { amount?: Amount | null; target_temperature_celsius?: number | null; destination?: string | null };
  } | null;
}

export interface Transcription {
  /** Recogniser output after phonetic + attention rescoring: what the command model sees. */
  text: string;
  /** Every distinct rescored decoding pass, `text` first (ranked by the backend's climate/media classifier). */
  hypotheses?: string[];
  status: string;
  error: string | null;
  engine: string | null;
  /** Driver recognised from the voice (enrolled voiceprints), or null when unsure or nobody is enrolled. */
  speaker?: { profile: ProfileId; score: number } | null;
  /** The language spoken ("ta"); `text` is already English when the cloud translated it. */
  language?: string | null;
}

/** A downloadable on-device model: one per Indian language (offline speech) and the assistant (Gemma 3). */
export interface PackInfo {
  id: string;
  kind: 'language' | 'assistant';
  name: string;
  mb: number;
  installed: boolean;
  /** Hindi: understood offline by the built-in Hinglish model, no download needed. */
  builtin: boolean;
  downloading?: boolean;
  done?: number;
  total?: number;
  error?: string | null;
}
export interface PackStatus { active_language: string | null; packs: PackInfo[] }

export interface SpeakerStatus {
  /** Speaker model installed on the backend. */
  ready: boolean;
  /** Enrolled sentences per profile. */
  enrolled: Partial<Record<ProfileId, number>>;
}

export interface WindSettings {
  enabled: boolean;
  strength: number;
  max_attenuation_db: number;
}

export interface WindTestVariant {
  text: string;
  status: string;
  error: string | null;
  language: string | null;
  latency_s: number | null;
}

export interface WindTestResult {
  wind_level_db: number;
  settings: WindSettings;
  clean: WindTestVariant;
  noisy_without_suppression: WindTestVariant;
  noisy_with_suppression: WindTestVariant;
}

/** A failed API call: HTTP status and the backend's error code (`detail.code`), if any. */
export class ApiError extends Error {
  status: number;
  code: string | null;
  constructor(path: string, status: number, code: string | null, message?: string) {
    super(message ?? `${path}: HTTP ${status}`);
    this.status = status;
    this.code = code;
  }
}

async function call<T>(path: string, init?: RequestInit, timeoutMs = TIMEOUT_MS): Promise<T> {
  const ctrl = new AbortController();
  const t = window.setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${API}${path}`, { ...init, signal: ctrl.signal });
    if (!res.ok) {
      const detail = (await res.json().catch(() => null))?.detail;
      throw new ApiError(path, res.status, detail?.code ?? null, typeof detail?.message === 'string' ? detail.message : undefined);
    }
    return (await res.json()) as T;
  } finally {
    window.clearTimeout(t);
  }
}

/** Voice tier for this browser, decided by the backend (subscription token or the dev switch), never by the UI. */
export interface Entitlement {
  tier: 'free' | 'premium';
  source: 'token' | 'dev' | 'default';
  expired: boolean;
  /** Premium tier and its cloud providers configured on the server. */
  premium_available: boolean;
  /** Missing server settings (names only). */
  problems: string[];
  dev_tier_switch: boolean;
  asr_model: string;
  llm_model: string;
  configured: boolean;
}

/** Premium transcript (Sarvam Saaras); `fallback` names why the on-device recogniser answered instead. */
export interface CloudTranscription extends Transcription {
  language: string | null;
  fallback: string | null;
}

/** The premium LLM's validated answer. `actions` are allowlisted commands to run now. */
export interface AssistantReply {
  status: 'execute' | 'confirm' | 'clarify' | 'unsupported' | 'chat' | 'cancelled';
  actions: Intent[];
  /** Held until the driver says yes (consequential commands). */
  pending_actions: Intent[];
  spoken_response: string;
  requires_confirmation: boolean;
  confidence: number;
}

/** The car LLM's answer: validated cockpit commands, or a short spoken reply when nothing is a car command. */
export interface CarUnderstanding { commands: Intent[]; reply: string; latency_s: number; model: string }

const UNDERSTAND_TIMEOUT_MS = 15000; // ~0.5 s on the GPU; the backend gives up after 15 s
const LOCAL_AI_TIMEOUT_MS = 30000; // Gemma 3 1B on the car's CPU: ~1 s on a laptop, a few s on a car chip
const ROUTE_TIMEOUT_MS = 10000; // Google Routes (backend timeout 6 s)
const CLOUD_TRANSCRIBE_TIMEOUT_MS = 30000; // Sarvam (with one retry), or the on-device fallback
const CLOUD_INTERPRET_TIMEOUT_MS = 25000; // GPT-6.1 Sol (with one retry)

export const backend = {
  health: () => call<BackendHealth>('/health'),
  entitlement: () => call<Entitlement>('/assistant/entitlement'),
  /** Development only: the backend refuses unless BD_DEV_TIER_SWITCH is on. */
  setDevTier: (tier: 'free' | 'premium') =>
    call<Entitlement>('/assistant/dev-tier', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tier }) }),
  cloudTranscribe: (audio: Blob) => {
    const fd = new FormData();
    fd.append('file', audio, `speech.${audio.type.includes('mp4') ? 'mp4' : audio.type.includes('ogg') ? 'ogg' : 'webm'}`);
    return call<CloudTranscription>('/assistant/transcribe', { method: 'POST', body: fd }, CLOUD_TRANSCRIBE_TIMEOUT_MS);
  },
  cloudInterpret: (text: string, state: object) =>
    call<AssistantReply>('/assistant/interpret', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, state }),
    }, CLOUD_INTERPRET_TIMEOUT_MS),
  reset: () => call<{ ok: boolean }>('/reset', { method: 'POST' }),
  understand: (text: string, state: object) =>
    call<CarUnderstanding>('/car/understand', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, state }),
    }, UNDERSTAND_TIMEOUT_MS),
  setAsrMode: (mode: 'cloud' | 'local') =>
    call<{ asr_mode: 'cloud' | 'local'; asr: string }>('/asr-mode', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }),
    }, TRANSCRIBE_TIMEOUT_MS), // switching to local loads the on-device model
  /** Driver profiles saved on the backend's disk, beside the voiceprints. */
  profiles: () => call<{ profiles: Record<string, unknown> }>('/profiles'),
  saveProfiles: (profiles: Record<string, unknown>) =>
    call<{ profiles: Record<string, unknown> }>('/profiles', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ profiles }),
    }),
  packs: () => call<PackStatus>('/packs'),
  downloadPack: (id: string) => call<PackStatus>(`/packs/${encodeURIComponent(id)}/download`, { method: 'POST' }),
  deletePack: (id: string) => call<PackStatus>(`/packs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  setDriverLanguage: (language: string | null) =>
    call<PackStatus>('/packs/active-language', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ language }) }),
  /** The on-device assistant (Gemma 3 1B): general questions, answered in English. */
  localAsk: (text: string, state: object) =>
    call<{ answer: string; language: string }>('/local-ai/ask', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, state }) }, LOCAL_AI_TIMEOUT_MS),
  route: (origin: { lat: number; lng: number }, destination: string) =>
    call<RouteInfo>('/nav/route', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ origin, destination }) }, ROUTE_TIMEOUT_MS),
  windSettings: () => call<WindSettings>('/wind-settings'),
  updateWindSettings: (settings: WindSettings) =>
    call<WindSettings>('/wind-settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(settings),
    }),
  text: (text: string) =>
    call<BackendResult>('/text', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) }),
  /** Any sentence -> cockpit commands, by the command LLM. The backend validates every command. */
  interpret: (text: string) =>
    call<{ intents: Intent[]; latency_s: number }>('/interpret', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) }, INTERPRET_TIMEOUT_MS),
  /** The backend decodes Hindi and English passes itself and returns the one the command model reads best. */
  transcribe: (audio: Blob) => {
    const fd = new FormData();
    const ext = audio.type.includes('mp4') ? 'mp4' : audio.type.includes('ogg') ? 'ogg' : 'webm';
    fd.append('file', audio, `speech.${ext}`);
    return call<Transcription>('/transcribe', { method: 'POST', body: fd }, TRANSCRIBE_TIMEOUT_MS);
  },
  windTest: (audio: Blob, windLevelDb = 6) => {
    const fd = new FormData();
    const ext = audio.type.includes('mp4') ? 'mp4' : audio.type.includes('ogg') ? 'ogg' : 'webm';
    fd.append('file', audio, `wind-test.${ext}`);
    fd.append('wind_level_db', String(windLevelDb));
    return call<WindTestResult>('/wind-test', { method: 'POST', body: fd }, WIND_TEST_TIMEOUT_MS);
  },
  speakers: () => call<SpeakerStatus>('/speaker'),
  /** Adds one spoken sentence to a profile's voiceprint (the backend keeps only the embedding). */
  enroll: async (profile: ProfileId, audio: Blob) => {
    const fd = new FormData();
    fd.append('file', audio, `voice.${audio.type.includes('mp4') ? 'mp4' : audio.type.includes('ogg') ? 'ogg' : 'webm'}`);
    const res = await fetch(`${API}/speaker/${profile}`, { method: 'POST', body: fd });
    const j = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = typeof j.detail === 'string' ? j.detail : j.detail?.message;
      throw new ApiError(`/speaker/${profile}`, res.status, j.detail?.code ?? null, detail ?? `HTTP ${res.status}`);
    }
    return j as { profile: ProfileId; samples: number };
  },
  forget: (profile: ProfileId) => call<{ samples: number }>(`/speaker/${profile}`, { method: 'DELETE' }),
};

/** Frontend intent types whose meaning the backend NLU covers. */
export const BACKEND_DOMAIN = new Set<Intent['type']>([
  'climate.setTemp', 'climate.adjustTemp', 'climate.power', 'climate.fan',
  'media.play', 'media.pause', 'media.skip', 'media.volume', 'nav.start',
]);

// Same small / normal / big steps as the local parser.
const STEP = { temp: [1, 2, 3], fan: [1, 1, 3], volume: [2, 4, 8] } as const;
const size = (kind: keyof typeof STEP, a?: Amount | null) => STEP[kind][a === 'small' ? 0 : a === 'large' ? 2 : 1];

/** Maps a validated backend vehicle action onto the cockpit's intent contract. */
export function toIntent(action: NonNullable<BackendResult['action']>): Intent | null {
  const p = action.parameters;
  switch (action.intent) {
    case 'climate_temperature_up': return { type: 'climate.adjustTemp', delta: size('temp', p.amount) };
    case 'climate_temperature_down': return { type: 'climate.adjustTemp', delta: -size('temp', p.amount) };
    case 'climate_temperature_set':
      return p.target_temperature_celsius != null ? { type: 'climate.setTemp', value: p.target_temperature_celsius } : null;
    case 'climate_fan_speed_up': return { type: 'climate.fan', delta: size('fan', p.amount) };
    case 'climate_fan_speed_down': return { type: 'climate.fan', delta: -size('fan', p.amount) };
    case 'climate_on': return { type: 'climate.power', on: true };
    case 'climate_off': return { type: 'climate.power', on: false };
    case 'volume_up': return { type: 'media.volume', delta: size('volume', p.amount) };
    case 'volume_down': return { type: 'media.volume', delta: -size('volume', p.amount) };
    case 'media_play': return { type: 'media.play' };
    case 'media_pause': return { type: 'media.pause' };
    case 'media_next': return { type: 'media.skip', dir: 1 };
    case 'media_previous': return { type: 'media.skip', dir: -1 };
    case 'navigation_destination_request':
      return p.destination ? { type: 'nav.start', destination: titleCase(p.destination) } : null;
    default: return null;
  }
}

const titleCase = (s: string) => s.replace(/\b\p{L}/gu, (ch) => ch.toUpperCase());

/**
 * Records one utterance from the microphone. It ends on `stop()`, after `silenceMs` of quiet
 * once speech was heard (like the browser recogniser does), or at `maxMs`.
 */
export interface RecordAudioOptions {
  noiseSuppression?: boolean;
  autoGainControl?: boolean;
}

export async function recordAudio(maxMs = 8000, silenceMs = 900, options: RecordAudioOptions = {}) {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      echoCancellation: true,
      noiseSuppression: options.noiseSuppression ?? true,
      // Do not let browser AGC amplify a quiet wind burst before the server's
      // adaptive low-frequency suppression gets a chance to process it.
      autoGainControl: options.autoGainControl ?? false,
      channelCount: 1,
    },
  });
  const rec = new MediaRecorder(stream);
  const chunks: Blob[] = [];
  rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };

  // Energy-based end-of-speech detection. The threshold follows the background noise level,
  // so quiet laptop mics and noisy cabins both work.
  const ctx = new AudioContext();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  ctx.createMediaStreamSource(stream).connect(analyser);
  const buf = new Float32Array(analyser.fftSize);
  let heard = false;
  let floor = 0.005;
  let quietSince = performance.now();
  const vad = window.setInterval(() => {
    analyser.getFloatTimeDomainData(buf);
    let sum = 0;
    for (const v of buf) sum += v * v;
    const level = Math.sqrt(sum / buf.length);
    const loud = level > Math.max(0.008, floor * 3);
    if (!loud) floor = floor * 0.9 + level * 0.1;
    const now = performance.now();
    if (loud) { heard = true; quietSince = now; }
    else if (heard && now - quietSince > silenceMs) stop();
  }, 100);

  const done = new Promise<Blob>((resolve) => {
    rec.onstop = () => {
      window.clearInterval(vad);
      void ctx.close();
      stream.getTracks().forEach((t) => t.stop());
      resolve(new Blob(chunks, { type: rec.mimeType || 'audio/webm' }));
    };
  });
  const timer = window.setTimeout(() => stop(), maxMs);
  function stop() {
    window.clearTimeout(timer);
    if (rec.state !== 'inactive') rec.stop();
    return done;
  }
  rec.start();
  return { stop, done };
}

/** The car's position (the browser's location stands in for the car's GPS), then its route to `destination`.
 * Never throws: a failure says why, so the car can tell the driver instead of guessing numbers. */
export async function fetchRoute(destination: string): Promise<RouteInfo | RouteFailure> {
  let origin: { lat: number; lng: number };
  try {
    origin = await new Promise((resolve, reject) => {
      if (!navigator.geolocation) { reject(new Error('no geolocation')); return; }
      navigator.geolocation.getCurrentPosition(
        (p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude }), reject,
        { timeout: 5000, maximumAge: 60000 });
    });
  } catch {
    return { error: "the car's location is not available", code: 'no_location' };
  }
  try {
    return await backend.route(origin, destination);
  } catch (e) {
    if (e instanceof ApiError) return { error: e.message || 'the maps service failed', code: e.code };
    return { error: 'the maps service is not reachable', code: 'network' };
  }
}
