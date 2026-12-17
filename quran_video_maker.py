import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

# ========================
# إعدادات المجلدات الأساسية
# ========================
SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_BASE = Path.home() / "Desktop" / "QuranVideos"
BASE_DIR = (
    SCRIPT_DIR
    if (SCRIPT_DIR / "backgrounds").exists() or os.environ.get("GITHUB_ACTIONS")
    else LOCAL_BASE
)
BG_DIR = BASE_DIR / "backgrounds"
OUT_DIR = BASE_DIR / "output"

# ========================
# بيانات القناة (تظهر أسفل الفيديو بشكل مختصر)
# ========================
CHANNEL_NAME = "أبو رعد البعداني"
CHANNEL_DISPLAY_URL = "@أبورعد_البعداني"
CHANNEL_FULL_URL = "https://www.youtube.com/@%D8%A3%D8%A8%D9%88%D8%B1%D8%B9%D8%AF_%D8%A7%D9%84%D8%A8%D8%B9%D8%AF%D8%A7%D9%86%D9%8A"

# ========================
# أبعاد الجودة العالية (4K عمودي 30 إطار — مناسب لتيليجرام ويوتيوب شورتس والمنصات)
# ========================
WIDTH = 2160
HEIGHT = 3840
FPS = 30

# ========================
# استبعاد القراء الأربعة المطلوب إلغاؤهم
# ========================
EXCLUDED_RECITER_IDS = {4, 5, 6, 8, 9, 12}
EXCLUDED_KEYWORDS = ("الحصري", "الشاطري", "المنشاوي", "الرفاعي")

# ========================
# قراء إضافيون موثوقون بصيغة آية بآية (EveryAyah)
# ========================
EVERYAYAH_RECITERS = [
    ("ياسر الدوسري", "everyayah", "Yasser_Ad-Dussary_128kbps"),
    ("سعد الغامدي", "everyayah", "Ghamadi_40kbps"),
    ("ماهر المعيقلي", "everyayah", "MaherAlMuaiqly128kbps"),
]

FALLBACK_QURANCOM_RECITERS = [
    ("مشاري راشد العفاسي", "qurancom", 7),
    ("عبد الباسط عبد الصمد", "qurancom", 2),
    ("عبد الرحمن السديس", "qurancom", 3),
    ("سعود الشريم", "qurancom", 10),
    ("سعد الغامدي", "qurancom", 13),
]

# ========================
# القرآن الكريم كاملاً ما عدا جزء عمّ (من سورة الفاتحة 1 إلى المرسلات 77)
# ========================
MAX_SURAH_ID = 77

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def to_arabic_num(n: int) -> str:
    return str(n).translate(ARABIC_DIGITS)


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


def fetch_chapters_without_juz_amma() -> list[dict]:
    data = http_get_json("https://api.quran.com/api/v4/chapters?language=ar")
    chapters = [
        c for c in data.get("chapters", []) if 1 <= int(c["id"]) <= MAX_SURAH_ID
    ]
    if not chapters:
        raise RuntimeError("تعذر جلب سور القرآن الكريم.")
    return chapters


def is_excluded_reciter(rid: int, name: str) -> bool:
    if rid in EXCLUDED_RECITER_IDS:
        return True
    return any(kw in name for kw in EXCLUDED_KEYWORDS)


def fetch_all_reciters() -> list[tuple[str, str, str | int]]:
    reciters: list[tuple[str, str, str | int]] = list(EVERYAYAH_RECITERS)
    try:
        data = http_get_json(
            "https://api.quran.com/api/v4/resources/recitations?language=ar"
        )
        for r in data.get("recitations", []):
            rid = r.get("id")
            tname = (r.get("translated_name") or {}).get("name")
            name = tname or r.get("reciter_name") or ""
            style = r.get("style")
            if rid and name and not is_excluded_reciter(int(rid), name):
                label = f"{name} ({style})" if style else name
                reciters.append((label, "qurancom", int(rid)))
    except Exception:
        reciters.extend(FALLBACK_QURANCOM_RECITERS)
    return reciters


def fetch_verse_text_uthmani(surah: int, ayah: int) -> str:
    url = f"https://api.quran.com/api/v4/quran/verses/uthmani?verse_key={surah}:{ayah}"
    data = http_get_json(url)
    verses = data.get("verses", [])
    if not verses or not verses[0].get("text_uthmani"):
        raise RuntimeError(f"تعذر جلب النص العثماني للآية {surah}:{ayah}")
    return verses[0]["text_uthmani"].strip()


def fetch_surah_audio_and_timestamps(reciter_id: int, surah: int, tmp: Path):
    url = f"https://api.quran.com/api/v4/chapter_recitations/{reciter_id}/{surah}?segments=true"
    data = http_get_json(url)
    audio_file = data.get("audio_file", {})
    audio_url = audio_file.get("audio_url")
    timestamps = audio_file.get("timestamps", [])
    if not audio_url or not timestamps:
        raise RuntimeError(f"تعذر جلب تلاوة سورة {surah} للقارئ {reciter_id}")

    full_mp3 = tmp / f"surah_{surah}_{reciter_id}.mp3"
    req = urllib.request.Request(audio_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=90) as resp, open(full_mp3, "wb") as f:
        shutil.copyfileobj(resp, f)

    ts_map = {t.get("verse_key"): t for t in timestamps if t.get("verse_key")}
    return full_mp3, ts_map


def download_everyayah_ayah(reciter_folder: str, surah: int, ayah: int, dest_mp3: Path):
    url = f"https://everyayah.com/data/{reciter_folder}/{surah:03d}{ayah:03d}.mp3"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp, open(dest_mp3, "wb") as f:
        shutil.copyfileobj(resp, f)


def slice_ayah_audio(full_mp3: Path, verse_ts: dict, dest_mp3: Path):
    start_ms = float(verse_ts["timestamp_from"])
    end_ms = float(verse_ts["timestamp_to"])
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
            str(dest_mp3),
        ],
        check=True,
        capture_output=True,
    )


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


# ========================
# تحليل ألوان وسطوع الخلفية تلقائياً لضمان وضوح النص 100%
# ========================
def analyze_region_rgb(bg_media: Path | None) -> tuple[float, float, float, float, float]:
    """
    تُرجع (متوسط_R, متوسط_G, متوسط_B, متوسط_السطوع, تباين_السطوع)
    لمنطقة الوسط التي تظهر فيها الآية القرآنية دون أي مكتبات إضافية.
    """
    if not bg_media or not bg_media.exists():
        return (10.0, 22.0, 32.0, 20.0, 5.0)

    sample_w, sample_h = 36, 64
    cmd = ["ffmpeg", "-v", "error"]
    if bg_media.suffix.lower() in VIDEO_EXTS:
        cmd.extend(["-ss", "1.0"])
    cmd.extend(
        [
            "-i",
            str(bg_media),
            "-frames:v",
            "1",
            "-vf",
            f"scale={sample_w}:{sample_h}:force_original_aspect_ratio=increase,crop={sample_w}:{sample_h}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ]
    )

    try:
        res = subprocess.run(cmd, capture_output=True, check=True)
        raw = res.stdout
    except Exception:
        return (20.0, 28.0, 36.0, 26.0, 10.0)

    if len(raw) < sample_w * sample_h * 3:
        return (20.0, 28.0, 36.0, 26.0, 10.0)

    rs, gs, bs, lums = [], [], [], []
    y_start, y_end = int(sample_h * 0.25), int(sample_h * 0.75)
    x_start, x_end = int(sample_w * 0.12), int(sample_w * 0.88)

    for y in range(y_start, y_end):
        for x in range(x_start, x_end):
            idx = (y * sample_w + x) * 3
            r, g, b = raw[idx], raw[idx + 1], raw[idx + 2]
            rs.append(r)
            gs.append(g)
            bs.append(b)
            lums.append(0.299 * r + 0.587 * g + 0.114 * b)

    count = max(1, len(lums))
    avg_r = sum(rs) / count
    avg_g = sum(gs) / count
    avg_b = sum(bs) / count
    avg_l = sum(lums) / count
    var_l = sum((l - avg_l) ** 2 for l in lums) / count
    std_l = var_l**0.5
    return (avg_r, avg_g, avg_b, avg_l, std_l)


def choose_adaptive_palette(bg_media: Path | None) -> dict[str, str]:
    avg_r, avg_g, avg_b, avg_l, std_l = analyze_region_rgb(bg_media)
    is_light = avg_l >= 145
    is_mixed = std_l >= 42

    if is_light:
        # خلفية فاتحة أو بيضاء → نص داكن متباين بعيد عن لون الخلفية
        if avg_g > avg_r + 12 and avg_g > avg_b + 10:
            text_color = "#0C1B33"
            accent_color = "#7A2E0E"
        elif avg_b > avg_r + 15:
            text_color = "#092A22"
            accent_color = "#7C4D00"
        else:
            text_color = "#0B2E26"
            accent_color = "#8A4F00"

        meta_color = "#14212B"
        stroke_color = "rgba(255, 255, 255, 0.45)"
        text_shadow = "0 6px 28px rgba(255, 255, 255, 0.92), 0 0 18px rgba(255, 255, 255, 0.80)"
        scrim_bg = (
            "radial-gradient(circle at center, rgba(255,255,255,0.68) 0%, rgba(255,255,255,0.34) 68%, rgba(255,255,255,0) 100%)"
            if is_mixed
            else "radial-gradient(circle at center, rgba(255,255,255,0.42) 0%, rgba(255,255,255,0.14) 70%, rgba(255,255,255,0) 100%)"
        )
        pill_bg = "rgba(255, 255, 255, 0.72)"
        pill_border = "rgba(15, 35, 30, 0.22)"
        pill_shadow = "0 4px 16px rgba(255, 255, 255, 0.65)"
    else:
        # خلفية داكنة → نص فاتح/ذهبي دافئ متباين مع لون الخلفية
        if avg_r > avg_b + 25 and avg_g > avg_b + 10:
            text_color = "#FFFFFF"
            accent_color = "#E8F4FF"
        else:
            text_color = "#FFF8E7"
            accent_color = "#F4D06F"

        meta_color = "#FFFFFF"
        stroke_color = "rgba(0, 0, 0, 0.28)"
        text_shadow = "0 10px 42px rgba(0, 0, 0, 0.96), 0 0 22px rgba(0, 0, 0, 0.72)"
        scrim_bg = (
            "radial-gradient(circle at center, rgba(5,10,16,0.62) 0%, rgba(5,10,16,0.28) 68%, rgba(0,0,0,0) 100%)"
            if is_mixed
            else "radial-gradient(circle at center, rgba(5,10,16,0.34) 0%, rgba(5,10,16,0.10) 70%, rgba(0,0,0,0) 100%)"
        )
        pill_bg = "rgba(0, 0, 0, 0.46)"
        pill_border = "rgba(255, 255, 255, 0.20)"
        pill_shadow = "0 6px 20px rgba(0, 0, 0, 0.92)"

    return {
        "mode": "فاتح" if is_light else "داكن",
        "text_color": text_color,
        "accent_color": accent_color,
        "meta_color": meta_color,
        "stroke_color": stroke_color,
        "text_shadow": text_shadow,
        "scrim_bg": scrim_bg,
        "pill_bg": pill_bg,
        "pill_border": pill_border,
        "pill_shadow": pill_shadow,
        "avg_l": f"{avg_l:.0f}",
        "std_l": f"{std_l:.0f}",
    }


def compute_font_size(verse_text: str) -> int:
    length = len(verse_text)
    if length > 280:
        return 84
    if length > 200:
        return 98
    if length > 140:
        return 112
    if length > 95:
        return 128
    if length > 60:
        return 146
    return 164


def render_static_verse_png(
    browser_path: str,
    verse_text: str,
    surah_name: str,
    ayah: int,
    palette: dict[str, str],
    out_png: Path,
):
    font_size = compute_font_size(verse_text)
    ayah_num_ar = to_arabic_num(ayah)

    html_content = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8">
<style>
  @import url('https://fonts.googleapis.com/css2?family=Scheherazade+New:wght@700&family=Cairo:wght@600;700&display=swap');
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
    position: relative;
  }}

  /* الأعلى: اسم السورة ورقم الآية فقط */
  .top-header {{
    position: absolute;
    top: 175px;
    left: 50%;
    transform: translateX(-50%);
    text-align: center;
    padding: 22px 64px;
    border-radius: 999px;
    background: {palette["pill_bg"]};
    border: 2px solid {palette["pill_border"]};
    box-shadow: {palette["pill_shadow"]};
    white-space: nowrap;
  }}
  .surah-title {{
    font-family: 'Cairo', 'Segoe UI', sans-serif;
    font-size: 58px;
    font-weight: 700;
    color: {palette["accent_color"]};
    line-height: 1.3;
  }}

  /* الوسط: الآية القرآنية كاملة بخط عثماني كبير وواضح */
  .center-wrap {{
    position: absolute;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: 1920px;
    padding: 96px 72px;
    text-align: center;
    background: {palette["scrim_bg"]};
    border-radius: 68px;
  }}
  .ayah {{
    font-family: 'Scheherazade New', 'Amiri', 'Traditional Arabic', serif;
    font-weight: 700;
    font-size: {font_size}px;
    line-height: 2.15;
    color: {palette["text_color"]};
    -webkit-text-stroke: 1.2px {palette["stroke_color"]};
    text-shadow: {palette["text_shadow"]};
  }}
  .ayah-num {{
    display: inline-block;
    font-size: {int(font_size * 0.72)}px;
    color: {palette["accent_color"]};
    margin-right: 16px;
    text-shadow: {palette["text_shadow"]};
  }}

  /* الأسفل: اسم القناة والمعرّف المختصر */
  .bottom-footer {{
    position: absolute;
    bottom: 165px;
    left: 50%;
    transform: translateX(-50%);
    text-align: center;
    padding: 20px 58px;
    border-radius: 999px;
    background: {palette["pill_bg"]};
    border: 2px solid {palette["pill_border"]};
    box-shadow: {palette["pill_shadow"]};
    white-space: nowrap;
  }}
  .channel-name {{
    font-family: 'Cairo', 'Segoe UI', sans-serif;
    font-size: 50px;
    font-weight: 700;
    color: {palette["accent_color"]};
    line-height: 1.3;
  }}
  .channel-url {{
    font-family: 'Cairo', 'Segoe UI', sans-serif;
    font-size: 38px;
    font-weight: 600;
    color: {palette["meta_color"]};
    direction: rtl;
    opacity: 0.92;
    margin-top: 2px;
  }}
</style>
</head>
<body>
  <div class="top-header">
    <div class="surah-title">سورة {surah_name} • آية {ayah_num_ar}</div>
  </div>

  <div class="center-wrap">
    <div class="ayah">{verse_text} <span class="ayah-num">۝{ayah_num_ar}</span></div>
  </div>

  <div class="bottom-footer">
    <div class="channel-name">{CHANNEL_NAME}</div>
    <div class="channel-url">{CHANNEL_DISPLAY_URL}</div>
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


def get_all_backgrounds() -> list[Path]:
    if not BG_DIR.exists():
        return []
    allowed = VIDEO_EXTS | IMAGE_EXTS
    files = [
        p for p in BG_DIR.iterdir() if p.is_file() and p.suffix.lower() in allowed
    ]
    random.shuffle(files)
    return files


def render_verse_segment(
    browser_path: str,
    audio_path: Path,
    verse_text: str,
    ayah: int,
    surah_name: str,
    bg_media: Path | None,
    seg_out: Path,
    tmp: Path,
):
    duration = get_audio_duration(audio_path) + 1.0
    palette = choose_adaptive_palette(bg_media)
    print(
        f"  ← الآية {ayah}: خلفية {palette['mode']} (سطوع {palette['avg_l']}, تباين {palette['std_l']}) | لون الخط: {palette['text_color']}"
    )

    overlay_png = tmp / f"overlay_a{ayah}.png"
    render_static_verse_png(
        browser_path,
        verse_text,
        surah_name,
        ayah,
        palette,
        overlay_png,
    )

    fade_out_start = max(0.5, duration - 0.75)

    if bg_media and bg_media.suffix.lower() in VIDEO_EXTS:
        bg_inputs = ["-stream_loop", "-1", "-i", str(bg_media)]
        bg_filter = (
            f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},fps={FPS}[bg];"
        )
    elif bg_media and bg_media.suffix.lower() in IMAGE_EXTS:
        bg_inputs = ["-loop", "1", "-t", f"{duration:.2f}", "-i", str(bg_media)]
        bg_filter = (
            f"[0:v]scale=2560:4552:force_original_aspect_ratio=increase,"
            f"crop=2560:4552,"
            f"zoompan=z='min(zoom+0.0008,1.15)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={WIDTH}x{HEIGHT}:fps={FPS}[bg];"
        )
    else:
        bg_inputs = [
            "-f",
            "lavfi",
            "-i",
            f"color=c=#0B1C26:s={WIDTH}x{HEIGHT}:r={FPS}:d={duration:.2f}",
        ]
        bg_filter = "[0:v]hue=h='t*8',vignette=PI/4,format=yuv420p[bg];"

    # صوت واضح وقوي وعميق مع صدى مسجد دافئ ومتزن
    audio_filter = (
        "[2:a]highpass=f=70,"
        "bass=g=4.0:f=110:w=0.6,"
        "equalizer=f=3200:t=q:w=1.2:g=2.8,"
        "aecho=0.88:0.90:55|110:0.26|0.13,"
        "loudnorm=I=-11:TP=-1.0:LRA=9[aout]"
    )

    filter_complex = (
        bg_filter
        + f"[1:v]format=rgba,fade=t=in:st=0.0:d=0.7:alpha=1,fade=t=out:st={fade_out_start:.2f}:d=0.7:alpha=1[txt];"
        + f"[bg][txt]overlay=(W-w)/2:(H-h)/2:shortest=1,fade=t=in:st=0.0:d=0.65,fade=t=out:st={fade_out_start:.2f}:d=0.65[vout];"
        + audio_filter
    )

    cmd = [
        "ffmpeg",
        "-y",
        *bg_inputs,
        "-loop",
        "1",
        "-t",
        f"{duration:.2f}",
        "-i",
        str(overlay_png),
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
        "19",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "256k",
        str(seg_out),
    ]
    subprocess.run(cmd, check=True)


def ensure_telegram_size_limit(video_path: Path, max_mb: float = 47.0) -> Path:
    size_mb = video_path.stat().st_size / (1024 * 1024)
    if size_mb <= max_mb:
        return video_path
    print(f"حجم الفيديو ({size_mb:.1f} MB) أكبر من حد تيليجرام، جاري التحسين إلى 1080p...")
    compressed = video_path.with_name(video_path.stem + "_tg.mp4")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vf",
            "scale=1080:1920",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(compressed),
        ],
        check=True,
    )
    return compressed


def send_to_telegram(video_path: Path, caption: str):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("تنبيه: لم يتم ضبط متغيرات تيليجرام، تم حفظ الفيديو محلياً فقط.")
        return

    send_path = ensure_telegram_size_limit(video_path)
    boundary = f"----QuranBot{uuid.uuid4().hex}"
    fields = {
        "chat_id": chat_id,
        "caption": caption[:1024],
        "supports_streaming": "true",
    }

    body = bytearray()
    for key, val in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n{val}\r\n'.encode(
                "utf-8"
            )
        )

    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="video"; filename="{send_path.name}"\r\n'
        f"Content-Type: video/mp4\r\n\r\n".encode("utf-8")
    )
    body.extend(send_path.read_bytes())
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


def pick_random_selection(
    chapters: list[dict], reciters: list[tuple[str, str, str | int]], tmp: Path
):
    for _ in range(8):
        chapter = random.choice(chapters)
        surah = int(chapter["id"])
        surah_name = chapter.get("name_arabic", f"سورة {surah}")
        verses_count = int(chapter["verses_count"])
        reciter_name, source_type, reciter_ref = random.choice(reciters)
        a_start = random.randint(1, verses_count)

        selected = []
        total_chars = 0

        if source_type == "qurancom":
            try:
                full_mp3, ts_map = fetch_surah_audio_and_timestamps(
                    int(reciter_ref), surah, tmp
                )
            except Exception:
                continue

            for offset in range(3):
                ayah = a_start + offset
                if ayah > verses_count:
                    break
                v_key = f"{surah}:{ayah}"
                if v_key not in ts_map:
                    break
                verse_text = fetch_verse_text_uthmani(surah, ayah)
                if selected and (total_chars + len(verse_text) > 260):
                    break
                audio_path = tmp / f"ayah_{ayah}.mp3"
                slice_ayah_audio(full_mp3, ts_map[v_key], audio_path)
                selected.append((ayah, verse_text, audio_path))
                total_chars += len(verse_text)
                if len(verse_text) > 180:
                    break
        else:
            for offset in range(3):
                ayah = a_start + offset
                if ayah > verses_count:
                    break
                verse_text = fetch_verse_text_uthmani(surah, ayah)
                if selected and (total_chars + len(verse_text) > 260):
                    break
                audio_path = tmp / f"ayah_{ayah}.mp3"
                try:
                    download_everyayah_ayah(str(reciter_ref), surah, ayah, audio_path)
                except Exception:
                    break
                selected.append((ayah, verse_text, audio_path))
                total_chars += len(verse_text)
                if len(verse_text) > 180:
                    break

        if selected:
            return surah, surah_name, reciter_name, selected

    raise RuntimeError(
        "تعذر العثور على تلاوة متاحة بعد عدة محاولات، يرجى إعادة المحاولة."
    )


def build_video():
    ensure_dirs()
    browser_path = find_browser()
    if not browser_path:
        raise RuntimeError("لم يتم العثور على Google Chrome أو Microsoft Edge.")

    chapters = fetch_chapters_without_juz_amma()
    reciters = fetch_all_reciters()
    bg_list = get_all_backgrounds()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        surah, surah_name, reciter_name, selected = pick_random_selection(
            chapters, reciters, tmp
        )
        a_start = selected[0][0]
        a_end = selected[-1][0]
        print(
            f"جاري تجهيز: سورة {surah_name} ({surah}:{a_start}-{a_end}) - القارئ: {reciter_name}"
        )

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = OUT_DIR / f"quran_s{surah}_a{a_start}-{a_end}_{timestamp}.mp4"

        segment_files = []
        all_verses_text = []

        for idx, (ayah, verse_text, audio_path) in enumerate(selected):
            bg_media = bg_list[idx % len(bg_list)] if bg_list else None
            seg_out = tmp / f"seg_{ayah}.mp4"
            render_verse_segment(
                browser_path,
                audio_path,
                verse_text,
                ayah,
                surah_name,
                bg_media,
                seg_out,
                tmp,
            )
            segment_files.append(seg_out)
            all_verses_text.append(f"{verse_text} ۝{to_arabic_num(ayah)}")

        concat_list = tmp / "segments.txt"
        concat_list.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in segment_files),
            encoding="utf-8",
        )

        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(output_file),
            ],
            check=True,
        )

    print(f"تم إنشاء الفيديو بنجاح في:\n{output_file}")
    range_label = (
        to_arabic_num(a_start)
        if a_start == a_end
        else f"{to_arabic_num(a_start)}-{to_arabic_num(a_end)}"
    )
    caption = (
        "﴿ " + " ".join(all_verses_text) + " ﴾\n\n"
        f"سورة {surah_name} • الآيات {range_label}\n"
        f"{CHANNEL_NAME}\n"
        f"{CHANNEL_FULL_URL}"
    )
    send_to_telegram(output_file, caption)


if __name__ == "__main__":
    try:
        build_video()
    except Exception as exc:
        print(f"حدث خطأ: {exc}", file=sys.stderr)
        sys.exit(1)