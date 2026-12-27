@echo off
cd /d C:\Users\tmtoh\Desktop\JARVIS
call .venv\Scripts\activate
uvicorn main:app --host 127.0.0.1 --port 8000