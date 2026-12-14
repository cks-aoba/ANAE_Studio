import mp3 from "@audio/encode-mp3";

export type AudioFormat = "wav" | "mp3" | "ogg";
export type WavSampleRate = 44100 | 48000;
export type ExportSampleRate = 44100 | 48000 | 96000;
export type WavBitDepth = 16 | 24 | 32;
export type Mp3Bitrate = 128 | 192 | 256 | 320;
export type OggBitrate = 96 | 128 | 192 | 256;
export type ExportChannels = 1 | 2;

export interface AudioExportOptions {
  readonly format: AudioFormat;
  readonly sampleRate: ExportSampleRate;
  readonly channels: ExportChannels;
  readonly durationSeconds: number;
  readonly wavBitDepth: WavBitDepth;
  readonly mp3Bitrate: Mp3Bitrate;
  readonly oggBitrate: OggBitrate;
  readonly filename?: string;
}

export interface DecodedWav {
  readonly sampleRate: number;
  readonly channels: readonly Float32Array[];
}

const ascii = (view: DataView, offset: number, length: number): string => {
  let text = "";
  for (let index = 0; index < length; index += 1) {
    text += String.fromCharCode(view.getUint8(offset + index));
  }
  return text;
};

const writeAscii = (view: DataView, offset: number, text: string): void => {
  for (let index = 0; index < text.length; index += 1) {
    view.setUint8(offset + index, text.charCodeAt(index));
  }
};

export function decodeMonoPcm16Wav(buffer: ArrayBuffer): Float32Array {
  if (buffer.byteLength < 44) throw new Error("WAV 文件过短。");
  const view = new DataView(buffer);
  if (ascii(view, 0, 4) !== "RIFF" || ascii(view, 8, 4) !== "WAVE") throw new Error("不是 RIFF/WAVE 文件。");
  if (view.getUint16(20, true) !== 1) throw new Error("WAV 不是 PCM 编码。");
  if (view.getUint16(22, true) !== 1) throw new Error("WAV 不是单声道。");
  if (view.getUint16(34, true) !== 16) throw new Error("WAV 不是 16 位采样。");
  const dataSize = view.getUint32(40, true);
  if (44 + dataSize > buffer.byteLength) throw new Error("WAV 数据长度不完整。");
  const samples = new Float32Array(dataSize / 2);
  for (let index = 0; index < samples.length; index += 1) {
    samples[index] = view.getInt16(44 + index * 2, true) / 32768;
  }
  return samples;
}

/** Decode any standard 16-bit PCM mono or stereo RIFF/WAVE buffer (skipping extra chunks). */
export function decodePcm16Wav(buffer: ArrayBuffer): DecodedWav {
  if (buffer.byteLength < 44) throw new Error("WAV 文件过短。");
  const view = new DataView(buffer);
  if (ascii(view, 0, 4) !== "RIFF" || ascii(view, 8, 4) !== "WAVE") {
    throw new Error("不是 RIFF/WAVE 文件。");
  }
  let offset = 12;
  let audioFormat = 0;
  let numChannels = 0;
  let sampleRate = 0;
  let bitsPerSample = 0;
  let dataOffset = -1;
  let dataSize = 0;

  while (offset + 8 <= buffer.byteLength) {
    const id = ascii(view, offset, 4);
    const size = view.getUint32(offset + 4, true);
    const chunkStart = offset + 8;
    if (id === "fmt " && size >= 16 && chunkStart + 16 <= buffer.byteLength) {
      audioFormat = view.getUint16(chunkStart, true);
      numChannels = view.getUint16(chunkStart + 2, true);
      sampleRate = view.getUint32(chunkStart + 4, true);
      bitsPerSample = view.getUint16(chunkStart + 14, true);
    } else if (id === "data") {
      dataOffset = chunkStart;
      dataSize = Math.min(size, buffer.byteLength - chunkStart);
      break;
    }
    offset = chunkStart + size + (size % 2);
  }

  if (audioFormat !== 1) throw new Error("WAV 不是 PCM 编码。");
  if (numChannels !== 1 && numChannels !== 2) throw new Error("仅支持单声道或立体声 WAV。");
  if (bitsPerSample !== 16) throw new Error("WAV 不是 16 位采样。");
  if (dataOffset < 0) throw new Error("WAV 缺少 data 块。");

  const bytesPerFrame = numChannels * 2;
  const frames = Math.floor(dataSize / bytesPerFrame);
  const channels = Array.from({ length: numChannels }, () => new Float32Array(frames));
  for (let frame = 0; frame < frames; frame += 1) {
    const base = dataOffset + frame * bytesPerFrame;
    for (let ch = 0; ch < numChannels; ch += 1) {
      channels[ch]![frame] = view.getInt16(base + ch * 2, true) / 32768;
    }
  }
  return { sampleRate, channels };
}

/** Encode mono or stereo Float32 channels into 16-bit PCM, 24-bit PCM, or 32-bit IEEE Float WAV. */
export function encodeWav(
  channels: readonly Float32Array[],
  sampleRate: number,
  bitDepth: WavBitDepth,
): Blob {
  const numChannels = Math.max(1, channels.length);
  const frames = channels[0]?.length ?? 0;
  const bytesPerSample = bitDepth / 8;
  const blockAlign = numChannels * bytesPerSample;
  const dataSize = frames * blockAlign;
  const isFloat = bitDepth === 32;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  writeAscii(view, 0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeAscii(view, 8, "WAVE");
  writeAscii(view, 12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, isFloat ? 3 : 1, true); // 3 = IEEE_FLOAT, 1 = PCM
  view.setUint16(22, numChannels, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * blockAlign, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, bitDepth, true);
  writeAscii(view, 36, "data");
  view.setUint32(40, dataSize, true);

  let pos = 44;
  for (let frame = 0; frame < frames; frame += 1) {
    for (let ch = 0; ch < numChannels; ch += 1) {
      const sample = Math.max(-1, Math.min(1, channels[ch]?.[frame] ?? 0));
      if (bitDepth === 16) {
        const s = sample < 0 ? Math.round(sample * 32768) : Math.round(sample * 32767);
        view.setInt16(pos, Math.max(-32768, Math.min(32767, s)), true);
      } else if (bitDepth === 24) {
        const s = Math.max(-8388608, Math.min(8388607, Math.round(sample * 8388607)));
        view.setUint8(pos, s & 0xff);
        view.setUint8(pos + 1, (s >> 8) & 0xff);
        view.setUint8(pos + 2, (s >> 16) & 0xff);
      } else {
        view.setFloat32(pos, sample, true);
      }
      pos += bytesPerSample;
    }
  }
  return new Blob([buffer], { type: "audio/wav" });
}

export async function encodeMonoMp3(
  samples: Float32Array,
  sampleRate: WavSampleRate,
  bitrate: 128 | 192 | 256 | 320,
): Promise<Blob> {
  return encodeMp3([samples], sampleRate, bitrate);
}

export async function encodeMp3(
  channels: readonly Float32Array[],
  sampleRate: WavSampleRate,
  bitrate: Mp3Bitrate,
): Promise<Blob> {
  const chCount = channels.length >= 2 ? 2 : 1;
  const encoder = await mp3({ sampleRate, channels: chCount, bitrate });
  try {
    const input = chCount === 2 ? [channels[0]!, channels[1]!] : [channels[0]!];
    const chunks = [encoder.encode(input), encoder.flush()];
    const total = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
    const output = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      output.set(chunk, offset);
      offset += chunk.length;
    }
    const head = encoder.head?.();
    if (head && head.length > 0) output.set(head.subarray(0, Math.min(head.length, output.length)), 0);
    return new Blob([output], { type: "audio/mpeg" });
  } finally {
    encoder.free();
  }
}

/* ── RFC 7845 / RFC 3533 Ogg Opus Muxer + WebCodecs Encoder ── */
const OGG_CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i += 1) {
    let r = i << 24;
    for (let bit = 0; bit < 8; bit += 1) {
      r = (r & 0x80000000) !== 0 ? ((r << 1) ^ 0x04c11db7) >>> 0 : (r << 1) >>> 0;
    }
    table[i] = r >>> 0;
  }
  return table;
})();

function oggCrc32(bytes: Uint8Array): number {
  let crc = 0;
  for (let i = 0; i < bytes.length; i += 1) {
    crc = ((crc << 8) ^ OGG_CRC_TABLE[((crc >>> 24) ^ bytes[i]!) & 0xff]!) >>> 0;
  }
  return crc >>> 0;
}

function buildOggPage(
  headerType: number,
  granulePosition: bigint,
  serial: number,
  pageSeq: number,
  packets: readonly Uint8Array[],
): Uint8Array {
  const segments: number[] = [];
  let payloadLen = 0;
  for (const packet of packets) {
    payloadLen += packet.length;
    let remaining = packet.length;
    while (remaining >= 255) {
      segments.push(255);
      remaining -= 255;
    }
    segments.push(remaining);
  }
  const headerLen = 27 + segments.length;
  const page = new Uint8Array(headerLen + payloadLen);
  const view = new DataView(page.buffer);
  writeAscii(view, 0, "OggS");
  page[4] = 0; // version
  page[5] = headerType;
  view.setBigUint64(6, granulePosition, true);
  view.setUint32(14, serial >>> 0, true);
  view.setUint32(18, pageSeq >>> 0, true);
  view.setUint32(22, 0, true); // CRC placeholder
  page[26] = segments.length;
  for (let i = 0; i < segments.length; i += 1) {
    page[27 + i] = segments[i]!;
  }
  let pos = headerLen;
  for (const packet of packets) {
    page.set(packet, pos);
    pos += packet.length;
  }
  view.setUint32(22, oggCrc32(page), true);
  return page;
}

/** Mux raw Opus packets into a standards-compliant Ogg Opus (.ogg) byte stream. */
export function muxOggOpus(
  packets: readonly Uint8Array[],
  inputSampleRate: number,
  channelCount: number,
  samplesPerPacket = 960,
  preSkip = 312,
): Uint8Array {
  const serial = 0x414e4145; // "ANAE"
  const pages: Uint8Array[] = [];

  // Page 0: OpusHead (BOS)
  const opusHead = new Uint8Array(19);
  const headView = new DataView(opusHead.buffer);
  writeAscii(headView, 0, "OpusHead");
  opusHead[8] = 1; // version
  opusHead[9] = Math.max(1, Math.min(2, channelCount));
  headView.setUint16(10, preSkip, true);
  headView.setUint32(12, inputSampleRate >>> 0, true);
  headView.setInt16(16, 0, true); // output gain
  opusHead[18] = 0; // channel mapping family 0 (mono/stereo)
  pages.push(buildOggPage(0x02, 0n, serial, 0, [opusHead]));

  // Page 1: OpusTags
  const vendor = new TextEncoder().encode("ANAE Studio");
  const opusTags = new Uint8Array(8 + 4 + vendor.length + 4);
  const tagsView = new DataView(opusTags.buffer);
  writeAscii(tagsView, 0, "OpusTags");
  tagsView.setUint32(8, vendor.length, true);
  opusTags.set(vendor, 12);
  tagsView.setUint32(12 + vendor.length, 0, true);
  pages.push(buildOggPage(0x00, 0n, serial, 1, [opusTags]));

  // Audio pages (up to 16 packets per page for compact framing)
  let seq = 2;
  let granule = BigInt(preSkip);
  const batchSize = 16;
  if (packets.length === 0) {
    pages.push(buildOggPage(0x04, granule, serial, seq, [new Uint8Array(0)]));
  } else {
    for (let i = 0; i < packets.length; i += batchSize) {
      const slice = packets.slice(i, i + batchSize);
      granule += BigInt(slice.length * samplesPerPacket);
      const isLast = i + batchSize >= packets.length;
      pages.push(buildOggPage(isLast ? 0x04 : 0x00, granule, serial, seq, slice));
      seq += 1;
    }
  }

  const total = pages.reduce((sum, p) => sum + p.length, 0);
  const output = new Uint8Array(total);
  let offset = 0;
  for (const page of pages) {
    output.set(page, offset);
    offset += page.length;
  }
  return output;
}

function resampleChannel(input: Float32Array, fromRate: number, toRate: number): Float32Array {
  if (fromRate === toRate || input.length === 0) return input;
  const outLength = Math.max(1, Math.round((input.length * toRate) / fromRate));
  const output = new Float32Array(outLength);
  const ratio = (input.length - 1) / Math.max(1, outLength - 1);
  for (let i = 0; i < outLength; i += 1) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const a = input[idx] ?? 0;
    const b = input[Math.min(input.length - 1, idx + 1)] ?? a;
    output[i] = a + (b - a) * frac;
  }
  return output;
}

export function isOggOpusSupported(): boolean {
  return typeof AudioEncoder === "function" && typeof AudioData === "function";
}

/** Encode mono or stereo Float32 channels into a playable OGG Opus (.ogg) Blob via WebCodecs. */
export async function encodeOggOpus(
  channels: readonly Float32Array[],
  sampleRate: number,
  bitrateKbps: OggBitrate,
): Promise<Blob> {
  if (!isOggOpusSupported()) {
    throw new Error("OGG_UNSUPPORTED");
  }
  const targetRate = 48000;
  const numChannels = channels.length >= 2 ? 2 : 1;
  const resampled = channels
    .slice(0, numChannels)
    .map((ch) => resampleChannel(ch, sampleRate, targetRate));
  const totalFrames = resampled[0]?.length ?? 0;
  const packets: Uint8Array[] = [];
  let encoderError: Error | null = null;

  const encoder = new AudioEncoder({
    output: (chunk) => {
      const buf = new Uint8Array(chunk.byteLength);
      chunk.copyTo(buf);
      packets.push(buf);
    },
    error: (err) => {
      encoderError = err instanceof Error ? err : new Error(String(err));
    },
  });

  try {
    const config: AudioEncoderConfig = {
      codec: "opus",
      sampleRate: targetRate,
      numberOfChannels: numChannels,
      bitrate: bitrateKbps * 1000,
    };
    const support = await AudioEncoder.isConfigSupported(config);
    if (!support.supported) {
      throw new Error("OGG_UNSUPPORTED");
    }
    encoder.configure(config);

    // Feed 20 ms frames (960 samples @ 48 kHz) in f32-planar layout
    const frameStep = 960;
    for (let offset = 0; offset < totalFrames; offset += frameStep) {
      const count = Math.min(frameStep, totalFrames - offset);
      const planar = new Float32Array(count * numChannels);
      for (let ch = 0; ch < numChannels; ch += 1) {
        planar.set(resampled[ch]!.subarray(offset, offset + count), ch * count);
      }
      const audioData = new AudioData({
        format: "f32-planar",
        sampleRate: targetRate,
        numberOfFrames: count,
        numberOfChannels: numChannels,
        timestamp: Math.round((offset / targetRate) * 1_000_000),
        data: planar,
      });
      encoder.encode(audioData);
      audioData.close();
    }
    await encoder.flush();
    if (encoderError !== null) throw encoderError;
  } finally {
    if (encoder.state !== "closed") encoder.close();
  }

  const oggBytes = muxOggOpus(packets, sampleRate, numChannels, 960, 312);
  return new Blob([oggBytes as BlobPart], { type: "audio/ogg" });
}

export function estimateExportSizeBytes(options: AudioExportOptions): number {
  const sec = Math.max(0.01, options.durationSeconds);
  if (options.format === "wav") {
    return 44 + Math.round(sec * options.sampleRate * options.channels * (options.wavBitDepth / 8));
  }
  const kbps = options.format === "mp3" ? options.mp3Bitrate : options.oggBitrate;
  return Math.round((kbps * 1000 * sec) / 8) + 2048;
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 1024) return `${Math.max(0, Math.round(bytes))} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function defaultExportFilename(
  graphId: string,
  revision: number | null,
  format: AudioFormat,
): string {
  const safeBase = (graphId || "anae-studio").replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "") || "anae-studio";
  const suffix = revision !== null ? `-r${revision}` : "";
  return `${safeBase}${suffix}.${format}`;
}
