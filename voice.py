import difflib
import re
import threading
import chess
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

SAMPLE_RATE = 16000

PIECE_NAMES_PL = {
    chess.KING: ["król", "króla", "królem"],
    chess.QUEEN: ["hetman", "hetmana", "dama", "damę"],
    chess.ROOK: ["wieża", "wieżę", "wieżą"],
    chess.BISHOP: ["goniec", "gońca", "gońcem"],
    chess.KNIGHT: ["skoczek", "skoczka", "koń", "konia"],
    chess.PAWN: ["pion", "pionek", "piona", ""],
}

LETTER_FIXES = {
    "a": "a", "be": "b", "b": "b", "ce": "c", "c": "c",
    "de": "d", "d": "d", "e": "e", "ef": "f", "f": "f",
    "gie": "g", "ge": "g", "g": "g", "ha": "h", "h": "h",
}

NUMBER_FIXES = {
    "jeden": "1", "raz": "1", "1": "1",
    "dwa": "2", "dwójka": "2", "2": "2",
    "trzy": "3", "trójka": "3", "3": "3",
    "cztery": "4", "czwórka": "4", "4": "4",
    "pięć": "5", "piątka": "5", "5": "5",
    "sześć": "6", "szóstka": "6", "6": "6",
    "siedem": "7", "siódemka": "7", "7": "7",
    "osiem": "8", "ósemka": "8", "8": "8",
}

DRAW_KEYWORDS = [
    "remis", "remisu", "proponuję remis", "zaproponuj remis",
    "akceptuję remis", "zgoda na remis", "przyjmuję remis",
]

RESIGN_KEYWORDS = [
    "poddaję się", "poddaje się", "poddaję", "poddaj",
    "rezygnuję", "rezygnuje", "koniec partii", "poddanie",
]

ACCEPT_KEYWORDS = [
    "zgadzam się", "akceptuję", "przyjmuję", "dobrze", "okej", "ok",
    "tak", "jest ok", "zgoda", "ruch jest ok", "ruch jest poprawny",
    "ruch jest dobry", "ruch jest akceptowalny", "ruch jest zgodny",
    "ruch jest w porządku", "ruch jest właściwy", "ruch jest odpowiedni",
    "ruch jest prawidłowy",
]

DECLINE_KEYWORDS = [
    "nie zgadzam się", "odrzucam", "odrzuć", "źle", "nie",
]

CHESS_INITIAL_PROMPT = (
    "Szachy po polsku. Figury: król, hetman, dama, wieża, goniec, skoczek, koń, pion, pionek. "
    "Pola: a1, a2, b3, c4, d5, e4, e2, f3, g5, h5, c6, d4, e5, f7, g1, h8. "
    "Komendy: mała roszada, duża roszada, krótka roszada, długa roszada, "
    "remis, proponuję remis, akceptuję remis, poddaję się, rezygnuję, "
    "zgadzam się, nie zgadzam się, akceptuję, odrzucam, ok, okej, tak, nie."
)


class VoiceRecognizer:
    def __init__(self, model_size: str = "small", device: str = "cpu", compute_type: str = "int8"):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model: WhisperModel | None = None
        self._lock = threading.Lock()

    def _get_model(self) -> WhisperModel:
        with self._lock:
            if self._model is None:
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                )
            return self._model

    @staticmethod
    def refresh_audio_devices() -> None:
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass

    def transcribe_pcm(self, pcm) -> str:
        model = self._get_model()
        segments, _info = model.transcribe(
            pcm,
            language="pl",
            initial_prompt=CHESS_INITIAL_PROMPT,
            vad_filter=False,
            beam_size=5,
            temperature=0.0,
            condition_on_previous_text=False,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()

    def listen_for_utterance(
        self,
        stop_event: threading.Event,
        on_status: callable = None,
        rms_threshold: float = 0.015,
        silence_after_speech_sec: float = 0.9,
        max_utterance_sec: float = 8.0,
        pre_roll_sec: float = 0.35,
    ) -> np.ndarray | None:
        """Czeka na mowę (odporne na długą ciszę i brak mikrofonu). Zwraca PCM lub None."""
        block_sec = 0.1
        block_samples = int(SAMPLE_RATE * block_sec)
        pre_roll_blocks = max(1, int(pre_roll_sec / block_sec))

        while not stop_event.is_set():
            try:
                pre_buffer: list[np.ndarray] = []
                speech_frames: list[np.ndarray] = []
                speaking = False
                silence_sec = 0.0
                speech_sec = 0.0

                with sd.InputStream(
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype="float32",
                    blocksize=block_samples,
                ) as stream:
                    if on_status:
                        on_status("Nasłuchuję (możesz mówić)...")

                    while not stop_event.is_set():
                        data, overflowed = stream.read(block_samples)
                        if overflowed:
                            continue
                        chunk = np.squeeze(data).copy()
                        rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0

                        if not speaking:
                            pre_buffer.append(chunk)
                            if len(pre_buffer) > pre_roll_blocks:
                                pre_buffer.pop(0)
                            if rms >= rms_threshold:
                                speaking = True
                                speech_frames = list(pre_buffer)
                                speech_sec = sum(len(c) for c in speech_frames) / SAMPLE_RATE
                                silence_sec = 0.0
                                if on_status:
                                    on_status("Wykryto mowę, nagrywam...")
                        else:
                            speech_frames.append(chunk)
                            speech_sec += block_sec
                            if rms < rms_threshold:
                                silence_sec += block_sec
                            else:
                                silence_sec = 0.0

                            if silence_sec >= silence_after_speech_sec or speech_sec >= max_utterance_sec:
                                if speech_sec >= 0.45:
                                    return np.concatenate(speech_frames)
                                speaking = False
                                speech_frames.clear()
                                silence_sec = 0.0
                                if on_status:
                                    on_status("Nasłuchuję (możesz mówić)...")

            except Exception:
                if stop_event.is_set():
                    return None
                if on_status:
                    on_status("Brak mikrofonu – ponawiam próbę za 3 s...")
                self.refresh_audio_devices()
                stop_event.wait(3.0)

        return None


def normalize_pl(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"[.,!?-]", " ", t)
    t = re.sub(r"\b(na|bije|bierze|z|do|szach|mat)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    words = [NUMBER_FIXES.get(w, LETTER_FIXES.get(w, w)) for w in t.split()]
    out = " ".join(words)
    out = re.sub(r"\b([a-h])\s+([1-8])\b", r"\1\2", out)
    return out


def _pick_preferred_move(moves: list[chess.Move]) -> chess.Move | None:
    if not moves:
        return None
    if len(moves) == 1:
        return moves[0]
    queen_promos = [m for m in moves if m.promotion == chess.QUEEN]
    if len(queen_promos) == 1:
        return queen_promos[0]
    return None


def parse_voice_command(transcript: str, board: chess.Board) -> tuple[str | None, chess.Move | None]:
    raw_lower = re.sub(r"[.,!?]+$", "", transcript.lower().strip())

    if any(kw in raw_lower for kw in RESIGN_KEYWORDS) or re.search(r"\b(poddaj\w*|rezygnuj\w*)\b", raw_lower):
        return "resign", None

    if any(kw in raw_lower for kw in DRAW_KEYWORDS) or "remis" in raw_lower:
        return "draw", None

    text = normalize_pl(transcript)

    if "roszad" in text:
        is_long = bool(re.search(r"\b(duż|dług|wielk)", text))
        for m in board.legal_moves:
            if is_long and board.is_queenside_castling(m):
                return "move", m
            if not is_long and board.is_kingside_castling(m):
                return "move", m

    phrases: dict[str, list[chess.Move]] = {}
    for move in board.legal_moves:
        piece = board.piece_at(move.from_square)
        if not piece:
            continue
        dst = chess.square_name(move.to_square)
        src = chess.square_name(move.from_square)
        for label in (f"{src} {dst}", f"{src}{dst}"):
            phrases.setdefault(label, []).append(move)
        for name in PIECE_NAMES_PL[piece.piece_type]:
            label = f"{name} {dst}".strip()
            phrases.setdefault(label, []).append(move)

    if text in phrases:
        picked = _pick_preferred_move(phrases[text])
        if picked is not None:
            return "move", picked

    best = difflib.get_close_matches(text, phrases.keys(), n=1, cutoff=0.68)
    if best:
        picked = _pick_preferred_move(phrases[best[0]])
        if picked is not None:
            return "move", picked

    return None, None


def parse_confirmation_voice(transcript: str) -> bool | None:
    text = re.sub(r"[.,!?]+", " ", transcript.lower().strip())
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None

    if any(re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", text) for kw in DECLINE_KEYWORDS):
        return False
    if any(re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", text) for kw in ACCEPT_KEYWORDS):
        return True
    return None
