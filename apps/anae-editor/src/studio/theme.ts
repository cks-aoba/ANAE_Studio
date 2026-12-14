export type StudioTheme = "light" | "dark" | "synth";

export interface ThemeMeta {
  readonly id: StudioTheme;
  readonly isDark: boolean;
  readonly barSurfaceHex: string;
  readonly modalSurfaceHex: string;
  readonly swatchBg: string;
  readonly swatchCard: string;
  readonly swatchAccent: string;
}

export const STUDIO_THEMES: readonly ThemeMeta[] = [
  {
    id: "light",
    isDark: false,
    barSurfaceHex: "#f1f3f8",
    modalSurfaceHex: "#f7f8fb",
    swatchBg: "#eef1f6",
    swatchCard: "#ffffff",
    swatchAccent: "#007aff",
  },
  {
    id: "dark",
    isDark: true,
    barSurfaceHex: "#13151b",
    modalSurfaceHex: "#16171d",
    swatchBg: "#090a0e",
    swatchCard: "#1b1d24",
    swatchAccent: "#4f8cff",
  },
  {
    id: "synth",
    isDark: false,
    barSurfaceHex: "#d5d8db",
    modalSurfaceHex: "#efede5",
    swatchBg: "#b9bfc4",
    swatchCard: "#f0eee6",
    swatchAccent: "#eb4b24",
  },
];

export function isStudioTheme(value: unknown): value is StudioTheme {
  return value === "light" || value === "dark" || value === "synth";
}

export function parseStoredTheme(value: unknown): StudioTheme {
  if (value === "midnight" || value === "sage") return "synth";
  return isStudioTheme(value) ? value : "light";
}

export function isDarkTheme(theme: StudioTheme): boolean {
  return theme === "dark";
}

export function themeMetaFor(theme: StudioTheme): ThemeMeta {
  return STUDIO_THEMES.find((item) => item.id === theme) ?? STUDIO_THEMES[0]!;
}

export type UiScaleOption = 0.9 | 1 | 1.1 | 1.25 | 1.4 | 1.5;

export const UI_SCALE_OPTIONS: readonly UiScaleOption[] = [0.9, 1, 1.1, 1.25, 1.4, 1.5];
export const DEFAULT_UI_SCALE: UiScaleOption = 1.25;

export function parseUiScale(raw: unknown): UiScaleOption {
  const num = typeof raw === "number" ? raw : Number(raw);
  if (Number.isFinite(num)) {
    for (const option of UI_SCALE_OPTIONS) {
      if (Math.abs(option - num) < 0.005) return option;
    }
  }
  return DEFAULT_UI_SCALE;
}

export function formatUiScale(scale: number): string {
  return `${Math.round(scale * 100)}%`;
}
