"""
QuikVid - Python API Bridge
============================
Lightweight Flask backend that acts as an intermediary between the web UI
and ComfyUI's REST API. Responsible for:

  - Accepting image uploads from the frontend
  - Injecting the uploaded image path + motion parameters into the SVD workflow
  - Submitting the workflow to ComfyUI's /prompt endpoint
  - Polling ComfyUI's /history endpoint until generation completes
  - Serving the resulting MP4 video back to the frontend

Architecture:
  [Web UI] <--> main.py (Flask, port 5000) <--> ComfyUI (port 8188)

VRAM Constraints (RTX 4050 6GB):
  - Resolution clamped to max 512x512
  - motion_bucket_id clamped to range 50-255
  - Single-request queue (one render at a time)
"""

import os
import json
import time
import uuid
import logging
import threading

import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from werkzeug.utils import secure_filename

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

COMFYUI_BASE_URL = "http://127.0.0.1:8188"
COMFYUI_PROMPT_URL = f"{COMFYUI_BASE_URL}/prompt"
COMFYUI_HISTORY_URL = f"{COMFYUI_BASE_URL}/history"
COMFYUI_VIEW_URL = f"{COMFYUI_BASE_URL}/view"

FLASK_HOST = "127.0.0.1"
FLASK_PORT = 5000

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
OUTPUT_FOLDER = os.path.join(BASE_DIR, "output")
WORKFLOW_TEMPLATE = os.path.join(BASE_DIR, "workflow.json")

# ComfyUI Portable paths
COMFYUI_PORTABLE = "C:\\ComfyUI_windows_portable"
COMFYUI_INPUT_DIR = os.path.join(COMFYUI_PORTABLE, "ComfyUI", "input")
COMFYUI_OUTPUT_DIR = os.path.join(COMFYUI_PORTABLE, "ComfyUI", "output")

MAX_WIDTH = 512
MAX_HEIGHT = 512
MIN_MOTION = 50
MAX_MOTION = 255
DEFAULT_MOTION = 120
DEFAULT_SEED = 42
DEFAULT_STEPS = 20
DEFAULT_CFG = 2.5

# Ensure required directories exist
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("QuikVid")

# ---------------------------------------------------------------------------
# Flask App Initialization
# ---------------------------------------------------------------------------

app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB limit
CORS(app)  # Allow cross-origin requests from the frontend

# Simple lock to enforce single-request queue
_queue_lock = threading.Lock()
_is_processing = False

# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------


def clamp(value, min_val, max_val):
    """Clamp *value* to the inclusive range [*min_val*, *max_val*]."""
    return max(min_val, min(value, max_val))


def load_workflow_template() -> dict:
    """Load the SVD workflow JSON from *workflow.json* and return it as a dict."""
    with open(WORKFLOW_TEMPLATE, "r", encoding="utf-8") as f:
        return json.load(f)


def inject_image_path(workflow: dict, image_filename: str) -> dict:
    """
    Replace the ``DYNAMIC_IMAGE_PATH`` placeholder in node 3 with the
    filename of the image (which must be inside ComfyUI's ``input/``
    directory).
    """
    workflow["3"]["inputs"]["image"] = image_filename
    return workflow


def inject_motion_params(
    workflow: dict,
    motion_bucket_id: int,
    seed: int = DEFAULT_SEED,
    steps: int = DEFAULT_STEPS,
    cfg: float = DEFAULT_CFG,
) -> dict:
    """
    Set motion parameters in the workflow:

    - Node 2 receives the *motion_bucket_id* value.
    - Node 4 (KSampler) receives *seed*, *steps*, and *cfg*.
    """
    workflow["2"]["inputs"]["motion_bucket_id"] = motion_bucket_id
    workflow["4"]["inputs"]["seed"] = seed
    workflow["4"]["inputs"]["steps"] = steps
    workflow["4"]["inputs"]["cfg"] = cfg
    return workflow


def submit_prompt_to_comfyui(prompt_data: dict) -> tuple[str | None, int, str]:
    """
    Send the workflow payload to ComfyUI's ``/prompt`` endpoint.

    Returns a tuple: (prompt_id, http_status, error_message)
      - On success: (prompt_id_string, 200, "")
      - On validation error: (None, 400, "validation error details")
      - On connection error: (None, 503, "ComfyUI connection error")
      - On other error: (None, status_code, error_message)
    """
    try:
        resp = requests.post(
            COMFYUI_PROMPT_URL,
            json={"prompt": prompt_data},
            timeout=30,
        )
        
        # Log actual HTTP status from ComfyUI
        logger.info("ComfyUI /prompt response status: %d", resp.status_code)
        
        if resp.status_code == 400:
            # Prompt validation error - ComfyUI rejected the workflow
            try:
                error_data = resp.json()
                error_msg = error_data.get("error", "Unknown validation error")
                logger.error("Prompt validation failed: %s", error_msg)
                return None, 400, f"ComfyUI validation error: {error_msg}"
            except:
                logger.error("Prompt validation failed (400), could not parse response")
                return None, 400, "ComfyUI rejected the prompt (validation error)"
        
        resp.raise_for_status()
        
        result = resp.json()
        prompt_id = result.get("prompt_id")
        if not prompt_id:
            logger.error("ComfyUI response missing 'prompt_id': %s", result)
            return None, 500, "ComfyUI response missing prompt_id"
        logger.info("Prompt submitted successfully. prompt_id=%s", prompt_id)
        return prompt_id, 200, ""
    except requests.ConnectionError as e:
        logger.error("Failed to connect to ComfyUI at %s: %s", COMFYUI_BASE_URL, e)
        return None, 503, f"Cannot connect to ComfyUI at {COMFYUI_BASE_URL}"
    except requests.Timeout as e:
        logger.error("ComfyUI request timeout: %s", e)
        return None, 504, "ComfyUI request timed out"
    except requests.RequestException as e:
        logger.error("Failed to submit prompt to ComfyUI: %s", e)
        return None, 500, f"ComfyUI error: {str(e)}"


def poll_comfyui_history(
    prompt_id: str, poll_interval: float = 2.0, timeout: float = 300.0
) -> dict | None:
    """
    Poll ComfyUI's ``/history`` endpoint until generation for *prompt_id* is
    complete or *timeout* seconds have elapsed.

    Returns the history entry dict on success, or ``None`` on timeout / error.
    """
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            resp = requests.get(
                f"{COMFYUI_HISTORY_URL}/{prompt_id}",
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                if prompt_id in data:
                    logger.info(
                        "Generation complete for prompt_id=%s", prompt_id
                    )
                    return data[prompt_id]
            else:
                # History not yet available; keep polling
                pass
        except requests.RequestException as e:
            logger.warning("Polling error for prompt_id=%s: %s", prompt_id, e)

        time.sleep(poll_interval)

    logger.error("Timeout reached for prompt_id=%s", prompt_id)
    return None


def locate_output_files(history_entry: dict) -> list[dict] | None:
    """
    Traverse the ComfyUI history entry to find saved ``SaveImage``
    output (individual frames).

    Returns a list of dicts like:
      ``[{"filename": "frame_00001.png", "subfolder": "", "type": "output"}, ...]``

    or ``None`` if nothing found.
    """
    try:
        outputs = history_entry.get("outputs", {})
        for node_id, node_data in outputs.items():
            images = node_data.get("images")
            if isinstance(images, list) and len(images) > 0:
                return images
    except Exception as e:
        logger.error("Error locating output files: %s", e)
    return None


def frames_to_video(frame_filenames: list[dict], output_path: str, fps: int = 12):
    """
    Use the ``av`` library (pyav, bundled with ComfyUI) to combine a
    list of frame image files into an MP4 video.

    *frame_filenames* is a list of dicts from ComfyUI's history with
    ``"filename"``, ``"subfolder"`` and ``"type"`` keys.  The files
    are read from ``COMFYUI_OUTPUT_DIR``.
    """
    import av

    # Sort frames by filename (they are zero-padded, so string sort works)
    frame_filenames = sorted(frame_filenames, key=lambda f: f["filename"])

    # Open first image to get dimensions
    first = frame_filenames[0]
    first_path = os.path.join(COMFYUI_OUTPUT_DIR,
                              first.get("subfolder", ""),
                              first["filename"])
    from PIL import Image
    first_img = Image.open(first_path)
    width, height = first_img.size

    output_path = os.path.abspath(output_path)
    container = av.open(output_path, mode="w", format="mp4")
    stream = container.add_stream("libx264", rate=fps)
    stream.width = width
    stream.height = height
    stream.pix_fmt = "yuv420p"
    stream.options = {"crf": "18", "preset": "medium"}

    for frame_info in frame_filenames:
        frame_path = os.path.join(
            COMFYUI_OUTPUT_DIR,
            frame_info.get("subfolder", ""),
            frame_info["filename"],
        )
        if not os.path.exists(frame_path):
            logger.warning("Frame not found: %s", frame_path)
            continue
        img = Image.open(frame_path).convert("RGB")
        av_frame = av.VideoFrame.from_image(img)
        for packet in stream.encode(av_frame):
            container.mux(packet)

    # Flush remaining packets
    for packet in stream.encode():
        container.mux(packet)

    container.close()
    logger.info("Video created: %s", output_path)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/generate", methods=["POST"])
def generate():
    """
    Accept an image upload and motion parameters, trigger SVD generation in
    ComfyUI, and return the resulting video URL.

    Request (multipart/form-data):
      - ``image`` (file, required): Source image (PNG/JPG).
      - ``motion`` (int, optional): Motion bucket ID (50-255, default 120).
      - ``seed`` (int, optional): Random seed (default 42).
      - ``steps`` (int, optional): Sampling steps (default 20).
      - ``cfg`` (float, optional): CFG scale (default 2.5).

    Response (JSON):
      - On success: ``{"status": "ok", "video_url": "/output/<filename>"}``
      - On error: ``{"status": "error", "message": "..."}``
    """
    global _is_processing

    # ---- Enforce single-request queue ----
    if not _queue_lock.acquire(blocking=False):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Another generation is already in progress. "
                    "Please wait for it to complete.",
                }
            ),
            429,
        )

    try:
        _is_processing = True

        # ---- Validate input ----
        if "image" not in request.files:
            return jsonify({"status": "error", "message": "No image file provided."}), 400

        file = request.files["image"]
        if file.filename == "":
            return jsonify({"status": "error", "message": "Empty filename."}), 400

        # ---- Save uploaded image ----
        ext = secure_filename(file.filename).rsplit(".", 1)[-1] if "." in file.filename else "png"
        unique_name = f"{uuid.uuid4().hex}.{ext}"
        upload_path = os.path.join(UPLOAD_FOLDER, unique_name)
        file.save(upload_path)
        logger.info("Image saved to %s", upload_path)

        # ---- Parse parameters ----
        try:
            motion_val = int(request.form.get("motion", DEFAULT_MOTION))
        except (ValueError, TypeError):
            motion_val = DEFAULT_MOTION
        motion_val = clamp(motion_val, MIN_MOTION, MAX_MOTION)

        try:
            seed_val = int(request.form.get("seed", DEFAULT_SEED))
        except (ValueError, TypeError):
            seed_val = DEFAULT_SEED

        try:
            steps_val = int(request.form.get("steps", DEFAULT_STEPS))
        except (ValueError, TypeError):
            steps_val = DEFAULT_STEPS

        try:
            cfg_val = float(request.form.get("cfg", DEFAULT_CFG))
        except (ValueError, TypeError):
            cfg_val = DEFAULT_CFG

        logger.info(
            "Params: motion=%d, seed=%d, steps=%d, cfg=%.2f",
            motion_val, seed_val, steps_val, cfg_val,
        )

        # ---- Build workflow payload ----
        # Copy image to ComfyUI's input directory so LoadImage can find it
        os.makedirs(COMFYUI_INPUT_DIR, exist_ok=True)
        comfyui_input_path = os.path.join(COMFYUI_INPUT_DIR, unique_name)
        import shutil
        shutil.copy2(upload_path, comfyui_input_path)
        logger.info("Copied image to ComfyUI input: %s", comfyui_input_path)

        workflow = load_workflow_template()
        # Use only the filename (ComfyUI LoadImage reads from its input/ folder)
        workflow = inject_image_path(workflow, unique_name)
        workflow = inject_motion_params(workflow, motion_val, seed_val, steps_val, cfg_val)

        # ---- Submit to ComfyUI ----
        prompt_id, http_status, error_msg = submit_prompt_to_comfyui(workflow)
        if prompt_id is None:
            # Return the specific error with appropriate HTTP status
            if http_status == 400:
                # Validation error - return 400 so frontend knows it's a prompt issue
                return jsonify({"status": "error", "message": error_msg}), 400
            elif http_status == 503:
                # Connection error - ComfyUI is offline
                return jsonify({"status": "error", "message": error_msg}), 503
            elif http_status == 504:
                # Timeout
                return jsonify({"status": "error", "message": error_msg}), 504
            else:
                # Other errors
                return jsonify({"status": "error", "message": error_msg}), 500

        # ---- Poll for completion ----
        history_entry = poll_comfyui_history(prompt_id)
        if history_entry is None:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": "Generation timed out or failed. "
                        "Check ComfyUI logs for details.",
                    }
                ),
                504,
            )

        # ---- Locate output frames ----
        frame_files = locate_output_files(history_entry)
        if frame_files is None or len(frame_files) == 0:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": "Could not locate output frames in "
                        "ComfyUI results.",
                    }
                ),
                500,
            )

        # ---- Combine frames into an MP4 video ----
        video_filename = f"quikvid_{uuid.uuid4().hex}.mp4"
        local_video_path = os.path.join(OUTPUT_FOLDER, video_filename)
        frames_to_video(frame_files, local_video_path, fps=12)
        logger.info("Video created locally: %s", local_video_path)

        video_url = f"/output/{video_filename}"
        return jsonify({"status": "ok", "video_url": video_url})

    except Exception as e:
        logger.exception("Unexpected error during generation")
        return jsonify({"status": "error", "message": str(e)}), 500

    finally:
        _is_processing = False
        _queue_lock.release()


@app.route("/output/<filename>")
def serve_output(filename):
    """
    Serve generated video files from the local *output/* directory.

    If the file is not found locally, fall back to proxying from ComfyUI's
    ``/view`` endpoint.
    """
    local_path = os.path.join(OUTPUT_FOLDER, filename)
    if os.path.exists(local_path):
        return send_from_directory(OUTPUT_FOLDER, filename)
    else:
        # Proxy from ComfyUI
        try:
            resp = requests.get(
                COMFYUI_VIEW_URL,
                params={"filename": filename, "type": "output"},
                stream=True,
                timeout=30,
            )
            resp.raise_for_status()
            return resp.content, resp.status_code, {
                "Content-Type": resp.headers.get("Content-Type", "video/mp4"),
            }
        except requests.RequestException as e:
            logger.error("Failed to proxy video from ComfyUI: %s", e)
            return jsonify({"status": "error", "message": "Video not found."}), 404


@app.route("/")
def serve_frontend():
    """Serve the main frontend HTML page."""
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/status", methods=["GET"])
def status():
    """Health-check endpoint. Returns whether the backend is ready."""
    return jsonify(
        {
            "status": "ok",
            "processing": _is_processing,
            "comfyui_url": COMFYUI_BASE_URL,
        }
    )


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logger.info("=" * 50)
    logger.info("QuikVid API Bridge starting...")
    logger.info("Listening on http://%s:%d", FLASK_HOST, FLASK_PORT)
    logger.info("ComfyUI target: %s", COMFYUI_BASE_URL)
    logger.info("=" * 50)
    app.run(host=FLASK_HOST, port=FLASK_PORT, debug=False, threaded=True)