import os
import json
import glob
import math
import wave
import random
import asyncio
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageFont

try:
    import edge_tts
    HAS_EDGE_TTS = True
except ImportError:
    HAS_EDGE_TTS = False

EPISODE_JSON = os.environ.get("EPISODE_JSON", "episodes/episode.json")
ASSETS_DIR = "assets"
BUILD_DIR = "build"
os.makedirs(BUILD_DIR, exist_ok=True)

OUTPUT_MP4 = os.path.join(BUILD_DIR, "output.mp4")
COVER_JPG = os.path.join(BUILD_DIR, "cover.jpg")
RAW_VIDEO = os.path.join(BUILD_DIR, "video_no_audio.mp4")
MIXED_AUDIO = os.path.join(BUILD_DIR, "mixed_audio.wav")

FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSerifDevanagari-Bold.ttf",
    "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
]
FONT_REG_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
    "/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf",
]

VOICE_MAP = {
    "RAGHAV": "hi-IN-MadhurNeural",
    "LAKSHYA": "hi-IN-MadhurNeural",
    "DASHANAN": "hi-IN-MadhurNeural",
    "SIYA": "hi-IN-SwaraNeural",
    "KAIKEYI": "hi-IN-SwaraNeural",
}

SPEAKER_COLORS = {
    "RAGHAV": (40, 175, 255),
    "LAKSHYA": (70, 210, 145),
    "SIYA": (255, 195, 70),
    "DASHANAN": (225, 55, 65),
    "KAIKEYI": (190, 95, 245),
}


def pick_font(candidates):
    for p in candidates:
        if os.path.exists(p):
            return p
    for pattern in (
        "/usr/share/fonts/**/*Devanagari*.ttf",
        "/usr/share/fonts/**/*Deva*.ttf",
        "/usr/share/fonts/**/*.ttf",
    ):
        matches = sorted(glob.glob(pattern, recursive=True))
        if matches:
            return matches[0]
    raise FileNotFoundError(f"Hindi font not found. Tried: {candidates}")


def ease_out_cubic(x):
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def ease_in_out(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3.0 - 2.0 * x)


def wrap_text(draw, text, font, max_width):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        cand = (cur + " " + w).strip()
        bb = draw.textbbox((0, 0), cand, font=font)
        if bb[2] - bb[0] <= max_width or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit_cover(img, target_w, target_h, scale=1.0):
    bw, bh = img.size
    ratio = max(target_w / bw, target_h / bh) * scale
    nw, nh = int(bw * ratio), int(bh * ratio)
    resized = img.resize((nw, nh), Image.LANCZOS)
    left = max(0, (nw - target_w) // 2)
    top = max(0, (nh - target_h) // 2)
    return resized.crop((left, top, left + target_w, top + target_h))


async def synthesize_lines(lines):
    if not HAS_EDGE_TTS:
        raise RuntimeError("edge-tts is not installed.")
    audio_parts = []
    for idx, item in enumerate(lines):
        spk = str(item.get("speaker", "RAGHAV")).upper()
        text = str(item.get("text", "")).strip()
        voice = VOICE_MAP.get(spk, "hi-IN-MadhurNeural")
        mp3_path = os.path.join(BUILD_DIR, f"line_{idx:02d}.mp3")
        wav_path = os.path.join(BUILD_DIR, f"line_{idx:02d}.wav")
        last_err = None
        for attempt in range(1, 4):
            try:
                communicate = edge_tts.Communicate(text, voice, rate="-2%")
                await communicate.save(mp3_path)
                if os.path.exists(mp3_path) and os.path.getsize(mp3_path) > 0:
                    last_err = None
                    break
                last_err = RuntimeError(f"Empty MP3 for line {idx}")
            except Exception as exc:
                last_err = exc
                print(f"edge-tts attempt {attempt}/3 failed for line {idx}: {exc}")
                await asyncio.sleep(2 * attempt)
        if last_err is not None:
            raise last_err
        subprocess.run([
            "ffmpeg", "-y", "-i", mp3_path, "-ar", "24000", "-ac", "1", wav_path
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with wave.open(wav_path, "rb") as wf:
            dur = wf.getnframes() / wf.getframerate()
        audio_parts.append((spk, text, wav_path, dur))
    return audio_parts


def build_dialogue_and_timeline(audio_parts, intro_pad=2.0, gap=0.35):
    sr = 24000
    chunks = [np.zeros(int(intro_pad * sr), dtype=np.int16)]
    timeline = []
    t = intro_pad
    for spk, text, wav_path, dur in audio_parts:
        with wave.open(wav_path, "rb") as wf:
            data = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
        chunks.append(data)
        timeline.append((t, t + dur, spk, text))
        t += dur
        chunks.append(np.zeros(int(gap * sr), dtype=np.int16))
        t += gap
    chunks.append(np.zeros(int(3.2 * sr), dtype=np.int16))
    min_samples = int(60.5 * sr)
    cur_len = sum(len(c) for c in chunks)
    if cur_len < min_samples:
        chunks.append(np.zeros(min_samples - cur_len, dtype=np.int16))
    full = np.concatenate(chunks)
    dlg_wav = os.path.join(BUILD_DIR, "dialogue_full.wav")
    with wave.open(dlg_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(full.tobytes())
    return dlg_wav, timeline, len(full) / sr, full.astype(np.float32) / 32768.0, sr


def main():
    with open(EPISODE_JSON, "r", encoding="utf-8") as f:
        ep = json.load(f)

    W, H, FPS = 1080, 1920, 24
    print("Generating Neo-Kosala Hindi voices with edge-tts...")
    audio_parts = asyncio.run(synthesize_lines(ep["lines"]))
    dlg_wav, timeline, DURATION, wave_f32, sr = build_dialogue_and_timeline(audio_parts)
    TOTAL_FRAMES = int(DURATION * FPS)
    print(f"Total video duration: {DURATION:.2f}s ({TOTAL_FRAMES} frames, {W}x{H} @ {FPS}fps)")

    # Mix background music with -stream_loop -1 (FFmpeg-safe)
    music_path = next((os.path.join(ASSETS_DIR, c) for c in ("music.mp3", "music.wav", "music.m4a") if os.path.exists(os.path.join(ASSETS_DIR, c))), None)
    if music_path:
        fc = (
            f"[0:a]atrim=0:{DURATION:.3f},asetpts=PTS-STARTPTS,volume=0.20,"
            f"afade=t=in:st=0:d=1.0,afade=t=out:st={max(0, DURATION-2.2):.3f}:d=2.2[m];"
            f"[1:a]volume=1.18[d];"
            f"[m][d]amix=inputs=2:duration=shortest:normalize=0,alimiter=limit=0.95[out]"
        )
        res = subprocess.run([
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", music_path, "-i", dlg_wav,
            "-filter_complex", fc, "-map", "[out]", "-ar", "44100", "-ac", "2", MIXED_AUDIO
        ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg audio mix failed ({res.returncode}):\n{res.stderr.decode(errors='ignore')}")
    else:
        subprocess.run([
            "ffmpeg", "-y", "-i", dlg_wav, "-ar", "44100", "-ac", "2", MIXED_AUDIO
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    bg1 = Image.open(os.path.join(ASSETS_DIR, "bg1.png")).convert("RGB")
    bg2_path = os.path.join(ASSETS_DIR, "bg2.png")
    bg2 = Image.open(bg2_path).convert("RGB") if os.path.exists(bg2_path) else bg1

    f_title = ImageFont.truetype(pick_font(FONT_BOLD_CANDIDATES), 82)
    f_subt = ImageFont.truetype(pick_font(FONT_REG_CANDIDATES), 40)
    f_sub = ImageFont.truetype(pick_font(FONT_BOLD_CANDIDATES), 44)
    f_spk = ImageFont.truetype(pick_font(FONT_BOLD_CANDIDATES), 32)

    # Generate high-CTR cover JPEG alongside video
    cover = fit_cover(bg1, W, H, 1.04).convert("RGBA")
    cov_ui = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    cd = ImageDraw.Draw(cov_ui)
    cd.rectangle((0, 0, W, H), fill=(10, 8, 22, 110))
    cd.rounded_rectangle((70, 560, W - 70, 1280), radius=32, fill=(14, 12, 30, 185), outline=(255, 200, 85, 220), width=4)
    t_str = ep.get("title", "NEO-KOSALA")
    tb = cd.textbbox((0, 0), t_str, font=f_title)
    cd.text(((W - (tb[2] - tb[0])) / 2, 650), t_str, font=f_title, fill=(255, 220, 115, 255))
    sub_lines = wrap_text(cd, ep.get("subtitle", ""), f_sub, W - 220)
    cy = 820
    for ln in sub_lines[:3]:
        bb = cd.textbbox((0, 0), ln, font=f_sub)
        cd.text(((W - (bb[2] - bb[0])) / 2, cy), ln, font=f_sub, fill=(255, 248, 236, 255))
        cy += 68
    cover.alpha_composite(cov_ui)
    cover.convert("RGB").save(COVER_JPG, "JPEG", quality=92)
    print(f"Saved cover: {COVER_JPG}")

    rng = random.Random(2099)
    sparks = [{"x": rng.uniform(0, W), "y": rng.uniform(0, H),
               "vy": rng.uniform(45, 130), "r": rng.uniform(2, 5),
               "alpha": rng.randint(70, 175)} for _ in range(48)]

    proc = subprocess.Popen([
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
        "-pix_fmt", "yuv420p", RAW_VIDEO
    ], stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    mid_t = DURATION * 0.50
    for fi in range(TOTAL_FRAMES):
        t = fi / FPS
        scale = 1.02 + 0.08 * ease_in_out(t / DURATION)
        if t < mid_t - 0.8:
            canvas = fit_cover(bg1, W, H, scale).convert("RGBA")
        elif t < mid_t + 0.8:
            k = ease_in_out((t - (mid_t - 0.8)) / 1.6)
            canvas = Image.blend(fit_cover(bg1, W, H, scale), fit_cover(bg2, W, H, scale), k).convert("RGBA")
        else:
            canvas = fit_cover(bg2, W, H, scale).convert("RGBA")

        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        for sp in sparks:
            sx = (sp["x"] + math.sin(t * 0.9 + sp["r"]) * 24) % W
            sy = (sp["y"] - t * sp["vy"]) % H
            r = sp["r"]
            od.ellipse((sx - r, sy - r, sx + r, sy + r), fill=(255, 210, 105, sp["alpha"]))
        canvas.alpha_composite(overlay)

        ui = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ud = ImageDraw.Draw(ui)

        # Persistent subtle top series pill
        ud.rounded_rectangle((W / 2 - 200, 110, W / 2 + 200, 168), radius=28,
                             fill=(12, 10, 28, 175), outline=(255, 195, 85, 180), width=2)
        badge = "NEO-KOSALA // 2099"
        bb_b = ud.textbbox((0, 0), badge, font=f_spk)
        ud.text(((W - (bb_b[2] - bb_b[0])) / 2, 120), badge, font=f_spk, fill=(255, 224, 130, 255))

        # Intro card
        if t < 2.2:
            ta = ease_out_cubic(t / 0.5) if t < 0.5 else (1.0 if t < 1.6 else 1.0 - ease_in_out((t - 1.6) / 0.6))
            ud.rectangle((0, 0, W, H), fill=(8, 6, 18, int(155 * ta)))
            title = ep.get("title", "NEO-KOSALA")
            tb = ud.textbbox((0, 0), title, font=f_title)
            ud.text(((W - (tb[2] - tb[0])) / 2, H * 0.40), title, font=f_title, fill=(255, 220, 115, int(255 * ta)))
            sub = ep.get("subtitle", "")
            for idx, ln in enumerate(wrap_text(ud, sub, f_subt, W - 160)[:2]):
                sb = ud.textbbox((0, 0), ln, font=f_subt)
                ud.text(((W - (sb[2] - sb[0])) / 2, H * 0.48 + idx * 52), ln, font=f_subt, fill=(240, 240, 255, int(240 * ta)))

        # Active subtitle card
        active_spk, active_txt, sub_alpha = None, None, 0.0
        for s, e, spk, txt in timeline:
            if s <= t <= e:
                active_spk, active_txt = spk, txt
                sub_alpha = max(0.0, min(1.0, (t - s) / 0.18, (e - t) / 0.18))
                break

        if active_txt and sub_alpha > 0.02 and t < DURATION - 3.2:
            col = SPEAKER_COLORS.get(active_spk, (255, 195, 70))
            wrapped = wrap_text(ud, active_txt, f_sub, int(W * 0.80))
            lh = 62
            pad_x, pad_y = 40, 26
            lw_max = max(ud.textbbox((0, 0), ln, font=f_sub)[2] for ln in wrapped)
            box_w = max(460, lw_max + pad_x * 2)
            box_h = len(wrapped) * lh + pad_y * 2
            bx0 = (W - box_w) / 2
            by0 = H * 0.62 - box_h / 2
            ud.rounded_rectangle((bx0, by0, bx0 + box_w, by0 + box_h), radius=24,
                                 fill=(12, 10, 26, int(210 * sub_alpha)),
                                 outline=(*col, int(210 * sub_alpha)), width=4)
            sb = ud.textbbox((0, 0), active_spk, font=f_spk)
            ud.rounded_rectangle((bx0 + 28, by0 - 26, bx0 + 28 + (sb[2] - sb[0]) + 40, by0 + 26),
                                 radius=16, fill=(*col, int(245 * sub_alpha)))
            ud.text((bx0 + 48, by0 - 18), active_spk, font=f_spk, fill=(10, 10, 18, int(255 * sub_alpha)))
            cy = by0 + pad_y
            for ln in wrapped:
                bb = ud.textbbox((0, 0), ln, font=f_sub)
                ud.text(((W - (bb[2] - bb[0])) / 2, cy), ln, font=f_sub, fill=(255, 250, 242, int(255 * sub_alpha)))
                cy += lh

        # Closing card
        if t >= DURATION - 3.4:
            ea = ease_in_out((t - (DURATION - 3.4)) / 0.9)
            ud.rectangle((0, 0, W, H), fill=(8, 6, 18, int(185 * ea)))
            cl = ep.get("closing_line", "आगे की कहानी देखिए अगले एपिसोड में!")
            for idx, ln in enumerate(wrap_text(ud, cl, f_sub, W - 180)[:3]):
                cb = ud.textbbox((0, 0), ln, font=f_sub)
                ud.text(((W - (cb[2] - cb[0])) / 2, H * 0.44 + idx * 62), ln, font=f_sub, fill=(255, 220, 115, int(255 * ea)))

        if t > DURATION - 0.8:
            fa = ease_in_out((t - (DURATION - 0.8)) / 0.8)
            ud.rectangle((0, 0, W, H), fill=(6, 5, 14, int(255 * fa)))

        canvas.alpha_composite(ui)
        proc.stdin.write(canvas.convert("RGB").tobytes())

    proc.stdin.close()
    stderr = proc.stderr.read().decode(errors="ignore")
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(stderr)

    subprocess.run([
        "ffmpeg", "-y", "-i", RAW_VIDEO, "-i", MIXED_AUDIO,
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart", OUTPUT_MP4
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    print(f"DONE: {OUTPUT_MP4}")


if __name__ == "__main__":
    main()
