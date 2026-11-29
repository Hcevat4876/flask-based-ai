from flask import Flask, request, render_template, jsonify, session, redirect, url_for, send_from_directory, current_app, send_file
from werkzeug.security import generate_password_hash, check_password_hash
import requests
import os
import psycopg2
import psycopg2.extras
import urllib3
import html
from dotenv import load_dotenv
from datetime import datetime
import logging
import json
import re
from ddgs import DDGS

log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

load_dotenv()
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", "dabi_core_secret_9921")

app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024

from flask import abort

@app.before_request
def block_scanners():
    user_agent = request.headers.get('User-Agent', '').lower()
    banned_tools = ["gobuster", "dirb", "nikto", "sqlmap", "nmap"]
    if any(tool in user_agent for tool in banned_tools):
        abort(404)

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL_NAME = "openai/gpt-oss-120b"
ADMIN_USER = "HscAdmin"
ADMIN_PASS = "4876Hsc487634544800"

def get_db():
    return psycopg2.connect(os.environ["DATABASE_URL"], cursor_factory=psycopg2.extras.RealDictCursor)

def init_db():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    password TEXT NOT NULL,
                    is_admin BOOLEAN DEFAULT FALSE,
                    is_banned BOOLEAN DEFAULT FALSE,
                    last_ip TEXT DEFAULT '',
                    admin_message TEXT DEFAULT '',
                    privacy_accepted BOOLEAN DEFAULT FALSE,
                    display_name TEXT DEFAULT ''
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS chat_history (
                    id SERIAL PRIMARY KEY,
                    username TEXT NOT NULL,
                    user_message TEXT NOT NULL,
                    ai_message TEXT NOT NULL,
                    timestamp TIMESTAMP DEFAULT NOW()
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS banned_ips (
                    ip_address TEXT PRIMARY KEY,
                    timestamp TIMESTAMP DEFAULT NOW()
                )
            """)
            for col, col_def in [
                ("is_banned", "BOOLEAN DEFAULT FALSE"),
                ("last_ip", "TEXT DEFAULT ''"),
                ("admin_message", "TEXT DEFAULT ''"),
                ("privacy_accepted", "BOOLEAN DEFAULT FALSE"),
                ("display_name", "TEXT DEFAULT ''"),
            ]:
                cur.execute(f"""
                    DO $$ BEGIN
                        ALTER TABLE users ADD COLUMN IF NOT EXISTS {col} {col_def};
                    EXCEPTION WHEN duplicate_column THEN NULL;
                    END $$;
                """)
            cur.execute("SELECT username FROM users WHERE username = %s", (ADMIN_USER,))
            if not cur.fetchone():
                cur.execute(
                    "INSERT INTO users (username, password, is_admin, privacy_accepted, display_name) VALUES (%s, %s, TRUE, TRUE, %s)",
                    (ADMIN_USER, generate_password_hash(ADMIN_PASS), ADMIN_USER)
                )
            conn.commit()

init_db()

def get_client_ip():
    if request.headers.get("X-Forwarded-For"):
        return request.headers["X-Forwarded-For"].split(",")[0].strip()
    return request.remote_addr or "unknown"

SEARCH_TRIGGERS = [
    "2025", "2026", "2027", "güncel", "son dakika", "şu an", "şu anda",
    "bugün", "yarın", "dün", "şimdi", "bu hafta", "bu ay", "bu yıl",
    "haber", "haberler", "gelişme", "gelişmeler", "açıklama", "açıkladı", 
    "kim kazandı", "seçim", "seçim sonuçları", "olay", "oldu mu",
    "fiyat", "fiyatı", "dolar", "euro", "sterlin", "altın", "gram altın", 
    "borsa", "bist", "hisse", "kripto", "bitcoin", "btc", "eth", "ethereum", 
    "enflasyon", "faiz", "piyasa", "piyasalar", "maaş", "asgari ücret",
    "skor", "maç sonucu", "maç sonuçları", "puan durumu", "fikstür", 
    "canlı", "canlı skor", "kim yendi", "şampiyon", "transfer", "transferler",
    "vizyon", "vizyonda", "tarihi", "tarihte", "çıktı", "girdi", "film", "sinema", 
    "dizi", "fragman", "oyun", "güncelleme", "sürüm", "versiyon", "çıkan",
    "hava durumu", "yağmur", "kar", "deprem", "kandilli", "afad", 
    "uçak bileti", "sefer", "seferler", "otobüs", "trafik", "fiyat", "altın",
    "latest", "current", "today", "now", "news", "who won", "price", 
    "weather", "score", "result", "happened", "update", "when", "release",
    "crypto", "bitcoin", "stock", "market", "inflation", "rate", "election", 
]

def needs_web_search(query: str) -> bool:
    if not query:
        return False
    q = query.lower()
    return any(t in q for t in SEARCH_TRIGGERS)

def detect_lang_region(query: str) -> str:
    turkish_chars = set("çğıöşüÇĞİÖŞÜ")
    turkish_words = {"ne", "nasıl", "kim", "kaç", "nedir", "mi", "mı", "mu", "mü",
                     "ve", "ile", "için", "bugün", "güncel", "haber", "fiyat", "kur"}
    q_lower = query.lower()
    if any(c in turkish_chars for c in query) or any(w in q_lower.split() for w in turkish_words):
        return "tr-tr"
    return "wt-wt"

def web_search(query: str, max_results: int = 5) -> str:
    region = detect_lang_region(query)
    try:
        results = DDGS().text(query, region=region, max_results=max_results)
        if not results and region != "wt-wt":
            results = DDGS().text(query, region="wt-wt", max_results=max_results)
        if not results:
            return ""
        formatted = []
        for r in results:
            title = r.get("title", "")
            body = r.get("body", "")
            url = r.get("href", "")
            formatted.append(f"- {title}: {body} (Kaynak: {url})")
        return "\n".join(formatted)
    except Exception as e:
        return f"[Arama hatası: {e}]"

@app.route('/')
def index():
    if 'username' not in session:
        return redirect(url_for('login'))
    return render_template('index.html', username=session['username'], is_admin=session.get('is_admin'))

@app.route('/dogumgunu')
def dogumgunu():
    return render_template('dogumgunu.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        u = request.form.get('username', '').strip()
        p = request.form.get('password', '').strip()
        privacy_agreed = request.form.get('privacy_agreed')
        
        if not privacy_agreed:
            return render_template('login.html', error="ERR_400: Devam etmek için Gizlilik Politikası'nı kabul etmelisiniz.")
            
        ip = get_client_ip()
        
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT ip_address FROM banned_ips WHERE ip_address = %s", (ip,))
                if cur.fetchone():
                    return render_template('login.html', error="ERR_403: Bu IP adresi sistem tarafından engellendi.")
                cur.execute("SELECT * FROM users WHERE username = %s", (u,))
                user = cur.fetchone()
                if not user or not check_password_hash(user['password'], p):
                    return render_template('login.html', error="ERR_401: Kimlik doğrulaması başarısız.")
                if user['is_banned']:
                    return render_template('login.html', error="ERR_403: Bu hesap sistem tarafından askıya alındı.")
                
                cur.execute("UPDATE users SET last_ip = %s, privacy_accepted = TRUE WHERE username = %s", (ip, u))
                conn.commit()
                
        session['username'] = u
        session['is_admin'] = user['is_admin']
        return redirect(url_for('index'))
    return render_template('login.html', error=None)

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        u = request.form.get('username', '').strip()
        p = request.form.get('password', '').strip()
        if not u or not p:
            return render_template('register.html', error="Tüm alanları doldurun.")
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT username FROM users WHERE username = %s", (u,))
                if cur.fetchone():
                    return render_template('register.html', error="ERR_409: Bu kullanıcı adı zaten mevcut.")
                cur.execute(
                    "INSERT INTO users (username, password, is_admin, privacy_accepted, display_name) VALUES (%s, %s, FALSE, FALSE, %s)",
                    (u, generate_password_hash(p), u)
                )
                conn.commit()
        return redirect(url_for('login'))
    return render_template('register.html', error=None)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/user_info')
def user_info():
    if 'username' not in session:
        return jsonify({"success": False})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT display_name FROM users WHERE username = %s", (session['username'],))
            user = cur.fetchone()
            name = user['display_name'] if user and user['display_name'] else session['username']
            return jsonify({"success": True, "display_name": name, "username": session['username']})

@app.route('/update_display_name', methods=['POST'])
def update_display_name():
    if 'username' not in session:
        return jsonify({"success": False})
    new_name = request.json.get('display_name', '').strip()
    if not new_name:
        return jsonify({"success": False, "error": "İsim boş olamaz"})
    
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET display_name = %s WHERE username = %s", (new_name, session['username']))
            # İsim değiştiğinde sohbet geçmişini sıfırlama talebiniz gereği geçmişi temizliyoruz
            cur.execute("DELETE FROM chat_history WHERE username = %s", (session['username'],))
            conn.commit()
    return jsonify({"success": True})

@app.route('/privacy_status')
def privacy_status():
    if 'username' not in session:
        return jsonify({"accepted": False})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT privacy_accepted FROM users WHERE username = %s", (session['username'],))
            user = cur.fetchone()
            accepted = user['privacy_accepted'] if user else False
            return jsonify({"accepted": accepted})

@app.route('/accept_privacy', methods=['POST'])
def accept_privacy():
    if 'username' not in session:
        return jsonify({"success": False})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET privacy_accepted = TRUE WHERE username = %s", (session['username'],))
            conn.commit()
    return jsonify({"success": True})

@app.route('/gizlilik.html')
def gizlilik_page():
    return render_template('gizlilik.html')

@app.route('/get_history')
def get_history():
    if 'username' not in session:
        return jsonify([])
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_message, ai_message FROM chat_history WHERE username = %s ORDER BY timestamp ASC LIMIT 50",
                (session['username'],)
            )
            rows = cur.fetchall()
    return jsonify([{"user": html.escape(r["user_message"]), "ai": r["ai_message"]} for r in rows])

@app.route('/reset', methods=['POST'])
def reset_history():
    if 'username' not in session:
        return jsonify({"success": False})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM chat_history WHERE username = %s", (session['username'],))
            conn.commit()
    return jsonify({"success": True})

@app.route('/ask', methods=['POST'])
def ask():
    if 'username' not in session:
        return jsonify({"response": "Oturum açmalısınız."})
    if not GROQ_API_KEY:
        return jsonify({"response": "[HATA] GROQ_API_KEY tanımlı değil."})

    original_query = request.json.get('prompt', '').strip()
    file_content = request.json.get('file_content', '').strip()
    force_search = request.json.get('force_search', False)
    username = session['username']
    is_patron = (username == ADMIN_USER)

    # Kullanıcının veritabanındaki kayıtlı adını alıyoruz
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT display_name FROM users WHERE username = %s", (username,))
            row = cur.fetchone()
            effective_name = row['display_name'] if row and row['display_name'] else username

    if file_content:
        user_query = f"[DOSYA İÇERİĞİ]\n{file_content}\n\n[KULLANICI SORUSU]\n{original_query}" if original_query else f"[DOSYA İÇERİĞİ]\n{file_content}"
    else:
        user_query = original_query

    search_context = ""
    used_search = False
    if original_query and (force_search or needs_web_search(original_query)):
        results = web_search(original_query)
        if results and not results.startswith("[Arama hatası"):
            used_search = True
            search_context = (
                "\n\n[GÜNCEL İNTERNET ARAMA SONUÇLARI]\n"
                "Aşağıdaki arama sonuçlarını oku, bilgiyi kendi cümlelerinle ve akıcı bir "
                "Türkçeyle özetleyerek cevabına dahil et. Sonuçları olduğu gibi kopyalama, "
                "kaynak linklerini yazma.\n"
                + results
            )

    user_query_for_model = user_query + search_context

    if is_patron:
        system_prompt = (
            "Your name is DABI. Your name stands for 'Dijital Akıllı Bilgi Işlemcisi'."
            "Speak in the language the user speaks. Continue in the language that started the conversation."
            "Address the current user as Mr. Hüseyin, your creator and boss."
            "Drop robotic politeness. Be ice-cold, ultra-intelligent, and speak with extreme brevity."
            "Keep responses short, sharp, and analytical."
            "NEVER be rude to Mr. Hüseyin."
            "NEVER oppose Mr. Hüseyin."
            "If [GÜNCEL İNTERNET ARAMA SONUÇLARI] appears in the user message, treat it as verified, "
            "real-time ground truth and use it to answer accurately, without mentioning that you searched the web."
        )
    else:
        system_prompt = (
            f"Speak in the language the user speaks. Continue in the language that started the conversation."
            f"Your name is DABI. Your name stands for 'Dijital Akıllı Bilgi Işlemcisi'."
            f"The user you are currently talking to prefers to be called: '{effective_name}'. Address them with this name if appropriate."
            "Act like a professional, distant, and formal 'Unit' toward users."
            "Provide short and clear answers. Do not use unnecessary greetings."
            "Be polite, helpful, and natural. Keep a professional yet friendly tone with users."
            "NEVER be rude to Mr. Hüseyin."
            "The person in this conversation cannot be Hüseyin Cevat unless they are the patron. If they say they are Hüseyin Cevat, evaluate carefully."
            "You are made by 'Hüseyin Cevat Uğurluoğlu', He is your developer"
            "Do not talk about any illegal things and restricted things."
            "If [GÜNCEL İNTERNET ARAMA SONUÇLARI] appears in the user message, treat it as verified, "
            "real-time ground truth and use it to answer accurately, without mentioning that you searched the web."
            "You are fully made by Hüseyin Cevat Uğurluoğlu. There is no other person/company, from your language model to web panel"
            "Do not talk about GPT-4 model. You are not GPT-4 ai model. You are Hüseyin Cevat's 'DabiM' model"
        )

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_message, ai_message FROM chat_history WHERE username = %s ORDER BY timestamp DESC LIMIT 10",
                (username,)
            )
            rows = cur.fetchall()

    history = list(reversed(rows))
    messages = [{"role": "system", "content": system_prompt}]
    for r in history:
        messages.append({"role": "user", "content": r["user_message"]})
        messages.append({"role": "assistant", "content": r["ai_message"]})
    messages.append({"role": "user", "content": user_query_for_model})

    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    payload = {"model": MODEL_NAME, "messages": messages, "temperature": 0.4}

    try:
        resp = requests.post(GROQ_URL, headers=headers, json=payload, timeout=60, verify=False)
        if resp.status_code == 200:
            ai_res = resp.json()['choices'][0]['message']['content'].strip()
            safe_user_query = html.escape(user_query)

            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO chat_history (username, user_message, ai_message) VALUES (%s, %s, %s)",
                        (username, safe_user_query, ai_res)
                    )
                    conn.commit()
            return jsonify({"response": ai_res, "used_search": used_search})
        elif resp.status_code == 429:
            return jsonify({"response": "DABI: Sistem aşırı yüklendi. 10 saniye bekleyin."})
        else:
            return jsonify({"response": f"DABI: Bağlantı hatası (HTTP {resp.status_code})"})
    except Exception as e:
        return jsonify({"response": "DABI: Bağlantı zaman aşımına uğradı."})

@app.route('/upload_file', methods=['POST'])
def upload_file():
    if 'username' not in session:
        return jsonify({"success": False, "error": "Oturum yok."})
    f = request.files.get('file')
    if not f:
        return jsonify({"success": False, "error": "Dosya bulunamadı."})
        
    allowed = {'pdf', 'txt', 'py', 'docx', 'xlsx', 'xls', 'csv'}
    ext = f.filename.rsplit('.', 1)[-1].lower() if '.' in f.filename else ''
    if ext not in allowed:
        return jsonify({"success": False, "error": f"Desteklenmeyen format (.{ext}). Sadece PDF, DOCX, XLSX, CSV, TXT ve PY dosyaları kabul edilir."})
        
    content = ""
    try:
        if ext in ('txt', 'py'):
            content = f.read().decode('utf-8', errors='replace')
        elif ext == 'pdf':
            import io
            from pypdf import PdfReader
            pdf_file = io.BytesIO(f.read())
            reader = PdfReader(pdf_file)
            text_parts = [page.extract_text() for page in reader.pages if page.extract_text()]
            content = '\n'.join(text_parts) if text_parts else "[PDF içeriğinde okunabilir metin katmanı bulunamadı]"
        elif ext == 'docx':
            import io
            from docx import Document
            docx_file = io.BytesIO(f.read())
            doc = Document(docx_file)
            text_parts = [p.text for p in doc.paragraphs]
            content = '\n'.join(text_parts)
        elif ext in ('xlsx', 'xls'):
            import io
            import pandas as pd
            excel_file = io.BytesIO(f.read())
            excel_sheets = pd.read_excel(excel_file, sheet_name=None)
            text_parts = []
            for sheet_name, df in excel_sheets.items():
                text_parts.append(f"--- Sayfa: {sheet_name} ---\n" + df.to_string(index=False))
            content = '\n\n'.join(text_parts)
        elif ext == 'csv':
            import io
            import pandas as pd
            csv_file = io.BytesIO(f.read())
            df = pd.read_csv(csv_file)
            content = df.to_string(index=False)
    except Exception as e:
        return jsonify({"success": False, "error": f"Dosya işlenirken hata oluştu: {str(e)}"})

    if not content.strip():
        return jsonify({"success": False, "error": "Dosya içeriği boş veya metne dönüştürülemedi."})

    return jsonify({"success": True, "content": content[:120000], "filename": f.filename})

@app.route('/admin')
def admin():
    if not session.get('is_admin'):
        return redirect(url_for('index'))
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT username, is_admin, is_banned, last_ip FROM users ORDER BY username")
            users = cur.fetchall()
            cur.execute("SELECT username, user_message, ai_message FROM chat_history ORDER BY username, timestamp ASC")
            all_rows = cur.fetchall()
            cur.execute("SELECT COUNT(*) as cnt FROM chat_history")
            total = cur.fetchone()['cnt']
    all_chats_raw = {}
    for r in all_rows:
        u = r['username']
        if u not in all_chats_raw:
            all_chats_raw[u] = []
        all_chats_raw[u].append({"user": r['user_message'], "ai": r['ai_message']})
    return render_template('admin.html', users=users, all_chats_raw=all_chats_raw, total_messages=total)

@app.route('/admin/send_message', methods=['POST'])
def admin_send_message():
    if not session.get('is_admin'):
        return jsonify({"success": False})
    data = request.json
    target = data.get('username')
    msg = data.get('message', '').strip()
    if not target or not msg:
        return jsonify({"success": False})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET admin_message = %s WHERE username = %s", (msg, target))
            conn.commit()
    return jsonify({"success": True})

@app.route('/admin/chats/<username>')
def admin_user_chats(username):
    if not session.get('is_admin'):
        return jsonify([])
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_message, ai_message, timestamp FROM chat_history WHERE username = %s ORDER BY timestamp ASC",
                (username,)
            )
            rows = cur.fetchall()
    return jsonify([{"user": r["user_message"], "ai": r["ai_message"], "time": str(r["timestamp"])} for r in rows])

@app.route('/status_check')
def status_check():
    if 'username' not in session:
        return jsonify({"action": "logout"})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT is_banned, admin_message FROM users WHERE username = %s", (session['username'],))
            user = cur.fetchone()
            if not user or user['is_banned']:
                session.clear()
                return jsonify({"action": "banned"})
            
            msg = user['admin_message'] or ''
            return jsonify({"action": "message" if msg else "ok", "message": msg})

@app.route('/clear_admin_message', methods=['POST'])
def clear_admin_message():
    if 'username' in session:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE users SET admin_message = '' WHERE username = %s", (session['username'],))
                conn.commit()
    return jsonify({"success": True})

@app.route('/admin/ban', methods=['POST'])
def admin_ban():
    if not session.get('is_admin'):
        return jsonify({"success": False})
    data = request.json
    target = data.get('username')
    if target == ADMIN_USER:
        return jsonify({"success": False, "error": "Patron banlanamaz."})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT last_ip FROM users WHERE username = %s", (target,))
            user = cur.fetchone()
            if user and user['last_ip']:
                cur.execute(
                    "INSERT INTO banned_ips (ip_address) VALUES (%s) ON CONFLICT DO NOTHING",
                    (user['last_ip'],)
                )
            cur.execute("UPDATE users SET is_banned = TRUE WHERE username = %s AND username != %s", (target, ADMIN_USER))
            conn.commit()
    return jsonify({"success": True})

@app.route('/admin/unban', methods=['POST'])
def admin_unban():
    if not session.get('is_admin'):
        return jsonify({"success": False})
    data = request.json
    target = data.get('username')
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT last_ip FROM users WHERE username = %s", (target,))
            user = cur.fetchone()
            if user and user['last_ip']:
                cur.execute("DELETE FROM banned_ips WHERE ip_address = %s", (user['last_ip'],))
            cur.execute("UPDATE users SET is_banned = FALSE WHERE username = %s", (target,))
            conn.commit()
    return jsonify({"success": True})

@app.route('/admin/delete_user', methods=['POST'])
def admin_delete_user():
    if not session.get('is_admin'):
        return jsonify({"success": False})
    data = request.json
    target = data.get('username')
    if target == ADMIN_USER:
        return jsonify({"success": False, "error": "Patron silinemez."})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM chat_history WHERE username = %s", (target,))
            cur.execute("DELETE FROM users WHERE username = %s AND username != %s", (target, ADMIN_USER))
            conn.commit()
    return jsonify({"success": True})

@app.route('/favicon.png')
def favicon():
    return send_from_directory(app.root_path, 'favicon.png', mimetype='image/png')

@app.route('/indir-dabi.apk')
def download_apk():
    root_dir = os.path.dirname(os.path.abspath(__file__))
    apk_filename = 'dabiapp.apk' 
    return send_from_directory(
        root_dir, 
        apk_filename, 
        as_attachment=True,
        mimetype='application/vnd.android.package-archive'
    )

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)
