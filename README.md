# QuikVid — Minimalist Local Image-to-Video Generator

**QuikVid** is a dead-simple, local GUI and backend pipeline to generate Image-to-Video VFX (like sudden explosions or object transformations), optimized strictly for an **NVIDIA RTX 4050 (6GB VRAM)** laptop.

It uses **Stable Video Diffusion (SVD-XT)** running in **FP8 precision** with strict VRAM paging, bypassing ComfyUI's complex node interface via its background API server.

---

## ⚙️ System Requirements

| Component | Requirement |
|-----------|-------------|
| **OS** | Windows 10/11 |
| **GPU** | NVIDIA RTX 4050 (6GB VRAM) + CUDA drivers |
| **ComfyUI** | ComfyUI Portable (for Windows) |

---

## 🏗️ Architecture

```
[ Web UI (HTML/JS) ]  <-->  [ Python API Bridge (main.py) ]  <-->  [ ComfyUI Portable (Port 8188) --lowvram ]
        :5000                        :5000                              :8188
```

**Data flow:**
1. User uploads an image via the web UI
2. Frontend sends the image + motion parameters to `main.py`
3. `main.py` injects the image path into the SVD workflow template (`workflow.json`)
4. Workflow is submitted to ComfyUI's REST API at `http://127.0.0.1:8188/prompt`
5. `main.py` polls ComfyUI's `/history` endpoint until generation completes
6. The resulting MP4 is copied to the local `output/` directory and served to the frontend

---

## 🚀 Setup & Installation

### Step 1: Install ComfyUI Portable

1. Download **ComfyUI Portable** for Windows from the [official releases page](https://github.com/comfyanonymous/ComfyUI/releases)
2. Extract the ZIP to **`C:\ComfyUI_windows_portable\`**
3. Download the **SVD-XT model** (`svd_xt.safetensors`) and place it in:
   ```
   C:\ComfyUI_windows_portable\ComfyUI\models\checkpoints\svd_xt.safetensors
   ```

### Step 2: Install QuikVid Dependencies

QuikVid's Python bridge requires Flask and Requests. Install them using ComfyUI Portable's embedded Python:

```bash
"C:\ComfyUI_windows_portable\python_embeded\python.exe" -m pip install flask flask-cors requests
```

### Step 3: Run QuikVid

**Option A — Double-click `RUN.bat`:**
- Starts ComfyUI Portable headless with VRAM optimizations
- Installs dependencies automatically if missing
- Launches the API bridge
- Opens the web UI in your browser

**Option B — Manual startup:**
```bash
# Terminal 1: Start ComfyUI Portable in headless mode
set PYTHONPATH=C:\ComfyUI_windows_portable\ComfyUI

"C:\ComfyUI_windows_portable\python_embeded\python.exe" ^
    "C:\ComfyUI_windows_portable\ComfyUI\main.py" ^
    --lowvram --fp8_e4m3fn --listen 127.0.0.1 --port 8188

# Terminal 2 (after ComfyUI is ready): Start API bridge
cd C:\Users\kevin\OneDrive\Desktop\Codigo\QuikVid
"C:\ComfyUI_windows_portable\python_embeded\python.exe" main.py

# Open http://127.0.0.1:5000 in your browser
```

---

## 🎮 Usage

1. **Select an image** — Drag & drop or click to browse (PNG/JPG)
2. **Adjust effect intensity** — Slide "Intensidad del Efecto" (50 = smooth, 255 = explosive/chaotic)
3. **(Optional) Configure advanced options:**
   - **Seed**: Random seed for reproducible results (default: 42)
   - **Pasos (Steps)**: Number of denoising steps (10–50, default: 20)
   - **CFG Scale**: Classifier-free guidance scale (1.0–10.0, default: 2.5)
4. Click **"Generar Video"** and wait (generation typically takes 1–3 minutes)
5. Preview, download, or start a new generation

---

## 📡 API Reference

### `POST /generate`
Generate a video from an uploaded image.

**Request** (multipart/form-data):
| Field | Type | Required | Default | Description |
|-------|------|----------|---------|-------------|
| `image` | file | ✅ | — | Source image (PNG/JPG) |
| `motion` | int | ❌ | 120 | Motion bucket ID (50–255) |
| `seed` | int | ❌ | 42 | Random seed |
| `steps` | int | ❌ | 20 | Sampling steps |
| `cfg` | float | ❌ | 2.5 | CFG scale |

**Response** (200):
```json
{
  "status": "ok",
  "video_url": "/output/EdicionLoca_SVD_00001.mp4"
}
```

**Error responses**: 400 (bad request), 429 (already processing), 502 (ComfyUI unavailable), 504 (timeout), 500 (internal error).

### `GET /output/<filename>`
Serve a generated video file.

### `GET /status`
Health check endpoint.
```json
{
  "status": "ok",
  "processing": false,
  "comfyui_url": "http://127.0.0.1:8188"
}
```

---

## 🛡️ VRAM Guardrails

| Constraint | Reason |
|------------|--------|
| Resolution capped at 512×512 | Prevents CUDA OOM on 6GB VRAM |
| `--lowvram` flag mandatory | Enables aggressive memory paging |
| `--fp8_e4m3fn` flag mandatory | Compresses model weights to fit 6GB |
| One generation at a time | No concurrent renders to avoid memory spikes |
| motion_bucket_id: 50–255 | Sanity limits on motion intensity |

---

## 📁 Project Structure

```
QuikVid/                          # This project
├── main.py          # Flask API bridge (backend)
├── index.html       # Web UI (frontend)
├── workflow.json    # SVD workflow template
├── RUN.bat          # Single-click launcher
├── CHANGELOG.md     # Change log
├── README.md        # This file
├── uploads/         # Temporary uploaded images (created at runtime)
└── output/          # Generated videos (created at runtime)

ComfyUI Portable:                 # External dependency
  Root:  C:\ComfyUI_windows_portable\
  Engine:    %ROOT%\ComfyUI\main.py
  Python:    %ROOT%\python_embeded\python.exe
  Models:    %ROOT%\ComfyUI\models\checkpoints\
  Output:    %ROOT%\ComfyUI\output\
```

---

## 🔧 How SVD Works (No Text Prompts)

Unlike text-to-image models, **SVD does not use text prompts**. Motion is controlled via numeric parameters:

- **`motion_bucket_id`** (50–255): Higher values produce more chaotic motion (explosions, sudden transformations). Lower values produce smooth, subtle movement.
- **`augmentation_level`**: Blur applied to the input image (kept at 0.0 for maximum fidelity).
- **`fps`**: Frames per second (12 FPS for 25 frames ≈ 2 seconds of video).

---

## ❗ Troubleshooting

| Problem | Solution |
|---------|----------|
| "Failed to submit prompt to ComfyUI" | Ensure ComfyUI is running on port 8188. Check `RUN.bat` path. |
| CUDA Out of Memory | Verify ComfyUI started with `--lowvram --fp8_e4m3fn` flags |
| "Another generation is already in progress" | Wait for the current render to finish |
| Empty response from `/generate` | Check ComfyUI terminal for error messages |
| Slow generation | Expected on RTX 4050 (6GB). Each video takes 1–3 minutes. |

---

## 📄 License

MIT — Free to use, modify, and distribute.

---

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request