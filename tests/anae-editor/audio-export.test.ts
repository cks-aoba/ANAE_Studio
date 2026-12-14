import assert from 'node:assert/strict';
import { test } from 'node:test';
import { encodeMonoPcm16 } from '../../packages/renderer-webaudio/src/wav.ts';
import {
  decodeMonoPcm16Wav,
  decodePcm16Wav,
  encodeMonoMp3,
  encodeMp3,
  encodeWav,
  estimateExportSizeBytes,
  muxOggOpus,
} from '../../apps/anae-editor/src/audio-export.ts';

async function samples(): Promise<Float32Array> {
  const input = new Float32Array(4800);
  for (let index = 0; index < input.length; index += 1) input[index] = Math.sin(index / 48000 * 2 * Math.PI * 440) * 0.25;
  return input;
}

test('decodes the mono 16-bit PCM WAV produced by the renderer at both sample rates', async () => {
  const input = await samples();
  for (const rate of [44100, 48000] as const) {
    const blob = encodeMonoPcm16(input, rate);
    const decoded = decodeMonoPcm16Wav(await blob.arrayBuffer());
    assert.equal(decoded.length, input.length);
    assert.ok(Math.abs(decoded[10]! - input[10]!) < 1 / 32768);
    assert.equal(new DataView(await blob.arrayBuffer()).getUint32(24, true), rate);
  }
});

test('rejects a non-WAV buffer before decoding', () => {
  assert.throws(() => decodeMonoPcm16Wav(new Uint8Array([1, 2, 3, 4]).buffer), /WAV/);
});

test('encodes mono PCM to a non-empty MP3 stream at the requested bitrate', async () => {
  const encoded = await encodeMonoMp3(await samples(), 48000, 128);
  const bytes = new Uint8Array(await encoded.arrayBuffer());
  assert.ok(bytes.length > 1000);
  assert.equal(encoded.type, 'audio/mpeg');
  assert.ok(bytes[0] === 0x49 && bytes[1] === 0x44 && bytes[2] === 0x33 || bytes[0] === 0xff);
});

test('encodes 16-bit, 24-bit PCM, and 32-bit IEEE float stereo WAV cleanly', async () => {
  const left = await samples();
  const right = await samples();
  const wav16 = encodeWav([left, right], 48000, 16);
  const decoded = decodePcm16Wav(await wav16.arrayBuffer());
  assert.equal(decoded.sampleRate, 48000);
  assert.equal(decoded.channels.length, 2);
  assert.equal(decoded.channels[0]!.length, left.length);

  const wav24 = encodeWav([left, right], 96000, 24);
  const view24 = new DataView(await wav24.arrayBuffer());
  assert.equal(view24.getUint16(20, true), 1);
  assert.equal(view24.getUint16(22, true), 2);
  assert.equal(view24.getUint32(24, true), 96000);
  assert.equal(view24.getUint16(34, true), 24);

  const wav32 = encodeWav([left], 48000, 32);
  const view32 = new DataView(await wav32.arrayBuffer());
  assert.equal(view32.getUint16(20, true), 3); // IEEE float
  assert.equal(view32.getUint16(34, true), 32);
});

test('encodes stereo MP3 at 320 kbps and muxes RFC 7845 Ogg Opus pages', async () => {
  const left = await samples();
  const right = await samples();
  const mp3Blob = await encodeMp3([left, right], 48000, 320);
  assert.equal(mp3Blob.type, 'audio/mpeg');
  assert.ok((await mp3Blob.arrayBuffer()).byteLength > 2000);

  const ogg = muxOggOpus([new Uint8Array([0xf8, 0xff, 0xfe]), new Uint8Array([0xf8, 0xff, 0xfe])], 48000, 2);
  const header = new TextDecoder().decode(ogg.subarray(0, 4));
  assert.equal(header, 'OggS');
  assert.ok(new TextDecoder().decode(ogg).includes('OpusHead'));
  assert.ok(new TextDecoder().decode(ogg).includes('OpusTags'));

  const estWav = estimateExportSizeBytes({
    format: 'wav',
    sampleRate: 48000,
    channels: 2,
    durationSeconds: 2,
    wavBitDepth: 24,
    mp3Bitrate: 192,
    oggBitrate: 128,
  });
  assert.equal(estWav, 44 + 48000 * 2 * 2 * 3);
});