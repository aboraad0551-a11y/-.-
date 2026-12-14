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
BASE_DIR = SCRIPT_DIR if (SCRIPT_DIR / "backgrounds").exists() or os.environ.get("GITHUB_ACTIONS") else LOCAL_BASE
BG_DIR = BASE_DIR / "backgrounds"
OUT_DIR = BASE_DIR / "output"

# ========================
# أبعاد الجودة العالية (4K عمودي 30 إطار — مناسب لتيليجرام والمنصات)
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
        c for c in data.get("chapters", [])
        if 1 <= int(c["id"]) <= MAX_SURAH_ID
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
        data = http_get_json("https://api.quran.com/api/v4/resources/recitations?language=ar")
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

    segments = []
    for seg in verse_ts.get("segments", []):
        if len(seg) >= 3:
            w_idx = int(seg[0]) - 1
            w_start = max(0.0, (float(seg[1]) - start_ms) / 1000.0)
            w_end = max(w_start + 0.08, (float(seg[2]) - start_ms) / 1000.0)
            segments.append((w_idx, w_start, w_end))
    return segments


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
    if total_chars > 220:
        return 88
    if total_chars > 140:
        return 104
    if total_chars > 95:
        return 120
    if total_chars > 65:
        return 138
    if total_chars > 40:
        return 156
    return 172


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
    ayah_num_ar = to_arabic_num(ayah)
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
  .center-wrap {{
    position: absolute;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: 1880px;
    text-align: center;
  }}
  .ayah {{
    font-family: 'Scheherazade New', 'Amiri', 'Traditional Arabic', serif;
    font-weight: 700;
    font-size: {font_size}px;
    line-height: 2.1;
  }}
  .ayah-num {{
    display: inline-block;
    font-size: {int(font_size * 0.72)}px;
    color: #F4D06F;
    margin-right: 16px;
    text-shadow: 0 8px 34px rgba(0, 0, 0, 0.98);
  }}
  .word.read {{
    color: #FFFFFF;
    -webkit-text-stroke: 1.5px rgba(255, 255, 255, 0.25);
    text-shadow: 0 12px 46px rgba(0, 0, 0, 0.98), 0 0 22px rgba(255, 255, 255, 0.22);
  }}
  .word.active {{
    color: #FFE484;
    -webkit-text-stroke: 2px rgba(255, 228, 132, 0.35);
    text-shadow: 0 0 46px rgba(255, 215, 100, 0.85), 0 12px 48px rgba(0, 0, 0, 0.98);
  }}
  .word.upcoming {{
    color: rgba(255, 255, 255, 0.42);
    text-shadow: 0 10px 36px rgba(0, 0, 0, 0.92);
  }}
  .bottom-badge {{
    position: absolute;
    bottom: 180px;
    left: 50%;
    transform: translateX(-50%);
    padding: 16px 46px;
    border-radius: 999px;
    background: rgba(0, 0, 0, 0.42);
    border: 2px solid rgba(255, 255, 255, 0.16);
    font-family: 'Cairo', 'Segoe UI', sans-serif;
    font-size: 44px;
    font-weight: 700;
    color: rgba(255, 255, 255, 0.88);
    white-space: nowrap;
    text-shadow: 0 4px 16px rgba(0, 0, 0, 0.95);
  }}
</style>
</head>
<body>
  <div class="center-wrap">
    <div class="ayah">{words_html} <span class="ayah-num">۝{ayah_num_ar}</span></div>
  </div>
  <div class="bottom-badge">سورة {surah_name} • آية {ayah_num_ar} &nbsp;|&nbsp; {reciter_name}</div>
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
    prefix: str,
    tmp: Path,
) -> Path:
    word_times: dict[int, float] = {}
    for w_idx, w_start, _ in segments:
        if 0 <= w_idx < len(words) and w_idx not in word_times:
            word_times[w_idx] = w_start

    if len(word_times) < len(words):
        step = max(0.25, (duration - 0.8) / max(1, len(words)))
        timeline = [(i, i * step) for i in range(len(words))]
    else:
        timeline = sorted(word_times.items(), key=lambda x: x[1])

    png_cache: dict[int, Path] = {}
    slides_lines = []

    first_start = timeline[0][1]
    if first_start > 0.08:
        intro_png = tmp / f"{prefix}_intro.png"
        render_word_state_png(browser_path, words, -1, surah_name, ayah, reciter_name, intro_png)
        slides_lines.append(f"file '{intro_png.as_posix()}'")
        slides_lines.append(f"duration {first_start:.3f}")

    for idx, (w_idx, t_start) in enumerate(timeline):
        if w_idx not in png_cache:
            p = tmp / f"{prefix}_w{w_idx}.png"
            render_word_state_png(browser_path, words, w_idx, surah_name, ayah, reciter_name, p)
            png_cache[w_idx] = p

        next_t = timeline[idx + 1][1] if idx + 1 < len(timeline) else duration
        dur = max(0.08, next_t - t_start)
        slides_lines.append(f"file '{png_cache[w_idx].as_posix()}'")
        slides_lines.append(f"duration {dur:.3f}")

    final_png = tmp / f"{prefix}_final.png"
    render_word_state_png(browser_path, words, len(words), surah_name, ayah, reciter_name, final_png)
    slides_lines.append(f"file '{final_png.as_posix()}'")
    slides_lines.append("duration 0.900")
    slides_lines.append(f"file '{final_png.as_posix()}'")

    concat_file = tmp / f"{prefix}_slides.txt"
    concat_file.write_text("\n".join(slides_lines), encoding="utf-8")
    return concat_file


def get_all_backgrounds() -> list[Path]:
    if not BG_DIR.exists():
        return []
    allowed = VIDEO_EXTS | IMAGE_EXTS
    files = [p for p in BG_DIR.iterdir() if p.is_file() and p.suffix.lower() in allowed]
    random.shuffle(files)
    return files


def render_verse_segment(
    browser_path: str,
    audio_path: Path,
    segments: list[tuple[int, float, float]],
    words: list[str],
    ayah: int,
    surah_name: str,
    reciter_name: str,
    bg_media: Path | None,
    seg_out: Path,
    tmp: Path,
):
    duration = get_audio_duration(audio_path) + 0.8

    concat_file = build_synced_overlay_concat(
        browser_path,
        words,
        segments,
        duration,
        surah_name,
        ayah,
        reciter_name,
        f"a{ayah}",
        tmp,
    )

    fade_out_start = max(0.4, duration - 0.65)

    if bg_media and bg_media.suffix.lower() in VIDEO_EXTS:
        bg_inputs = ["-stream_loop", "-1", "-i", str(bg_media)]
        bg_filter = (
            f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},eq=brightness=-0.16:contrast=1.06:saturation=1.10,fps={FPS}[bg];"
        )
    elif bg_media and bg_media.suffix.lower() in IMAGE_EXTS:
        bg_inputs = ["-loop", "1", "-t", f"{duration:.2f}", "-i", str(bg_media)]
        bg_filter = (
            f"[0:v]scale=2560:4552:force_original_aspect_ratio=increase,"
            f"crop=2560:4552,"
            f"zoompan=z='min(zoom+0.0009,1.16)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={WIDTH}x{HEIGHT}:fps={FPS},"
            f"eq=brightness=-0.16:contrast=1.06:saturation=1.10[bg];"
        )
    else:
        bg_inputs = ["-f", "lavfi", "-i", f"color=c=#08141E:s={WIDTH}x{HEIGHT}:r={FPS}:d={duration:.2f}"]
        bg_filter = "[0:v]hue=h='t*8',vignette=PI/4,format=yuv420p[bg];"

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
        + f"[bg][txt]overlay=(W-w)/2:(H-h)/2:shortest=1,fade=t=in:st=0:d=0.6,fade=t=out:st={fade_out_start:.2f}:d=0.6[vout];"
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
        body.extend(f'Content-Disposition: form-data; name="{key}"\r\n\r\n{val}\r\n'.encode("utf-8"))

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


def pick_random_selection(chapters: list[dict], reciters: list[tuple[str, str, str | int]], tmp: Path):
    for _ in range(8):
        chapter = random.choice(chapters)
        surah = int(chapter["id"])
        surah_name = chapter.get("name_arabic", f"سورة {surah}")
        verses_count = int(chapter["verses_count"])
        reciter_name, source_type, reciter_ref = random.choice(reciters)
        a_start = random.randint(1, verses_count)

        selected = []
        total_words = 0

        if source_type == "qurancom":
            try:
                full_mp3, ts_map = fetch_surah_audio_and_timestamps(int(reciter_ref), surah, tmp)
            except Exception:
                continue

            for offset in range(3):
                ayah = a_start + offset
                if ayah > verses_count:
                    break
                v_key = f"{surah}:{ayah}"
                if v_key not in ts_map:
                    break
                words = fetch_verse_words(surah, ayah)
                if selected and (total_words + len(words) > 45):
                    break
                audio_path = tmp / f"ayah_{ayah}.mp3"
                segments = slice_ayah_audio(full_mp3, ts_map[v_key], audio_path)
                selected.append((ayah, words, audio_path, segments))
                total_words += len(words)
                if len(words) > 26:
                    break
        else:
            for offset in range(3):
                ayah = a_start + offset
                if ayah > verses_count:
                    break
                words = fetch_verse_words(surah, ayah)
                if selected and (total_words + len(words) > 45):
                    break
                audio_path = tmp / f"ayah_{ayah}.mp3"
                try:
                    download_everyayah_ayah(str(reciter_ref), surah, ayah, audio_path)
                except Exception:
                    break
                selected.append((ayah, words, audio_path, []))
                total_words += len(words)
                if len(words) > 26:
                    break

        if selected:
            return surah, surah_name, reciter_name, selected

    raise RuntimeError("تعذر العثور على تلاوة متاحة بعد عدة محاولات، يرجى إعادة المحاولة.")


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
        surah, surah_name, reciter_name, selected = pick_random_selection(chapters, reciters, tmp)
        a_start = selected[0][0]
        a_end = selected[-1][0]
        print(f"جاري تجهيز: سورة {surah_name} ({surah}:{a_start}-{a_end}) - القارئ: {reciter_name}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = OUT_DIR / f"quran_s{surah}_a{a_start}-{a_end}_{timestamp}.mp4"

        segment_files = []
        all_verses_text = []

        for idx, (ayah, words, audio_path, segments) in enumerate(selected):
            bg_media = bg_list[idx % len(bg_list)] if bg_list else None
            seg_out = tmp / f"seg_{ayah}.mp4"
            render_verse_segment(
                browser_path,
                audio_path,
                segments,
                words,
                ayah,
                surah_name,
                reciter_name,
                bg_media,
                seg_out,
                tmp,
            )
            segment_files.append(seg_out)
            all_verses_text.append(f"{' '.join(words)} ۝{to_arabic_num(ayah)}")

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
    range_label = to_arabic_num(a_start) if a_start == a_end else f"{to_arabic_num(a_start)}-{to_arabic_num(a_end)}"
    caption = (
        "﴿ " + " ".join(all_verses_text) + " ﴾\n\n"
        f"سورة {surah_name} • الآيات {range_label}\n"
        f"القارئ: {reciter_name}"
    )
    send_to_telegram(output_file, caption)


if __name__ == "__main__":
    try:
        build_video()
    except Exception as exc:
        print(f"حدث خطأ: {exc}", file=sys.stderr)
        sys.exit(1)