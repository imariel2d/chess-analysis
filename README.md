# ♟️ Offline Voice Chess Assistant

A fully **offline** chess analysis assistant with a desktop UI. Enter moves by
**dragging pieces**, **typing** (natural language *or* algebraic), or **speaking**
them — the app tracks the position, shows an **eval bar**, and tells you
Stockfish's **best move** (on screen and, optionally, out loud).

No internet, no API keys, no cost. Everything runs locally on your Mac.

## Screenshots

> Generate these yourself with `./venv/bin/python scripts/make_screenshots.py`
> (needs Screen Recording permission — see [Screenshots](#regenerating-the-screenshots)).

| Start position | Mid-game |
|---|---|
| ![Start](assets/01_start.png) | ![Mid-game](assets/02_midgame.png) |

| Legal-move highlights | Flipped board |
|---|---|
| ![Legal moves](assets/03_legalmoves.png) | ![Flipped](assets/04_flipped.png) |

## Features

- **Drag-and-drop pieces** like a real board, with **legal-move highlights**
  (dots for quiet moves, red tint for captures). Illegal drops snap back;
  promotions auto-queen.
- **Eval bar** down the left side (white fills from White's side of the board),
  with a numeric readout (`+0.4`, `-1.2`, `M3`).
- **WHITE | BLACK move table** that fills in as you play.
- **Best move** shown for the side to move, plus a **▶ Play Best Move** button
  that plays it with one click (walk through a whole line, or let the engine
  play itself).
- **Voice input** (🎤 Mic toggle) — say *"knight to f3"*, *"pawn takes e5"*,
  *"castle kingside"*. Fully offline via Vosk.
- **Spoken replies** (🔊 Voice toggle) — hear the best move announced; toggle it
  off any time (even mid-sentence).
- **Switch Sides** to flip the board, **Undo**, and **New Game**.
- Soft, low-contrast theme that's easy on the eyes.

## Requirements

- macOS (uses the built-in speech synthesizer for spoken replies)
- Python 3
- [Stockfish](https://stockfishchess.org/) engine
- Tk (for the desktop UI)

## Setup

```bash
brew install stockfish
brew install python-tk@3.14        # for the desktop UI
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

The Vosk speech model (for voice input) lives in
`models/vosk-model-small-en-us-0.15/`. If it's missing, download it:

```bash
mkdir -p models && cd models
curl -L -o m.zip https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
unzip m.zip && rm m.zip
```

## Run

### Desktop UI (recommended)

```bash
./venv/bin/python chess_ui.py
```

- **Drag** a piece to move it, or **type** a move in the box and press Enter.
- Click **🎤 Mic: OFF** to turn on voice input, then just speak your move.
- Click **🔊 Voice** to mute/unmute spoken replies.
- **▶ Play Best Move** plays the engine's suggestion.
- **Undo** · **Switch Sides ⇅** · **New Game**.

This is an **analysis assistant**: you narrate *both* sides' moves, and after
each one it suggests the best reply for whoever is to move. Watch the prompt /
turn label so you don't enter a move for the wrong color.

### Terminal (no GUI)

```bash
./venv/bin/python main.py             # type moves, spoken replies
./venv/bin/python main.py --voice     # speak moves (mic) + spoken replies
./venv/bin/python main.py --no-voice  # text only, silent
./venv/bin/python main.py --think 1.0 # stronger analysis (1s/move)
```

Type moves in natural language *or* algebraic (`Nf3`, `e4`). Commands:
`undo` · `position` · `fen` · `help` · `quit`.

## How it works

```
chess-bot/
├── chess_ui.py            desktop UI (board, eval bar, move table, controls)
├── main.py                terminal loop: listen → match → engine → speak
├── chess_engine/
│   ├── board.py           GameState: python-chess wrapper, undo
│   ├── matcher.py         natural language → legal move  (the clever bit)
│   └── stockfish.py       Stockfish wrapper: best move + eval
├── speech/
│   ├── speaker.py         offline text-to-speech (macOS)
│   └── recognizer.py      offline speech-to-text (Vosk) + chess grammar
└── scripts/
    └── make_screenshots.py  regenerate the README screenshots
```

**The matcher never trusts text to be valid notation.** It asks python-chess
for every *legal* move in the position and scores each against what you said or
typed, so mishearings and loose phrasing that don't fit any legal move are
discarded automatically. Ambiguity (e.g. two knights that can reach a square)
is detected and reported.

**Engine access is serialized.** python-chess's engine is not thread-safe, so
all analysis goes through a single background worker thread that always analyses
the latest position and skips stale intermediate ones. This keeps the UI
responsive without corrupting the engine.

## Voice input

Voice uses Vosk with a constrained chess-only vocabulary (`CHESS_GRAMMAR` in
`speech/recognizer.py`), so it can't mishear "bishop" as "fish shop". If single
letters are shaky ("b" vs "d"), the NATO fallback words are already in the
grammar — say *"bravo five"* instead of *"b five"*. For higher accuracy, swap in
the larger Vosk model (`vosk-model-en-us-0.22`, ~1.8GB) and point `Recognizer`
at it.

## Regenerating the screenshots

```bash
./venv/bin/python scripts/make_screenshots.py
```

This drives the UI through four states and writes `assets/*.png`. It needs
macOS **Screen Recording** permission for your terminal app:
**System Settings ▸ Privacy & Security ▸ Screen Recording** → enable your
terminal (Terminal, iTerm, VS Code, etc.), then restart it. Without the
permission, `screencapture` fails with *"could not create image from display"*.
