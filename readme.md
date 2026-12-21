# LichessVoice

Aplikacja desktopowa dla Windows do obsługi partii korespondencyjnych na **Lichess** za pomocą **głosu** (po polsku) oraz interaktywnej szachownicy SVG. Działa w tle w zasobniku systemowym (tray), pojawia się w prawym górnym rogu ekranu na wierzchu (bez wymuszania fokusu — nie przerywa gry) i wymaga dwuetapowego potwierdzenia każdej akcji.

## Główne funkcje

- **Automatyczne sprawdzanie partii w tle** – cyklicznie odpytuje API Lichess o partie korespondencyjne, w których przyszła Twoja tura.
- **Sterowanie głosem offline (`faster-whisper`)** – automatyczne wykrywanie mowy (VAD po RMS), odporne na długą ciszę przed komendą oraz na podłączenie mikrofonu dopiero po pojawieniu się okna.
- **Dwuetapowe potwierdzanie** – wykonanie ruchu, propozycja/akceptacja remisu oraz poddanie partii wymagają potwierdzenia głosem, przyciskiem lub skrótem klawiszowym (`Enter` / `Esc`).
- **Interaktywna szachownica SVG** – obsługa kliknięć myszą (w tym podgląd legalnych ruchów i wybór figury przy promocji pionka).
- **Okno bez kradzieży fokusu** – pojawia się w prawym górnym rogu z opcją *Zawsze na wierzchu*, ale nie przechwytuje klawiatury ani myszy podczas grania w inne gry.
- **Ustawienia i zasobnik systemowy (`pystray`)** – domyślne okno *Ustawienia* z zapisem do `settings.json` oraz ikona w trayu do przywracania okna, ręcznego sprawdzenia partii i zamykania aplikacji.

## Komendy głosowe (PL)

### Wykonywanie akcji
- **Ruchy figur i pionków:** np. *"skoczek f3"*, *"goniec c4"*, *"hetman h5"*, *"e4"*, *"e2 e4"*
- **Roszada:** *"mała roszada"*, *"duża roszada"*
- **Remis:** *"remis"*, *"proponuję remis"*, *"zaproponuj remis"*, *"akceptuję remis"*, *"przyjmuję remis"*
- **Poddanie:** *"poddaję się"*, *"poddaj"*, *"rezygnuję"*, *"koniec partii"*

### Potwierdzanie akcji
- **Akceptacja:** *"zgadzam się"*, *"akceptuję"*, *"przyjmuję"*, *"dobrze"*, *"okej"*, *"ok"*
- **Odrzucenie:** *"nie zgadzam się"*, *"odrzucam"*, *"nie akceptuję"*, *"nie przyjmuję"*, *"nie"*, *"nie okej"*

## Wymagania

- Python 3.10+ (zalecane lokalne środowisko `.venv`)
- Windows (ikona w zasobniku systemowym `pystray` i obsługa Z-order)
- Token API Lichess z uprawnieniami do gry (`board:play`)
- Mikrofon (może zostać podłączony dopiero po wyświetleniu okna z partią)
