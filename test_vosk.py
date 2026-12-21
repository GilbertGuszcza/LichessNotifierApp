import json
import numpy as np
import sounddevice as sd
from vosk import Model, KaldiRecognizer

SAMPLE_RATE = 16000
SECONDS = 3.5
MODEL_PATH = "model-vosk"  # ścieżka do rozpakowanego folderu modelu

model = Model(MODEL_PATH)
rec = KaldiRecognizer(model, SAMPLE_RATE)
# Opcjonalnie ogranicz słownictwo (jeśli model to obsługuje):
# rec = KaldiRecognizer(model, SAMPLE_RATE, '["e2", "e4", "f3", "skoczek", "roszada", "[unk]"]')

print("Mów ruch...")
audio = sd.rec(int(SECONDS * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="int16")
sd.wait()

rec.AcceptWaveform(audio.tobytes())
result = json.loads(rec.FinalResult())
print("Rozpoznano:", result.get("text", ""))
