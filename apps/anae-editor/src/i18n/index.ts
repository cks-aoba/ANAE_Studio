import { enUS } from "./en-US.ts";
import { jaJP } from "./ja-JP.ts";
import { zhCN, type MessageKey } from "./zh-CN.ts";
import { zhTW } from "./zh-TW.ts";

export type Locale = "zh-CN" | "zh-TW" | "ja-JP" | "en-US";
export type { MessageKey };

export const SUPPORTED_LOCALES: readonly { readonly id: Locale; readonly label: string; readonly shortLabel: string }[] = [
  { id: "zh-CN", label: "简体中文", shortLabel: "简中" },
  { id: "zh-TW", label: "繁體中文", shortLabel: "繁中" },
  { id: "ja-JP", label: "日本語", shortLabel: "日本語" },
  { id: "en-US", label: "English", shortLabel: "EN" },
];

const MESSAGES: Readonly<Record<Locale, Readonly<Record<MessageKey, string>>>> = {
  "zh-CN": zhCN,
  "zh-TW": zhTW,
  "ja-JP": jaJP,
  "en-US": enUS,
};

/**
 * Optional friendly localized labels for known core module IDs.
 * Any module not listed here automatically falls back to a clean derived label
 * from its `moduleId` (never hardcoding module count or blocking unknown plugins).
 */
const MODULE_DISPLAY_LABELS: Readonly<Record<Locale, Readonly<Record<string, string>>>> = {
  "zh-CN": {
    "anae.sine": "正弦振荡器",
    "anae.triangle": "三角波",
    "anae.square": "方波",
    "anae.sawtooth": "锯齿波",
    "anae.fm": "FM 振荡器",
    "anae.white-noise": "白噪声",
    "anae.pink-noise": "粉噪声",
    "anae.noise-burst": "噪声脉冲",
    "anae.lowpass": "低通滤波",
    "anae.highpass": "高通滤波",
    "anae.bandpass": "带通滤波",
    "anae.notch": "陷波滤波",
    "anae.parametric-eq": "参数均衡",
    "anae.distortion": "失真",
    "anae.saturation": "饱和",
    "anae.delay": "延迟",
    "anae.reverb": "混响",
    "anae.modal-resonator": "模态共振",
    "anae.compressor": "压缩器",
    "anae.limiter": "限幅器",
    "anae.gain": "增益",
    "anae.pan": "声像",
    "anae.mixer": "混音器",
    "anae.gate": "门控",
    "anae.lfo": "低频振荡器",
    "anae.event-source": "事件源",
    "anae.sample-player": "采样播放器",
  },
  "zh-TW": {
    "anae.sine": "正弦振盪器",
    "anae.triangle": "三角波",
    "anae.square": "方波",
    "anae.sawtooth": "鋸齒波",
    "anae.fm": "FM 振盪器",
    "anae.white-noise": "白雜訊",
    "anae.pink-noise": "粉紅雜訊",
    "anae.noise-burst": "雜訊脈衝",
    "anae.lowpass": "低通濾波",
    "anae.highpass": "高通濾波",
    "anae.bandpass": "帶通濾波",
    "anae.notch": "陷波濾波",
    "anae.parametric-eq": "參數等化器",
    "anae.distortion": "失真",
    "anae.saturation": "飽和",
    "anae.delay": "延遲",
    "anae.reverb": "混響",
    "anae.modal-resonator": "模態共振",
    "anae.compressor": "壓縮器",
    "anae.limiter": "限幅器",
    "anae.gain": "增益",
    "anae.pan": "聲像",
    "anae.mixer": "混音器",
    "anae.gate": "閘門",
    "anae.lfo": "低頻振盪器",
    "anae.event-source": "事件源",
    "anae.sample-player": "取樣播放器",
  },
  "ja-JP": {
    "anae.sine": "サイン波",
    "anae.triangle": "三角波",
    "anae.square": "矩形波",
    "anae.sawtooth": "ノコギリ波",
    "anae.fm": "FM オシレーター",
    "anae.white-noise": "ホワイトノイズ",
    "anae.pink-noise": "ピンクノイズ",
    "anae.noise-burst": "ノイズバースト",
    "anae.lowpass": "ローパス",
    "anae.highpass": "ハイパス",
    "anae.bandpass": "バンドパス",
    "anae.notch": "ノッチフィルター",
    "anae.parametric-eq": "パラメトリック EQ",
    "anae.distortion": "ディストーション",
    "anae.saturation": "サチュレーション",
    "anae.delay": "ディレイ",
    "anae.reverb": "リバーブ",
    "anae.modal-resonator": "モーダル共振",
    "anae.compressor": "コンプレッサー",
    "anae.limiter": "リミッター",
    "anae.gain": "ゲイン",
    "anae.pan": "パン",
    "anae.mixer": "ミキサー",
    "anae.gate": "ゲート",
    "anae.lfo": "LFO",
    "anae.event-source": "イベントソース",
    "anae.sample-player": "サンプルプレーヤー",
  },
  "en-US": {
    "anae.sine": "Sine Oscillator",
    "anae.triangle": "Triangle Oscillator",
    "anae.square": "Square Oscillator",
    "anae.sawtooth": "Sawtooth Oscillator",
    "anae.fm": "FM Oscillator",
    "anae.white-noise": "White Noise",
    "anae.pink-noise": "Pink Noise",
    "anae.noise-burst": "Noise Burst",
    "anae.lowpass": "Lowpass Filter",
    "anae.highpass": "Highpass Filter",
    "anae.bandpass": "Bandpass Filter",
    "anae.notch": "Notch Filter",
    "anae.parametric-eq": "Parametric EQ",
    "anae.distortion": "Distortion",
    "anae.saturation": "Saturation",
    "anae.delay": "Delay",
    "anae.reverb": "Reverb",
    "anae.modal-resonator": "Modal Resonator",
    "anae.compressor": "Compressor",
    "anae.limiter": "Limiter",
    "anae.gain": "Gain",
    "anae.pan": "Stereo Pan",
    "anae.mixer": "Mixer",
    "anae.gate": "Gate",
    "anae.lfo": "LFO",
    "anae.event-source": "Event Source",
    "anae.sample-player": "Sample Player",
  },
};

export function translate(
  locale: Locale,
  key: MessageKey,
  params?: Readonly<Record<string, string | number>>,
): string {
  const template = MESSAGES[locale][key] ?? zhCN[key];
  if (params === undefined) return template;
  return template.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, token: string) => {
    const value = params[token];
    return value === undefined ? match : String(value);
  });
}

export function formatModuleDisplayName(locale: Locale, moduleId: string): string {
  const explicit = MODULE_DISPLAY_LABELS[locale][moduleId];
  if (explicit !== undefined) return explicit;
  if (moduleId.startsWith("anae.subgraph.")) {
    const suffix = moduleId.slice("anae.subgraph.".length);
    if (locale === "zh-CN") return `子图 · ${suffix}`;
    if (locale === "zh-TW") return `子圖 · ${suffix}`;
    if (locale === "ja-JP") return `サブグラフ · ${suffix}`;
    return `Subgraph · ${suffix}`;
  }
  return moduleId
    .replace(/^anae\./, "")
    .split(/[-.]+/)
    .filter((segment) => segment.length > 0)
    .map((segment) => segment.charAt(0).toUpperCase() + segment.slice(1))
    .join(" ");
}
