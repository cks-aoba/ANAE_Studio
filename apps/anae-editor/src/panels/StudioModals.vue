<script setup lang="ts">
import { computed, ref, watch } from "vue";
import {
  defaultExportFilename,
  estimateExportSizeBytes,
  formatFileSize,
  isOggOpusSupported,
  type AudioExportOptions,
  type AudioFormat,
  type ExportChannels,
  type ExportSampleRate,
  type Mp3Bitrate,
  type OggBitrate,
  type WavBitDepth,
} from "../audio-export.ts";
import BrandLogo from "../components/BrandLogo.vue";
import { SUPPORTED_LOCALES, type Locale, type MessageKey } from "../i18n/index.ts";
import {
  formatUiScale,
  isDarkTheme,
  STUDIO_THEMES,
  UI_SCALE_OPTIONS,
  type StudioTheme,
  type UiScaleOption,
} from "../studio/theme.ts";

export type ActiveModalKind = "open" | "saveAs" | "settings" | "plugins" | "about" | "exportAudio" | null;

const props = defineProps<{
  kind: ActiveModalKind;
  recentPaths: readonly string[];
  currentPath: string | null;
  graphId: string;
  graphRevision: number | null;
  defaultDurationSeconds: number;
  defaultStereo: boolean;
  busy: boolean;
  moduleCount: number;
  theme: StudioTheme;
  uiScale: UiScaleOption;
  locale: Locale;
  t: (key: MessageKey, params?: Readonly<Record<string, string | number>>) => string;
}>();

const emit = defineEmits<{
  (e: "close"): void;
  (e: "open-path", path: string): void;
  (e: "save-as", path: string): void;
  (e: "set-theme", theme: StudioTheme): void;
  (e: "set-ui-scale", scale: UiScaleOption): void;
  (e: "set-locale", locale: Locale): void;
  (e: "open-model-settings"): void;
  (e: "export-audio", options: AudioExportOptions): void;
}>();

const pathDraft = ref("");

/* ── Export Audio Modal State ── */
const exportFormat = ref<AudioFormat>("wav");
const exportSampleRate = ref<ExportSampleRate>(48000);
const exportChannels = ref<ExportChannels>(1);
const exportDuration = ref<number>(5);
const exportWavBitDepth = ref<WavBitDepth>(16);
const exportMp3Bitrate = ref<Mp3Bitrate>(192);
const exportOggBitrate = ref<OggBitrate>(128);
const exportFilename = ref("");
const oggSupported = computed(() => isOggOpusSupported());

const THEME_LABEL_KEYS: Readonly<Record<StudioTheme, MessageKey>> = {
  light: "topbar.themeLight",
  dark: "topbar.themeDark",
  synth: "topbar.themeSynth",
};

const sampleRateOptions = computed<readonly ExportSampleRate[]>(() =>
  exportFormat.value === "wav" ? [44100, 48000, 96000] : [44100, 48000],
);

const exportOptionsDraft = computed<AudioExportOptions>(() => ({
  format: exportFormat.value,
  sampleRate:
    exportFormat.value === "wav"
      ? exportSampleRate.value
      : exportSampleRate.value === 44100
        ? 44100
        : 48000,
  channels: exportChannels.value,
  durationSeconds: Math.max(0.05, Math.min(60, Number(exportDuration.value) || 5)),
  wavBitDepth: exportWavBitDepth.value,
  mp3Bitrate: exportMp3Bitrate.value,
  oggBitrate: exportOggBitrate.value,
  filename: exportFilename.value.trim(),
}));

const estimatedSizeLabel = computed(() =>
  formatFileSize(estimateExportSizeBytes(exportOptionsDraft.value)),
);

const isDark = computed(() => isDarkTheme(props.theme));

watch(exportFormat, (next) => {
  if (next !== "wav" && exportSampleRate.value === 96000) {
    exportSampleRate.value = 48000;
  }
  const current = exportFilename.value.trim();
  if (current === "") {
    exportFilename.value = defaultExportFilename(props.graphId, props.graphRevision, next);
  } else {
    exportFilename.value = current.replace(/\.(wav|mp3|ogg)$/i, "") + `.${next}`;
  }
});

watch(
  () => props.kind,
  (next) => {
    if (next === "open") {
      pathDraft.value = props.currentPath ?? props.recentPaths[0] ?? "combined.soundgraph.json";
    } else if (next === "saveAs") {
      pathDraft.value = props.currentPath ?? "untitled.soundgraph.json";
    } else if (next === "exportAudio") {
      exportChannels.value = props.defaultStereo ? 2 : 1;
      exportDuration.value = props.defaultDurationSeconds;
      exportFilename.value = defaultExportFilename(props.graphId, props.graphRevision, exportFormat.value);
    }
  },
);

function submitOpen(): void {
  const trimmed = pathDraft.value.trim();
  if (trimmed === "") return;
  emit("open-path", trimmed);
  emit("close");
}

function submitSaveAs(): void {
  const trimmed = pathDraft.value.trim();
  if (trimmed === "") return;
  const finalPath = trimmed.endsWith(".soundgraph.json") ? trimmed : `${trimmed}.soundgraph.json`;
  emit("save-as", finalPath);
  emit("close");
}

function submitExportAudio(): void {
  if (exportFormat.value === "ogg" && !oggSupported.value) return;
  emit("export-audio", exportOptionsDraft.value);
  emit("close");
}
</script>

<template>
  <Teleport to="body">
    <Transition name="modal-fade">
      <div v-if="kind !== null" class="modal-backdrop" :class="{ dark: isDark }" @pointerdown.self="emit('close')">
        <div class="modal-sheet" :class="`modal-${kind}`" role="dialog" aria-modal="true">
          <header class="modal-head">
            <h3 class="modal-title">
              {{
                kind === "open"
                  ? t("modal.open.title")
                  : kind === "saveAs"
                    ? t("modal.saveAs.title")
                    : kind === "settings"
                      ? t("modal.settings.title")
                      : kind === "plugins"
                        ? t("modal.plugins.title")
                        : kind === "exportAudio"
                          ? t("modal.export.title")
                          : t("modal.about.title")
              }}
            </h3>
            <button type="button" class="modal-close" :aria-label="t('modal.close')" @click="emit('close')">×</button>
          </header>

          <!-- Open Project Modal -->
          <div v-if="kind === 'open'" class="modal-body">
            <input
              v-model="pathDraft"
              type="text"
              class="modal-input"
              :placeholder="t('modal.open.placeholder')"
              @keydown.enter.prevent="submitOpen"
            />
            <div v-if="recentPaths.length > 0" class="quick-list">
              <span class="quick-label">{{ t("modal.open.recentLabel") }}</span>
              <div class="quick-chips">
                <button
                  v-for="item in recentPaths"
                  :key="item"
                  type="button"
                  class="quick-chip"
                  @click="emit('open-path', item); emit('close')"
                >
                  {{ item }}
                </button>
              </div>
            </div>
            <footer class="modal-foot">
              <button type="button" class="btn-secondary" @click="emit('close')">{{ t("modal.cancel") }}</button>
              <button type="button" class="btn-primary" @click="submitOpen">{{ t("modal.confirm") }}</button>
            </footer>
          </div>

          <!-- Save As Modal -->
          <div v-else-if="kind === 'saveAs'" class="modal-body">
            <input
              v-model="pathDraft"
              type="text"
              class="modal-input"
              :placeholder="t('modal.saveAs.placeholder')"
              @keydown.enter.prevent="submitSaveAs"
            />
            <footer class="modal-foot">
              <button type="button" class="btn-secondary" @click="emit('close')">{{ t("modal.cancel") }}</button>
              <button type="button" class="btn-primary" @click="submitSaveAs">{{ t("modal.confirm") }}</button>
            </footer>
          </div>

          <!-- Export Audio Modal (WAV / MP3 / OGG + Quality + Sample Rate + Channels) -->
          <div v-else-if="kind === 'exportAudio'" class="modal-body export-modal-body">
            <div class="pref-block">
              <span class="pref-label">{{ t("modal.export.format") }}</span>
              <div class="format-grid" role="radiogroup" :aria-label="t('modal.export.format')">
                <button
                  type="button"
                  role="radio"
                  class="format-card"
                  :class="{ active: exportFormat === 'wav' }"
                  :aria-checked="exportFormat === 'wav'"
                  @click="exportFormat = 'wav'"
                >
                  <strong>WAV</strong>
                  <span>{{ t("modal.export.formatWavDesc") }}</span>
                </button>
                <button
                  type="button"
                  role="radio"
                  class="format-card"
                  :class="{ active: exportFormat === 'mp3' }"
                  :aria-checked="exportFormat === 'mp3'"
                  @click="exportFormat = 'mp3'"
                >
                  <strong>MP3</strong>
                  <span>{{ t("modal.export.formatMp3Desc") }}</span>
                </button>
                <button
                  type="button"
                  role="radio"
                  class="format-card"
                  :class="{ active: exportFormat === 'ogg' }"
                  :aria-checked="exportFormat === 'ogg'"
                  @click="exportFormat = 'ogg'"
                >
                  <strong>OGG</strong>
                  <span>{{ t("modal.export.formatOggDesc") }}</span>
                </button>
              </div>
              <p v-if="exportFormat === 'ogg' && !oggSupported" class="export-warn">
                {{ t("modal.export.oggUnsupported") }}
              </p>
            </div>

            <!-- Quality / Bit Depth / Bitrate -->
            <div class="pref-block">
              <span class="pref-label">
                {{
                  exportFormat === "wav"
                    ? `${t("modal.export.quality")} · ${t("modal.export.bitDepth")}`
                    : `${t("modal.export.quality")} · ${t("modal.export.bitrate")}`
                }}
              </span>
              <div v-if="exportFormat === 'wav'" class="pill-choice-row">
                <button
                  v-for="depth in ([16, 24, 32] as const)"
                  :key="depth"
                  type="button"
                  class="choice-pill"
                  :class="{ active: exportWavBitDepth === depth }"
                  @click="exportWavBitDepth = depth"
                >
                  {{ depth === 32 ? "32-bit Float" : `${depth}-bit PCM` }}
                </button>
              </div>
              <div v-else-if="exportFormat === 'mp3'" class="pill-choice-row">
                <button
                  v-for="rate in ([128, 192, 256, 320] as const)"
                  :key="rate"
                  type="button"
                  class="choice-pill"
                  :class="{ active: exportMp3Bitrate === rate }"
                  @click="exportMp3Bitrate = rate"
                >
                  {{ rate }} kbps
                </button>
              </div>
              <div v-else class="pill-choice-row">
                <button
                  v-for="rate in ([96, 128, 192, 256] as const)"
                  :key="rate"
                  type="button"
                  class="choice-pill"
                  :class="{ active: exportOggBitrate === rate }"
                  @click="exportOggBitrate = rate"
                >
                  {{ rate }} kbps
                </button>
              </div>
            </div>

            <!-- Sample Rate & Channels -->
            <div class="export-two-col">
              <div class="pref-block">
                <span class="pref-label">{{ t("modal.export.sampleRate") }}</span>
                <div class="pill-choice-row">
                  <button
                    v-for="sr in sampleRateOptions"
                    :key="sr"
                    type="button"
                    class="choice-pill"
                    :class="{ active: exportSampleRate === sr }"
                    @click="exportSampleRate = sr"
                  >
                    {{ (sr / 1000).toFixed(sr === 44100 ? 1 : 0) }} kHz
                  </button>
                </div>
              </div>

              <div class="pref-block">
                <span class="pref-label">{{ t("modal.export.channels") }}</span>
                <div class="pill-choice-row">
                  <button
                    type="button"
                    class="choice-pill"
                    :class="{ active: exportChannels === 1 }"
                    @click="exportChannels = 1"
                  >
                    {{ t("modal.export.mono") }}
                  </button>
                  <button
                    type="button"
                    class="choice-pill"
                    :class="{ active: exportChannels === 2 }"
                    @click="exportChannels = 2"
                  >
                    {{ t("modal.export.stereo") }}
                  </button>
                </div>
              </div>
            </div>

            <!-- Duration & Filename -->
            <div class="export-meta-grid">
              <label class="pref-block">
                <span class="pref-label">{{ t("modal.export.duration") }}</span>
                <input
                  v-model.number="exportDuration"
                  type="number"
                  class="modal-input"
                  min="0.05"
                  max="60"
                  step="0.5"
                />
              </label>

              <label class="pref-block">
                <span class="pref-label">{{ t("modal.export.filename") }}</span>
                <input
                  v-model="exportFilename"
                  type="text"
                  class="modal-input"
                  @keydown.enter.prevent="submitExportAudio"
                />
              </label>
            </div>

            <footer class="modal-foot export-foot">
              <span class="export-size-pill">
                {{ t("modal.export.estimatedSize", { size: estimatedSizeLabel }) }}
              </span>
              <div class="foot-actions">
                <button type="button" class="btn-secondary" @click="emit('close')">{{ t("modal.cancel") }}</button>
                <button
                  type="button"
                  class="btn-primary"
                  :disabled="busy || (exportFormat === 'ogg' && !oggSupported)"
                  @click="submitExportAudio"
                >
                  {{ busy ? t("modal.export.exporting") : t("modal.export.submit") }}
                </button>
              </div>
            </footer>
          </div>

          <!-- General Preferences Modal (4 Themes + UI Scale + 4 Languages + Model Entry) -->
          <div v-else-if="kind === 'settings'" class="modal-body settings-modal-body">
            <div class="pref-block">
              <span class="pref-label">{{ t("modal.settings.appearance") }}</span>
              <div class="theme-swatch-grid" role="radiogroup" :aria-label="t('modal.settings.appearance')">
                <button
                  v-for="item in STUDIO_THEMES"
                  :key="item.id"
                  type="button"
                  role="radio"
                  class="theme-swatch-card"
                  :class="{ active: theme === item.id }"
                  :aria-checked="theme === item.id"
                  :data-theme-choice="item.id"
                  @click="emit('set-theme', item.id)"
                >
                  <span class="swatch-preview" :style="{ background: item.swatchBg }">
                    <span class="swatch-mini-card" :style="{ background: item.swatchCard }">
                      <span class="swatch-accent-dot" :style="{ background: item.swatchAccent }"></span>
                    </span>
                  </span>
                  <span class="swatch-name">{{ t(THEME_LABEL_KEYS[item.id]) }}</span>
                </button>
              </div>
            </div>

            <div class="pref-block">
              <div class="pref-head-inline">
                <span class="pref-label">{{ t("modal.settings.uiScale") }}</span>
                <span class="pref-hint">{{ t("modal.settings.uiScaleHint") }}</span>
              </div>
              <div class="pill-choice-row" role="radiogroup" :aria-label="t('modal.settings.uiScale')">
                <button
                  v-for="scale in UI_SCALE_OPTIONS"
                  :key="scale"
                  type="button"
                  role="radio"
                  class="choice-pill"
                  :class="{ active: Math.abs(uiScale - scale) < 0.005 }"
                  :aria-checked="Math.abs(uiScale - scale) < 0.005"
                  :data-ui-scale="scale"
                  @click="emit('set-ui-scale', scale)"
                >
                  {{ formatUiScale(scale) }}
                </button>
              </div>
            </div>

            <div class="pref-block">
              <span class="pref-label">{{ t("modal.settings.language") }}</span>
              <div class="pill-choice-row" role="radiogroup" :aria-label="t('modal.settings.language')">
                <button
                  v-for="loc in SUPPORTED_LOCALES"
                  :key="loc.id"
                  type="button"
                  role="radio"
                  class="choice-pill"
                  :class="{ active: locale === loc.id }"
                  :aria-checked="locale === loc.id"
                  @click="emit('set-locale', loc.id)"
                >
                  {{ loc.label }}
                </button>
              </div>
            </div>

            <div class="modal-divider"></div>

            <!-- Model settings live in the right dock (M3-01); this modal only
                 points there instead of duplicating a second settings surface. -->
            <div class="model-entry">
              <div class="model-entry-copy">
                <strong>{{ t("modal.settings.modelTitle") }}</strong>
                <p>{{ t("modal.settings.modelHint") }}</p>
              </div>
              <button type="button" class="btn-primary" @click="emit('open-model-settings')">
                {{ t("modal.settings.openModel") }}
              </button>
            </div>
          </div>

          <!-- Plugins Modal -->
          <div v-else-if="kind === 'plugins'" class="modal-body">
            <div class="plugin-card">
              <div class="plugin-row">
                <strong>{{ t("modal.plugins.loadedTitle") }}</strong>
                <span class="plugin-badge">{{ t("modal.plugins.loadedMeta", { count: moduleCount }) }}</span>
              </div>
            </div>
            <div class="plugin-card reserved">
              <strong>{{ t("modal.plugins.extTitle") }}</strong>
              <p>{{ t("modal.plugins.extReserved") }}</p>
            </div>
          </div>

          <!-- About ANAE Studio Modal -->
          <div v-else-if="kind === 'about'" class="modal-body about-body">
            <div class="about-hero">
              <BrandLogo :height="28" />
              <div>
                <h4 class="about-name">{{ t("app.title") }}</h4>
                <p class="about-tagline">{{ t("modal.about.tagline") }}</p>
              </div>
            </div>

            <dl class="about-meta">
              <div class="about-row">
                <dt>{{ t("modal.about.version") }}</dt>
                <dd><code>{{ t("app.version") }}</code></dd>
              </div>
              <div class="about-row">
                <dt>{{ t("modal.about.authors") }}</dt>
                <dd>{{ t("modal.about.authorsValue") }}</dd>
              </div>
              <div class="about-row">
                <dt>{{ t("modal.about.repo") }}</dt>
                <dd>
                  <a
                    href="https://github.com/cks-aoba/ANAE_Studio"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="about-link"
                  >
                    github.com/cks-aoba/ANAE_Studio ↗
                  </a>
                </dd>
              </div>
            </dl>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 300;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(15, 23, 42, 0.36);
  backdrop-filter: blur(10px);
}

.modal-sheet {
  display: flex;
  flex-direction: column;
  width: min(500px, 100%);
  max-height: 84vh;
  border-radius: 20px;
  border: 1px solid var(--anae-glass-pill-border);
  background: color-mix(in srgb, var(--anae-bg-topbar) 95%, var(--anae-bg-card-solid));
  box-shadow: var(--anae-glass-rim-top), var(--anae-shadow-elevated);
  backdrop-filter: blur(28px) saturate(180%);
  overflow: hidden;
}

.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 18px;
  border-bottom: 1px solid var(--anae-border-subtle);
}

.modal-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--anae-text-primary);
}

.modal-close {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 16px;
  line-height: 1;
}

.modal-close:hover {
  color: var(--anae-text-primary);
  border-color: var(--anae-border-strong);
}

.modal-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 16px 18px 18px;
  overflow-y: auto;
}

.modal-input {
  width: 100%;
  padding: 8px 11px;
  border-radius: var(--anae-radius-sm);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-input);
  color: var(--anae-text-primary);
  font-family: var(--anae-font-mono);
  font-size: 12px;
  outline: none;
}

.modal-input:focus {
  border-color: var(--anae-border-focus);
}

.quick-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.quick-label {
  font-size: 11px;
  color: var(--anae-text-muted);
}

.quick-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.quick-chip {
  padding: 5px 10px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-control);
  color: var(--anae-text-primary);
  font-family: var(--anae-font-mono);
  font-size: 11px;
}

.quick-chip:hover {
  border-color: var(--anae-accent-primary);
  background: var(--anae-accent-primary-soft);
}

.modal-foot {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
  padding-top: 4px;
}

.export-foot {
  justify-content: space-between;
}

.foot-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.export-size-pill {
  padding: 4px 10px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-well);
  color: var(--anae-text-secondary);
  font-family: var(--anae-font-mono);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

.btn-secondary {
  padding: 6px 14px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 12px;
  font-weight: 500;
}

.btn-primary {
  padding: 6px 16px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid color-mix(in srgb, var(--anae-accent-primary) 70%, transparent);
  background: var(--anae-accent-primary);
  color: #ffffff;
  font-size: 12px;
  font-weight: 600;
}

.pref-block {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.pref-head-inline {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.pref-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--anae-text-primary);
}

.pref-hint {
  font-size: 10.5px;
  color: var(--anae-text-muted);
}

/* ── 3-Theme Swatch Picker ── */
.theme-swatch-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.theme-swatch-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 6px 6px 8px;
  border-radius: 12px;
  border: 1.5px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  transition: border-color 0.15s ease, transform 0.12s ease, box-shadow 0.15s ease;
}

.theme-swatch-card:hover {
  border-color: var(--anae-border-strong);
  transform: translateY(-1px);
}

.theme-swatch-card.active {
  border-color: var(--anae-accent-primary);
  box-shadow: 0 0 0 2px var(--anae-accent-primary-soft);
}

.swatch-preview {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 36px;
  border-radius: 7px;
  border: 1px solid rgba(128, 128, 128, 0.22);
}

.swatch-mini-card {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  width: 64%;
  height: 20px;
  padding: 0 5px;
  border-radius: 5px;
  border: 1px solid rgba(128, 128, 128, 0.22);
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.14);
}

.swatch-accent-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.swatch-name {
  font-size: 11px;
  font-weight: 500;
  color: var(--anae-text-primary);
  white-space: nowrap;
}

/* ── Format & Pill Choice Controls ── */
.format-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.format-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 9px 11px;
  border-radius: 12px;
  border: 1.5px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
  text-align: left;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.format-card:hover {
  border-color: var(--anae-border-strong);
}

.format-card.active {
  border-color: var(--anae-accent-primary);
  background: var(--anae-accent-primary-soft);
}

.format-card strong {
  font-size: 13px;
  font-weight: 700;
  color: var(--anae-text-primary);
}

.format-card span {
  font-size: 10.5px;
  color: var(--anae-text-muted);
}

.export-warn {
  font-size: 11px;
  color: var(--anae-accent-danger);
}

.pill-choice-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.choice-pill {
  padding: 5px 11px;
  border-radius: var(--anae-radius-pill);
  border: 1px solid var(--anae-border-default);
  background: var(--anae-bg-control);
  color: var(--anae-text-secondary);
  font-size: 11.5px;
  font-weight: 500;
  transition: border-color 0.14s ease, background-color 0.14s ease, color 0.14s ease;
}

.choice-pill:hover {
  border-color: var(--anae-border-strong);
  color: var(--anae-text-primary);
}

.choice-pill.active {
  border-color: var(--anae-accent-primary);
  background: var(--anae-accent-primary-soft);
  color: var(--anae-accent-primary);
  font-weight: 600;
}

.export-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.export-meta-grid {
  display: grid;
  grid-template-columns: 112px minmax(0, 1fr);
  gap: 10px;
}

.modal-divider {
  height: 1px;
  background: var(--anae-border-subtle);
}

.model-entry {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border-radius: var(--anae-radius-sm);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
}

.model-entry-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.model-entry-copy strong {
  font-size: 12.5px;
  color: var(--anae-text-primary);
}

.model-entry-copy p {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--anae-text-muted);
}

.model-entry .btn-primary {
  align-self: flex-start;
}

.plugin-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px;
  border-radius: var(--anae-radius-sm);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-control);
}

.plugin-card.reserved {
  border-style: dashed;
}

.plugin-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.plugin-card strong {
  font-size: 12.5px;
  color: var(--anae-text-primary);
}

.plugin-card p {
  font-size: 11.5px;
  color: var(--anae-text-muted);
}

.plugin-badge {
  padding: 2px 8px;
  border-radius: var(--anae-radius-pill);
  background: var(--anae-accent-primary-soft);
  color: var(--anae-accent-primary);
  font-family: var(--anae-font-mono);
  font-size: 10.5px;
  font-weight: 600;
}

.about-hero {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
}

.about-name {
  font-size: 16px;
  font-weight: 700;
  color: var(--anae-text-primary);
}

.about-tagline {
  font-size: 11.5px;
  color: var(--anae-text-muted);
}

.about-meta {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: var(--anae-radius-sm);
  border: 1px solid var(--anae-border-subtle);
  background: var(--anae-bg-well);
}

.about-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
}

.about-row dt {
  color: var(--anae-text-muted);
}

.about-row dd {
  color: var(--anae-text-primary);
  font-weight: 500;
}

.about-link {
  color: var(--anae-accent-primary);
  text-decoration: none;
  font-family: var(--anae-font-mono);
  font-size: 11.5px;
}

.about-link:hover {
  text-decoration: underline;
}

.modal-fade-enter-active,
.modal-fade-leave-active {
  transition: opacity 0.18s ease;
}

.modal-fade-enter-from,
.modal-fade-leave-to {
  opacity: 0;
}
</style>
