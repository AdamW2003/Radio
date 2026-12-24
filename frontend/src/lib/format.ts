const UNITS: Record<string, number> = { "": 1e6, hz: 1, k: 1e3, m: 1e6, g: 1e9 };

/**
 * Parse a typed frequency to Hz. A bare number means MHz ("100.1"); k, M, G or Hz override
 * that ("7100k", "433.92M", "145800000 Hz"). Returns null if it isn't a frequency.
 */
export function parseFreq(text: string): number | null {
  const m = /^\s*(\d+(?:[.,]\d*)?|[.,]\d+)\s*(k|m|g)?\s*(hz)?\s*$/i.exec(text);
  if (!m) return null;
  const unit = m[2]?.toLowerCase() ?? (m[3] ? "hz" : "");
  return Math.round(parseFloat(m[1]!.replace(",", ".")) * UNITS[unit]!);
}

/** Frequency in MHz with enough decimals to show steps of `resolution` Hz. */
export function formatMHz(hz: number, resolution = 1): string {
  const decimals = Math.min(6, Math.max(0, Math.ceil(6 - Math.log10(Math.max(1, resolution)) - 1e-9)));
  return (hz / 1e6).toFixed(decimals);
}

/** MHz for a text field: at least 100 Hz precision, more only if needed. */
export function formatFreqInput(hz: number): string {
  return formatMHz(hz, 1).replace(/(\.\d{3}\d*?)0+$/, "$1");
}

export function formatRate(hz: number): string {
  return hz < 1e6 ? `${hz / 1e3} kS/s` : `${hz / 1e6} MS/s`;
}

export function formatSpan(hz: number): string {
  return hz < 1e6 ? `${(hz / 1e3).toFixed(hz < 1e5 ? 1 : 0)} kHz` : `${(hz / 1e6).toFixed(2)} MHz`;
}

export function formatKHz(hz: number): string {
  return `${parseFloat((hz / 1e3).toFixed(2))} kHz`;
}

/** Length of time as 1:02:03 or 02:03. */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const pad = (n: number) => String(n).padStart(2, "0");
  const rest = `${pad(Math.floor(s / 60) % 60)}:${pad(s % 60)}`;
  return s < 3600 ? rest : `${Math.floor(s / 3600)}:${rest}`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 999.5e3) return `${Math.ceil(bytes / 1e3)} kB`;
  const [value, unit] = bytes < 999.5e6 ? [bytes / 1e6, "MB"] : [bytes / 1e9, "GB"];
  return `${value.toFixed(value < 9.95 ? 1 : 0)} ${unit}`;
}

export function formatCount(n: number): string {
  if (n < 1e4) return String(n);
  return n < 1e6 ? `${(n / 1e3).toFixed(0)}k` : `${(n / 1e6).toFixed(1)}M`;
}
