"""Preliminary media-authenticity analysis for video (heuristic, explainable, NOT a trained deepfake classifier).

What it does: container metadata, face-vs-background sharpness/noise consistency, face-region temporal flicker,
face-box jitter, frozen/duplicated frames, scene-cut count, and (when ffmpeg is present) a lip-motion vs audio-energy
correlation check. Each check reports its measured value, the threshold used, and a level (info / weak / moderate).

What it does NOT do: it does not run a neural deepfake model (none is bundled), it does not detect synthetic speech,
and it never identifies a person or attributes a voice. Results are probabilistic indicators with high uncertainty,
can be false positives (compression, depth of field, screen recording) and false negatives (good fakes).
Output is a category, never a percentage.
"""
import base64
import math
import os
import shutil
import tempfile
import wave

import cv2
import numpy as np

from .media_processor import extract_audio_wav, find_ffmpeg, media_info

CAT_POSITIVE = "Potential manipulation indicators detected"
CAT_NEGATIVE = "No strong indicators detected by the implemented checks"
CAT_INCONCLUSIVE = "Inconclusive"

LIMITATIONS = [
    "This is a heuristic screening tool, not a trained deepfake detector; no neural model is used.",
    "Automated authenticity analysis is probabilistic and produces both false positives (e.g. heavy compression, "
    "shallow depth of field, screen recordings) and false negatives (high-quality fakes).",
    "Synthetic-speech detection is not implemented, and no check attributes a voice or face to any person.",
    "A result must never be treated as proof; use a qualified forensic examiner for anything legal or evidentiary.",
]


def _lap_var(gray):
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _hp_std(gray):
    blur = cv2.GaussianBlur(gray, (0, 0), 1.5)
    return float(np.std(gray.astype(np.float32) - blur.astype(np.float32)))


def _audio_envelope(wav_path, fps, stride, n):
    try:
        with wave.open(wav_path, "rb") as w:
            sr, raw = w.getframerate(), w.readframes(w.getnframes())
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        return None
    win = max(1, int(sr * stride / fps))
    env = [float(np.sqrt(np.mean(a[i * win:(i + 1) * win] ** 2))) if len(a[i * win:(i + 1) * win]) else 0.0
           for i in range(n)]
    return np.array(env)


def analyze_video(path, ffmpeg_cmd=None, max_frames=300):
    ffmpeg = find_ffmpeg(ffmpeg_cmd)
    info = media_info(path, ffmpeg)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return {"ok": False, "error": "The video could not be decoded (unsupported codec or corrupted file)."}
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    stride = max(1, math.ceil(total / max_frames)) if total else 1
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cascade_ok = not cascade.empty()  # OpenCV 5 builds may lack the bundled cascade files

    rows, prev_gray, prev_hist, dup, cuts, idx = [], None, None, 0, 0, 0
    thumbs_idx = set(int(i) for i in np.linspace(0, max(total // stride - 1, 0), 6)) if total else set()
    thumbs, k = [], 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if idx % stride == 0:
            ok, frame = cap.retrieve()
            if not ok:
                break
            h, w = frame.shape[:2]
            if w > 480:
                frame = cv2.resize(frame, (480, int(h * 480 / w)))
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            row = {"t": idx / fps, "lap": _lap_var(gray), "mean": float(gray.mean()), "face": None}
            faces = [] if not cascade_ok else cascade.detectMultiScale(gray, 1.1, 5, minSize=(max(40, gray.shape[1] // 10),) * 2)
            if len(faces):
                x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                roi = gray[y:y + fh, x:x + fw]
                mask = np.ones_like(gray, dtype=bool)
                mask[y:y + fh, x:x + fw] = False
                bg = gray[mask]
                row["face"] = {"box": (int(x), int(y), int(fw), int(fh)), "lap": _lap_var(roi), "hp": _hp_std(roi),
                               "mean": float(roi.mean()), "bg_mean": float(bg.mean()) if bg.size else row["mean"],
                               "bg_lap": _lap_var(cv2.resize(gray, (gray.shape[1], gray.shape[0]))),
                               "bg_hp": _hp_std(gray)}
                mouth = roi[int(fh * 0.62):, :]
                row["mouth"] = cv2.resize(mouth, (32, 16)).astype(np.float32) if mouth.size else None
                row["gray"] = gray
            hist = cv2.calcHist([frame], [0, 1, 2], None, [8, 8, 8], [0, 256] * 3)
            hist = cv2.normalize(hist, hist).flatten()
            if prev_gray is not None and prev_gray.shape == gray.shape:
                diff = float(np.mean(cv2.absdiff(prev_gray, gray)))
                row["diff"] = diff
                if diff < 0.2:
                    dup += 1
                if cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA) > 0.5:
                    cuts += 1
            rows.append(row)
            if k in thumbs_idx:
                vis = frame.copy()
                if row["face"]:
                    x, y, fw, fh = row["face"]["box"]
                    cv2.rectangle(vis, (x, y), (x + fw, y + fh), (255, 200, 0), 2)
                vis = cv2.resize(vis, (320, int(320 * vis.shape[0] / vis.shape[1])))
                _, buf = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 75])
                thumbs.append({"time_s": round(row["t"], 2), "face_detected": bool(row["face"]),
                               "data_url": "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()})
            k += 1
            prev_gray, prev_hist = gray, hist
        idx += 1
    cap.release()

    n = len(rows)
    face_rows = [r for r in rows if r["face"]]
    indicators = []
    # Stabilise the face box (running median) so detector jitter does not masquerade as flicker.
    if face_rows:
        boxes = np.array([r["face"]["box"] for r in face_rows], dtype=np.float32)
        for i, r in enumerate(face_rows):
            lo, hi = max(0, i - 4), min(len(face_rows), i + 5)
            x, y, fw, fh = [int(v) for v in np.median(boxes[lo:hi], axis=0)]
            g = r["gray"]
            cx0, cy0 = x + int(fw * 0.2), y + int(fh * 0.2)
            core = g[cy0:y + int(fh * 0.8), cx0:x + int(fw * 0.8)]
            m = np.ones_like(g, dtype=bool)
            m[y:y + fh, x:x + fw] = False
            r["face"]["mean_s"] = float(core.mean()) if core.size else r["face"]["mean"]
            r["face"]["bg_mean_s"] = float(g[m].mean()) if m.any() else float(g.mean())
    for r in rows:
        r.pop("gray", None)

    def add(name, method, value, threshold, level, why):
        indicators.append({"name": name, "method": method, "value": value, "threshold": threshold,
                           "level": level, "explanation": why})

    # --- metadata
    tags = info.get("tags", {})
    enc = tags.get("encoder") or tags.get("software")
    if not tags.get("creation_time"):
        add("Metadata: no creation time", "Container metadata", "missing", "present", "info",
            "Many editing, messaging and screen-recording tools strip creation time, so this is only context.")
    if enc:
        add("Metadata: encoder tag", "Container metadata", enc, "-", "info",
            "Re-encoding by a tool is normal for shared videos and is not evidence of manipulation.")

    # --- sharpness / noise consistency
    if len(face_rows) >= 5:
        ratios = [r["face"]["lap"] / max(r["face"]["bg_lap"], 1e-6) for r in face_rows]
        med = float(np.median(ratios))
        low_share = float(np.mean([x < 0.4 for x in ratios]))
        lvl = "moderate" if (med < 0.4 and low_share >= 0.6) else ("weak" if med > 4.0 else "none")
        add("Face vs. background sharpness", "Laplacian variance ratio", round(med, 2),
            "face notably softer if median < 0.4; much sharper if > 4", lvl,
            "Face swaps often leave the face region softer or sharper than the rest of the frame. "
            "Shallow depth of field and beauty filters can cause the same pattern.")
        nr = float(np.median([r["face"]["hp"] / max(r["face"]["bg_hp"], 1e-6) for r in face_rows]))
        add("Face vs. background noise level", "High-pass residual ratio", round(nr, 2),
            "outside 0.5-2.0 is unusual", "weak" if (nr < 0.5 or nr > 2.0) else "none",
            "Camera noise should be roughly consistent across a frame; pasted or generated regions can differ.")
        fm = np.array([r["face"]["mean_s"] for r in face_rows])
        bm = np.array([r["face"]["bg_mean_s"] for r in face_rows])
        if len(fm) >= 10:
            fd, bd = np.std(np.diff(fm)), max(np.std(np.diff(bm)), 0.3)
            ratio = float(fd / bd)

            add("Face-region brightness flicker", "Frame-to-frame brightness change, face vs background",
                round(ratio, 2), "moderate if > 3 and face change > 2.0 grey levels",
                "moderate" if (ratio > 3 and fd > 2.0) else "none",
                "Frame-wise generation can cause the face region to flicker independently of the background. "
                "Auto-exposure and moving lights can also do this.")
        if stride == 1 and len(face_rows) >= 12:
            cx = np.array([r["face"]["box"][0] + r["face"]["box"][2] / 2 for r in face_rows])
            wd = np.median([r["face"]["box"][2] for r in face_rows])
            jitter = float(np.std(np.diff(cx, 2)) / max(wd, 1))
            add("Face-box jitter", "Second-difference of face position / face width", round(jitter, 3),
                "> 0.12 face-widths", "weak" if jitter > 0.12 else "none",
                "Unstable face placement between consecutive frames can accompany synthetic faces, but also "
                "results from the simple face detector used here.")
    # --- temporal
    if n >= 10:
        add("Frozen / duplicated frames", "Consecutive-frame difference", f"{dup}/{n - 1}",
            "> 30% near-identical frames", "weak" if dup / max(n - 1, 1) > 0.3 else "none",
            "Long runs of identical frames can indicate re-timed or composited footage; screen recordings "
            "of static content do this normally.")
        add("Scene cuts", "Colour-histogram change", cuts, "-", "info",
            "Cuts are normal in edited videos; reported for context only.")
    # --- A/V sync
    sync_note = "Not evaluated"
    tmpdir = tempfile.mkdtemp(prefix="tn_df_")
    try:
        wav = os.path.join(tmpdir, "a.wav")
        if ffmpeg and info.get("has_audio") is not False and stride == 1 and len(face_rows) >= 30 \
                and extract_audio_wav(path, ffmpeg, wav, 300):
            env = _audio_envelope(wav, fps, stride, n)
            motion = []
            last = None
            for r in rows:
                m = r.get("mouth") if r.get("face") else None
                motion.append(float(np.mean(np.abs(m - last))) if (m is not None and last is not None) else np.nan)
                last = m
            motion = np.array(motion)
            ok_idx = ~np.isnan(motion)
            if env is not None and ok_idx.sum() >= 30 and np.std(env[ok_idx]) > 1e-4 and np.std(motion[ok_idx]) > 1e-4:
                r_val = float(np.corrcoef(env[ok_idx], motion[ok_idx])[0, 1])
                add("Lip motion vs. audio energy", "Pearson correlation (mouth-region motion, audio RMS)",
                    round(r_val, 2), "weak if < 0.05 while speech energy varies",
                    "weak" if r_val < 0.05 else "none",
                    "In genuine talking-head video, mouth movement usually tracks speech loudness. A low value can "
                    "also come from off-screen speakers, music or a poor face detection.")
                sync_note = "Evaluated"
            else:
                sync_note = "Not evaluated: not enough varying speech/mouth motion"
        else:
            sync_note = "Not evaluated: needs ffmpeg, an audio track and at least 30 consecutive face frames"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    add("Synthetic speech detection", "Not implemented", "-", "-", "info",
        "No voice model is bundled; the tool makes no claim about whether speech is synthetic or whose voice it is.")

    # --- overall
    moderate = sum(1 for i in indicators if i["level"] == "moderate")
    weak = sum(1 for i in indicators if i["level"] == "weak")
    reasons = []
    if not cascade_ok:
        category = CAT_INCONCLUSIVE
        reasons.append("The face-detector model file is not available in this OpenCV build "
                       "(install opencv-python-headless 4.x), so face-region checks could not run.")
    elif n < 10:
        category = CAT_INCONCLUSIVE
        reasons.append(f"Only {n} frame(s) could be analysed (need at least 10).")
    elif len(face_rows) < 5:
        category = CAT_INCONCLUSIVE
        reasons.append("A face was detected in fewer than 5 analysed frames, so face-region checks could not run. "
                       "Only general checks (metadata, frozen frames, cuts) were possible.")
    elif moderate >= 2 or (moderate >= 1 and weak >= 2):
        category = CAT_POSITIVE
        reasons.append(f"{moderate} moderate and {weak} weak indicator(s) were found by the implemented checks.")
    else:
        category = CAT_NEGATIVE
        reasons.append(f"{moderate} moderate and {weak} weak indicator(s) were found. This does not show the "
                       "video is authentic.")
    return {"ok": True, "category": category, "reasons": reasons, "uncertainty": "high",
            "video": {**{k2: v for k2, v in info.items() if k2 != "tags"}, "tags": tags,
                      "frames_analysed": n, "frames_with_face": len(face_rows), "frame_stride": stride},
            "indicators": indicators, "av_sync_status": sync_note, "thumbnails": thumbs,
            "methods": sorted({i["method"] for i in indicators if i["method"] != "Not implemented"}),
            "limitations": LIMITATIONS}
