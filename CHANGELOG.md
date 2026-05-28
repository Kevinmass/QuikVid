# Changelog — QuikVid

All notable changes to this project are documented in this file.

---

## [1.0.1] — 2026-05-28

### Fixed
- **`RUN.bat`**: Switched to **ComfyUI Portable** paths:
  - Root: `C:\ComfyUI_windows_portable\`
  - Python: `%ROOT%\python_embeded\python.exe`
  - Engine: `%ROOT%\ComfyUI\main.py`
  - No `--user-directory` needed (Portable uses default paths)
  - Added `PYTHONPATH` set to ComfyUI source directory
  - Added auto-install of Flask/Flask-CORS/Requests if missing
- **`main.py`**: Updated output path to `C:\ComfyUI_windows_portable\ComfyUI\output\`
- **`README.md`**: Rewritten setup instructions for ComfyUI Portable installation

## [1.0.2] — 2026-05-28

### Changed
- **`workflow.json`**: 
  - Replaced `SaveVideo` with `SaveImage` to avoid missing custom node errors (`VideoCombine` not available in vanilla ComfyUI 0.22.0). ComfyUI now saves individual frames instead of a video.
  - Fixed node connections for ComfyUI 0.22.0 API changes:
    - `ImageOnlyCheckpointLoader` now has 3 outputs: `[model(0), clip_vision(1), vae(2)]` (was 2 outputs).
    - `SVD_img2vid_Conditioning` now requires `vae` (from node 1, index 2), `clip_vision` (from node 1, index 1), and `image` (from node 3).
    - `VAEDecode` now connects `vae` to node 1, index 2.
  - `DYNAMIC_IMAGE_PATH` placeholder now expects just a filename (image must be in ComfyUI's `input/` folder).
- **`main.py`**: 
  - Replaced `locate_output_file` with `locate_output_files` (reads frame images from history).
  - Added `frames_to_video()` function that uses the `av` library (pyav, bundled with ComfyUI) to combine frames into an MP4 video with libx264 encoding.
  - Updated `/generate` to: submit workflow → get frames → combine into MP4 → serve video.
  - Added `COMFYUI_INPUT_DIR` and `COMFYUI_OUTPUT_DIR` constants for Portable paths.

## [1.0.0] — 2026-05-27

### Added

#### `workflow.json` — SVD Workflow Template
- Standalone JSON template for the Stable Video Diffusion (SVD-XT) workflow, extracted from the project spec.
- Contains 6 nodes: `ImageOnlyCheckpointLoader`, `SVD_img2vid_Conditioning`, `LoadImage`, `KSampler`, `VAEDecode`, `SaveVideo`.
- Uses a `DYNAMIC_IMAGE_PATH` placeholder that `main.py` replaces at runtime with the actual uploaded image path.
- Resolution fixed at 512×512 with 25 frames at 12 FPS (optimized for RTX 4050 6GB VRAM).

#### `main.py` — Python API Bridge
- **Framework**: Flask + Flask-CORS, single-threaded with a threading lock for one-at-a-time queue enforcement.
- **Endpoint `POST /generate`**:
  - Accepts multipart/form-data with `image` (file), `motion` (50–255), `seed`, `steps`, `cfg`.
  - Saves uploaded image to `uploads/` with UUID-based naming.
  - Loads `workflow.json`, injects image path and motion params.
  - Submits workflow to ComfyUI's `POST /prompt` endpoint.
  - Polls ComfyUI's `GET /history/{prompt_id}` until generation completes (120s timeout).
  - Locates the output `.mp4` in the ComfyUI history response, copies it to `output/`.
  - Returns `{"status": "ok", "video_url": "/output/<filename>"}`.
- **Endpoint `GET /output/<filename>`**:
  - Serves generated video files from the local `output/` directory.
  - Falls back to proxying from ComfyUI's `/view` endpoint if the file isn't found locally.
- **Endpoint `GET /status`**: Health check returning backend state and ComfyUI URL.
- **VRAM safeguards**: motion_bucket_id clamped to 50–255, single-request lock, resolution locked to 512×512.
- **Error handling**: Returns appropriate HTTP status codes (400, 429, 502, 504, 500) with descriptive JSON error messages.
- **Logging**: Timestamped INFO-level logging to stdout.

#### `index.html` — Web Frontend
- **UI Components**:
  - File upload area with drag-and-drop support and dashed border styling.
  - Range slider labeled "Intensidad del Efecto" (50–255, default 120) with real-time value display.
  - Collapsible "Opciones avanzadas" section with Seed, Pasos (steps), and CFG Scale inputs.
  - "Generar Video" button, disabled until an image is selected.
  - Status bar with color-coded dot indicator (idle/loading/success/error).
  - Video player with download and "Nueva generación" reset buttons.
- **Styling**: Pure native CSS with dark theme (GitHub-dark inspired), no frameworks.
- **JS Logic**:
  - Drag-and-drop file handling with visual feedback.
  - FormData construction and `fetch()` POST to `/generate`.
  - Backend connectivity check on page load via `GET /status`.
  - Full state management (selected file, processing lock, video display).

#### `RUN.bat` — Automation Script
- Single-click launcher that starts the full QuikVid ecosystem.
- **Step 1**: Launches ComfyUI headless with mandatory VRAM flags:
  - `--lowvram` — aggressive memory paging
  - `--fp8_e4m3fn` — FP8 weight compression
  - `--listen 127.0.0.1 --port 8188`
- **Step 2**: Waits 8 seconds for ComfyUI initialization.
- **Step 3**: Starts `main.py` (checks for local venv first, falls back to system Python).
- **Step 4**: Opens the Web UI at `http://127.0.0.1:5000` in the default browser.
- **Cleanup**: Kills ComfyUI and bridge processes when any key is pressed.
- **Error handling**: Checks for existence of ComfyUI directory and Python executable with descriptive Spanish error messages.

#### `CHANGELOG.md` (this file)
- Tracks all implemented changes with dates, file descriptions, and technical details.

### Notes
- Project follows strict guardrails from the specification:
  - No resolutions > 512×512
  - `--lowvram` and `--fp8_e4m3fn` flags are mandatory
  - No databases, no user queues, one render at a time
  - Pure vanilla HTML/JS, no CSS frameworks
  - SVD model used (no text prompts, motion_bucket_id controls effect intensity)