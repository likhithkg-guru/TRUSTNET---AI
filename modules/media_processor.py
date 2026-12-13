"""Audio / video evidence processing: metadata, frame sampling + OCR, audio extraction, speech-to-text.

Optional dependencies (the app runs without them and reports clearly what is unavailable):
  * ffmpeg  - audio extraction / metadata (set FFMPEG_CMD, or `pip install imageio-ffmpeg`)
  * faster-whisper - local speech-to-text (model is downloaded on first use; needs internet once)
Original uploads are never modified; previews are written to a separate folder.
"""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

_WHISPER = {}


def find_ffmpeg(configured=None):
    if configured and Path(configured).exists():
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def whisper_available():
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def media_info(path, ffmpeg=None):
    """Container/stream metadata. cv2 gives basic properties; ffmpeg -i text adds tags when available."""
    info = {"file_size": os.path.getsize(path)}
    cap = cv2.VideoCapture(str(path))
    if cap.isOpened():
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        info.update(width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                    fps=round(fps, 2), frame_count=int(frames),
                    duration_s=round(frames / fps, 2) if fps else None)
    cap.release()
    if ffmpeg:
        try:
            out = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                                 timeout=30, shell=False).stderr
            info["has_audio"] = bool(re.search(r"Stream #.*Audio", out))
            info["has_video"] = bool(re.search(r"Stream #.*Video", out))
            m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", out)
            if m:
                info["duration_s"] = round(int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]), 2)
            for key in ("encoder", "creation_time", "handler_name", "major_brand", "title", "software"):
                m = re.search(rf"^\s*{key}\s*:\s*(.+)$", out, re.M | re.I)
                if m:
                    info.setdefault("tags", {})[key] = m.group(1).strip()[:120]
            vc = re.search(r"Video:\s*([\w]+)", out)
            ac = re.search(r"Audio:\s*([\w]+)", out)
            info["video_codec"], info["audio_codec"] = (vc[1] if vc else None), (ac[1] if ac else None)
        except (subprocess.SubprocessError, OSError):
            pass
    return info


def extract_audio_wav(src, ffmpeg, out_path, max_seconds=900):
    """16 kHz mono WAV copy for analysis/transcription. Returns True on success."""
    if not ffmpeg:
        return False
    try:
        r = subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
                            "-t", str(max_seconds), str(out_path)], capture_output=True, timeout=180, shell=False)
        return r.returncode == 0 and Path(out_path).exists() and Path(out_path).stat().st_size > 1000
    except (subprocess.SubprocessError, OSError):
        return False


def transcribe(audio_path, ffmpeg=None, model_name="base"):
    """Speech-to-text with faster-whisper. Returns dict(status, text, language, method, error)."""
    if not whisper_available():
        return {"status": "unavailable", "text": "", "method": None,
                "error": "Speech-to-text is not installed. Run: pip install faster-whisper (and "
                         "pip install imageio-ffmpeg for audio decoding), then press 'Reprocess'."}
    wav = audio_path
    tmpdir = None
    try:
        if not str(audio_path).lower().endswith(".wav") and ffmpeg:
            tmpdir = tempfile.mkdtemp(prefix="tn_aud_")
            wav = os.path.join(tmpdir, "a.wav")
            if not extract_audio_wav(audio_path, ffmpeg, wav):
                return {"status": "failed", "text": "", "method": None, "error": "Could not decode the audio track."}
        from faster_whisper import WhisperModel
        if model_name not in _WHISPER:
            _WHISPER[model_name] = WhisperModel(model_name, device="cpu", compute_type="int8")
        segments, ginfo = _WHISPER[model_name].transcribe(wav, vad_filter=True)
        lines = [f"[{int(s.start) // 60:02d}:{int(s.start) % 60:02d}] {s.text.strip()}" for s in segments]
        text = "\n".join(lines)
        return {"status": "processed" if text else "no_text", "text": text, "language": ginfo.language,
                "method": f"faster-whisper ({model_name}), detected language: {ginfo.language}",
                "error": None if text else "No speech was detected."}
    except Exception as exc:
        return {"status": "failed", "text": "", "method": None,
                "error": f"Transcription failed ({exc.__class__.__name__}). If this is the first run, the model "
                         "must be downloaded once (internet required)."}
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


def sample_frames(path, n=8):
    """Evenly spaced frames: list of (frame_index, time_s, BGR image)."""
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return []
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    out = []
    if total <= 0:
        cap.release()
        return out
    for idx in sorted({int(i) for i in np.linspace(0, max(total - 2, 0), num=min(n, total))}):
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if ok and frame is not None:
            out.append((idx, idx / fps, frame))
    cap.release()
    return out


def process_audio(path, ctx):
    ffmpeg = find_ffmpeg(ctx.get("ffmpeg_cmd"))
    t = transcribe(path, ffmpeg, ctx.get("whisper_model", "base"))
    status = {"processed": "processed", "no_text": "no_text", "unavailable": "transcription_unavailable"}.get(
        t["status"], "failed")
    return {"status": status, "text": t["text"], "confidence": None,
            "method": t["method"] or "speech-to-text unavailable", "error": t["error"],
            "extra": {"kind": "audio", "info": media_info(path, ffmpeg)}}


def process_video(path, ctx):
    """Sample frames -> OCR, extract audio -> transcribe. Previews go to ctx['preview_dir']."""
    from .ocr_engine import _ocr_image  # local import avoids a cycle
    from PIL import Image
    ffmpeg = find_ffmpeg(ctx.get("ffmpeg_cmd"))
    info = media_info(path, ffmpeg)
    frames = sample_frames(path, n=8)
    if not frames:
        return {"status": "failed", "text": "", "confidence": None, "method": "OpenCV",
                "error": "The video could not be decoded (unsupported codec or corrupted file).",
                "extra": {"kind": "video", "info": info, "frames": []}}
    preview_dir = Path(ctx["preview_dir"])
    preview_dir.mkdir(parents=True, exist_ok=True)
    parts, confs, frame_meta, ocr_missing = [], [], [], False
    for n, (idx, t, frame) in enumerate(frames):
        name = f"{ctx['evidence_id']}_frame{n}.jpg"
        thumb = cv2.resize(frame, (480, int(480 * frame.shape[0] / frame.shape[1]))) if frame.shape[1] > 480 else frame
        cv2.imwrite(str(preview_dir / name), thumb, [cv2.IMWRITE_JPEG_QUALITY, 80])
        text = ""
        if not ocr_missing:
            try:
                img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                text, conf = _ocr_image(img, ctx.get("tesseract_cmd"))
                if conf is not None:
                    confs.append(conf)
            except Exception:
                ocr_missing = True
        text = text.strip()
        if text:
            parts.append(f"[Frame @ {int(t) // 60:02d}:{int(t) % 60:02d}]\n{text}")
        frame_meta.append({"index": n, "time_s": round(t, 2), "preview": name, "ocr_chars": len(text)})
    notes = []
    if ocr_missing:
        notes.append("Frame OCR unavailable (Tesseract not found).")
    if not ffmpeg:
        transcript = {"status": "unavailable", "text": "", "error": "Audio track not extracted (ffmpeg unavailable)."}
    else:
        transcript = {"status": "no_audio", "text": "", "error": "The video has no audio track."}
    if info.get("has_audio") is not False and ffmpeg:
        tmpdir = tempfile.mkdtemp(prefix="tn_vid_")
        try:
            wav = os.path.join(tmpdir, "a.wav")
            if extract_audio_wav(path, ffmpeg, wav):
                transcript = transcribe(wav, ffmpeg, ctx.get("whisper_model", "base"))
            else:
                transcript = {"status": "no_audio", "text": "", "error": "No audio track found."}
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
    if transcript.get("text"):
        parts.append("[Audio transcript]\n" + transcript["text"])
    elif transcript.get("error"):
        notes.append(transcript["error"])
    text = "\n\n".join(parts)
    return {"status": "processed" if text else "no_text", "text": text,
            "confidence": (sum(confs) / len(confs)) if confs else None,
            "method": f"{len(frames)} sampled frames OCR" + (" + " + transcript.get("method", "")
                                                              if transcript.get("text") else ""),
            "error": " ".join(notes) or (None if text else "No readable text or speech was found."),
            "extra": {"kind": "video", "info": info, "frames": frame_meta,
                      "transcript_status": transcript.get("status")}}
