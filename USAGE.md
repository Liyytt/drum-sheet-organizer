# Drum Sheet Organizer — Quick Usage

## Option 1: Standalone executable (no Python needed)

1. Download [`DrumSheetOrganizer.exe`](https://github.com/Liyytt/drum-sheet-organizer/releases/download/v1.0.0/DrumSheetOrganizer.exe) and double-click it.
2. A console window opens and your browser opens `http://127.0.0.1:18765/`.
3. Paste a Bilibili link or click **Choose local video**.
4. Click **Generate PDF** and wait for the download.
5. Keep the console window open while using the app; closing it stops the server.

If Windows shows a SmartScreen warning on first launch: **More info → Run anyway**.

## Option 2: Run from source

1. Install Python 3.10+ for Windows (tick "Add python.exe to PATH").
2. Double-click `start.bat`.
3. On first run it installs dependencies into `vendor\` automatically.
4. Use `http://127.0.0.1:18765/` in your browser.

## Tips

- The same Bilibili link is downloaded only once; cached videos live in `downloads\`.
- Use **Cancel** at any time during generation.
- If a cached video cannot be played, the app re-downloads it automatically once.
- Only process content you have the right to use.
