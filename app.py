import json
import os
import threading

import streamlit as st
import streamlit.components.v1 as components

import media_server
from subtitles import parse_srt, parse_vocab

st.set_page_config(page_title="Умные Субтитры", page_icon="🎬", layout="centered")

st.title("🎬 Испанские Субтитры с подсветкой слов")
st.caption("Локальный плеер с отображением загруженного словаря")

# --- УМНЫЙ МЕДИА-СЕРВЕР С ПОДДЕРЖКОЙ HTTP RANGE (ДЛЯ ПЕРЕМОТКИ) ---
PORT = 8555
VIDEO_DIR = os.path.join(os.getcwd(), "media_temp")
os.makedirs(VIDEO_DIR, exist_ok=True)

if "server_started" not in st.session_state:
    threading.Thread(target=media_server.serve_forever, args=(VIDEO_DIR, "", PORT), daemon=True).start()
    st.session_state.server_started = True

# --- ИНТЕРФЕЙС STREAMLIT ---
st.sidebar.header("⚙️ Настройки отображения")
highlight_color = st.sidebar.color_picker("Цвет знакомых слов:", "#2ECC71")
font_size = st.sidebar.slider("Размер шрифта субтитров (px):", 16, 40, 24)

st.subheader("1. Загрузка материалов")
col1, col2 = st.columns(2)

with col1:
    video_file = st.file_uploader("Шаг А: Загрузите Видео (.mp4)", type=["mp4", "webm"])
with col2:
    srt_file = st.file_uploader("Шаг Б: Загрузите Субтитры (.srt)", type=["srt"])

vocab_file = st.file_uploader("Шаг В: Загрузите Словарь (.txt)", type=["txt"])

if "vocab_set" not in st.session_state:
    st.session_state.vocab_set = set()
if "parsed_subs" not in st.session_state:
    st.session_state.parsed_subs = []

# Парсинг словаря
if vocab_file is not None:
    st.session_state.vocab_set = parse_vocab(vocab_file.read().decode("utf-8-sig"))

# --- ДОБАВЛЕННЫЙ ВЫВОД СЛОВ ИЗ TXT ДЛЯ ДЕБАГА ---
if st.session_state.vocab_set:
    with st.sidebar.expander("🔍 Debug: Спискок слов в памяти", expanded=True):
        st.write(f"Всего распознано слов: **{len(st.session_state.vocab_set)}**")
        # Отображаем отсортированный список слов в памяти приложения
        sorted_vocab = sorted(list(st.session_state.vocab_set))
        st.json(sorted_vocab)

if srt_file is not None:
    st.session_state.parsed_subs = parse_srt(srt_file.read().decode("utf-8-sig"))

if video_file and st.session_state.parsed_subs:
    st.write("---")
    st.subheader("2. Просмотр видео")
    
    temp_filename = "movie.mp4"
    temp_filepath = os.path.join(VIDEO_DIR, temp_filename)
    
    with open(temp_filepath, "wb") as f:
        f.write(video_file.getbuffer())
        
    video_web_url = f"http://localhost:{PORT}/{temp_filename}"
    
    js_subs = json.dumps(st.session_state.parsed_subs)
    js_vocab = json.dumps(list(st.session_state.vocab_set))
    
    html_code = f"""
    <div style="max-width: 100%; text-align: center; background-color: #0E1117; font-family: sans-serif;">
        <video id="my-video" controls style="width: 100%; max-height: 400px; border-radius: 8px;">
            <source src="{video_web_url}" type="video/mp4">
            Ваш браузер не поддерживает видео.
        </video>
        
        <div id="subtitles-container" style="
            background-color: #1E1E1E; 
            padding: 15px; 
            border-radius: 8px; 
            text-align: center; 
            margin-top: 15px;
            min-height: 60px;
            color: #FFFFFF;
            font-size: {font_size}px;
            line-height: 1.4;
        ">
            Запустите плеер для отображения умных субтитров...
        </div>

        <div id="debug-container" style="
            background-color: #2b1d1d; 
            border: 1px dashed #ff4b4b;
            padding: 8px 15px; 
            border-radius: 6px; 
            text-align: left; 
            margin-top: 10px;
            color: #FF8F8F;
            font-size: 14px;
            font-family: monospace;
        ">
            🔍 Текущие совпадения в кадре: пока нет текста
        </div>
    </div>

    <script>
        const video = document.getElementById('my-video');
        const subBox = document.getElementById('subtitles-container');
        const debugBox = document.getElementById('debug-container');
        const subtitles = {js_subs};
        const vocab = new Set({js_vocab});
        const highlightColor = "{highlight_color}";

        function processText(text) {{
            const words = text.match(/\\p{{L}}+|\\s|[^\\p{{L}}\\s]/gu) || [];
            const foundWords = [];
            
            const htmlResult = words.map(word => {{
                const cleanWord = word.toLowerCase();
                if (vocab.has(cleanWord)) {{
                    if (!foundWords.includes(cleanWord)) {{
                        foundWords.push(cleanWord);
                    }}
                    return '<span style="color: ' + highlightColor + '; font-weight: bold;">' + word + '</span>';
                }}
                return word;
            }}).join('');

            return {{ html: htmlResult, detected: foundWords }};
        }}

        video.ontimeupdate = () => {{
            const currentTime = video.currentTime;
            let currentText = "";
            
            for (let sub of subtitles) {{
                if (currentTime >= sub.start && currentTime <= sub.end) {{
                    currentText = sub.text;
                    break;
                }}
            }}
            
            if (currentText) {{
                const result = processText(currentText);
                subBox.innerHTML = result.html;
                
                if (result.detected.length > 0) {{
                    debugBox.innerHTML = "🔍 Совпадения в кадре: " + result.detected.join(', ');
                    debugBox.style.backgroundColor = "#1d2b21";
                    debugBox.style.borderColor = "#2ecc71";
                    debugBox.style.color = "#a2ffc2";
                }} else {{
                    debugBox.innerHTML = "🔍 Совпадения в кадре: [В этой фразе нет совпадений]";
                    debugBox.style.backgroundColor = "#222";
                    debugBox.style.borderColor = "#555";
                    debugBox.style.color = "#aaa";
                }}
            }} else {{
                subBox.innerHTML = "&nbsp;";
                debugBox.innerHTML = "🔍 Совпадения в кадре: [Ожидание фразы...]";
                debugBox.style.backgroundColor = "#1b1b1b";
                debugBox.style.borderColor = "#333";
                debugBox.style.color = "#888";
            }}
        }};
    </script>
    """
    
    components.html(html_code, height=600)
    st.caption(f"📊 Загружено слов в словарь: {len(st.session_state.vocab_set)}")

else:
    st.info("💡 Чтобы запустить плеер, загрузите видеофайл, файл субтитров (.srt) и ваш словарь (.txt).")
