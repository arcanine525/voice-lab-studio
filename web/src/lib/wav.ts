/**
 * Encode mono Float32Array PCM samples into a standard 16-bit PCM WAV Blob.
 * Lets browser mic recordings upload directly as lossless .wav without WebM transcoding.
 */
export function encodeMonoWav(chunks: Float32Array[], sampleRate: number): Blob {
  let totalLength = 0;
  for (const c of chunks) totalLength += c.length;

  const buffer = new ArrayBuffer(44 + totalLength * 2);
  const view = new DataView(buffer);

  writeAscii(view, 0, "RIFF");
  view.setUint32(4, 36 + totalLength * 2, true);
  writeAscii(view, 8, "WAVE");
  writeAscii(view, 12, "fmt ");
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeAscii(view, 36, "data");
  view.setUint32(40, totalLength * 2, true);

  let offset = 44;
  for (const chunk of chunks) {
    for (let i = 0; i < chunk.length; i++) {
      const s = Math.max(-1, Math.min(1, chunk[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      offset += 2;
    }
  }
  return new Blob([buffer], { type: "audio/wav" });
}

function writeAscii(view: DataView, offset: number, str: string): void {
  for (let i = 0; i < str.length; i++) {
    view.setUint8(offset + i, str.charCodeAt(i));
  }
}

export async function decodeAudioDuration(file: File | Blob): Promise<number | null> {
  try {
    const arr = await file.arrayBuffer();
    const ctx = new AudioContext();
    try {
      const audio = await ctx.decodeAudioData(arr.slice(0));
      return audio.duration;
    } finally {
      await ctx.close();
    }
  } catch {
    return null;
  }
}

export async function extractWaveformPeaks(blob: Blob, bars = 96): Promise<number[]> {
  try {
    const arr = await blob.arrayBuffer();
    const ctx = new AudioContext();
    try {
      const decoded = await ctx.decodeAudioData(arr.slice(0));
      const data = decoded.getChannelData(0);
      const step = Math.max(1, Math.floor(data.length / bars));
      const peaks: number[] = [];
      let maxPeak = 0.001;
      for (let i = 0; i < bars; i++) {
        const start = i * step;
        const end = Math.min(data.length, start + step);
        let peak = 0;
        for (let j = start; j < end; j++) {
          const abs = Math.abs(data[j]);
          if (abs > peak) peak = abs;
        }
        if (peak > maxPeak) maxPeak = peak;
        peaks.push(peak);
      }
      return peaks.map((p) => Math.max(0.08, p / maxPeak));
    } finally {
      await ctx.close();
    }
  } catch {
    // Fallback subtle neutral bars if browser fails decode
    return Array.from({ length: bars }, (_, i) => 0.25 + 0.35 * Math.abs(Math.sin(i * 0.45)));
  }
}
