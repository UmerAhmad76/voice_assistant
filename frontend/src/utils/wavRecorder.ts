const OUTPUT_SAMPLE_RATE = 16_000;

export type WavRecorder = {
  stop: () => Promise<Blob>;
  cancel: () => Promise<void>;
};

export async function startWavRecording(): Promise<WavRecorder> {
  const context = new AudioContext();
  let stream: MediaStream | undefined;

  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
      },
    });

    await context.resume();
    const source = context.createMediaStreamSource(stream);
    const processor = context.createScriptProcessor(4096, 1, 1);
    const silentGain = context.createGain();
    const chunks: Float32Array[] = [];
    let captured = 0;
    const maxSamples = context.sampleRate * 55;

    silentGain.gain.value = 0;
    processor.onaudioprocess = (event) => {
      const remaining = maxSamples - captured;
      if (remaining <= 0) return;
      const chunk = new Float32Array(event.inputBuffer.getChannelData(0).subarray(0, remaining));
      chunks.push(chunk);
      captured += chunk.length;
    };
    source.connect(processor);
    processor.connect(silentGain);
    silentGain.connect(context.destination);

    let finished = false;
    const release = async () => {
      processor.onaudioprocess = null;
      source.disconnect();
      processor.disconnect();
      silentGain.disconnect();
      stream?.getTracks().forEach((track) => track.stop());
      if (context.state !== "closed") await context.close();
    };

    return {
      async stop() {
        if (finished) throw new Error("This recording has already ended.");
        finished = true;
        await release();

        const length = chunks.reduce((total, chunk) => total + chunk.length, 0);
        if (length === 0) {
          throw new Error("No audio was captured. Check microphone access and try again.");
        }
        const recorded = new Float32Array(length);
        let offset = 0;
        for (const chunk of chunks) {
          recorded.set(chunk, offset);
          offset += chunk.length;
        }
        return encodeWav(resample(recorded, context.sampleRate));
      },
      async cancel() {
        if (finished) return;
        finished = true;
        await release();
      },
    };
  } catch (error) {
    stream?.getTracks().forEach((track) => track.stop());
    if (context.state !== "closed") await context.close();
    throw error;
  }
}

function resample(input: Float32Array, inputSampleRate: number): Float32Array {
  if (inputSampleRate === OUTPUT_SAMPLE_RATE) return input;
  const ratio = inputSampleRate / OUTPUT_SAMPLE_RATE;
  const outputLength = Math.floor(input.length / ratio);
  const output = new Float32Array(outputLength);

  for (let index = 0; index < outputLength; index += 1) {
    const start = Math.floor(index * ratio);
    const end = Math.min(Math.floor((index + 1) * ratio), input.length);
    let total = 0;
    for (let sample = start; sample < end; sample += 1) {
      total += input[sample];
    }
    output[index] = total / Math.max(end - start, 1);
  }
  return output;
}

function encodeWav(samples: Float32Array): Blob {
  const bytesPerSample = 2;
  const dataLength = samples.length * bytesPerSample;
  const buffer = new ArrayBuffer(44 + dataLength);
  const view = new DataView(buffer);

  writeText(view, 0, "RIFF");
  view.setUint32(4, 36 + dataLength, true);
  writeText(view, 8, "WAVE");
  writeText(view, 12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, OUTPUT_SAMPLE_RATE, true);
  view.setUint32(28, OUTPUT_SAMPLE_RATE * bytesPerSample, true);
  view.setUint16(32, bytesPerSample, true);
  view.setUint16(34, 16, true);
  writeText(view, 36, "data");
  view.setUint32(40, dataLength, true);

  for (let index = 0; index < samples.length; index += 1) {
    const sample = Math.max(-1, Math.min(1, samples[index]));
    const pcm = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
    view.setInt16(44 + index * bytesPerSample, pcm, true);
  }

  return new Blob([buffer], { type: "audio/wav" });
}

function writeText(view: DataView, offset: number, text: string): void {
  for (let index = 0; index < text.length; index += 1) {
    view.setUint8(offset + index, text.charCodeAt(index));
  }
}
