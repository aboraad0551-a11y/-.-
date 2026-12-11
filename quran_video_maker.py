import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

# ========================
# إعدادات المجلدات الأساسية
# ========================
SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_BASE = Path.home() / "Desktop" / "QuranVideos"
BASE_DIR = SCRIPT_DIR if (SCRIPT_DIR / "backgrounds").exists() or os.environ.get("GITHUB_ACTIONS") else LOCAL_BASE
BG_DIR = BASE_DIR / "backgrounds"
OUT_DIR = BASE_DIR / "output"
HISTORY_FILE = BASE_DIR / "history.json"

# ========================
# أبعاد الجودة الفائقة (4K عمودي 60 إطار)
# ========================
WIDTH = 2160
HEIGHT = 3840
FPS = 60

# ========================
# القراء الداعمون للمزامنة كلمة بكلمة (Quran.com API v4)
# ========================
RECITERS = [
    ("مشاري راشد العفاسي", 7),
    ("محمود خليل الحصري", 6),
    ("عبد الباسط عبد الصمد", 2),
    ("عبد الرحمن السديس", 3),
    ("أبو بكر الشاطري", 4),
]

# ========================
# قائمة آيات قصيرة ومؤثرة (تظهر بخط كبير وواضح جداً)
# ========================
VERSES = [
    (94, 5, "الشرح"),
    (94, 6, "الشرح"),
    (93, 5, "الضحى"),
    (13, 28, "الرعد"),
    (3, 173, "آل عمران"),
    (21, 87, "الأنبياء"),
    (65, 3, "الطلاق"),
    (2, 152, "البقرة"),
    (40, 60, "غافر"),
    (39, 10, "الزمر"),
    (29, 69, "العنكبوت"),
    (55, 60, "الرحمن"),
    (14, 7, "إبراهيم"),
    (16, 128, "النحل"),
]

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def ensure_dirs():
    BG_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)


def find_browser() -> str | None:
    candidates = [
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return str(path)
    return None


def http_get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_verse_words(surah: int, ayah: int) -> list[str]:
    url = f"https://api.quran.com/api/v4/verses/by_key/{surah}:{ayah}?words=true&word_fields=text_uthmani"
    data = http_get_json(url)
    words_raw = data.get("verse", {}).get("words", [])
    words = [
        w["text_uthmani"].strip()
        for w in words_raw
        if w.get("char_type_name") != "end" and w.get("text_uthmani")
    ]
    if not words:
        raise RuntimeError(f"تعذر جلب كلمات الآية {surah}:{ayah}")
    return words


def fetch_recitation_and_segments(reciter_id: int, surah: int, ayah: int, tmp: Path):
    verse_key = f"{surah}:{ayah}"
    url = f"https://api.quran.com/api/v4/chapter_recitations/{reciter_id}/{surah}?segments=true"
    data = http_get_json(url)
    audio_file = data.get("audio_file", {})
    audio_url = audio_file.get("audio_url")
    timestamps = audio_file.get("timestamps", [])

    verse_ts = next((t for t in timestamps if t.get("verse_key") == verse_key), None)
    if not audio_url or not verse_ts:
        raise RuntimeError(f"تعذر جلب التلاوة أو التوقيتات للآية {verse_key}")

    full_mp3 = tmp / "full_surah.mp3"
    req = urllib.request.Request(audio_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(full_mp3, "wb") as f:
        shutil.copyfileobj(resp, f)

    start_ms = float(verse_ts["timestamp_from"])
    end_ms = float(verse_ts["timestamp_to"])
    clip_mp3 = tmp / "recitation.mp3"

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start_ms / 1000.0:.3f}",
            "-to",
            f"{end_ms / 1000.0:.3f}",
            "-i",
            str(full_mp3),
            "-c",
            "copy",
            str(clip_mp3),
        ],
        check=True,
        capture_output=True,
    )

    raw_segments = verse_ts.get("segments", [])
    segments = []
    for seg in raw_segments:
        if len(seg) >= 3:
            w_idx = int(seg[0]) - 1
            w_start = max(0.0, (float(seg[1]) - start_ms) / 1000.0)
            w_end = max(w_start + 0.08, (float(seg[2]) - start_ms) / 1000.0)
            segments.append((w_idx, w_start, w_end))

    return clip_mp3, segments


def get_audio_duration(audio_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


def compute_font_size(words: list[str]) -> int:
    total_chars = sum(len(w) for w in words)
    if total_chars > 75:
        return 125
    if total_chars > 45:
        return 145
    return 170


def render_word_state_png(
    browser_path: str,
    words: list[str],
    active_idx: int,
    surah_name: str,
    ayah: int,
    reciter_name: str,
    out_png: Path,
):
    font_size = compute_font_size(words)
    spans = []
    for i, word in enumerate(words):
        if i < active_idx:
            cls = "word read"
        elif i == active_idx:
            cls = "word active"
        else:
            cls = "word upcoming"
        spans.append(f'<span class="{cls}">{word}</span>')
    words_html = " ".join(spans)

    html_content = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8">
<style>
  @import url('https://fonts.googleapis.com/css2?family=Scheherazade+New:wght@700&family=Cairo:wght@700&display=swap');
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  html, body {{
    width: {WIDTH}px;
    height: {HEIGHT}px;
    background: transparent !important;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .card {{
    width: 1920px;
    padding: 130px 90px;
    text-align: center;
    background: radial-gradient(circle at center, rgba(4, 10, 16, 0.62) 0%, rgba(4, 10, 16, 0.25) 70%, rgba(0, 0, 0, 0) 100%);
    border-radius: 72px;
  }}
  .ayah {{
    font-family: 'Scheherazade New', 'Amiri', 'Traditional Arabic', serif;
    font-weight: 700;
    font-size: {font_size}px;
    line-height: 2.25;
    margin-bottom: 90px;
  }}
  .bracket {{
    color: #F4D06F;
    text-shadow: 0 8px 36px rgba(0, 0, 0, 0.95);
  }}
  .word {{
    transition: none;
  }}
  .word.read {{
    color: #FFFFFF;
    -webkit-text-stroke: 2px rgba(255, 255, 255, 0.35);
    text-shadow: 0 10px 40px rgba(0, 0, 0, 0.95);
  }}
  .word.active {{
    color: #FFE484;
    -webkit-text-stroke: 2.5px rgba(255, 228, 132, 0.45);
    text-shadow: 0 0 42px rgba(255, 215, 100, 0.85), 0 10px 44px rgba(0, 0, 0, 0.98);
  }}
  .word.upcoming {{
    color: rgba(255, 255, 255, 0.32);
    text-shadow: 0 8px 30px rgba(0, 0, 0, 0.75);
  }}
  .meta {{
    font-family: 'Cairo', 'Segoe UI', sans-serif;
    font-size: 66px;
    font-weight: 700;
    color: #F4D06F;
    text-shadow: 0 6px 24px rgba(0, 0, 0, 0.95);
  }}
</style>
</head>
<body>
  <div class="card">
    <div class="ayah"><span class="bracket">﴿</span> {words_html} <span class="bracket">﴾</span></div>
    <div class="meta">سورة {surah_name} • آية {ayah} &nbsp;|&nbsp; القارئ: {reciter_name}</div>
  </div>
</body>
</html>"""

    html_path = out_png.with_suffix(".html")
    html_path.write_text(html_content, encoding="utf-8")

    cmd = [
        browser_path,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--default-background-color=00000000",
        f"--window-size={WIDTH},{HEIGHT}",
        "--virtual-time-budget=3500",
        f"--screenshot={str(out_png)}",
        html_path.as_uri(),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def build_synced_overlay_concat(
    browser_path: str,
    words: list[str],
    segments: list[tuple[int, float, float]],
    duration: float,
    surah_name: str,
    ayah: int,
    reciter_name: str,
    tmp: Path,
) -> Path:
    # بناء جدول زمني مرتب لكل كلمة
    word_times: dict[int, float] = {}
    for w_idx, w_start, _ in segments:
        if 0 <= w_idx < len(words) and w_idx not in word_times:
            word_times[w_idx] = w_start

    # في حال نقص بعض التوقيتات يتم توزيعها تلقائياً
    if len(word_times) < len(words):
        step = max(0.25, (duration - 1.5) / max(1, len(words)))
        timeline = [(i, i * step) for i in range(len(words))]
    else:
        timeline = sorted(word_times.items(), key=lambda x: x[1])

    png_cache: dict[int, Path] = {}
    slides_lines = []

    first_start = timeline[0][1]
    if first_start > 0.08:
        intro_png = tmp / "state_intro.png"
        render_word_state_png(browser_path, words, -1, surah_name, ayah, reciter_name, intro_png)
        slides_lines.append(f"file '{intro_png.as_posix()}'")
        slides_lines.append(f"duration {first_start:.3f}")

    for idx, (w_idx, t_start) in enumerate(timeline):
        if w_idx not in png_cache:
            p = tmp / f"state_{w_idx}.png"
            render_word_state_png(browser_path, words, w_idx, surah_name, ayah, reciter_name, p)
            png_cache[w_idx] = p

        next_t = timeline[idx + 1][1] if idx + 1 < len(timeline) else duration
        dur = max(0.08, next_t - t_start)
        slides_lines.append(f"file '{png_cache[w_idx].as_posix()}'")
        slides_lines.append(f"duration {dur:.3f}")

    # إظهار الآية كاملة مضاءة في الثواني الأخيرة
    final_png = tmp / "state_final.png"
    render_word_state_png(browser_path, words, len(words), surah_name, ayah, reciter_name, final_png)
    slides_lines.append(f"file '{final_png.as_posix()}'")
    slides_lines.append("duration 1.500")
    slides_lines.append(f"file '{final_png.as_posix()}'")

    concat_file = tmp / "slides.txt"
    concat_file.write_text("\n".join(slides_lines), encoding="utf-8")
    return concat_file


def pick_next_item():
    if os.environ.get("GITHUB_ACTIONS"):
        slot = int(time.time() // 36000)
        surah, ayah, surah_name = VERSES[slot % len(VERSES)]
        reciter_name, reciter_id = RECITERS[slot % len(RECITERS)]
        return surah, ayah, surah_name, reciter_name, reciter_id

    history = []
    if HISTORY_FILE.exists():
        try:
            history = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            history = []

    used_keys = set(history[-len(VERSES) + 1 :]) if len(history) >= len(VERSES) else set(history)
    available = [v for v in VERSES if f"{v[0]}:{v[1]}" not in used_keys]
    if not available:
        available = VERSES

    surah, ayah, surah_name = random.choice(available)
    reciter_name, reciter_id = random.choice(RECITERS)

    history.append(f"{surah}:{ayah}")
    HISTORY_FILE.write_text(json.dumps(history[-50:], ensure_ascii=False, indent=2), encoding="utf-8")
    return surah, ayah, surah_name, reciter_name, reciter_id


def pick_background() -> Path | None:
    if not BG_DIR.exists():
        return None
    allowed = VIDEO_EXTS | IMAGE_EXTS
    files = [p for p in BG_DIR.iterdir() if p.is_file() and p.suffix.lower() in allowed]
    return random.choice(files) if files else None


def send_to_telegram(video_path: Path, caption: str):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("تنبيه: لم يتم ضبط متغيرات تيليجرام، تم حفظ الفيديو محلياً فقط.")
        return

    boundary = f"----QuranBot{uuid.uuid4().hex}"
    fields = {
        "chat_id": chat_id,
        "caption": caption,
        "supports_streaming": "true",
    }

    body = bytearray()
    for key, val in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{key}"\r\n\r\n{val}\r\n'.encode("utf-8"))

    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="video"; filename="{video_path.name}"\r\n'
        f"Content-Type: video/mp4\r\n\r\n".encode("utf-8")
    )
    body.extend(video_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    url = f"https://api.telegram.org/bot{token}/sendVideo"
    req = urllib.request.Request(
        url,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        result = json.loads(resp.read().decode("utf-8"))
        if not result.get("ok"):
            raise RuntimeError(f"فشل إرسال الفيديو إلى تيليجرام: {result}")
    print("تم إرسال الفيديو إلى تيليجرام بنجاح!")


def build_video():
    ensure_dirs()
    browser_path = find_browser()
    if not browser_path:
        raise RuntimeError("لم يتم العثور على Google Chrome أو Microsoft Edge.")

    surah, ayah, surah_name, reciter_name, reciter_id = pick_next_item()
    print(f"جاري تجهيز: سورة {surah_name} ({surah}:{ayah}) - القارئ: {reciter_name}")

    words = fetch_verse_words(surah, ayah)
    verse_text = " ".join(words)
    bg_media = pick_background()

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_file = OUT_DIR / f"quran_4k_s{surah}_a{ayah}_{timestamp}.mp4"

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        audio_path, segments = fetch_recitation_and_segments(reciter_id, surah, ayah, tmp)
        duration = get_audio_duration(audio_path) + 1.5
        concat_file = build_synced_overlay_concat(
            browser_path, words, segments, duration, surah_name, ayah, reciter_name, tmp
        )

        if bg_media and bg_media.suffix.lower() in VIDEO_EXTS:
            bg_inputs = ["-stream_loop", "-1", "-i", str(bg_media)]
            bg_filter = (
                f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
                f"crop={WIDTH}:{HEIGHT},eq=brightness=-0.10:saturation=1.15,fps={FPS}[bg];"
            )
        elif bg_media and bg_media.suffix.lower() in IMAGE_EXTS:
            bg_inputs = ["-loop", "1", "-t", f"{duration:.2f}", "-i", str(bg_media)]
            bg_filter = (
                f"[0:v]scale=2560:4552:force_original_aspect_ratio=increase,"
                f"crop=2560:4552,"
                f"zoompan=z='min(zoom+0.0007,1.15)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={WIDTH}x{HEIGHT}:fps={FPS},"
                f"eq=brightness=-0.10:saturation=1.15[bg];"
            )
        else:
            bg_inputs = ["-f", "lavfi", "-i", f"color=c=#0B2224:s={WIDTH}x{HEIGHT}:r={FPS}:d={duration:.2f}"]
            bg_filter = "[0:v]hue=h='t*8',vignette=PI/4,format=yuv420p[bg];"

        # صوت قوي وعميق وواضح جداً مع صدى مسجد دافئ
        audio_filter = (
            "[2:a]highpass=f=70,"
            "bass=g=4.5:f=110:w=0.6,"
            "equalizer=f=3200:t=q:w=1.2:g=3.0,"
            "aecho=0.88:0.90:55|110:0.30|0.15,"
            "loudnorm=I=-11:TP=-1.0:LRA=9[aout]"
        )

        filter_complex = (
            bg_filter
            + "[1:v]format=rgba[txt];"
            + "[bg][txt]overlay=(W-w)/2:(H-h)/2:shortest=1[vout];"
            + audio_filter
        )

        cmd = [
            "ffmpeg",
            "-y",
            *bg_inputs,
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_file),
            "-i",
            str(audio_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-t",
            f"{duration:.2f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            "-movflags",
            "+faststart",
            str(output_file),
        ]
        subprocess.run(cmd, check=True)

    print(f"تم إنشاء فيديو 4K بنجاح في:\n{output_file}")
    caption = f"﴿ {verse_text} ﴾\n\nسورة {surah_name} • آية {ayah}\nالقارئ: {reciter_name}"
    send_to_telegram(output_file, caption)


if __name__ == "__main__":
    try:
        build_video()
    except Exception as exc:
        print(f"حدث خطأ: {exc}", file=sys.stderr)
        sys.exit(1)