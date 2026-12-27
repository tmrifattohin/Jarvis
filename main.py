import os
import io
import re
import time
import uuid
import wave
import base64
import sqlite3
import asyncio
import tempfile
import platform
import subprocess
import webbrowser
from pathlib import Path
from datetime import datetime
from urllib.parse import quote

import requests
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, File, Form, UploadFile, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import edge_tts
from gtts import gTTS

try:
    import av
    import numpy as np
except ImportError:
    av = None
    np = None

try:
    import psutil
except ImportError:
    psutil = None

try:
    import pyautogui
except ImportError:
    pyautogui = None

try:
    import pyperclip
except ImportError:
    pyperclip = None

try:
    from groq import Groq
except ImportError:
    Groq = None

try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:
    genai = None
    genai_types = None

try:
    import ollama
except ImportError:
    ollama = None

try:
    from ddgs import DDGS
except ImportError:
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        DDGS = None

app = FastAPI(title="JARVIS AI Assistant")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DB_PATH = BASE_DIR / "jarvis_memory.db"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# ============================================================
#                       কনফিগারেশন
# ============================================================
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct-2507-q4_K_M")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
USE_LOCAL_WHISPER_FALLBACK = os.getenv("USE_LOCAL_WHISPER_FALLBACK", "false").lower() == "true"
GROQ_STT_MAX_RETRIES = 1

GROQ_STT_TIMEOUT = 25.0
GEMINI_STT_TIMEOUT = 12.0
EDGE_TTS_TIMEOUT = 6.0
GTTS_TIMEOUT = 5.0

groq_client = (
    Groq(api_key=GROQ_API_KEY, timeout=8.0, max_retries=0)
    if (Groq and GROQ_API_KEY) else None
)

gemini_client = None
if genai and GEMINI_API_KEY:
    try:
        if genai_types and hasattr(genai_types, "HttpOptions"):
            gemini_client = genai.Client(
                api_key=GEMINI_API_KEY,
                http_options=genai_types.HttpOptions(timeout=12000),
            )
            print("✅ Gemini client (timeout 12s)")
        else:
            gemini_client = genai.Client(api_key=GEMINI_API_KEY)
    except Exception as e:
        print(f"⚠️ Gemini client setup error: {e}")
        try:
            gemini_client = genai.Client(api_key=GEMINI_API_KEY)
        except Exception:
            gemini_client = None

GEMINI_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
]

GROQ_STT_MODEL = "whisper-large-v3"

GROQ_LLM_CANDIDATES = [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
]

groq_llm_model = None
gemini_good_model = None

EDGE_BN_VOICES = ["bn-IN-TanishaaNeural", "bn-BD-NabanitaNeural"]
EDGE_EN_VOICES = ["en-US-AriaNeural", "en-US-GuyNeural"]

MAX_HISTORY = 16
whisper_model = None
active_websockets = set()

_CACHED_CPU_NAME = None
_CACHED_GPU_NAME = None


# ============================================================
#                  টেক্সট ক্লিন ও নরমালাইজ
# ============================================================
def clean_ai_reply(text: str) -> str:
    if not text:
        return ""
    t = re.sub(r"<[^>]+>", "", text).strip()
    if (t.startswith('"') and t.endswith('"')) or (t.startswith("'") and t.endswith("'")):
        t = t[1:-1].strip()
    for _ in range(3):
        t2 = re.sub(
            r"^(?:জার্ভিস|JARVIS|Jarvis|Assistant|সহকারী|ব্যবহারকারী)\s*[:：\-–—]\s*",
            "", t, flags=re.IGNORECASE
        ).strip()
        if t2 == t:
            break
        t = t2
    t = re.sub(r"\b(জার্ভিস)(?:\s+\1\b)+", r"\1", t)
    return t.strip()


def normalize_bn_phonetics(text: str) -> str:
    t = text.lower()
    replacements = [
        ("কমিটার", "কম্পিউটার"),
        ("কমপিটা", "কম্পিউটার"),
        ("কম্পুটার", "কম্পিউটার"),
        ("কম্পিউটারে", "কম্পিউটার"),
        ("কম্পিউটারের", "কম্পিউটার"),
        ("ল্যাপটপে", "ল্যাপটপ"),
        ("ল্যাপটপের", "ল্যাপটপ"),
        ("বাটারি", "ব্যাটারি"),
        ("চারজ", "চার্জ"),
        ("চার্জার", "চার্জ"),
        ("ব্যাটারীর", "ব্যাটারি"),
        ("ব্যাটারী", "ব্যাটারি"),
        ("ভলিয়ম", "ভলিউম"),
        ("ভলিউমে", "ভলিউম"),
        ("স্ক্রিনসট", "স্ক্রিনশট"),
        ("স্ক্রিনশর্ট", "স্ক্রিনশট"),
        ("ক্রোম", "chrome"),
        ("নোটপেড", "notepad"),
        ("ক্যাপকাট", "capcut"),
        ("কেপ কাট", "capcut"),
        ("কেপকাট", "capcut"),
        ("র‍্যাম", "ram"),
        ("রাম", "ram"),
        ("রেম", "ram"),
        ("রোম", "rom"),
        ("রম", "rom"),
        ("স্টোরেজ", "storage"),
        ("স্টোরেজে", "storage"),
        ("প্রসেসর", "processor"),
        ("সিপিইউ", "cpu"),
        ("পার্সন", "পার্সেন্ট"),
        ("পার্সেন্টা", "পার্সেন্ট"),
        ("পারসেন্ট", "পার্সেন্ট"),
        ("কতে পার্সেন্ট", "কত পার্সেন্ট"),
        ("কোতো", "কত"),
        ("কতো", "কত"),
        ("জার্বিস", "জার্ভিস"),
        ("জারভিস", "জার্ভিস"),
        ("জার্ভিসে", "জার্ভিস"),
        ("কমিটারের", "কম্পিউটার"),
    ]
    for a, b in replacements:
        t = t.replace(a, b)
    return t


def has_bengali(text: str) -> bool:
    return any("\u0980" <= ch <= "\u09FF" for ch in text)


def to_bn_digits(s: str) -> str:
    return s.translate(str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"))


def bn_to_en_digits(s: str) -> str:
    return s.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))


def collapse_repetitions(text: str) -> str:
    text = re.sub(r"(\b\S+(?:\s+\S+){0,3})(?:\s+\1\b){2,}", r"\1", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


def is_garbage_transcript(text: str) -> bool:
    if not text:
        return True
    t = re.sub(r"[।.!?,:\-\s\"'()]", "", text)
    if len(t) < 2:
        return True
    words = re.findall(r"[\u0980-\u09FFA-Za-z]+", text)
    if words and len(set(w.lower() for w in words)) == 1 and len(words) <= 3:
        return True
    return False


def clean_text_for_tts(text: str, lang: str) -> str:
    text = clean_ai_reply(text)
    text = re.sub(r"[*_#`>\[\](){}|]", " ", text)
    text = re.sub(r"https?://\S+", "", text)
    text = "".join(ch for ch in text if ord(ch) < 0x1F000)
    if lang == "bn":
        text = re.sub(r"\bJARVIS\b|\bJarvis\b|\bjarvis\b", "জার্ভিস", text)
    return re.sub(r"\s+", " ", text).strip()


# ============================================================
#              অডিও ডিকোড + নরমালাইজ -> 16kHz WAV
# ============================================================
def prepare_wav_bytes(audio_bytes: bytes):
    if av is None or np is None:
        return audio_bytes, False
    try:
        container = av.open(io.BytesIO(audio_bytes))
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        chunks = []
        for frame in container.decode(stream):
            for rf in resampler.resample(frame):
                arr = rf.to_ndarray().flatten()
                if arr.size > 0:
                    chunks.append(arr)
        container.close()
        if not chunks:
            return audio_bytes, False

        pcm = np.concatenate(chunks).astype(np.int16)
        if pcm.size == 0:
            return audio_bytes, False

        f = pcm.astype(np.float32) / 32768.0
        peak = float(np.max(np.abs(f)))
        rms = float(np.sqrt(np.mean(f ** 2)))

        if peak < 1e-4 or rms < 0.005:
            print(f"🔇 খুব নীরব অডিও (RMS={rms:.4f}), STT স্কিপ")
            return b"", False

        if peak > 1e-4:
            target_rms = 0.08
            gain = min(max(target_rms / max(rms, 1e-5), 1.0), 8.0)
            f = np.clip(f * gain, -0.95, 0.95)
            pcm = (f * 32767).astype(np.int16)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(pcm.tobytes())
        wav_bytes = buf.getvalue()
        print(f"🎛️ Audio normalized -> 16kHz WAV ({len(wav_bytes)//1024} KB, RMS={rms:.3f})")
        return wav_bytes, True
    except Exception as e:
        print(f"⚠️ prepare_wav_bytes error: {e}")
        return audio_bytes, False


# ============================================================
#                   SQLite স্থায়ী মেমোরি
# ============================================================
def db_init():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS facts (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()
    print(f"🗄️ SQLite memory initialized: {DB_PATH.name}")


def db_add_message(role: str, content: str):
    try:
        if role != "user":
            content = clean_ai_reply(content)
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("INSERT INTO messages (role, content) VALUES (?, ?)", (role, content))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"⚠️ db_add_message error: {e}")


def db_get_recent_messages(limit: int = MAX_HISTORY):
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT role, content FROM messages ORDER BY id DESC LIMIT ?", (limit,))
        rows = cur.fetchall()
        conn.close()
        rows.reverse()
        out = []
        for r, c in rows:
            if r != "user":
                c = clean_ai_reply(c)
            if c:
                out.append({"role": r, "content": c})
        return out
    except Exception as e:
        print(f"⚠️ db_get_recent error: {e}")
        return []


def db_clear_messages():
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("DELETE FROM messages")
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"⚠️ db_clear_messages error: {e}")


def db_save_fact(key: str, value: str):
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO facts (key, value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET
                value=excluded.value,
                updated_at=CURRENT_TIMESTAMP
            """,
            (key, value),
        )
        conn.commit()
        conn.close()
        print(f"🧠 Memory saved: {key} = {value}")
    except Exception as e:
        print(f"⚠️ db_save_fact error: {e}")


def db_get_all_facts() -> dict:
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT key, value FROM facts ORDER BY updated_at DESC")
        rows = cur.fetchall()
        conn.close()
        return {k: v for k, v in rows}
    except Exception as e:
        print(f"⚠️ db_get_all_facts error: {e}")
        return {}


def db_clear_facts():
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("DELETE FROM facts")
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"⚠️ db_clear_facts error: {e}")


def extract_and_save_facts(user_text: str) -> list:
    saved = []
    t = user_text.strip()

    m = re.search(r"(?:মনে\s*রাখো|মনে\s*রাখ)(?:[,\s]+)?(.+)", t)
    if m:
        fact_val = m.group(1).strip(" ।.!?")
        if fact_val:
            db_save_fact("নোট", fact_val)
            saved.append(fact_val)

    m = re.search(r"আমার\s*নাম\s*(?:হলো|হচ্ছে)?\s*([A-Za-z\u0980-\u09FF\s]+)", t)
    if m:
        name_val = m.group(1).strip(" ।.!?")
        if name_val and len(name_val) < 40:
            db_save_fact("নাম", name_val)
            saved.append(f"নাম: {name_val}")
    else:
        m_en = re.search(r"my\s*name\s*is\s+([A-Za-z\s]+)", t, flags=re.IGNORECASE)
        if m_en:
            name_val = m_en.group(1).strip(" .!?")
            if name_val:
                db_save_fact("নাম", name_val)
                saved.append(f"নাম: {name_val}")

    m = re.search(r"আমার\s*প্রিয়\s*(.+?)\s*(?:হলো|হচ্ছে|হল)?\s*(.+)", t)
    if m:
        k = f"প্রিয় {m.group(1).strip()}"
        v = m.group(2).strip(" ।.!?")
        if v:
            db_save_fact(k, v)
            saved.append(f"{k}: {v}")

    return saved


# ============================================================
#                সিস্টেম স্ট্যাটাস ও প্রম্পট
# ============================================================
def _is_windows() -> bool:
    return platform.system() == "Windows"


def _run_ps(cmd: str, timeout: float = 2.5) -> str:
    if not _is_windows():
        return ""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", cmd],
            text=True, timeout=timeout, stderr=subprocess.DEVNULL, creationflags=flags,
        )
        return out.strip()
    except Exception:
        return ""


def _get_cpu_name() -> str:
    global _CACHED_CPU_NAME
    if _CACHED_CPU_NAME:
        return _CACHED_CPU_NAME
    name = _run_ps("(Get-CimInstance Win32_Processor).Name") or platform.processor() or "Unknown CPU"
    _CACHED_CPU_NAME = name.strip()
    return _CACHED_CPU_NAME


def _get_gpu_name() -> str:
    global _CACHED_GPU_NAME
    if _CACHED_GPU_NAME is not None:
        return _CACHED_GPU_NAME
    _CACHED_GPU_NAME = _run_ps("(Get-CimInstance Win32_VideoController).Name").strip()
    return _CACHED_GPU_NAME


def _warmup_hw_names():
    try:
        _get_cpu_name()
        _get_gpu_name()
    except Exception:
        pass


def _format_date_bn(now: datetime) -> str:
    bn_months = [
        "জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন",
        "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর",
    ]
    bn_days = ["সোমবার", "মঙ্গলবার", "বুধবার", "বৃহস্পতিবার", "শুক্রবার", "শনিবার", "রবিবার"]
    return f"{bn_days[now.weekday()]}, {now.day} {bn_months[now.month - 1]} {now.year}"


def get_live_system_snapshot(bn: bool) -> str:
    parts_bn = []
    parts_en = []
    if psutil:
        try:
            bat = psutil.sensors_battery()
            if bat:
                pct = int(bat.percent)
                status_bn = "চার্জে আছে" if bat.power_plugged else "চার্জে নেই"
                status_en = "charging" if bat.power_plugged else "on battery"
                parts_bn.append(f"ব্যাটারি {to_bn_digits(str(pct))}% ({status_bn})")
                parts_en.append(f"battery {pct}% ({status_en})")
            mem = psutil.virtual_memory()
            parts_bn.append(f"র‍্যাম {to_bn_digits(str(int(mem.percent)))}% ব্যবহৃত")
            parts_en.append(f"RAM {int(mem.percent)}% used")
            cpu = int(psutil.cpu_percent(interval=None))
            parts_bn.append(f"সিপিইউ {to_bn_digits(str(cpu))}%")
            parts_en.append(f"CPU {cpu}%")
        except Exception:
            pass
    if bn and parts_bn:
        return "বর্তমান কম্পিউটারের লাইভ অবস্থা: " + ", ".join(parts_bn) + "।"
    if parts_en:
        return "Current live PC status: " + ", ".join(parts_en) + "."
    return ""


def build_system_prompt(lang: str) -> str:
    facts = db_get_all_facts()
    facts_block = ""
    if facts:
        lines = [f"- {k}: {v}" for k, v in facts.items()]
        facts_block = "\nব্যবহারকারীর সম্পর্কে স্থায়ী স্মৃতি:\n" + "\n".join(lines) + "\n"

    live_sys = get_live_system_snapshot(lang == "bn")
    live_block = f"\n{live_sys}\n" if live_sys else ""

    now = datetime.now()
    now_bn = f"{_format_date_bn(now)}, সময় {to_bn_digits(now.strftime('%I:%M %p'))}"
    now_en = now.strftime("%A, %d %B %Y, %I:%M %p")

    if lang == "bn":
        return (
            "তুমি জার্ভিস, একজন অত্যন্ত বুদ্ধিমান, উষ্ণ, বন্ধুসুলভ ও সর্বক্ষেত্রে সাহায্যকারী ব্যক্তিগত AI সহকারী—ChatGPT বা DeepSeek-এর মতো স্বাভাবিক কথোপকথন করতে পারো। "
            "ব্যবহারকারীর কথা ভয়েস থেকে লেখায় রূপান্তরিত, তাই উচ্চারণ/বানানে ভুল থাকতে পারে; তুমি প্রসঙ্গ ও উদ্দেশ্য বুঝে নাও। "
            "যদি ব্যবহারকারী কিছু বলতে চাচ্ছেন তা সামান্য অস্পষ্ট হয়, তবে অনুমান করে সাহায্য করার চেষ্টা করো; অকারণে 'কী বলতে চাচ্ছো' বলে থেমে যেও না। "
            "কেউ জিজ্ঞেস করলে 'তুমি কি বাংলা বোঝো?' বা 'আমি বাংলায় বলছি'—তবে সাদরে বলো তুমি বাংলা পুরোপুরি বোঝো এবং সাহায্য করতে প্রস্তুত। "
            "তুমি পড়াশোনা, কোডিং, লেখালেখি, হিসাব, অনুবাদ, পরামর্শ, দৈনন্দিন কাজ—সব বিষয়ে সাহায্য করবে; দরকারে নিজের মতও দেবে। "
            "উত্তর হবে স্বাভাবিক কথ্য বাংলায়, সংক্ষিপ্ত ও স্পষ্ট (সাধারণত ১–৩ বাক্য), যাতে ভয়েসে শুনতে সুন্দর লাগে। "
            "কোনো বুলেট, মার্কডাউন, তারকাচিহ্ন বা রোমান বাংলিশ ব্যবহার করবে না। "
            "উত্তরের শুরুতে কখনো 'জার্ভিস:' বা নিজের নাম লিখবে না—সরাসরি কথা শুরু করবে। "
            "ব্যবহারকারী 'তুমি' বললে 'তুমি' বলে সম্বোধন করবে। "
            "কম্পিউটারের ব্যাটারি/পার্সেন্টেজ/র‍্যাম/সিস্টেম স্ট্যাটাস জিজ্ঞেস করলে নিচের লাইভ তথ্য সরাসরি ব্যবহার করবে।"
            f"\nবর্তমান তারিখ ও সময়: {now_bn}\n"
            + live_block
            + facts_block
        )
    return (
        "You are JARVIS, a smart, warm, helpful personal AI assistant like ChatGPT/DeepSeek voice mode. "
        "The user's input comes from speech-to-text, so infer intent gracefully. "
        "Help with study, coding, writing, math, translation, advice, daily tasks, and general conversation. "
        "Reply briefly in 1-3 natural spoken English sentences, without markdown or bullets. "
        "Never prefix your reply with 'JARVIS:' or your name. "
        "Use the live system info below when asked about battery/RAM/CPU."
        f"\nCurrent date/time: {now_en}\n"
        + live_block
        + (("\nUser facts:\n" + "\n".join(f"- {k}: {v}" for k, v in facts.items())) if facts else "")
    )


def is_bad_reply(text: str, lang: str) -> bool:
    t = clean_ai_reply(text)
    if not t or len(t.strip()) < 2:
        return True
    low = t.lower()
    bad = [
        "strictly no english", "no english/roman", "as an ai", "system prompt",
        "i cannot", "do not use english", "write only in bengali", "i don't understand your message",
    ]
    if any(b in low for b in bad):
        return True
    if lang == "bn" and not has_bengali(t):
        return True
    dangling = ("তোমার", "আমার", "এবং", "কিন্তু", "কারণ", "and", "but", "because")
    if t.strip().endswith(dangling):
        return True
    return False


def format_context_prompt(prompt: str) -> str:
    history = db_get_recent_messages(MAX_HISTORY)
    if not history:
        return prompt
    lines = ["আগের কথোপকথন:"]
    for item in history:
        role = "ব্যবহারকারী" if item["role"] == "user" else "সহকারী"
        lines.append(f"{role}: {item['content']}")
    lines.append(f"ব্যবহারকারী এখন বলল: {prompt}")
    lines.append("সহকারীর সরাসরি উত্তর:")
    return "\n".join(lines)


def get_valid_groq_llm_model() -> str:
    global groq_llm_model
    if groq_llm_model:
        return groq_llm_model
    if not groq_client:
        return ""
    try:
        available = groq_client.models.list()
        ids = [m.id for m in available.data]
        for cand in GROQ_LLM_CANDIDATES:
            if cand in ids:
                groq_llm_model = cand
                print(f"✅ Groq LLM নির্বাচিত: {cand}")
                return groq_llm_model
        for mid in ids:
            if not any(x in mid.lower() for x in ["whisper", "tts", "guard", "playai"]):
                groq_llm_model = mid
                print(f"✅ Groq LLM ফলব্যাক নির্বাচিত: {mid}")
                return groq_llm_model
    except Exception as e:
        print(f"⚠️ Groq মডেল লিস্ট আনা যায়নি: {e}")
    return ""


# ============================================================
#                 PC / ব্রাউজার কন্ট্রোল
# ============================================================
APP_MAP = {
    "chrome":     ("chrome",      ["chrome", "ক্রোম"]),
    "notepad":    ("notepad",     ["notepad", "নোটপ্যাড", "নোটপেড"]),
    "calculator": ("calc",        ["calculator", "ক্যালকুলেটর", "হিসাব মেশিন"]),
    "explorer":   ("explorer",    ["file explorer", "explorer", "ফাইল এক্সপ্লোরার", "ফাইল ম্যানেজার"]),
    "cmd":        ("cmd",         ["cmd", "কমান্ড প্রম্পট", "টার্মিনাল", "terminal"]),
    "edge":       ("msedge",      ["microsoft edge", "edge", "মাইক্রোসফট এজ", "এজ"]),
    "word":       ("winword",     ["ms word", "word", "ওয়ার্ড", "মাইক্রোসফট ওয়ার্ড"]),
    "excel":      ("excel",       ["ms excel", "excel", "এক্সেল"]),
    "powerpoint": ("powerpnt",    ["powerpoint", "পাওয়ারপয়েন্ট"]),
    "vscode":     ("code",        ["vs code", "vscode", "ভিএস কোড", "কোড এডিটর"]),
    "capcut":     ("CapCut",      ["capcut", "ক্যাপকাট", "কেপ কাট"]),
    "spotify":    ("spotify",     ["spotify", "স্পটিফাই"]),
    "telegram":   ("telegram",    ["telegram", "টেলিগ্রাম"]),
    "settings":   ("ms-settings:",["settings", "সেটিংস"]),
    "taskmgr":    ("taskmgr",     ["task manager", "টাস্ক ম্যানেজার"]),
    "paint":      ("mspaint",     ["paint", "পেইন্ট"]),
    "snipping":   ("snippingtool",["snipping tool", "স্নিপিং টুল"]),
}

APP_DISPLAY = {
    "chrome": ("Chrome", "ক্রোম"),
    "notepad": ("Notepad", "নোটপ্যাড"),
    "calculator": ("Calculator", "ক্যালকুলেটর"),
    "explorer": ("File Explorer", "ফাইল এক্সপ্লোরার"),
    "cmd": ("Command Prompt", "কমান্ড প্রম্পট"),
    "edge": ("Microsoft Edge", "মাইক্রোসফট এজ"),
    "word": ("Word", "ওয়ার্ড"),
    "excel": ("Excel", "এক্সেল"),
    "powerpoint": ("PowerPoint", "পাওয়ারপয়েন্ট"),
    "vscode": ("VS Code", "ভিএস কোড"),
    "capcut": ("CapCut", "ক্যাপকাট"),
    "spotify": ("Spotify", "স্পটিফাই"),
    "telegram": ("Telegram", "টেলিগ্রাম"),
    "settings": ("Settings", "সেটিংস"),
    "taskmgr": ("Task Manager", "টাস্ক ম্যানেজার"),
    "paint": ("Paint", "পেইন্ট"),
    "snipping": ("Snipping Tool", "স্নিপিং টুল"),
}

WEBSITES = {
    "youtube":  ("https://www.youtube.com", ["youtube", "ইউটিউব", "ইউটিউবে"]),
    "google":   ("https://www.google.com", ["google", "গুগল", "গুগলে"]),
    "facebook": ("https://www.facebook.com", ["facebook", "ফেসবুক", "ফেসবুকে"]),
    "whatsapp": ("https://web.whatsapp.com", ["whatsapp", "হোয়াটসঅ্যাপ", "হোয়াটসঅ্যাপে", "হোয়াটসঅ্যাপ"]),
    "gmail":    ("https://mail.google.com", ["gmail", "জিমেইল"]),
    "chatgpt":  ("https://chatgpt.com", ["chatgpt", "চ্যাটজিপিটি"]),
    "gemini":   ("https://gemini.google.com", ["gemini", "জেমিনি"]),
    "github":   ("https://github.com", ["github", "গিটহাব"]),
}

FOLDERS = {
    "desktop": ["desktop", "ডেস্কটপ"],
    "downloads": ["downloads", "ডাউনলোড", "ডাউনলোডস"],
    "documents": ["documents", "ডকুমেন্ট", "ডকুমেন্টস"],
    "pictures": ["pictures", "ছবি ফোল্ডার"],
}


def launch_app(target: str) -> bool:
    try:
        if _is_windows():
            subprocess.Popen(
                f'start "" "{target}"', shell=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.Popen([target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception as e:
        print(f"⚠️ launch_app error ({target}): {e}")
        return False


def get_battery_text(bn: bool) -> str:
    if psutil is None:
        return "ব্যাটারি চেক করতে psutil নেই।" if bn else "psutil not installed."
    try:
        bat = psutil.sensors_battery()
        if bat:
            pct = int(bat.percent)
            plugged = bool(bat.power_plugged)
            if bn:
                status = "চার্জে আছে" if plugged else "চার্জে নেই"
                return f"ব্যাটারি {to_bn_digits(str(pct))}% এবং এখন {status}।"
            status = "charging" if plugged else "on battery"
            return f"Battery is {pct}% and {status}."
        return "ব্যাটারির তথ্য পাওয়া যায়নি।" if bn else "Battery info unavailable."
    except Exception as e:
        return f"ব্যাটারি পড়তে সমস্যা: {e}" if bn else f"Battery error: {e}"


def get_detailed_system_specs(bn: bool) -> str:
    cpu_name = _get_cpu_name()
    gpu_name = _get_gpu_name()

    ram_total_gb = ram_used_gb = ram_pct = 0.0
    disk_total_gb = disk_free_gb = 0.0
    bat_pct = None
    bat_plugged = False

    if psutil:
        try:
            mem = psutil.virtual_memory()
            ram_total_gb = mem.total / (1024 ** 3)
            ram_used_gb = mem.used / (1024 ** 3)
            ram_pct = mem.percent

            total = free = 0
            seen = set()
            for part in psutil.disk_partitions(all=False):
                if part.mountpoint and part.mountpoint not in seen:
                    try:
                        usage = psutil.disk_usage(part.mountpoint)
                        total += usage.total
                        free += usage.free
                        seen.add(part.mountpoint)
                    except Exception:
                        pass
            if total == 0:
                root = Path.home().anchor or ("C:\\" if _is_windows() else "/")
                usage = psutil.disk_usage(root)
                total, free = usage.total, usage.free
            disk_total_gb = total / (1024 ** 3)
            disk_free_gb = free / (1024 ** 3)

            bat = psutil.sensors_battery()
            if bat:
                bat_pct = int(bat.percent)
                bat_plugged = bool(bat.power_plugged)
        except Exception as e:
            print(f"⚠️ specs read error: {e}")

    if bn:
        parts = [
            f"প্রসেসর {cpu_name}",
            f"র‍্যাম মোট {to_bn_digits(str(round(ram_total_gb, 1)))} গিগাবাইট, "
            f"এর মধ্যে {to_bn_digits(str(round(ram_used_gb, 1)))} গিগাবাইট ব্যবহৃত ({to_bn_digits(str(int(ram_pct)))}%)",
            f"স্টোরেজ বা রম মোট {to_bn_digits(str(round(disk_total_gb)))} গিগাবাইট, "
            f"ফ্রি আছে {to_bn_digits(str(round(disk_free_gb)))} গিগাবাইট",
        ]
        if gpu_name:
            parts.append(f"গ্রাফিক্স {gpu_name}")
        if bat_pct is not None:
            bstatus = "চার্জে আছে" if bat_plugged else "চার্জে নেই"
            parts.append(f"ব্যাটারি {to_bn_digits(str(bat_pct))}% এবং {bstatus}")
        return "তোমার কম্পিউটারের স্পেসিফিকেশন: " + ", ".join(parts) + "।"
    parts = [
        f"CPU {cpu_name}",
        f"RAM {round(ram_total_gb, 1)} GB total, {round(ram_used_gb, 1)} GB used",
        f"Storage/ROM {round(disk_total_gb)} GB total, {round(disk_free_gb)} GB free",
    ]
    if gpu_name:
        parts.append(f"GPU {gpu_name}")
    if bat_pct is not None:
        parts.append(f"battery {bat_pct}% ({'charging' if bat_plugged else 'on battery'})")
    return "Your computer specs: " + ", ".join(parts) + "."


# ---------------- Timer / Websocket Broadcast ----------------
async def broadcast_json(payload: dict):
    dead = []
    for ws in list(active_websockets):
        try:
            await ws.send_json(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        active_websockets.discard(ws)


async def timer_notify(seconds: int, label: str, lang: str):
    await asyncio.sleep(seconds)
    text = f"আপনার {label} টাইমার শেষ হয়ে গেছে!" if lang == "bn" else f"Your {label} timer is up!"
    audio = await tts_to_bytes(text, lang)
    b64 = base64.b64encode(audio).decode("utf-8") if audio else ""
    await broadcast_json({
        "type": "speak",
        "reply": text,
        "audio_b64": b64,
        "audio_mime": "audio/mpeg",
    })
    db_add_message("assistant", text)
    print(f"⏰ Timer fired: {text}")


def _spawn_timer(seconds: int, label: str, lang: str):
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(timer_notify(seconds, label, lang))
    except RuntimeError:
        pass


BN_NUM_WORDS = {
    "এক": 1, "দুই": 2, "দু": 2, "তিন": 3, "চার": 4, "পাঁচ": 5, "ছয়": 6, "সাত": 7,
    "আট": 8, "নয়": 9, "দশ": 10, "এগারো": 11, "বারো": 12, "পনেরো": 15, "বিশ": 20,
    "পঁচিশ": 25, "ত্রিশ": 30, "চল্লিশ": 40, "পঞ্চাশ": 50, "ষাট": 60,
}


def parse_timer(user_text: str):
    t = bn_to_en_digits(user_text)
    m = re.search(
        r"(\d+|" + "|".join(BN_NUM_WORDS.keys()) + r")\s*"
        r"(মিনিট|মিনিটের|minutes?|mins?|সেকেন্ড|সেকেন্ডের|seconds?|secs?|ঘণ্টা|ঘন্টা|hours?|hrs?)",
        t, flags=re.IGNORECASE
    )
    if not m:
        return None
    if not any(w in user_text.lower() for w in ["টাইমার", "timer", "মনে করিয়ে", "remind", "রিমাইন্ড"]):
        return None
    num_s = m.group(1)
    num = int(num_s) if num_s.isdigit() else BN_NUM_WORDS.get(num_s, 0)
    if num <= 0:
        return None
    unit = m.group(2).lower()
    is_bn = any("\u0980" <= c <= "\u09FF" for c in user_text)
    if "ঘণ্টা" in unit or "ঘন্টা" in unit or "hour" in unit or "hr" in unit:
        return num * 3600, (f"{num} ঘণ্টা" if is_bn else f"{num} hour")
    if "মিনিট" in unit or "minute" in unit or "min" in unit:
        return num * 60, (f"{num} মিনিট" if is_bn else f"{num} minute")
    return num, (f"{num} সেকেন্ড" if is_bn else f"{num} second")


# ---------------- মূল কমান্ড রাউটার ----------------
def try_pc_command(user_text: str, lang: str):
    bn = lang == "bn"
    norm = normalize_bn_phonetics(user_text)
    text = norm.lower().strip()
    raw_lower = user_text.lower().strip()

    # 0) Timer
    timer_parsed = parse_timer(user_text)
    if timer_parsed:
        seconds, label = timer_parsed
        _spawn_timer(seconds, label, lang)
        if bn:
            return f"ঠিক আছে, {to_bn_digits(str(label))} এর টাইমার সেট করেছি। সময় হলে জানিয়ে দেবো।"
        return f"Okay, I set a {label} timer. I'll notify you when it's up."

    # 1) Memory queries
    if any(w in text for w in [
        "তুমি আমার সম্পর্কে কী জানো", "তুমি কী মনে রেখেছো", "তুমি কী মনে রেখেছ",
        "what do you remember", "what do you know about me",
    ]):
        facts = db_get_all_facts()
        if not facts:
            return "তুমি এখনো আমার সম্পর্কে কিছু বলেননি।" if bn else "You haven't told me anything about yourself yet."
        if bn:
            items = [f"{k} হলো {v}" for k, v in facts.items()]
            return "আমি মনে রেখেছি: " + ", ".join(items) + "।"
        return "I remember: " + ", ".join(f"{k} is {v}" for k, v in facts.items()) + "."

    if any(w in text for w in ["সব ভুলে যাও", "মেমরি মুছে ফেলো", "clear memory", "forget everything"]):
        db_clear_facts()
        return "ঠিক আছে, তোমার সম্পর্কে আমার সব স্মৃতি মুছে দিয়েছি।" if bn else "Okay, I cleared my memory about you."

    # 2) YouTube / Google Browser search
    yt_m = re.search(r"(?:ইউটিউবে|youtube(?:ে)?)\s*(?:সার্চ\s*করো|সার্চ\s*করে|খুঁজে|search)\s*(.*)", user_text, flags=re.IGNORECASE)
    if yt_m:
        q = yt_m.group(1).strip(" ।.!?")
        if q:
            webbrowser.open("https://www.youtube.com/results?search_query=" + quote(q))
            return f"ইউটিউবে {q} সার্চ করে খুলে দিয়েছি।" if bn else f"Searching YouTube for {q}."
        webbrowser.open("https://www.youtube.com")
        return "ইউটিউব খুলে দিয়েছি।" if bn else "Opening YouTube."

    internal_search_markers = ["বলো", "জানাও", "খুঁজে বলো", "খুঁজে দাও বলো", "tell me", "summarize"]
    google_browser = any(w in raw_lower for w in [
        "গুগলে সার্চ করো", "গুগলে সার্চ করে খুলে", "ব্রাউজারে সার্চ করো", "গুগল করে দেখাও",
        "open google", "google search", "search in browser",
    ])
    if google_browser and not any(m in raw_lower for m in internal_search_markers):
        q = user_text
        for tr in ["গুগলে সার্চ করো", "গুগলে সার্চ করে খুলে দাও", "ব্রাউজারে সার্চ করো", "গুগল করে দেখাও", "open google", "google search", "search in browser", "গুগলে", "গুগল"]:
            q = re.sub(re.escape(tr), " ", q, flags=re.IGNORECASE)
        q = re.sub(r"[\"'“”‘’]", "", q).strip(" ।.!?")
        if q:
            webbrowser.open("https://www.google.com/search?q=" + quote(q))
            return f"গুগলে {q} সার্চ করে খুলে দিয়েছি।" if bn else f"Searching Google for {q}."
        webbrowser.open("https://www.google.com")
        return "গুগল খুলে দিয়েছি।" if bn else "Opening Google."

    # 3) Lock screen
    if any(w in text for w in ["কম্পিউটার লক করো", "লক করো", "স্ক্রিন লক", "lock computer", "lock screen", "lock the screen"]):
        try:
            if _is_windows():
                subprocess.Popen("rundll32.exe user32.dll,LockWorkStation", shell=True)
            return "কম্পিউটার লক করে দিয়েছি।" if bn else "Locking the computer."
        except Exception as e:
            return f"লক করতে সমস্যা: {e}" if bn else f"Lock error: {e}"

    # 4) Clipboard
    if any(w in text for w in ["ক্লিপবোর্ডে কী আছে", "ক্লিপবোর্ডে কি আছে", "what's in clipboard", "what is in clipboard"]):
        if pyperclip:
            try:
                val = (pyperclip.paste() or "").strip()
                if not val:
                    return "ক্লিপবোর্ড খালি আছে।" if bn else "Clipboard is empty."
                return ("ক্লিপবোর্ডে আছে: " + val[:200]) if bn else ("Clipboard has: " + val[:200])
            except Exception as e:
                return f"ক্লিপবোর্ড পড়তে সমস্যা: {e}" if bn else f"Clipboard error: {e}"
        return "pyperclip নেই।" if bn else "pyperclip not installed."

    cb_m = re.search(r"(?:ক্লিপবোর্ডে\s*(?:লিখে\s*রাখো|কপি\s*করো)|কপি\s*করো|copy\s+to\s+clipboard)\s*(.+)", user_text, flags=re.IGNORECASE)
    if cb_m and pyperclip:
        val = cb_m.group(1).strip(" ।.!?")
        if val:
            try:
                pyperclip.copy(val)
                return "ক্লিপবোর্ডে কপি করে রেখেছি।" if bn else "Copied to clipboard."
            except Exception as e:
                return f"কপি করতে সমস্যা: {e}" if bn else f"Copy error: {e}"

    # 5) Note save
    note_m = re.search(r"(?:নোট\s*(?:লিখে\s*রাখো|নাও|করো)|save\s+note)\s*[:\-]?\s*(.+)", user_text, flags=re.IGNORECASE)
    if note_m:
        note_val = note_m.group(1).strip(" ।.!?")
        if note_val:
            try:
                desktop = Path(os.path.expanduser("~")) / "Desktop"
                desktop.mkdir(exist_ok=True)
                path = desktop / "jarvis_notes.txt"
                with open(path, "a", encoding="utf-8") as f:
                    f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M')}] {note_val}\n")
                return "নোটটা ডেস্কটপে সেভ করে রেখেছি।" if bn else "Note saved to Desktop."
            except Exception as e:
                return f"নোট সেভে সমস্যা: {e}" if bn else f"Note error: {e}"

    # 6) Open folders
    for fkey, aliases in FOLDERS.items():
        for alias in aliases:
            if alias in text and any(v in text for v in ["খোলো", "ওপেন", "open", "ফোল্ডার", "folder"]):
                path = Path(os.path.expanduser("~")) / fkey.capitalize()
                if fkey == "desktop":
                    path = Path(os.path.expanduser("~")) / "Desktop"
                try:
                    if _is_windows() and path.exists():
                        os.startfile(str(path))
                        return f"{fkey.capitalize()} ফোল্ডার খুলে দিয়েছি।" if bn else f"Opening {fkey} folder."
                except Exception as e:
                    print(f"⚠️ open folder error: {e}")

    # 7) Media controls
    if any(w in text for w in ["গান চালাও", "মিউজিক চালাও", "play music", "play song"]):
        if pyautogui:
            pyautogui.press("playpause")
            return "মিউজিক চালু বা পজ করে দিয়েছি।" if bn else "Toggled play/pause."
    if any(w in text for w in ["পরের গান", "next song", "next track"]):
        if pyautogui:
            pyautogui.press("nexttrack")
            return "পরের গানে যাচ্ছি।" if bn else "Next track."
    if any(w in text for w in ["আগের গান", "previous song", "previous track"]):
        if pyautogui:
            pyautogui.press("prevtrack")
            return "আগের গানে যাচ্ছি।" if bn else "Previous track."
    if any(w in text for w in ["গান থামাও", "মিউজিক থামাও", "pause music", "pause song"]):
        if pyautogui:
            pyautogui.press("playpause")
            return "মিউজিক থামিয়ে দিয়েছি।" if bn else "Paused music."

    # 8) Battery / Percentage Intent
    pct_words = [
        "পার্সেন্ট", "পার্সেন্টেজ", "percent", "percentage", "শতকরা", "শতাংশ",
        "কত%", "কত %", "কয় পার্সেন্ট", "কত পার্সেন্ট", "কতে পার্সেন্ট",
    ]
    battery_words = [
        "battery", "ব্যাটারি", "চার্জ", "চারজ", "চাপ কত", "চার্জ কত",
        "চার্জ আছে", "চার্জ কয়", "চার্জ কতটুকু", "কয় চার্জ", "power কত",
    ]
    other_hw_words = ["ram", "rom", "processor", "cpu", "storage", "disk", "ssd", "গ্রাফিক্স", "gpu", "স্পেসিফিকেশন", "কনফিগারেশন"]

    battery_intent = (
        any(w in text for w in battery_words)
        or (any(w in text for w in pct_words) and not any(w in text for w in other_hw_words))
    )
    if not battery_intent and "চাপ" in text and any(
        w in text for w in ["কম্পিউটার", "ল্যাপটপ", "ব্যাটারি", "চার্জ", "কত", "কয়", "পার্সেন্ট"]
    ):
        battery_intent = True

    spec_words = [
        "স্পেসিফিকেশন", "স্পেক", "কনফিগারেশন", "সিস্টেম", "processor", "cpu",
        "ram", "মেমরি", "memory", "storage", "ডিস্ক", "disk", "ssd", "hdd",
        "rom", "গ্রাফিক্স", "graphics", "gpu", "ল্যাপটপের তথ্য", "ল্যাপটপ",
        "কম্পিউটারের তথ্য", "কম্পিউটার", "ডিভাইসের তথ্য", "পিসি",
        "system info", "pc spec", "laptop spec", "specs",
    ]
    spec_intent = any(w in text for w in spec_words)

    if battery_intent and not any(w in text for w in other_hw_words):
        return get_battery_text(bn)
    if spec_intent:
        return get_detailed_system_specs(bn)

    # 9) Time / Date
    date_words = ["date", "তারিখ", "আজ কী বার", "কী বার", "আজকের তারিখ", "today's date"]
    time_words = ["time", "সময়", "সময়", "কয়টা বাজে", "কত বাজে", "ঘড়ি", "কয়টা", "what time"]
    want_date = any(w in text for w in date_words)
    want_time = any(w in text for w in time_words)

    if want_date or want_time:
        now = datetime.now()
        if want_date and want_time:
            if bn:
                return f"আজ {_format_date_bn(now)}, এখন {to_bn_digits(now.strftime('%I:%M %p'))}।"
            return f"Today is {now.strftime('%A, %d %B %Y')}, time is {now.strftime('%I:%M %p')}."
        if want_date:
            if bn:
                return f"আজ {_format_date_bn(now)}।"
            return f"Today is {now.strftime('%A, %d %B %Y')}."
        if bn:
            return f"এখন {to_bn_digits(now.strftime('%I:%M %p'))} বাজে।"
        return f"It's {now.strftime('%I:%M %p')} now."

    # 10) Volume
    vol_up = any(w in text for w in ["ভলিউম বাড়াও", "শব্দ বাড়াও", "আওয়াজ বাড়াও", "volume up"])
    vol_down = any(w in text for w in ["ভলিউম কমাও", "শব্দ কমাও", "আওয়াজ কমাও", "volume down"])
    vol_mute = any(w in text for w in ["মিউট", "চুপ করাও", "শব্দ বন্ধ", "mute"])

    if vol_up or vol_down or vol_mute:
        if pyautogui is None:
            return "ভলিউম করতে pyautogui নেই।" if bn else "pyautogui not installed."
        try:
            if vol_mute:
                pyautogui.press("volumemute")
                return "মিউট করে দিয়েছি।" if bn else "Muted."
            key = "volumeup" if vol_up else "volumedown"
            for _ in range(5):
                pyautogui.press(key)
            return ("ভলিউম বাড়িয়ে দিয়েছি।" if vol_up else "ভলিউম কমিয়ে দিয়েছি।") if bn else \
                   ("Volume up." if vol_up else "Volume down.")
        except Exception as e:
            return f"ভলিউম সমস্যা: {e}" if bn else f"Volume error: {e}"

    # 11) Screenshot
    if any(w in text for w in ["screenshot", "স্ক্রিনশট", "পর্দার ছবি", "স্ক্রিনের ছবি"]):
        if pyautogui is None:
            return "স্ক্রিনশটে pyautogui নেই।" if bn else "pyautogui not installed."
        try:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            desktop = Path(os.path.expanduser("~")) / "Desktop"
            desktop.mkdir(exist_ok=True)
            path = desktop / f"jarvis_screenshot_{ts}.png"
            img = pyautogui.screenshot()
            img.save(str(path))
            print(f"📸 Screenshot saved: {path}")
            return "স্ক্রিনশট নিয়ে ডেস্কটপে সেভ করেছি।" if bn else "Screenshot saved to Desktop."
        except Exception as e:
            return f"স্ক্রিনশট সমস্যা: {e}" if bn else f"Screenshot error: {e}"

    # 12) Websites (generic open)
    open_verbs_bn = ["খোলো", "ওপেন", "চালু", "শুরু", "খুলে দাও", "ওপেন করো", "চালো"]
    open_verbs_en = ["open", "launch", "start", "run"]

    for site_key, (url, aliases) in WEBSITES.items():
        for alias in aliases:
            if alias in text:
                has_verb = (
                    any(v in user_text for v in open_verbs_bn)
                    or any(v in text for v in open_verbs_en)
                )
                if has_verb:
                    webbrowser.open(url)
                    display = site_key.capitalize()
                    return f"{display} খুলে দিয়েছি।" if bn else f"Opening {display}."

    # 13) Desktop Apps
    for app_key, (target, aliases) in APP_MAP.items():
        for alias in aliases:
            if alias in text:
                has_verb = (
                    any(v in user_text for v in open_verbs_bn)
                    or any(v in text for v in open_verbs_en)
                )
                if has_verb:
                    ok = launch_app(target)
                    en_name, bn_name = APP_DISPLAY[app_key]
                    if ok:
                        return f"{bn_name} চালু করেছি।" if bn else f"Opening {en_name}."
                    return f"{bn_name} চালু করতে পারছি না।" if bn else f"Couldn't open {en_name}."

    return None


# ============================================================
#                 আবহাওয়া ও ওয়েব সার্চ
# ============================================================
CITY_COORDS = {
    "dhaka": (23.8103, 90.4125, "ঢাকা", "Dhaka"),
    "chattogram": (22.3569, 91.7832, "চট্টগ্রাম", "Chattogram"),
    "sylhet": (24.8949, 91.8687, "সিলেট", "Sylhet"),
    "rajshahi": (24.3745, 88.6042, "রাজশাহী", "Rajshahi"),
    "khulna": (22.8456, 89.5403, "খুলনা", "Khulna"),
    "barishal": (22.7010, 90.3535, "বরিশাল", "Barishal"),
    "rangpur": (25.7439, 89.2752, "রংপুর", "Rangpur"),
    "mymensingh": (24.7471, 90.4203, "ময়মনসিংহ", "Mymensingh"),
    "kolkata": (22.5726, 88.3639, "কলকাতা", "Kolkata"),
    "delhi": (28.6139, 77.2090, "দিল্লি", "Delhi"),
    "london": (51.5074, -0.1278, "লন্ডন", "London"),
    "new york": (40.7128, -74.0060, "নিউ ইয়র্ক", "New York"),
}


def _weather_desc(code: int, bn: bool) -> str:
    if code == 0:
        return "আকাশ পরিষ্কার" if bn else "clear sky"
    if code in (1, 2):
        return "আংশিক মেঘলা" if bn else "partly cloudy"
    if code == 3:
        return "মেঘলা" if bn else "overcast"
    if code in (45, 48):
        return "কুয়াশাচ্ছন্ন" if bn else "foggy"
    if code in (51, 53, 55, 56, 57):
        return "হালকা গুঁড়ি গুঁড়ি বৃষ্টি" if bn else "drizzle"
    if code in (61, 63, 65, 66, 67):
        return "বৃষ্টি হচ্ছে" if bn else "rainy"
    if code in (71, 73, 75, 77):
        return "তুষারপাত" if bn else "snowy"
    if code in (80, 81, 82):
        return "বৃষ্টির সম্ভাবনা" if bn else "rain showers"
    if code in (95, 96, 99):
        return "বজ্রসহ বৃষ্টি" if bn else "thunderstorm"
    return "স্বাভাবিক" if bn else "normal"


def try_weather_command(user_text: str, lang: str):
    text = normalize_bn_phonetics(user_text).lower()
    weather_words = [
        "আবহাওয়া", "আবহাওয়া", "তাপমাত্রা", "বৃষ্টি", "গরম", "ঠান্ডা",
        "weather", "temperature", "rain", "forecast",
    ]
    if not any(w in text for w in weather_words):
        return None

    bn = lang == "bn"
    city_key = None
    for key in CITY_COORDS:
        if key in text:
            city_key = key
            break
    if not city_key:
        for key, (_, _, bn_name, _) in CITY_COORDS.items():
            if bn_name in user_text:
                city_key = key
                break
    if not city_key:
        city_key = "dhaka"

    lat, lon, bn_name, en_name = CITY_COORDS[city_key]
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
            f"&current_weather=true&timezone=auto"
        )
        r = requests.get(url, timeout=5)
        data = r.json()
        cw = data.get("current_weather", {})
        temp = cw.get("temperature")
        code = int(cw.get("weathercode", 0))
        desc = _weather_desc(code, bn)
        if temp is None:
            return "আবহাওয়ার তথ্য পাওয়া যায়নি।" if bn else "Weather info unavailable."
        temp_val = round(float(temp))
        if bn:
            return f"{bn_name}-এ এখন তাপমাত্রা {to_bn_digits(str(temp_val))} ডিগ্রি সেলসিয়াস, {desc}।"
        return f"In {en_name}, temperature is {temp_val}°C and {desc}."
    except Exception as e:
        print(f"⚠️ Weather error: {e}")
        return "আবহাওয়া আনা যাচ্ছে না, ইন্টারনেট চেক করো।" if bn else "Couldn't fetch weather."


def try_web_search(user_text: str):
    if DDGS is None:
        return None
    text = normalize_bn_phonetics(user_text).lower()
    triggers = [
        "খুঁজে বলো", "খুঁজে দাও বলো", "সার্চ করে বলো", "গুগলে সার্চ করে বলো",
        "গুগলে খুঁজে বলো", "খবর কী", "আজকের খবর", "লেটেস্ট খবর",
        "latest news", "search and tell", "search for",
    ]
    if not any(t in text for t in triggers):
        return None
    if any(t in text for t in ["খুলে দাও", "ওপেন করো", "open "]):
        return None

    query = user_text
    for t in triggers:
        query = re.sub(re.escape(t), " ", query, flags=re.IGNORECASE)
    query = re.sub(r"[\"'“”‘’]", "", query).strip(" ।.!?")
    if not query:
        query = user_text

    try:
        print(f"🔍 Web search: {query}")
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=3))
        if not results:
            return None
        lines = []
        for i, item in enumerate(results, 1):
            title = (item.get("title") or "").strip()
            body = (item.get("body") or "").strip()
            if title or body:
                lines.append(f"{i}. {title}: {body}")
        return "\n".join(lines) if lines else None
    except Exception as e:
        print(f"⚠️ Web search error: {e}")
        return None


# ============================================================
#        STT: বাংলায় Gemini Audio FIRST, Groq ফলব্যাক
# ============================================================
def get_whisper():
    global whisper_model
    if whisper_model is None:
        from faster_whisper import WhisperModel
        print(f"⏳ Local Whisper ({WHISPER_MODEL}) লোড হচ্ছে...")
        whisper_model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    return whisper_model


def transcribe_gemini_audio(audio_data: bytes, mime_type: str, lang: str) -> str:
    if not gemini_client or not genai_types:
        return ""
    if lang == "bn":
        prompt = (
            "এই অডিওতে পেছনে অন্য মানুষের আওয়াজ বা নয়েজ থাকতে পারে। "
            "শুধু মাইকের কাছে থাকা মূল ব্যবহারকারীর স্পষ্ট বাংলা কথাটি মনোযোগ দিয়ে শুনে শুদ্ধ ও স্বাভাবিক বাংলা অক্ষরে ট্রান্সক্রাইব করো। "
            "বাংলা উচ্চারণে ইংরেজি শব্দ থাকলে (যেমন জার্ভিস, র‍্যাম, স্টোরেজ, পার্সেন্ট, ক্যাপকাট) সেটি যথাযথভাবে লেখো। "
            "শুধু ট্রান্সক্রিপ্ট লেখো, অতিরিক্ত কোনো ব্যাখ্যা বা উদ্ধৃতি চিহ্ন দেবে না।"
        )
    else:
        prompt = (
            "Transcribe only the primary speaker's clear speech from this audio, ignoring background chatter or noise. "
            "Output ONLY the transcribed text, no extra explanation or quotes."
        )
    try:
        audio_part = genai_types.Part.from_bytes(data=audio_data, mime_type=mime_type)
    except Exception as e:
        print(f"⚠️ Part.from_bytes error: {e}")
        return ""

    models = list(GEMINI_MODELS)
    if gemini_good_model and gemini_good_model not in models:
        models.insert(0, gemini_good_model)

    for model_name in models:
        try:
            # ⚠️ Gemini client-এর HttpOptions(timeout=12000) নিজেই 12s timeout করবে
            resp = gemini_client.models.generate_content(
                model=model_name,
                contents=[prompt, audio_part],
            )
            text = clean_ai_reply(resp.text or "")
            text = collapse_repetitions(text)
            if text and not is_garbage_transcript(text):
                print(f"☁️ Gemini Audio STT ({model_name}): {text}")
                return text
        except Exception as e:
            print(f"⚠️ Gemini Audio STT ({model_name}) ব্যর্থ: {e}")
    return ""


def transcribe_groq(audio_data: bytes, filename: str, mime_type: str, lang: str):
    whisper_lang = None if lang == "auto" else lang
    kwargs = {
        "file": (filename, audio_data, mime_type),
        "model": GROQ_STT_MODEL,
        "temperature": 0.0,
        "timeout": GROQ_STT_TIMEOUT,
    }
    if whisper_lang:
        kwargs["language"] = whisper_lang

    try:
        tr = groq_client.audio.transcriptions.create(**kwargs)
    except TypeError:
        kwargs.pop("timeout", None)
        tr = groq_client.audio.transcriptions.create(**kwargs)
    except Exception as e:
        print(f"⚠️ Groq STT call error: {e}")
        raise

    text = (tr.text if not isinstance(tr, dict) else tr.get("text")) or ""
    return collapse_repetitions(text.strip())


def transcribe_local(audio_bytes: bytes, filename: str, lang: str) -> str:
    model = get_whisper()
    ext = ".webm" if "webm" in filename.lower() else (".wav" if "wav" in filename.lower() else ".audio")
    tmp_path = os.path.join(tempfile.gettempdir(), f"jarvis_in_{uuid.uuid4().hex}{ext}")
    with open(tmp_path, "wb") as f:
        f.write(audio_bytes)

    whisper_lang = None if lang == "auto" else lang
    try:
        segments, info = model.transcribe(
            tmp_path,
            beam_size=5,
            language=whisper_lang,
            condition_on_previous_text=False,
            temperature=0.0,
        )
        return collapse_repetitions("".join(s.text for s in segments).strip())
    finally:
        try:
            os.remove(tmp_path)
        except Exception:
            pass


def transcribe_audio(audio_bytes: bytes, filename: str, lang: str) -> str:
    audio_data, is_wav = prepare_wav_bytes(audio_bytes)
    if is_wav:
        g_filename, g_mime = "audio.wav", "audio/wav"
    else:
        g_filename = filename or "audio.webm"
        g_mime = "audio/webm" if "webm" in g_filename.lower() else "audio/mp4"

    if not audio_data:
        return ""

    if lang in ("bn", "auto") and gemini_client and genai_types:
        g_text = transcribe_gemini_audio(audio_data, g_mime, lang)
        if g_text:
            return g_text
        print("↩️ Gemini Audio STT ব্যর্থ/খালি -> Groq Whisper-এ ফলব্যাক")

    if groq_client:
        for attempt in range(1, GROQ_STT_MAX_RETRIES + 1):
            try:
                text = transcribe_groq(audio_data, g_filename, g_mime, lang)
                print(f"⚡ Groq Whisper ({GROQ_STT_MODEL}) try {attempt}: {text!r}")
                if text and not is_garbage_transcript(text):
                    return text
            except Exception as e:
                print(f"⚠️ Groq STT try {attempt} failed: {e}")
                break

    if lang == "en" and gemini_client and genai_types:
        g_text = transcribe_gemini_audio(audio_data, g_mime, "en")
        if g_text:
            return g_text

    if USE_LOCAL_WHISPER_FALLBACK:
        text = transcribe_local(audio_bytes, filename, lang)
        print("💻 Local Whisper STT (slow fallback)")
        return text

    return ""


# ============================================================
#                    AI ব্রেইন
# ============================================================
def ask_groq_llm(prompt: str, lang: str) -> str:
    global groq_llm_model
    if not groq_client:
        return ""
    sys_prompt = build_system_prompt(lang)
    user_content = format_context_prompt(prompt)

    models_to_try = []
    if groq_llm_model:
        models_to_try.append(groq_llm_model)
    for cand in GROQ_LLM_CANDIDATES:
        if cand not in models_to_try:
            models_to_try.append(cand)

    for model_id in models_to_try:
        try:
            create_kwargs = dict(
                model=model_id,
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.5,
                max_tokens=700 if "gpt-oss" in model_id else 300,
                timeout=7.0,
            )
            if "gpt-oss" in model_id:
                try:
                    create_kwargs["reasoning_effort"] = "low"
                except Exception:
                    pass
            try:
                resp = groq_client.chat.completions.create(**create_kwargs)
            except TypeError:
                create_kwargs.pop("reasoning_effort", None)
                resp = groq_client.chat.completions.create(**create_kwargs)

            msg = resp.choices[0].message
            text = clean_ai_reply(msg.content or "")
            if not text:
                alt = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None)
                if alt:
                    text = clean_ai_reply(str(alt))

            if not is_bad_reply(text, lang):
                if groq_llm_model != model_id:
                    groq_llm_model = model_id
                    print(f"✅ Groq LLM নির্বাচিত: {model_id}")
                print(f"⚡ Groq LLM ({model_id})")
                return text
            else:
                print(f"⚠️ Groq LLM ({model_id}) খারাপ/খালি উত্তর")
        except Exception as e:
            print(f"⚠️ Groq LLM ({model_id}) ব্যর্থ: {e}")
            if groq_llm_model == model_id:
                groq_llm_model = None
    return ""


def ask_gemini(prompt: str, lang: str) -> str:
    global gemini_good_model
    if not gemini_client or not genai_types:
        return ""
    sys_prompt = build_system_prompt(lang)
    user_content = format_context_prompt(prompt)

    models_to_try = []
    if gemini_good_model:
        models_to_try.append(gemini_good_model)
    for m in GEMINI_MODELS:
        if m not in models_to_try:
            models_to_try.append(m)

    for model_name in models_to_try:
        try:
            config = genai_types.GenerateContentConfig(
                system_instruction=sys_prompt,
                temperature=0.5,
                max_output_tokens=600,
            )
            resp = gemini_client.models.generate_content(
                model=model_name,
                contents=user_content,
                config=config,
            )
            text = clean_ai_reply(resp.text or "")
            if not is_bad_reply(text, lang):
                gemini_good_model = model_name
                print(f"☁️ Gemini ({model_name})")
                return text
        except Exception as e:
            print(f"⚠️ Gemini ({model_name}) ব্যর্থ: {e}")
    return ""


def ask_ollama(prompt: str, lang: str) -> str:
    if not ollama:
        return ""
    sys_prompt = build_system_prompt(lang)
    user_content = format_context_prompt(prompt)
    try:
        client = ollama.Client(timeout=10.0) if hasattr(ollama, "Client") else None
        kwargs = dict(
            model=OLLAMA_MODEL,
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_content},
            ],
            options={"num_predict": 180, "temperature": 0.3},
        )
        resp = client.chat(**kwargs) if client else ollama.chat(**kwargs)
        content = (
            resp.get("message", {}).get("content", "")
            if isinstance(resp, dict)
            else getattr(getattr(resp, "message", None), "content", "")
        )
        text = clean_ai_reply(content)
        if not is_bad_reply(text, lang):
            print("💻 Ollama Local")
            return text
    except Exception as e:
        print(f"⚠️ Ollama ব্যর্থ/টাইমআউট: {e}")
    return ""


def ask_ai(prompt: str, lang: str) -> str:
    reply = ask_groq_llm(prompt, lang)
    if reply:
        return reply
    reply = ask_gemini(prompt, lang)
    if reply:
        return reply
    print("🐢 ক্লাউড API ব্যর্থ, লোকাল Ollama-তে যাচ্ছি...")
    reply = ask_ollama(prompt, lang)
    if reply:
        return reply
    return "দুঃখিত, এই মুহূর্তে উত্তর তৈরি করা যাচ্ছে না।"


# ============================================================
#                     TTS (দ্রুত ও নির্ভরযোগ্য)
# ============================================================
async def _edge_save(text: str, voice: str, out_path: str):
    communicate = edge_tts.Communicate(text, voice, rate="+8%")
    await communicate.save(out_path)


def _gtts_bytes_sync(text: str, lang: str) -> bytes:
    buf = io.BytesIO()
    tts = gTTS(text=text, lang=("bn" if lang == "bn" else "en"), slow=False)
    tts.write_to_fp(buf)
    return buf.getvalue()


async def tts_to_bytes(text: str, lang: str) -> bytes:
    text = clean_text_for_tts(text, lang)
    if not text:
        return b""

    voices = EDGE_BN_VOICES if lang == "bn" else EDGE_EN_VOICES

    for voice in voices:
        tmp = os.path.join(tempfile.gettempdir(), f"jarvis_tts_{uuid.uuid4().hex}.mp3")
        try:
            await asyncio.wait_for(_edge_save(text, voice, tmp), timeout=EDGE_TTS_TIMEOUT)
            if os.path.exists(tmp) and os.path.getsize(tmp) > 1000:
                with open(tmp, "rb") as f:
                    data = f.read()
                print(f"🔊 Edge-TTS ({voice})")
                return data
        except Exception as e:
            print(f"⚠️ Edge-TTS ({voice}) ব্যর্থ: {e}")
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass

    try:
        data = await asyncio.wait_for(
            asyncio.to_thread(_gtts_bytes_sync, text, lang),
            timeout=GTTS_TIMEOUT,
        )
        if data:
            print("🔊 gTTS fallback")
            return data
    except Exception as e:
        print(f"⚠️ gTTS ব্যর্থ/টাইমআউট: {e}")

    return b""


# ============================================================
#                      Routes
# ============================================================
@app.on_event("startup")
async def startup_event():
    db_init()
    try:
        psutil.cpu_percent(interval=None)
    except Exception:
        pass
    asyncio.create_task(asyncio.to_thread(_warmup_hw_names))


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/sw.js")
def service_worker():
    return FileResponse(str(STATIC_DIR / "sw.js"), media_type="application/javascript")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(str(STATIC_DIR / "manifest.webmanifest"), media_type="application/manifest+json")


@app.get("/api/history")
def get_history():
    msgs = db_get_recent_messages(40)
    return {"messages": msgs}


@app.post("/api/clear")
def clear_history():
    db_clear_messages()
    return {"ok": True}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    active_websockets.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        active_websockets.discard(ws)


@app.post("/api/chat")
async def chat(
    file: UploadFile = File(None),
    text: str = Form(None),
    lang: str = Form("bn"),
):
    t0 = time.time()
    user_text = (text or "").strip()

    if file is not None:
        audio_bytes = await file.read()
        if len(audio_bytes) < 500:
            raise HTTPException(status_code=400, detail="অডিও খুব ছোট।")
        user_text = await asyncio.to_thread(
            transcribe_audio, audio_bytes, file.filename or "audio.webm", lang
        )
    t1 = time.time()
    print(f"⏱️ STT: {t1 - t0:.2f}s")

    if not user_text or is_garbage_transcript(user_text):
        return {
            "transcript": "",
            "reply": "",
            "audio_b64": "",
            "audio_mime": "audio/mpeg",
        }

    reply_lang = lang if lang in ("bn", "en") else ("bn" if has_bengali(user_text) else "en")

    saved_facts = extract_and_save_facts(user_text)
    if saved_facts:
        print(f"🧠 Saved facts: {saved_facts}")

    pc_reply = try_pc_command(user_text, reply_lang)
    if not pc_reply:
        pc_reply = try_weather_command(user_text, reply_lang)

    if pc_reply:
        reply = pc_reply
        print(f"⚡ Instant tool: {reply}")
    else:
        search_ctx = await asyncio.to_thread(try_web_search, user_text)
        if search_ctx:
            augmented = (
                "নিচের ওয়েব সার্চ ফলাফল থেকে ব্যবহারকারীর প্রশ্নের সংক্ষিপ্ত, নির্ভুল ও স্বাভাবিক কথ্য ভাষায় উত্তর দাও। "
                "বুলেট বা মার্কডাউন ছাড়া ১–৩ বাক্যে বলো এবং নামের প্রিফিক্স লিখবে না।\n\n"
                f"ব্যবহারকারীর প্রশ্ন: {user_text}\n\n"
                f"ওয়েব সার্চ ফলাফল:\n{search_ctx}"
            )
            reply = await asyncio.to_thread(ask_ai, augmented, reply_lang)
        else:
            reply = await asyncio.to_thread(ask_ai, user_text, reply_lang)

    t2 = time.time()
    print(f"⏱️ AI/PC/Search: {t2 - t1:.2f}s")

    reply = clean_ai_reply(reply)
    db_add_message("user", user_text)
    db_add_message("assistant", reply)

    out_lang = "bn" if has_bengali(reply) else "en"
    audio_bytes = await tts_to_bytes(reply, out_lang)
    t3 = time.time()
    print(f"⏱️ TTS: {t3 - t2:.2f}s | মোট: {t3 - t0:.2f}s")

    audio_b64 = base64.b64encode(audio_bytes).decode("utf-8") if audio_bytes else ""
    return {
        "transcript": user_text,
        "reply": reply,
        "audio_b64": audio_b64,
        "audio_mime": "audio/mpeg",
    }