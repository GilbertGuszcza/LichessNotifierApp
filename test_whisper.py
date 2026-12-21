import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

SAMPLE_RATE = 16000
SECONDS = 3.5

print("Mów ruch...")
audio = sd.rec(int(SECONDS * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
sd.wait()
pcm = np.squeeze(audio)

model = WhisperModel("medium", device="cpu", compute_type="int8")
segments, _ = model.transcribe(
    pcm,
    language="pl",
    beam_size=5,
    vad_filter=True,
    initial_prompt="Szachy: e2e4, g1f3, skoczek f3, goniec c4, roszada, duża roszada, hetman d5.",
)
text = " ".join(seg.text.strip() for seg in segments).strip()
print("Rozpoznano:", text)
