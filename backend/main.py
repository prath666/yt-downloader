from fastapi import FastAPI, Form, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
import yt_dlp
import os
import uuid
import time
import json

# -----------------------------
# FASTAPI APP
# -----------------------------
app = FastAPI(title="YouTube Downloader API")

# -----------------------------
# CORS
# -----------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# -----------------------------
# DOWNLOAD DIRECTORY
# -----------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.path.join(BASE_DIR, "downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# -----------------------------
# PROGRESS STORE (GLOBAL)
# -----------------------------
progress_store = {}

# -----------------------------
# HELPER: CLEANUP
# -----------------------------
def remove_file(path: str):
    if os.path.exists(path):
        os.remove(path)

# -----------------------------
# ROOT
# -----------------------------
@app.get("/")
def home():
    return {"message": "YouTube Downloader API is running"}

# -----------------------------
# VIDEO INFO
# -----------------------------
@app.post("/info")
def video_info(url: str = Form(...)):
    # Using 'quiet' to prevent spamming console
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        info = ydl.extract_info(url, download=False)

    return {
        "title": info.get("title"),
        "thumbnail": info.get("thumbnail"),
        "duration": info.get("duration"),
        "uploader": info.get("uploader"),
    }

# -----------------------------
# PROGRESS HOOK
# -----------------------------
def progress_hook(d, task_id):
    if d["status"] == "downloading":
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        downloaded = d.get("downloaded_bytes", 0)

        if total:
            percent = int(downloaded / total * 100)
            progress_store[task_id] = percent
        # Fallback for post-processing (e.g., converting mp4 to mp3) where total bytes might be unknown
        else:
            # Keep old progress or set a default if needed
            pass 

    elif d["status"] == "finished":
        # yt-dlp might report 'finished' before 'processing' starts
        # We keep it at 100 or handle 'processing' if we want more granular steps
        progress_store[task_id] = 100

# -----------------------------
# DOWNLOAD
# -----------------------------
@app.post("/download")
def download_media(
    background_tasks: BackgroundTasks,
    url: str = Form(...),
    format: str = Form("720")
):
    task_id = str(uuid.uuid4())
    progress_store[task_id] = 0

    output_template = os.path.join(DOWNLOAD_DIR, f"{task_id}.%(ext)s")

    ydl_opts = {
        "outtmpl": output_template,
        "quiet": True,
        "progress_hooks": [lambda d: progress_hook(d, task_id)],
    }

    audio_formats = ["mp3", "m4a", "wav"]

    if format in audio_formats:
        ydl_opts["format"] = "bestaudio/best"
        ydl_opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": format,
            "preferredquality": "192",
        }]
    else:
        # Merging best video and best audio for requested resolution
        ydl_opts["format"] = f"bestvideo[height<={format}]+bestaudio/best"

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.extract_info(url, download=True)

    downloaded_file = None
    for f in os.listdir(DOWNLOAD_DIR):
        if f.startswith(task_id):
            downloaded_file = os.path.join(DOWNLOAD_DIR, f)
            break

    # CRITICAL FIX: Do NOT delete the file here.
    # We only return the path. The file will be deleted when the user actually gets it.
    
    return {
        "task_id": task_id,
        "download_url": f"/file/{os.path.basename(downloaded_file)}"
    }

# -----------------------------
# FILE SERVE (UPDATED)
# -----------------------------
@app.get("/file/{filename}")
def get_file(filename: str, background_tasks: BackgroundTasks):
    path = os.path.join(DOWNLOAD_DIR, filename)
    
    # CRITICAL FIX: Schedule the deletion to happen AFTER the file is sent to the user.
    # BackgroundTasks execute *after* the response is sent.
    background_tasks.add_task(remove_file, path)
    
    return FileResponse(path, filename=filename)

# -----------------------------
# PROGRESS (SSE)
# -----------------------------
@app.get("/progress/{task_id}")
def progress(task_id: str):
    def event_stream():
        while True:
            # Check if task exists
            if task_id in progress_store:
                prog = progress_store[task_id]
            else:
                prog = 0
            
            yield f"data: {json.dumps({'progress': prog})}\n\n"

            if prog >= 100:
                # Give a tiny delay to ensure client receives the 100% signal before closing
                time.sleep(0.5) 
                break

            time.sleep(0.5)

    return StreamingResponse(event_stream(), media_type="text/event-stream")