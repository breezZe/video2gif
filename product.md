# Video2GIF

A convenient tool to transform video files into animated GIFs with precise timeline control, live preview, and batch processing.

## Features

- **Drag & Drop** — Drag video files directly onto the window to load them
- **Timeline Selection** — Visual timeline with draggable handles for precise start/end range selection
- **Frame Stepping** — Step forward/backward by individual frames using arrow keys for pixel-perfect cuts
- **Live Preview** — Instant GIF preview with auto-refresh on parameter changes (toggleable)
- **Quality Presets** — One-click switching between Small File / Balanced / High Quality modes
- **Size Estimation** — Real-time file size estimate based on current encoding parameters
- **Speed Control** — Playback speed from 0.25× (slow motion) to 4× (time-lapse), shorter GIF with smaller file
- **Video Info Panel** — Displays resolution, codec, frame rate, bitrate on load
- **Keyboard Shortcuts** — Space to play/pause, ←→ for frame stepping, I/O for in/out points, Ctrl+E to export
- **Dark Mode** — Light/dark theme toggle, auto-detects system preference on startup
- **Recent Files** — Quick access to recently opened videos via menu bar
- **Batch Processing** — Queue multiple videos with parallel encoding (2 concurrent), skip-on-error, and results summary
- **Format Support** — MP4, MOV, AVI, WebM, MKV, M4V

## Keyboard Shortcuts

| Key | Action |
| --- | ------ |
| `Space` | Play / Pause |
| `←` `→` | Step back / forward by one frame |
| `I` | Set range start (in point) at playhead |
| `O` | Set range end (out point) at playhead |
| `Ctrl+E` | Export GIF |

## Getting Started

1. Open Video2GIF
2. Drag-and-drop a video file or click "选择视频" to browse
3. Use the timeline to select the desired clip range
4. Adjust FPS, width, and palette settings as needed
5. Preview the GIF output and tweak parameters
6. Export your GIF

## System Requirements

- Python 3.12 or later
- FFmpeg (with ffmpeg and ffprobe in PATH)
- macOS / Windows / Linux
- 4 GB RAM minimum

## License

MIT License
