import io
import json
import os
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import cairosvg
import chess
import chess.variant
import chess.svg
import requests
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageTk

try:
    import pystray
except ImportError:
    pystray = None

from voice import VoiceRecognizer, parse_confirmation_voice, parse_voice_command

import sys

if not getattr(sys, "frozen", False):
    load_dotenv()


SETTINGS_FILE = Path(__file__).resolve().parent / "settings.json"
DEFAULT_CHECK_INTERVAL_MINUTES = 15
DEFAULT_BOARD_SIZE = 480
DEFAULT_MARGIN = 20
DEFAULT_WHISPER_MODEL = "small"


def load_settings() -> dict:
    defaults = {
        "api_key": os.getenv("API_KEY", "").strip(),
        "check_interval_minutes": DEFAULT_CHECK_INTERVAL_MINUTES,
        "board_size": DEFAULT_BOARD_SIZE,
        "margin": DEFAULT_MARGIN,
        "auto_listen": True,
        "always_on_top": True,
        "whisper_model": DEFAULT_WHISPER_MODEL,
    }
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                defaults.update(data)
        except Exception as exc:
            print(f"[Ustawienia] Błąd odczytu {SETTINGS_FILE}: {exc}")
    return defaults


def save_settings(settings: dict) -> None:
    SETTINGS_FILE.write_text(
        json.dumps(settings, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def create_tray_icon_image(size: int = 64) -> Image.Image:
    """Prosta ikona szachownicy do zasobnika systemowego."""
    img = Image.new("RGBA", (size, size), (30, 30, 35, 255))
    draw = ImageDraw.Draw(img)
    pad = 6
    cell = (size - 2 * pad) // 4
    for r in range(4):
        for c in range(4):
            color = (240, 235, 225, 255) if (r + c) % 2 == 0 else (75, 115, 153, 255)
            x0 = pad + c * cell
            y0 = pad + r * cell
            draw.rectangle([x0, y0, x0 + cell, y0 + cell], fill=color)
    return img


def get_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/x-ndjson",
    }


def get_my_turn_games(token: str, nb: int = 50) -> list[dict]:
    url = "https://lichess.org/api/account/playing"
    response = requests.get(
        url,
        headers=get_headers(token),
        params={"nb": nb},
        timeout=30,
    )
    response.raise_for_status()
    games = response.json().get("nowPlaying", [])
    return [
        game
        for game in games
        if game.get("isMyTurn") and game.get("speed") == "correspondence"
    ]


def fetch_game_state(token: str, game_id: str) -> tuple[chess.Board, dict]:
    """Pobiera pierwszy event (gameFull) ze strumienia partii i buduje planszę."""
    url = f"https://lichess.org/api/board/game/stream/{game_id}"
    with requests.get(url, headers=get_headers(token), stream=True, timeout=30) as response:
        response.raise_for_status()
        for line in response.iter_lines(decode_unicode=True):
            if not line:
                continue
            event = json.loads(line)
            if event.get("type") == "gameFull":
                initial_fen = event.get("initialFen", "startpos")
                moves_str = event.get("state", {}).get("moves", "")
                board = chess.Board() if initial_fen == "startpos" else chess.Board(initial_fen)
                for move_uci in moves_str.split():
                    board.push_uci(move_uci)
                return board, event
    raise RuntimeError(f"Nie udało się pobrać stanu partii {game_id}")


def make_move(token: str, game_id: str, move: str) -> dict:
    url = f"https://lichess.org/api/board/game/{game_id}/move/{move}"
    response = requests.post(url, headers=get_headers(token), timeout=30)
    response.raise_for_status()
    return response.json()


def offer_draw(token: str, game_id: str, accept: bool = True) -> dict:
    choice = "yes" if accept else "no"
    url = f"https://lichess.org/api/board/game/{game_id}/draw/{choice}"
    response = requests.post(url, headers=get_headers(token), timeout=30)
    response.raise_for_status()
    return response.json()


def resign_game(token: str, game_id: str) -> dict:
    url = f"https://lichess.org/api/board/game/{game_id}/resign"
    response = requests.post(url, headers=get_headers(token), timeout=30)
    response.raise_for_status()
    return response.json()


def render_svg_to_photoimage(
    board: chess.Board,
    my_color: str,
    selected_square: chess.Square | None = None,
    legal_targets: set[chess.Square] | None = None,
    pending_move: chess.Move | None = None,
    size: int = DEFAULT_BOARD_SIZE,
) -> ImageTk.PhotoImage:
    orientation = chess.BLACK if my_color == "black" else chess.WHITE

    display_board = board.copy()
    last_move = board.peek() if board.move_stack else None

    fill: dict[chess.Square, str] = {}
    if pending_move is not None:
        display_board.push(pending_move)
        last_move = pending_move
        fill[pending_move.from_square] = "#f59e0b88"
        fill[pending_move.to_square] = "#22c55e88"
    else:
        if legal_targets:
            for sq in legal_targets:
                fill[sq] = "#3b82f688"
        if selected_square is not None:
            fill[selected_square] = "#f59e0b99"

    check_square = display_board.king(display_board.turn) if display_board.is_check() else None

    svg_str = chess.svg.board(
        board=display_board,
        orientation=orientation,
        lastmove=last_move,
        check=check_square,
        fill=fill,
        size=size,
        coordinates=True,
    )
    png_bytes = cairosvg.svg2png(bytestring=svg_str.encode("utf-8"))
    image = Image.open(io.BytesIO(png_bytes))
    return ImageTk.PhotoImage(image)


def ask_promotion_piece(parent: tk.Tk) -> str | None:
    """Proste okno wyboru figury przy promocji pionka."""
    dialog = tk.Toplevel(parent)
    dialog.title("Promocja pionka")
    dialog.transient(parent)
    dialog.grab_set()
    dialog.resizable(False, False)

    choice: dict[str, str | None] = {"value": None}

    ttk.Label(dialog, text="Wybierz figurę:", padding=(16, 12, 16, 8)).pack()
    btns = ttk.Frame(dialog, padding=(12, 0, 12, 12))
    btns.pack()

    options = [("Hetman (Q)", "q"), ("Wieża (R)", "r"), ("Goniec (B)", "b"), ("Skoczek (N)", "n")]
    for text, code in options:
        def _pick(c=code):
            choice["value"] = c
            dialog.destroy()
        ttk.Button(btns, text=text, command=_pick).pack(side=tk.LEFT, padx=3)

    parent.wait_window(dialog)
    return choice["value"]


class LichessNotifierApp:
    def __init__(self, token: str | None = None):
        self.settings = load_settings()
        if token:
            self.settings["api_key"] = token.strip()

        self.token: str = self.settings.get("api_key", "").strip()
        self.board_size: int = int(self.settings.get("board_size", DEFAULT_BOARD_SIZE))
        self.margin: int = int(self.settings.get("margin", DEFAULT_MARGIN))
        self.check_interval_seconds: int = max(
            10, int(float(self.settings.get("check_interval_minutes", DEFAULT_CHECK_INTERVAL_MINUTES)) * 60)
        )
        self.always_on_top: bool = bool(self.settings.get("always_on_top", True))

        self.root = tk.Tk()
        self.root.title("Lichess – Ustawienia i szachownica")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close_window)
        self.root.bind("<Return>", lambda _e: self.on_confirm_pending())
        self.root.bind("<Escape>", lambda _e: self.on_cancel_pending())

        self.games: list[dict] = []
        self.current_index = 0
        self.current_board: chess.Board | None = None
        self.current_color: str = "white"
        self.board_photo: ImageTk.PhotoImage | None = None

        self.selected_square: chess.Square | None = None
        self.legal_targets: set[chess.Square] = set()
        self.pending_action: str | None = None  # "move" | "draw" | "resign" | None
        self.pending_move: chess.Move | None = None
        self.busy = False

        # Cykl życia automatycznego nasłuchu (aktywne tylko przy widocznej szachownicy)
        self.auto_listen_enabled = bool(self.settings.get("auto_listen", True))
        self._listen_stop = threading.Event()
        self._listen_stop.set()
        self._listen_thread: threading.Thread | None = None

        self._poll_wake = threading.Event()
        self._app_closing = False
        self._tray_icon = None

        whisper_model = self.settings.get("whisper_model", DEFAULT_WHISPER_MODEL)
        self.voice = VoiceRecognizer(model_size=whisper_model, device="cpu", compute_type="int8")

        self._build_ui()
        self._load_settings_into_form()

        # Domyślnie otwieramy zakładkę Ustawienia
        self.notebook.select(self.settings_tab)

        # Ładowanie modelu faster-whisper w tle po starcie aplikacji
        threading.Thread(target=self.voice._get_model, daemon=True).start()

        self.worker = threading.Thread(target=self._background_loop, daemon=True)
        self.worker.start()

        self._start_tray_icon()

    def _start_tray_icon(self):
        if pystray is None:
            print("[Tray] Brak pakietu pystray – użyj `pip install pystray`, aby przywracać okno z zasobnika.")
            return

        menu = pystray.Menu(
            pystray.MenuItem("Ustawienia", lambda _icon, _item: self.root.after(0, self.show_settings)),
            pystray.MenuItem("Szachownica", lambda _icon, _item: self.root.after(0, self.show_board_tab)),
            pystray.MenuItem("Sprawdź teraz", lambda _icon, _item: self.root.after(0, self.on_check_now)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Wyjdź", lambda _icon, _item: self.root.after(0, self.quit_app)),
        )
        icon = pystray.Icon(
            "lichess_voice_notifier",
            create_tray_icon_image(),
            "Lichess – Szachownica",
            menu,
        )
        self._tray_icon = icon
        threading.Thread(target=icon.run, daemon=True).start()

    def _build_ui(self):
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self.settings_tab = ttk.Frame(self.notebook, padding=16)
        self.board_tab = ttk.Frame(self.notebook, padding=12)

        self.notebook.add(self.settings_tab, text="Ustawienia")
        self.notebook.add(self.board_tab, text="Szachownica")

        self._build_settings_tab()
        self._build_board_tab()

    def _build_settings_tab(self):
        grid = ttk.Frame(self.settings_tab)
        grid.pack(fill=tk.X)
        grid.columnconfigure(1, weight=1)

        # Klucz API
        ttk.Label(grid, text="Klucz API Lichess:").grid(row=0, column=0, sticky="w", pady=(0, 8), padx=(0, 10))
        token_row = ttk.Frame(grid)
        token_row.grid(row=0, column=1, sticky="ew", pady=(0, 8))
        token_row.columnconfigure(0, weight=1)

        self.api_key_var = tk.StringVar()
        self.api_key_entry = ttk.Entry(token_row, textvariable=self.api_key_var, show="*", width=42)
        self.api_key_entry.grid(row=0, column=0, sticky="ew")

        self.show_key_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            token_row,
            text="Pokaż",
            variable=self.show_key_var,
            command=self._toggle_api_key_visibility,
        ).grid(row=0, column=1, padx=(8, 0))

        # Interwał sprawdzania (minuty)
        ttk.Label(grid, text="Interwał sprawdzania (min):").grid(row=1, column=0, sticky="w", pady=(0, 8), padx=(0, 10))
        self.interval_var = tk.StringVar()
        ttk.Entry(grid, textvariable=self.interval_var, width=12).grid(row=1, column=1, sticky="w", pady=(0, 8))

        # Rozmiar planszy
        ttk.Label(grid, text="Rozmiar planszy (px):").grid(row=2, column=0, sticky="w", pady=(0, 8), padx=(0, 10))
        self.board_size_var = tk.StringVar()
        ttk.Entry(grid, textvariable=self.board_size_var, width=12).grid(row=2, column=1, sticky="w", pady=(0, 8))

        # Margines od prawego górnego rogu
        ttk.Label(grid, text="Margines rogu (px):").grid(row=3, column=0, sticky="w", pady=(0, 8), padx=(0, 10))
        self.margin_var = tk.StringVar()
        ttk.Entry(grid, textvariable=self.margin_var, width=12).grid(row=3, column=1, sticky="w", pady=(0, 8))

        # Model Whisper
        ttk.Label(grid, text="Model Whisper:").grid(row=4, column=0, sticky="w", pady=(0, 12), padx=(0, 10))
        self.whisper_model_var = tk.StringVar()
        ttk.Combobox(
            grid,
            textvariable=self.whisper_model_var,
            values=["tiny", "base", "small", "medium"],
            state="readonly",
            width=12,
        ).grid(row=4, column=1, sticky="w", pady=(0, 12))

        # Checkboxy
        self.auto_listen_var = tk.BooleanVar()
        ttk.Checkbutton(
            self.settings_tab,
            text="Automatyczny nasłuch głosowy po pojawieniu się partii",
            variable=self.auto_listen_var,
        ).pack(anchor="w", pady=(0, 6))

        self.always_on_top_var = tk.BooleanVar()
        ttk.Checkbutton(
            self.settings_tab,
            text="Pokazuj okno na wierzchu (bez wymuszania fokusu)",
            variable=self.always_on_top_var,
        ).pack(anchor="w", pady=(0, 14))

        # Przyciski akcji
        btn_row = ttk.Frame(self.settings_tab)
        btn_row.pack(fill=tk.X)

        ttk.Button(btn_row, text="Zapisz ustawienia", command=self.on_save_settings).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_row, text="Sprawdź teraz", command=self.on_check_now).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btn_row, text="Minimalizuj do tła", command=self.hide_window).pack(side=tk.RIGHT)

        tray_hint = (
            "Kliknij ikonę w zasobniku systemowym (tray), aby przywrócić okno."
            if pystray is not None
            else "Uwaga: zainstaluj pystray, aby mieć ikonę w zasobniku systemowym."
        )
        self.settings_status = ttk.Label(
            self.settings_tab,
            text=f"Plik konfiguracji: {SETTINGS_FILE.name} | {tray_hint}",
            foreground="#555",
        )
        self.settings_status.pack(anchor="w", pady=(14, 0))

    def _build_board_tab(self):
        self.info_label = ttk.Label(self.board_tab, text="Brak aktywnej partii.", font=("Segoe UI", 11, "bold"))
        self.info_label.pack(pady=(0, 8))

        self.board_canvas = tk.Canvas(
            self.board_tab, width=self.board_size, height=self.board_size, highlightthickness=0
        )
        self.board_canvas.pack()
        self.board_canvas.bind("<Button-1>", self.on_board_click)

        confirm_frame = ttk.Frame(self.board_tab, padding=(0, 10, 0, 0))
        confirm_frame.pack(fill=tk.X)

        self.pending_label = ttk.Label(
            confirm_frame,
            text="Brak akcji do zatwierdzenia",
            font=("Segoe UI", 10, "bold"),
        )
        self.pending_label.pack(side=tk.LEFT)

        self.cancel_btn = ttk.Button(
            confirm_frame, text="Anuluj (Esc)", command=self.on_cancel_pending, state=tk.DISABLED
        )
        self.cancel_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.confirm_btn = ttk.Button(
            confirm_frame, text="Zatwierdź (Enter)", command=self.on_confirm_pending, state=tk.DISABLED
        )
        self.confirm_btn.pack(side=tk.RIGHT)

        actions_frame = ttk.Frame(self.board_tab, padding=(0, 8, 0, 0))
        actions_frame.pack(fill=tk.X)

        self.voice_toggle_btn = ttk.Button(
            actions_frame,
            text="Pauzuj nasłuch" if self.auto_listen_enabled else "Wznów nasłuch",
            command=self.toggle_auto_listen,
        )
        self.voice_toggle_btn.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(actions_frame, text="Odśwież", command=self.on_refresh).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(actions_frame, text="Zaproponuj remis", command=self.request_draw_confirmation).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(actions_frame, text="Poddaj się", command=self.request_resign_confirmation).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self.next_btn = ttk.Button(actions_frame, text="Następna partia →", command=self.on_next_game, state=tk.DISABLED)
        self.next_btn.pack(side=tk.RIGHT)

        self.status_label = ttk.Label(
            self.board_tab,
            text="Oczekiwanie na nasłuch...",
            foreground="#555",
        )
        self.status_label.pack(pady=(8, 0), anchor="w")

    def _load_settings_into_form(self):
        self.api_key_var.set(self.settings.get("api_key", ""))
        self.interval_var.set(str(self.settings.get("check_interval_minutes", DEFAULT_CHECK_INTERVAL_MINUTES)))
        self.board_size_var.set(str(self.settings.get("board_size", DEFAULT_BOARD_SIZE)))
        self.margin_var.set(str(self.settings.get("margin", DEFAULT_MARGIN)))
        self.whisper_model_var.set(self.settings.get("whisper_model", DEFAULT_WHISPER_MODEL))
        self.auto_listen_var.set(bool(self.settings.get("auto_listen", True)))
        self.always_on_top_var.set(bool(self.settings.get("always_on_top", True)))

    def _toggle_api_key_visibility(self):
        self.api_key_entry.config(show="" if self.show_key_var.get() else "*")

    def on_save_settings(self):
        api_key = self.api_key_var.get().strip()
        try:
            interval_min = float(self.interval_var.get().replace(",", "."))
            board_size = int(self.board_size_var.get())
            margin = int(self.margin_var.get())
        except ValueError:
            messagebox.showerror("Błąd", "Interwał, rozmiar planszy i margines muszą być liczbami.")
            return

        if interval_min <= 0 or board_size < 240 or margin < 0:
            messagebox.showerror("Błąd", "Podaj poprawne wartości (rozmiar planszy >= 240, interwał > 0).")
            return

        whisper_model = self.whisper_model_var.get() or DEFAULT_WHISPER_MODEL
        model_changed = whisper_model != self.voice.model_size

        updated = {
            "api_key": api_key,
            "check_interval_minutes": interval_min,
            "board_size": board_size,
            "margin": margin,
            "auto_listen": bool(self.auto_listen_var.get()),
            "always_on_top": bool(self.always_on_top_var.get()),
            "whisper_model": whisper_model,
        }
        save_settings(updated)
        self.settings = updated

        self.token = api_key
        self.check_interval_seconds = max(10, int(interval_min * 60))
        self.board_size = board_size
        self.margin = margin
        self.always_on_top = updated["always_on_top"]
        self.auto_listen_enabled = updated["auto_listen"]

        self.board_canvas.config(width=self.board_size, height=self.board_size)
        self.voice_toggle_btn.config(text="Pauzuj nasłuch" if self.auto_listen_enabled else "Wznów nasłuch")

        if model_changed:
            self._stop_auto_listen()
            self.voice = VoiceRecognizer(model_size=whisper_model, device="cpu", compute_type="int8")
            threading.Thread(target=self.voice._get_model, daemon=True).start()

        if self.games and self.current_board:
            self._redraw_board()
            if self.auto_listen_enabled:
                self._start_auto_listen()

        self._poll_wake.set()
        self.settings_status.config(text="Zapisano ustawienia.")

    def on_check_now(self):
        self.token = self.api_key_var.get().strip()
        if not self.token:
            self.show_settings()
            messagebox.showwarning("Brak klucza API", "Najpierw wpisz i zapisz klucz API Lichess.")
            return
        self.settings_status.config(text="Sprawdzanie partii na Lichess...")
        self._poll_wake.set()

    def _start_auto_listen(self):
        if not self.auto_listen_enabled:
            return
        if self._listen_thread and self._listen_thread.is_alive():
            return
        self._listen_stop.clear()
        self._listen_thread = threading.Thread(target=self._auto_listen_loop, daemon=True)
        self._listen_thread.start()

    def _stop_auto_listen(self):
        self._listen_stop.set()

    def toggle_auto_listen(self):
        self.auto_listen_enabled = not self.auto_listen_enabled
        self.settings["auto_listen"] = self.auto_listen_enabled
        self.auto_listen_var.set(self.auto_listen_enabled)
        save_settings(self.settings)

        if self.auto_listen_enabled:
            self.voice_toggle_btn.config(text="Pauzuj nasłuch")
            self._start_auto_listen()
            self.status_label.config(text="Wznowiono automatyczny nasłuch.")
        else:
            self.voice_toggle_btn.config(text="Wznów nasłuch")
            self._stop_auto_listen()
            self.status_label.config(text="Nasłuch głosowy wstrzymany.")

    def _auto_listen_loop(self):
        while not self._listen_stop.is_set() and not self._app_closing:
            if self.busy or self.current_board is None or not self.games:
                time.sleep(0.25)
                continue

            board_snapshot = self.current_board.copy()
            awaiting_confirmation = self.pending_action is not None

            pcm = self.voice.listen_for_utterance(
                stop_event=self._listen_stop,
                on_status=lambda msg: self.root.after(0, self.status_label.config, {"text": msg}),
            )
            if pcm is None or self._listen_stop.is_set():
                break

            if self.busy or self.current_board is None:
                continue

            self.root.after(0, self.status_label.config, {"text": "Rozpoznaję mowę..."})

            try:
                transcript = self.voice.transcribe_pcm(pcm)
                if not transcript or self._listen_stop.is_set():
                    continue
                if awaiting_confirmation:
                    decision = parse_confirmation_voice(transcript)
                    self.root.after(0, self._apply_confirmation_voice, transcript, decision)
                else:
                    action, move = parse_voice_command(transcript, board_snapshot)
                    self.root.after(0, self._apply_voice_result, transcript, action, move)
            except Exception as exc:
                self.root.after(0, self._after_voice_err, f"Błąd rozpoznawania głosu: {exc}")

    def _background_loop(self):
        while not self._app_closing:
            self._poll_wake.clear()
            token = self.token
            if token:
                try:
                    games = get_my_turn_games(token)
                    if games:
                        self.root.after(0, self.show_games, games)
                    else:
                        self.root.after(0, self.settings_status.config, {"text": "Brak partii z Twoim ruchem."})
                except requests.RequestException as exc:
                    print(f"[Błąd API] {exc}")
                    self.root.after(0, self.settings_status.config, {"text": f"Błąd API: {exc}"})
                except Exception as exc:
                    print(f"[Błąd] {exc}")

            self._poll_wake.wait(self.check_interval_seconds)

    def show_settings(self):
        self._stop_auto_listen()
        self.notebook.select(self.settings_tab)
        self.root.state("normal")
        self.root.deiconify()
        self._place_top_right(margin=self.margin)
        self.root.attributes("-topmost", self.always_on_top)
        self.root.lift()

    def show_board_tab(self):
        self.notebook.select(self.board_tab)
        self.root.state("normal")
        self.root.deiconify()
        self._place_top_right(margin=self.margin)
        self.root.attributes("-topmost", self.always_on_top)
        self.root.lift()
        if self.games and self.current_board:
            self._start_auto_listen()

    def show_games(self, games: list[dict]):
        self.games = games
        self.current_index = 0
        self._load_current_game()

        self.notebook.select(self.board_tab)
        self.root.state("normal")
        self.root.deiconify()
        self._place_top_right(margin=self.margin)
        self.root.attributes("-topmost", self.always_on_top)
        self.root.lift()

        self.root.after(500, self._reassert_topmost)
        self.root.after(1500, self._reassert_topmost)

        self._start_auto_listen()

    def _reassert_topmost(self):
        if self._app_closing or str(self.root.state()) == "withdrawn":
            return
        self._place_top_right(margin=self.margin)
        self.root.attributes("-topmost", self.always_on_top)
        self.root.lift()

    def _clear_selection_and_pending(self):
        self.selected_square = None
        self.legal_targets.clear()
        self.pending_action = None
        self.pending_move = None
        self.confirm_btn.config(state=tk.DISABLED)
        self.cancel_btn.config(state=tk.DISABLED)
        self.pending_label.config(text="Brak akcji do zatwierdzenia")

    def _set_pending_action(self, action: str, move: chess.Move | None = None, prefix: str = ""):
        self.selected_square = None
        self.legal_targets.clear()
        self.pending_action = action
        self.pending_move = move if action == "move" else None

        self.confirm_btn.config(state=tk.NORMAL)
        self.cancel_btn.config(state=tk.NORMAL)

        if action == "move" and move is not None and self.current_board is not None:
            san = self.current_board.san(move)
            desc = f"Ruch: {san} ({move.uci()})"
        elif action == "draw":
            desc = "Remis (propozycja / akceptacja)"
        elif action == "resign":
            desc = "Poddanie partii"
        else:
            self._clear_selection_and_pending()
            return

        label_prefix = f"{prefix} – " if prefix else ""
        self.pending_label.config(text=f"Do zatwierdzenia ({label_prefix}{desc})")
        self.status_label.config(
            text="Powiedz „zgadzam się” / „nie zgadzam się” albo użyj przycisków."
        )
        self._redraw_board()

    def _load_current_game(self):
        if not self.games:
            self.hide_window()
            return

        game = self.games[self.current_index]
        game_id = game["gameId"]
        self.current_color = game.get("color", "white")
        opponent = game.get("opponent", {}).get("username", "Nieznany")

        self._clear_selection_and_pending()

        self.info_label.config(
            text=f"Partia {self.current_index + 1}/{len(self.games)} | ID: {game_id} | "
                 f"Przeciwnik: {opponent} | Grasz: {self.current_color}"
        )

        try:
            board, _ = fetch_game_state(self.token, game_id)
            self.current_board = board
            self._redraw_board()
            self.status_label.config(text="Kliknij bierkę lub powiedz ruch / „remis” / „poddaję się”.")
        except Exception as exc:
            self.status_label.config(text=f"Błąd pobierania partii: {exc}")

        self.next_btn.config(state=tk.NORMAL if len(self.games) > 1 else tk.DISABLED)

    def _redraw_board(self):
        if not self.current_board:
            return
        self.board_photo = render_svg_to_photoimage(
            board=self.current_board,
            my_color=self.current_color,
            selected_square=self.selected_square,
            legal_targets=self.legal_targets,
            pending_move=self.pending_move if self.pending_action == "move" else None,
            size=self.board_size,
        )
        self.board_canvas.delete("all")
        self.board_canvas.create_image(0, 0, anchor=tk.NW, image=self.board_photo)

    def _coords_to_square(self, x: int, y: int) -> chess.Square | None:
        margin = self.board_size * 0.045
        inner = self.board_size - 2 * margin
        if x < margin or x > self.board_size - margin or y < margin or y > self.board_size - margin:
            return None

        col = int((x - margin) / (inner / 8))
        row = int((y - margin) / (inner / 8))
        col = max(0, min(7, col))
        row = max(0, min(7, row))

        if self.current_color == "black":
            file_idx = 7 - col
            rank_idx = row
        else:
            file_idx = col
            rank_idx = 7 - row

        return chess.square(file_idx, rank_idx)

    def on_board_click(self, event: tk.Event):
        if self.busy or not self.current_board or not self.games:
            return

        square = self._coords_to_square(event.x, event.y)
        if square is None:
            return

        my_turn = (self.current_color == "white" and self.current_board.turn == chess.WHITE) or (
            self.current_color == "black" and self.current_board.turn == chess.BLACK
        )
        if not my_turn:
            self.status_label.config(text="To nie jest Twoja tura w tej partii.")
            return

        if self.selected_square is not None and square in self.legal_targets:
            from_sq = self.selected_square
            move = chess.Move(from_sq, square)

            piece = self.current_board.piece_at(from_sq)
            if piece and piece.piece_type == chess.PAWN and chess.square_rank(square) in (0, 7):
                promo = ask_promotion_piece(self.root)
                if not promo:
                    return
                move = chess.Move(from_sq, square, promotion=chess.PIECE_SYMBOLS.index(promo))

            if move in self.current_board.legal_moves:
                self._set_pending_action("move", move=move, prefix="plansza")
                return

        self.pending_action = None
        self.pending_move = None
        self.confirm_btn.config(state=tk.DISABLED)
        self.cancel_btn.config(state=tk.DISABLED)
        self.pending_label.config(text="Brak akcji do zatwierdzenia")

        piece = self.current_board.piece_at(square)
        if piece is not None and piece.color == self.current_board.turn:
            targets = {m.to_square for m in self.current_board.legal_moves if m.from_square == square}
            if targets:
                self.selected_square = square
                self.legal_targets = targets
                self._redraw_board()
                self.status_label.config(
                    text=f"Wybrano {chess.square_name(square)} – kliknij podświetlone pole docelowe."
                )
                return

        self.selected_square = None
        self.legal_targets.clear()
        self._redraw_board()

    def request_draw_confirmation(self):
        if self.busy or not self.games:
            return
        self._set_pending_action("draw", prefix="przycisk")

    def request_resign_confirmation(self):
        if self.busy or not self.games:
            return
        self._set_pending_action("resign", prefix="przycisk")

    def _apply_confirmation_voice(self, transcript: str, decision: bool | None):
        if decision is True:
            self.status_label.config(text=f"Potwierdzono głosem: „{transcript}”")
            self.on_confirm_pending()
        elif decision is False:
            self.status_label.config(text=f"Odrzucono głosem: „{transcript}”")
            self.on_cancel_pending()
        else:
            self.status_label.config(
                text=f"Nie rozpoznano zgody/odmowy („{transcript}”). Powiedz „zgadzam się” lub „nie zgadzam się”."
            )

    def _apply_voice_result(self, transcript: str, action: str | None, move: chess.Move | None):
        if not self.current_board:
            return

        if action == "move" and move is not None and move in self.current_board.legal_moves:
            self._set_pending_action("move", move=move, prefix=f"głos: „{transcript}”")
        elif action == "draw":
            self._set_pending_action("draw", prefix=f"głos: „{transcript}”")
        elif action == "resign":
            self._set_pending_action("resign", prefix=f"głos: „{transcript}”")
        else:
            self.status_label.config(text=f"Nie rozpoznano komendy: „{transcript}”")

    def _after_voice_err(self, error_msg: str):
        self.status_label.config(text=error_msg)

    def on_cancel_pending(self):
        if self.busy or self.pending_action is None:
            return
        self._clear_selection_and_pending()
        self._redraw_board()
        self.status_label.config(text="Anulowano akcję. Możesz mówić dalej.")

    def on_confirm_pending(self):
        if self.busy or self.pending_action is None or not self.games:
            return

        action = self.pending_action
        game_id = self.games[self.current_index]["gameId"]

        if action == "move":
            if not self.pending_move or not self.current_board:
                return
            move_uci = self.pending_move.uci()
            san = self.current_board.san(self.pending_move)
            desc = f"{san} ({move_uci})"

            self._set_busy_for_submit(f"Wysyłanie ruchu {desc}...")

            def _move_worker():
                try:
                    make_move(self.token, game_id, move_uci)
                    self.root.after(0, self._after_action_ok, game_id, f"Wykonano ruch {desc}", True)
                except requests.RequestException as exc:
                    self.root.after(0, self._after_action_err, str(exc))

            threading.Thread(target=_move_worker, daemon=True).start()

        elif action == "draw":
            if not messagebox.askyesno(
                "Potwierdzenie remisu",
                f"Czy na pewno wysłać/zaakceptować propozycję remisu w partii {game_id}?",
            ):
                return

            self._set_busy_for_submit("Wysyłanie decyzji o remisie...")

            def _draw_worker():
                try:
                    offer_draw(self.token, game_id, accept=True)
                    self.root.after(
                        0, self._after_action_ok, game_id, "Wysłano/zaakceptowano propozycję remisu", False
                    )
                except requests.RequestException as exc:
                    self.root.after(0, self._after_action_err, str(exc))

            threading.Thread(target=_draw_worker, daemon=True).start()

        elif action == "resign":
            if not messagebox.askyesno(
                "Potwierdzenie poddania",
                f"Czy na pewno chcesz poddać partię {game_id}?",
            ):
                return

            self._set_busy_for_submit("Wysyłanie poddania partii...")

            def _resign_worker():
                try:
                    resign_game(self.token, game_id)
                    self.root.after(0, self._after_action_ok, game_id, "Partia została poddana", True)
                except requests.RequestException as exc:
                    self.root.after(0, self._after_action_err, str(exc))

            threading.Thread(target=_resign_worker, daemon=True).start()

    def _set_busy_for_submit(self, status_text: str):
        self.busy = True
        self.confirm_btn.config(state=tk.DISABLED)
        self.cancel_btn.config(state=tk.DISABLED)
        self.voice_toggle_btn.config(state=tk.DISABLED)
        self.status_label.config(text=status_text)

    def _after_action_ok(self, game_id: str, message: str, remove_game: bool):
        self.busy = False
        self.voice_toggle_btn.config(state=tk.NORMAL)
        self._clear_selection_and_pending()
        self.status_label.config(text=f"{message} ({game_id}).")

        if remove_game:
            self.games.pop(self.current_index)
            if not self.games:
                self.hide_window()
            else:
                self.current_index %= len(self.games)
                self._load_current_game()
        else:
            self._redraw_board()

    def _after_action_err(self, error_msg: str):
        self.busy = False
        self.voice_toggle_btn.config(state=tk.NORMAL)
        self._clear_selection_and_pending()
        self._redraw_board()
        messagebox.showerror("Błąd API", error_msg)

    def on_refresh(self):
        self._load_current_game()

    def on_next_game(self):
        if len(self.games) > 1:
            self.current_index = (self.current_index + 1) % len(self.games)
            self._load_current_game()

    def _place_top_right(self, margin: int = DEFAULT_MARGIN):
        self.root.update_idletasks()
        width = self.root.winfo_width() or self.root.winfo_reqwidth()
        screen_w = self.root.winfo_screenwidth()
        x = max(0, screen_w - width - margin)
        y = margin
        self.root.geometry(f"+{x}+{y}")

    def hide_window(self):
        self._stop_auto_listen()
        self.root.attributes("-topmost", False)
        self.root.withdraw()

    def on_close_window(self):
        self.hide_window()

    def quit_app(self):
        self._app_closing = True
        self._stop_auto_listen()
        self._poll_wake.set()
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        self.root.quit()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    app = LichessNotifierApp()
    app.run()
