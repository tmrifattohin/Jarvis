# JARVIS — বাংলা ভয়েস AI অ্যাসিস্ট্যান্ট

একটি ব্যক্তিগত AI সহকারী যা বাংলা ও ইংরেজিতে ভয়েসে কথা বলে, কম্পিউটার নিয়ন্ত্রণ করে, এবং কথোপকথনের স্মৃতি রাখে। PWA হিসেবে ইনস্টল করা যায় এবং Windows Startup-এ অটো চালু করা যায়।

## ✨ ফিচার

- 🎤 **বাংলা ও ইংরেজি ভয়েস চ্যাট** — Groq Whisper, Gemini Audio STT ও লোকাল faster-whisper ফলব্যাক
- 🎧 **"Hey Jarvis" Wake Word** — Web Speech API দিয়ে হ্যান্ডস-ফ্রি অ্যাক্টিভেশন
- 🤖 **একাধিক AI ব্রেইন** — Groq (GPT-OSS), Gemini, এবং লোকাল Ollama ফলব্যাক
- 🔊 **একাধিক TTS** — Edge-TTS (বাংলা/ইংরেজি নিউরাল ভয়েস), gTTS ফলব্যাক
- 🖥️ **PC কন্ট্রোল** — অ্যাপ/ওয়েবসাইট খোলা, ভলিউম, স্ক্রিনশট, মিডিয়া কন্ট্রোল, ক্লিপবোর্ড
- 📊 **লাইভ সিস্টেম তথ্য** — ব্যাটারি, র‍্যাম, সিপিইউ, স্টোরেজ, স্পেসিফিকেশন
- 🧠 **স্থায়ী স্মৃতি** — SQLite-এ কথোপকথন ও ব্যবহারকারীর তথ্য সংরক্ষণ
- ⏰ **টাইমার ও রিমাইন্ডার** — WebSocket দিয়ে নোটিফিকেশন
- 🌤️ **আবহাওয়া ও ওয়েব সার্চ** — Open-Meteo API ও DuckDuckGo
- 📱 **PWA সাপোর্ট** — ব্রাউজার থেকে "Install App" করে ডেস্কটপ অ্যাপের মতো চালানো

## 🛠️ টেক স্ট্যাক

| স্তর | প্রযুক্তি |
|---|---|
| ব্যাকএন্ড | FastAPI, Uvicorn |
| AI ব্রেইন | Groq (GPT-OSS), Google Gemini, Ollama |
| STT | Groq Whisper, Gemini Audio, faster-whisper |
| TTS | Edge-TTS, gTTS |
| মেমোরি | SQLite |
| PC কন্ট্রোল | PyAutoGUI, psutil, pyperclip |
| ফ্রন্টএন্ড | HTML/CSS/JS, Web Speech API, MediaRecorder, WebSocket |

## 📋 প্রয়োজনীয়তা

- Python 3.10+ (3.12-এ পরীক্ষিত)
- Windows (PC কন্ট্রোল ফিচারের জন্য; অন্যান্য OS-এ আংশিক কাজ করে)
- ইন্টারনেট সংযোগ (ক্লাউড API-র জন্য)
- আধুনিক ব্রাউজার (Chrome বা Edge — Wake Word ও PWA-র জন্য)

## 🚀 দ্রুত শুরু

### ১. ক্লোন ও ভার্চুয়াল এনভায়রনমেন্ট

```bash
git clone https://github.com/yourusername/jarvis.git
cd jarvis
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Linux/macOS