# Drum Sheet Organizer

Turn scrolling drum-sheet videos into clean, printable A4 PDFs — automatically and locally, with no manual screenshots.

Paste a Bilibili video link or choose a local video. The app captures the original score frames, removes duplicates and overlaps, stitches them into a continuous chart, lays it out on A4 pages, and downloads a ready-to-print PDF.

> The PDF only places original video frames on A4 pages. It does not recognize, rewrite, or re-engrave any notes.

## Features

- **One-click workflow:** link or local video → **Generate PDF** → download
- **Bilibili links:** full URLs, short links, `BV`/`av` IDs, and share text containing a BV ID
- **Local videos:** MP4, WebM, MOV; drag and drop is supported
- **Contiguous layout:** overlapping rows are removed so bar numbers do not repeat; pages are filled in order
- **Print-ready A4:** portrait pages with the song title and page number in the footer
- **Progress and cancel:** live status, elapsed time, and a **Cancel** button; errors are shown in plain language
- **Local cache:** a downloaded video is reused for the same link
- **Runs offline after download:** no account, no cloud service; videos stay on your computer

## How to use

### Run the executable (Windows 64-bit, recommended)

1. Download [`DrumSheetOrganizer.exe`](https://github.com/Liyytt/drum-sheet-organizer/releases/download/v1.0.0/DrumSheetOrganizer.exe) (about 62 MB) and put it in a writable folder (for example Desktop or Documents).
2. Double-click `DrumSheetOrganizer.exe`.
3. A console window opens and your browser opens `http://127.0.0.1:18765/`.
4. Paste a Bilibili link / BV ID, or click **Choose local video** (or drag a video onto the card).
5. Click **Generate PDF** and wait. The PDF downloads automatically when finished; if the download is blocked, click **Download PDF**.
6. Keep the console window open while using the app. Closing it stops the service.

If Windows SmartScreen appears on first launch, click **More info → Run anyway** (the executable is unsigned).

### Run from source (Windows, Python 3.10+)

1. Install Python 3.10 or newer and make sure it is on `PATH`.
2. Double-click `start.bat`. On first run it installs the required packages into `vendor\` automatically.
3. Your browser opens `http://127.0.0.1:18765/` — use it the same way as above.

## Project structure

```
.
├── DrumSheetOrganizer.exe      # Standalone Windows x64 executable (download from Releases)
├── drum-sheet-organizer.html   # Web page: interface, frame capture, stitching and PDF creation
├── server.py                   # Local backend on 127.0.0.1:18765: serves the page and downloads videos
├── start.bat                   # One-click launcher for running from source
├── README.md                   # This file
├── USAGE.md                    # Quick usage card
└── .gitignore
```

The app creates two folders next to the executable (or next to `server.py` when run from source):

- `downloads/` — cached video files
- `data/` — job records and server status

Both can be deleted safely; they are recreated on the next run.

## Good to know

- Windows 64-bit only; macOS and Linux are not supported.
- Local videos must be playable in the browser; H.264 MP4 or WebM works best.
- Some Bilibili videos require login or premium membership and cannot be downloaded; use public videos.
- Very long videos take longer to analyze.
- Closing the page discards frames in memory; already downloaded PDFs are not affected.

## Copyright and responsible use

- The tool only captures original video frames and places them into a PDF; it does not re-engrave music.
- Drum-sheet arrangements, visual design, songs and recordings belong to their respective authors and publishers.
- Personal practice is typically a low-risk use case. Sharing, redistributing, publishing, selling or commercial use of generated PDFs or source videos may infringe copyright.
- Downloading from Bilibili may also conflict with its terms of service. Only process content you have the right to use.

## License

No license file is included. All rights reserved by the repository owner unless otherwise stated.
