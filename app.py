# -*- coding: utf-8 -*-
"""
秋招投递助手 - 本地 Web 应用
数据存储: ./data/data.db
启动: python app.py
"""

import sqlite3
import os
import re
import json
import io
import gzip
import hashlib
import secrets
from functools import wraps
from datetime import datetime
from flask import Flask, g, jsonify, request, render_template, send_file, session, redirect
from urllib.parse import urlparse
from resume_ai import ResumeModelError, call_deepseek, prepare_resume_request, resolve_role, split_model_output
from resume_facts import restore_resume, review_resume, verify_fact_anchors
from resume_metrics import ACTIONS, init_resume_metrics, record_action, record_generation, summarize
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user

# ===== 配置 =====
BASE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
DB_PATH = os.path.join(BASE_DIR, 'data.db')

app = Flask(__name__)
app.config['JSON_AS_ASCII'] = False
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB 上传限制
app.secret_key = os.environ.get('SECRET_KEY', hashlib.sha256(secrets.token_bytes(32)).hexdigest()[:32])

# ===== Flask-Login 配置 =====
login_manager = LoginManager()
login_manager.init_app(app)


class User(UserMixin):
    def __init__(self, user_id, username):
        self.id = user_id
        self.username = username


@login_manager.user_loader
def load_user(user_id):
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT id, username FROM users WHERE id=?", (int(user_id),)).fetchone()
    db.close()
    return User(row['id'], row['username']) if row else None


@login_manager.unauthorized_handler
def unauthorized():
    if request.path.startswith('/api/'):
        return jsonify({'error': 'unauthorized'}), 401
    return render_template('index.html', resume=RESUME, sidebar_name=SIDEBAR_NAME,
                           sidebar_subtitle=SIDEBAR_SUBTITLE, login_mode=True)


def _hash_pw(password):
    return hashlib.sha256(password.encode()).hexdigest()


# ===== 全局 admin（兼容旧 HTTP Basic Auth） =====
APP_USER = os.environ.get('APP_USER', '')
APP_PASSWORD = os.environ.get('APP_PASSWORD', '')

@app.before_request
def _check_basic_auth():
    """部署端点 + admin basic auth 兜底 + API 登录拦截"""
    if request.path.startswith('/api/deploy/'):
        return None
    if current_user.is_authenticated:
        return None
    # 先尝试 Basic Auth 登录（对所有路径生效，含 /api/auth/status 等）
    if APP_USER and APP_PASSWORD:
        auth = request.authorization
        if auth and auth.username == APP_USER and auth.password == APP_PASSWORD:
            db = sqlite3.connect(DB_PATH)
            db.row_factory = sqlite3.Row
            admin = db.execute("SELECT id, username FROM users WHERE username=?",
                               (APP_USER,)).fetchone()
            db.close()
            if admin:
                login_user(User(admin['id'], admin['username']))
    if request.path.startswith('/static/'):
        return None
    if request.path.startswith('/api/extension/'):
        return None  # 扩展下载为公开资源，免登录
    if request.path.startswith('/api/auth/'):
        return None  # register/login/logout/status 放行
    # 未认证访问业务 API → 401
    if request.path.startswith('/api/') and not current_user.is_authenticated:
        return jsonify({'error': 'unauthorized'}), 401
    return None


def _ensure_admin():
    if APP_USER and APP_PASSWORD:
        db = sqlite3.connect(DB_PATH)
        if not db.execute("SELECT id FROM users WHERE username=?",
                          (APP_USER,)).fetchone():
            db.execute("INSERT INTO users (username, password_hash) VALUES (?,?)",
                       (APP_USER, _hash_pw(APP_PASSWORD)))
        db.commit()
        db.close()

# 自动加载 .env
_ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
if os.path.exists(_ENV_PATH):
    with open(_ENV_PATH) as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith('#') and '=' in _line:
                _k, _v = _line.split('=', 1)
                if _k.strip() not in os.environ:
                    os.environ[_k.strip()] = _v.strip().strip('"').strip("'")

# .env 加载后重读（APP_USER/APP_PASSWORD 定义在 .env 加载之前，必须刷新）
APP_USER = os.environ.get('APP_USER', '')
APP_PASSWORD = os.environ.get('APP_PASSWORD', '')

# ===== 简历关键信息 =====
try:
    from config_local import RESUME as _resume, SIDEBAR_NAME as _sname, SIDEBAR_SUBTITLE as _ssub
except ImportError:
    from config import RESUME as _resume, SIDEBAR_NAME as _sname, SIDEBAR_SUBTITLE as _ssub

RESUME = json.loads(os.environ.get('RESUME_JSON', 'null')) or _resume
SIDEBAR_NAME = os.environ.get('SIDEBAR_NAME') or _sname
SIDEBAR_SUBTITLE = os.environ.get('SIDEBAR_SUBTITLE') or _ssub

# ===== AI 配置 =====
AI_CONFIG = {
    'api_key': os.environ.get('DEEPSEEK_API_KEY', ''),
    'base_url': os.environ.get('DEEPSEEK_BASE_URL', ''),
    'model': os.environ.get('DEEPSEEK_MODEL', ''),
}
if not AI_CONFIG['api_key']:
    try:
        from config_local import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
        AI_CONFIG = {'api_key': DEEPSEEK_API_KEY, 'base_url': DEEPSEEK_BASE_URL, 'model': DEEPSEEK_MODEL}
    except ImportError:
        pass

# ===== 简历全文文件 =====
RESUME_MD_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'resume.md')

# ===== DeepSeek 调用 =====
def _call_deepseek(messages, max_tokens=4000, temperature=0.4):
    return call_deepseek(AI_CONFIG, messages, max_tokens=max_tokens, temperature=temperature)


def _run_resume_ai(workflow, original, *, jd='', current='', feedback=''):
    db = get_db()
    row = db.execute('SELECT target_role FROM users WHERE id=?', (current_user.id,)).fetchone()
    target_role = row['target_role'] if row else ''
    role_profile = resolve_role(target_role)
    messages, replacements = prepare_resume_request(
        workflow, original, target_role=target_role, jd=jd, current=current,
        feedback=feedback, name=(RESUME or {}).get('name', '') or '')
    try:
        result = _call_deepseek(messages)
    except ResumeModelError as error:
        record_generation(db, user_id=current_user.id, workflow=workflow, role=role_profile, usage=error.usage)
        return jsonify({'error': str(error), 'usage': error.usage}), error.status
    resume_part, summary = split_model_output(result.content)
    draft = restore_resume(resume_part, replacements).replace('\r\n', '\n').replace('\r', '\n')
    review = review_resume(original, draft)
    eval_id = record_generation(db, user_id=current_user.id, workflow=workflow, role=role_profile,
                                usage=result.usage, gate_level=review['fact_check']['gate_level'])
    return jsonify({'ok': True, 'resume': draft, 'summary': summary, 'usage': result.usage,
                    'role_profile': role_profile, 'eval_id': eval_id, **review})


@app.route('/api/resume/metrics', methods=['GET'])
@login_required
def api_resume_metrics():
    return jsonify({'workflows': summarize(get_db(), current_user.id)})


@app.route('/api/resume/action', methods=['POST'])
@login_required
def api_resume_action():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': '采纳事件参数无效'}), 400
    eval_id, action = data.get('eval_id'), data.get('action')
    if not isinstance(eval_id, str) or not 1 <= len(eval_id) <= 100 or not isinstance(action, str) or action not in ACTIONS:
        return jsonify({'error': '采纳事件参数无效'}), 400
    if not record_action(get_db(), current_user.id, eval_id, action):
        return jsonify({'error': '这份改稿不支持该操作'}), 409
    return jsonify({'ok': True})


@app.route('/api/resume/review', methods=['POST'])
def api_resume_review():
    """Recheck a mixed draft before the editor is updated. Never calls an external model."""
    data = request.get_json()
    original, draft, confirmed = (data.get(k) for k in ('original', 'draft', 'confirmed'))
    if not all(isinstance(value, str) and len(value) <= 32000 for value in (original, draft, confirmed)):
        return jsonify({'error': '简历核验参数无效或过长'}), 400
    if not original.strip() or not draft.strip():
        return jsonify({'error': '原文和采纳后的简历均不能为空'}), 400
    check = verify_fact_anchors(original, draft)
    verified = verify_fact_anchors(original, confirmed)
    hard_keys = ('added_numbers', 'altered_dates', 'unresolved_placeholders')
    confirmed_only = not check['unresolved_placeholders'] and all(check[k] == verified[k] for k in hard_keys)
    return jsonify({'fact_check': check, 'may_apply': not check['block_apply_all'] or confirmed_only})


# ===== API: 简历全文读写 =====
@app.route('/api/resume', methods=['GET'])
def api_resume_get():
    if os.path.exists(RESUME_MD_PATH):
        with open(RESUME_MD_PATH, 'r', encoding='utf-8') as f:
            return jsonify({'text': f.read()})
    return jsonify({'text': ''})


@app.route('/api/resume', methods=['POST'])
def api_resume_save():
    data = request.get_json()
    text = data.get('text', '')
    os.makedirs(os.path.dirname(RESUME_MD_PATH), exist_ok=True)
    with open(RESUME_MD_PATH, 'w', encoding='utf-8') as f:
        f.write(text)
    return jsonify({'ok': True, 'length': len(text)})


# ===== API: 通用简历优化 =====
@app.route('/api/resume/optimize', methods=['POST'])
def api_resume_optimize():
    data = request.get_json()
    resume_text = data.get('text', '').replace('\r\n', '\n').replace('\r', '\n').strip()
    if not resume_text:
        return jsonify({'error': '简历内容为空，请先填写或粘贴简历'}), 400
    if len(resume_text) > 12000:
        return jsonify({'error': '简历超过 12000 字，请缩短后再试'}), 400

    return _run_resume_ai('optimize', resume_text)


# ===== 简历 Markdown → Word 转换 =====
def _md_to_docx(md_text, output_stream):
    """轻量 Markdown → docx（支持 # 标题、**加粗**、- /· 列表、段落）"""
    from docx import Document
    from docx.shared import Pt
    from docx.oxml.ns import qn

    doc = Document()
    # 中文字体设置（微软雅黑）
    style = doc.styles['Normal']
    style.font.name = 'Microsoft YaHei'
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')

    for line in md_text.split('\n'):
        line = line.strip()
        if not line:
            continue
        if line.startswith('### '):
            doc.add_heading(line[4:], level=3)
        elif line.startswith('## '):
            doc.add_heading(line[3:], level=2)
        elif line.startswith('# '):
            doc.add_heading(line[2:], level=1)
        elif line.startswith('|'):
            continue  # 表格跳过（简历场景极少用）
        elif line.startswith('- ') or line.startswith('· '):
            p = doc.add_paragraph(style='List Bullet')
            _add_bold_runs(p, line[2:])
        else:
            p = doc.add_paragraph()
            _add_bold_runs(p, line)
    doc.save(output_stream)


def _add_bold_runs(paragraph, text):
    """按 **加粗** 标记拆分添加 run"""
    parts = text.split('**')
    for i, part in enumerate(parts):
        if not part:
            continue
        run = paragraph.add_run(part)
        if i % 2 == 1:
            run.bold = True


# ===== API: 简历上传（pdf/docx/md/txt → Markdown 文本） =====
@app.route('/api/resume/upload', methods=['POST'])
def api_resume_upload():
    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify({'error': '未收到文件'}), 400
    filename = f.filename
    content = f.read()
    lower = filename.lower()

    try:
        if lower.endswith('.md') or lower.endswith('.txt') or lower.endswith('.markdown'):
            text = content.decode('utf-8', errors='replace')
        elif lower.endswith('.docx'):
            import io as _io
            from docx import Document
            doc = Document(_io.BytesIO(content))
            text = '\n'.join(p.text for p in doc.paragraphs if p.text.strip())
        elif lower.endswith('.pdf'):
            import io as _io
            import pdfplumber
            with pdfplumber.open(_io.BytesIO(content)) as pdf:
                text = '\n'.join((pg.extract_text() or '') for pg in pdf.pages)
        else:
            return jsonify({'error': f'不支持的格式：{f.filename}（支持 pdf/docx/md/txt）'}), 400
    except Exception as e:
        return jsonify({'error': f'文件解析失败: {e}'}), 500

    if not text.strip():
        return jsonify({'error': '未能从文件中提取到文本内容（PDF 可能是扫描件）'}), 400
    return jsonify({'ok': True, 'text': text, 'filename': filename, 'length': len(text)})


# ===== API: 简历导出 Word =====
@app.route('/api/resume/export', methods=['POST'])
def api_resume_export():
    data = request.get_json()
    text = data.get('text', '').strip()
    if not text:
        return jsonify({'error': '简历内容为空'}), 400

    buf = io.BytesIO()
    try:
        _md_to_docx(text, buf)
    except Exception as e:
        return jsonify({'error': f'导出失败: {e}'}), 500
    buf.seek(0)
    name = (RESUME or {}).get('name', '简历')
    return send_file(buf, as_attachment=True,
                     download_name=f'{name}-简历.docx',
                     mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document')


# ===== API: 按 JD 定向优化 =====
@app.route('/api/resume/optimize-jd', methods=['POST'])
def api_resume_optimize_jd():
    data = request.get_json()
    resume_text = data.get('text', '').replace('\r\n', '\n').replace('\r', '\n').strip()
    jd_text = data.get('jd', '').strip()
    if not resume_text:
        return jsonify({'error': '简历内容为空，请先填写或粘贴简历'}), 400
    if not jd_text:
        return jsonify({'error': '请粘贴岗位 JD 内容'}), 400
    if len(resume_text) > 12000:
        return jsonify({'error': '简历超过 12000 字，请缩短后再试'}), 400
    if len(jd_text) > 6000:
        jd_text = jd_text[:6000]

    return _run_resume_ai('optimize_jd', resume_text, jd=jd_text)


# ===== API: 根据反馈修改 =====
@app.route('/api/resume/refine', methods=['POST'])
def api_resume_refine():
    data = request.get_json()
    original = data.get('original_text', '').replace('\r\n', '\n').replace('\r', '\n').strip()
    current = data.get('current_resume', '').strip()
    feedback = data.get('feedback', '').strip()
    if not original:
        return jsonify({'error': '缺少原始简历'}), 400
    if not current:
        return jsonify({'error': '缺少当前修改稿'}), 400
    if not feedback:
        return jsonify({'error': '请填写修改意见'}), 400
    if len(feedback) > 3000:
        return jsonify({'error': '修改意见超过 3000 字，请缩短后再试'}), 400
    if len(original) > 12000 or len(current) > 12000:
        return jsonify({'error': '简历超过 12000 字，请缩短后再试'}), 400

    return _run_resume_ai('refine', original, current=current, feedback=feedback)


# ===== 浏览器扩展下载 =====
EXT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'ext')


def _extension_token_user(db):
    auth = request.headers.get('Authorization', '')
    if not auth.startswith('Bearer '):
        return None
    token = auth[7:].strip()
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    return db.execute(
        "SELECT user_id FROM extension_tokens WHERE token_hash=?", (token_hash,)
    ).fetchone()


@app.after_request
def _extension_cors(resp):
    if request.path == '/api/extension/jobs':
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Headers'] = 'Authorization, Content-Type'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
    return resp


@app.route('/api/extension/jobs', methods=['POST', 'OPTIONS'])
def api_extension_job():
    if request.method == 'OPTIONS':
        return '', 204

    db = get_db()
    owner = _extension_token_user(db)
    if not owner:
        return jsonify({'error': '扩展 Token 无效，请在秋招助手中重新生成'}), 401

    raw_data = request.get_json(silent=True) or {}
    data = _normalize_job_payload(raw_data)
    if not data['company'] or not data['position']:
        return jsonify({'error': '缺少公司或岗位名称'}), 400

    url = data['jd_url'].split('#', 1)[0].rstrip('/')
    duplicate = db.execute(
        "SELECT id FROM jobs WHERE user_id=? AND ((jd_url!='' AND jd_url=?) OR (company=? AND position=?)) LIMIT 1",
        (owner['user_id'], url, data['company'], data['position'])
    ).fetchone()
    if duplicate:
        return jsonify({'ok': True, 'id': duplicate['id'], 'already': True,
                        'info': '该岗位已在职位追踪中'})

    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    apply_date = data['apply_date'] or datetime.now().strftime('%Y-%m-%d')
    db.execute('''INSERT INTO jobs
        (user_id, company, position, jd_url, channel, apply_date, status,
         match_level, city, salary, notes, interview_date, created_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (owner['user_id'], data['company'], data['position'], url,
         '浏览器扩展', apply_date, raw_data.get('status') or '已投递', data['match_level'],
         data['city'], data['salary'], data['notes'], data['interview_date'], now, now))
    db.commit()
    job_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    return jsonify({'ok': True, 'id': job_id, 'already': False,
                    'info': '已加入职位追踪'})


@app.route('/api/extension/download')
def api_extension_download():
    """打包扩展为 zip 下载"""
    import zipfile as _zip

    buf = io.BytesIO()
    with _zip.ZipFile(buf, 'w', _zip.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(EXT_DIR):
            for f in files:
                full = os.path.join(root, f)
                arcname = os.path.relpath(full, EXT_DIR)
                zf.write(full, f'boss-extension/{arcname}')
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name='BOSS直聘岗位助手-v1.2.0.zip',
                     mimetype='application/zip')


# ===== 数据库 =====
def get_db():
    if 'db' not in g:
        os.makedirs(BASE_DIR, exist_ok=True)
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        _init_if_empty(g.db)
    return g.db


def _init_if_empty(db):
    """延迟建表：首次连接时创建"""
    for tbl in ['jobs', 'users']:
        try:
            db.execute(f"SELECT COUNT(*) FROM {tbl}")
        except sqlite3.OperationalError:
            init_db(db)
            break
    init_resume_metrics(db)
    if APP_USER and APP_PASSWORD:
        try:
            if not db.execute("SELECT id FROM users WHERE username=?", (APP_USER,)).fetchone():
                db.execute("INSERT INTO users (username, password_hash) VALUES (?,?)",
                           (APP_USER, _hash_pw(APP_PASSWORD)))
                db.commit()
        except:
            pass


@app.teardown_appcontext
def close_db(e):
    db = g.pop('db', None)
    if db:
        db.close()


@app.after_request
def _gzip_response(resp):
    """文本类响应 gzip 压缩（静态 CSS/JS/HTML，显著提速弱网加载）"""
    try:
        if resp.status_code >= 300:
            return resp
        if getattr(resp, 'direct_passthrough', False):
            resp.direct_passthrough = False  # 静态文件流式响应改为缓冲以便压缩
        ctype = (resp.headers.get('Content-Type') or '').split(';')[0].lower()
        if ctype not in ('text/html', 'text/css', 'text/plain', 'text/javascript',
                         'application/javascript', 'application/json', 'image/svg+xml'):
            return resp
        # HTML 永不缓存（避免改版后浏览器拿到旧页面导致白屏/样式错乱）
        if ctype == 'text/html':
            resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate'
            resp.headers['Pragma'] = 'no-cache'
        if len(resp.data) < 256:
            return resp
        if 'gzip' not in (request.headers.get('Accept-Encoding') or ''):
            return resp
        resp.data = gzip.compress(resp.data, 6)
        resp.headers['Content-Encoding'] = 'gzip'
        resp.headers['Content-Length'] = str(len(resp.data))
        resp.headers['Vary'] = 'Accept-Encoding'
    except Exception:
        pass
    return resp


def init_db(db=None):
    if db is None:
        os.makedirs(BASE_DIR, exist_ok=True)
        db = sqlite3.connect(DB_PATH)
    db.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        grade TEXT DEFAULT '',
        job_type TEXT DEFAULT '',
        target_role TEXT DEFAULT '',
        major TEXT DEFAULT '',
        created_at TEXT DEFAULT (datetime('now','localtime'))
    )''')
    db.execute('''CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        company TEXT NOT NULL,
        position TEXT NOT NULL,
        jd_url TEXT,
        channel TEXT DEFAULT '官网校招',
        apply_date TEXT,
        status TEXT DEFAULT '待投递',
        match_level TEXT,
        city TEXT,
        salary TEXT DEFAULT '未披露',
        notes TEXT,
        jd_raw TEXT,
        match_analysis TEXT,
        interview_date TEXT,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        updated_at TEXT DEFAULT (datetime('now','localtime'))
    )''')

    # Migration: add ownership column for existing databases.
    cols = [r[1] for r in db.execute("PRAGMA table_info(jobs)").fetchall()]
    if 'user_id' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN user_id INTEGER")
        first_user = db.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
        if first_user:
            db.execute("UPDATE jobs SET user_id=? WHERE user_id IS NULL", (first_user[0],))
    if 'interview_date' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN interview_date TEXT")
        db.commit()

    # Status change timeline table
    db.execute('''CREATE TABLE IF NOT EXISTS status_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id INTEGER NOT NULL,
        old_status TEXT,
        new_status TEXT NOT NULL,
        changed_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
    )''')

    db.execute('''CREATE TABLE IF NOT EXISTS extension_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE NOT NULL,
        token_hash TEXT UNIQUE NOT NULL,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )''')

    # 聚合岗位表（公司官网/校招汇总源）
    db.execute('''CREATE TABLE IF NOT EXISTS aggregated_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        company TEXT NOT NULL,
        category TEXT,
        batch TEXT,
        url TEXT,
        status_text TEXT,
        update_date TEXT,
        source TEXT DEFAULT 'Campus2027',
        directions TEXT,
        city TEXT,
        favorite INTEGER DEFAULT 0,
        imported_job_id INTEGER,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        UNIQUE(company, batch, source)
    )''')
    # Migration: add new columns if missing
    cols = [r[1] for r in db.execute("PRAGMA table_info(aggregated_jobs)").fetchall()]
    if 'directions' not in cols:
        db.execute("ALTER TABLE aggregated_jobs ADD COLUMN directions TEXT")
    if 'city' not in cols:
        db.execute("ALTER TABLE aggregated_jobs ADD COLUMN city TEXT")
    if 'favorite' not in cols:
        db.execute("ALTER TABLE aggregated_jobs ADD COLUMN favorite INTEGER DEFAULT 0")
    # 用户画像字段升级
    for col in ['grade','job_type','target_role','major']:
        try:
            db.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT DEFAULT ''")
        except sqlite3.OperationalError:
            pass
    db.commit()


def _job_row_to_dict(row):
    """把 jobs 行转成前端兼容的字典。"""
    if not row:
        return None
    data = dict(row)
    data.setdefault('url', data.get('jd_url', ''))
    data.setdefault('note', data.get('notes', ''))
    data.setdefault('batch', data.get('channel', ''))
    data.setdefault('match', data.get('match_level', ''))
    return data


def _normalize_job_payload(data, partial=False):
    """兼容新旧前端字段名；partial 更新时不为缺省字段填默认值。"""
    payload = dict(data or {})
    aliases = {
        'jd_url': 'url',
        'channel': 'batch',
        'notes': 'note',
        'match_level': 'match',
    }
    for field, alias in aliases.items():
        if field not in payload and alias in payload:
            payload[field] = payload[alias]

    text_fields = ['company', 'position', 'jd_url', 'channel', 'apply_date',
                   'status', 'match_level', 'city', 'salary', 'notes',
                   'interview_date']
    for field in text_fields:
        if field in payload and payload[field] is not None:
            payload[field] = str(payload[field]).strip()

    if not partial:
        defaults = {
            'jd_url': '', 'channel': '官网校招', 'notes': '', 'match_level': '',
            'company': '', 'position': '', 'city': '', 'salary': '未披露',
            'status': '待投递', 'apply_date': '', 'interview_date': '',
        }
        for field, default in defaults.items():
            if payload.get(field) is None:
                payload[field] = default
    return payload


def _dashboard_stats():
    """统计仪表盘卡片与日历事件。"""
    db = get_db()
    rows = db.execute("SELECT company, position, status, interview_date FROM jobs WHERE user_id=?", (current_user.id,)).fetchall()
    status_count = {s: 0 for s in [
        '待投递', '已投递', '已测评', '待笔试', '待面试', '面试中', '已结束',
        '初筛中', '笔试', '一面', '二面', '终面', 'Offer', '已拒', '挂'
    ]}
    for r in rows:
        status = r['status'] or ''
        if status in status_count:
            status_count[status] += 1

    interview_count = sum(status_count[s] for s in ['一面', '二面', '终面', '待面试', '面试中'])
    upcoming_count = sum(status_count[s] for s in [
        '已投递', '已测评', '待笔试', '待面试', '初筛中', '笔试'
    ])
    events = [
        {
            'date': r['interview_date'],
            'title': f"{r['company']} · {r['position']}",
            'status': r['status'] or '',
        }
        for r in rows if r['interview_date']
    ]
    return status_count, interview_count, upcoming_count, events


# ===== 岗位方向推断（按公司行业 + 白名单） =====
DIRECTION_RULES = {
    '互联网 && AI': '运营/产品/市场/研发',
    '外企': '运营/市场/销售/研发',
    '外企（中国分部）': '运营/市场/销售/研发',
    '游戏公司': '运营/产品/市场/研发/美术',
    '车企&&通信&&IC': '硬件/IC/软件/销售',
    '机厂&&通信&&车厂&&IC': '硬件/IC/软件/销售',
    '银行&&保险&&金融&&地产&&国企': '市场/管培/运营/科技',
    '安全公司&&软件公司&&云服务': '研发/销售/运营',
}

# 运营岗位密集的知名公司（方向修正 + 高亮标记）
OPERATION_FRIENDLY = {
    '字节跳动', '腾讯', '阿里巴巴', '美团', '小红书', '拼多多', '京东', '哔哩哔哩',
    '快手', '百度', '网易', '携程', '滴滴', 'SHEIN', 'Shopee', 'Lazada',
    '蚂蚁集团', '得物', '唯品会', '新浪微博', '新浪/微博', '搜狐', '饿了么',
}


def _infer_directions(company, category):
    """按公司行业类别推断校招岗位方向"""
    if company in OPERATION_FRIENDLY:
        return '运营/产品/市场/电商'
    for key, dirs in DIRECTION_RULES.items():
        if category and key in category:
            return dirs
    return '综合'


# ===== 公司城市映射（总部 + 主要分部，OfferFree 词典思路） =====
# 格式：公司 → [总部城市, 分部城市1, 分部城市2, ...]
CITY_DIVISIONS = {
    '字节跳动': ['北京', '上海', '深圳', '杭州', '成都', '厦门'],
    '腾讯': ['深圳', '北京', '上海', '成都', '广州', '西安'],
    '阿里巴巴': ['杭州', '北京', '上海', '深圳'],
    '蚂蚁集团': ['杭州', '上海', '北京'],
    '美团': ['北京', '上海', '成都', '深圳'],
    '拼多多': ['上海'],
    '京东': ['北京', '上海', '深圳', '成都', '武汉'],
    '快手': ['北京', '杭州'],
    '小红书': ['上海', '北京'],
    '哔哩哔哩': ['上海'],
    '网易': ['杭州', '广州', '上海'],
    '网易游戏': ['广州', '杭州'],
    '百度': ['北京', '上海', '深圳'],
    '华为': ['深圳', '西安', '成都', '武汉', '上海', '北京', '杭州', '南京'],
    '小米': ['北京', '武汉', '南京', '深圳'],
    '滴滴': ['北京'],
    '360': ['北京'],
    'vivo': ['东莞', '深圳', '上海', '杭州'],
    'oppo': ['东莞', '深圳', '上海'],
    '大疆': ['深圳'],
    '米哈游': ['上海'],
    '莉莉丝': ['上海'],
    '鹰角网络': ['上海'],
    '蔚来': ['上海', '合肥'],
    '理想': ['北京'],
    '小鹏': ['广州'],
    '比亚迪': ['深圳', '西安', '长沙'],
    '吉利': ['杭州'],
    '携程': ['上海'],
    '得物': ['上海'],
    '唯品会': ['广州'],
    'SHEIN': ['广州', '深圳', '南京'],
    '顺丰': ['深圳'],
    '招商银行': ['深圳'],
    '平安': ['深圳'],
    '广发证券': ['广州'],
    '广发银行': ['广州'],
    '三七互娱': ['广州'],
    '多益网络': ['广州'],
    '虎牙': ['广州'],
    '宝洁': ['广州'],
    '美图': ['厦门'],
    '4399': ['厦门'],
    '网龙': ['福州', '厦门'],
    '吉比特': ['厦门'],
    '科大讯飞': ['合肥'],
    '海康威视': ['杭州'],
    '大华': ['杭州'],
    '中兴通讯': ['深圳', '西安', '南京'],
    '中兴': ['深圳', '西安', '南京'],
    '荣耀': ['深圳'],
    'TCL': ['深圳', '惠州'],
    '传音': ['深圳'],
    '深信服': ['深圳'],
    '迈瑞': ['深圳'],
    '金蝶': ['深圳'],
    '货拉拉': ['深圳'],
    '联想': ['北京'],
    '新东方': ['北京'],
    '好未来': ['北京'],
    '爱奇艺': ['北京'],
    '知乎': ['北京'],
    '脉脉': ['北京'],
    '贝壳': ['北京'],
    '用友': ['北京'],
    '金山': ['北京', '珠海'],
    '搜狐': ['北京'],
    '新浪': ['北京'],
    '新浪微博': ['北京'],
    '新浪/微博': ['北京'],
    '猿辅导': ['北京'],
    'BOSS直聘': ['北京'],
    'Boss直聘': ['北京'],
    '去哪儿': ['北京'],
    '航天智能院': ['北京'],
    '航天': ['北京'],
    '中移在线': ['北京'],
    '中国移动': ['北京'],
    '菜鸟': ['杭州'],
    '盒马': ['杭州', '上海'],
    '钉钉': ['杭州'],
    '恒生电子': ['杭州'],
    '有赞': ['杭州'],
    '同花顺': ['杭州'],
    '微店': ['杭州'],
    '贝贝集团': ['杭州'],
    '数梦工场': ['杭州'],
    '阅文': ['上海'],
    '喜马拉雅': ['上海'],
    '上汽': ['上海'],
    '浦发银行': ['上海'],
    '交通银行': ['上海'],
    '东方财富': ['上海'],
    '众安保险': ['上海'],
    '复星': ['上海'],
    '达达': ['上海'],
    '途虎养车': ['上海'],
    '汇川技术': ['深圳', '苏州'],
    '南芯科技': ['上海'],
    '虹软': ['杭州'],
    '虹软科技': ['杭州'],
    '矽力杰': ['杭州', '上海'],
    '联发科技': ['上海', '深圳'],
    '斗鱼': ['武汉'],
    '芒果TV': ['长沙'],
    '兴盛优选': ['长沙'],
    '微软': ['北京', '上海', '苏州'],
    '微软苏州': ['苏州'],
    '华为苏州': ['苏州'],
    '华为西安': ['西安'],
    '华为武汉': ['武汉'],
    '中兴西安': ['西安'],
    '小米武汉': ['武汉'],
    'Shopee': ['深圳', '上海'],
    'Lazada': ['深圳', '杭州'],
    '饿了么': ['上海'],
}


def _infer_city(company):
    """公司名 → 城市列表（总部+分部），返回 "北京/上海/成都" 格式"""
    if company in CITY_DIVISIONS:
        return '/'.join(CITY_DIVISIONS[company])
    for key, cities in CITY_DIVISIONS.items():
        if key in company or company in key:
            return '/'.join(cities)
    return ''


# ===== 聚合岗位：解析 GitHub 校招汇总 Markdown =====
# 原始源（可能被墙），服务器自动用镜像
AGG_SOURCES = {
    'Campus2027': 'https://raw.githubusercontent.com/namewyf/Campus2027/main/README.md',
}
# 中国服务器用镜像，本地开发直连
AGG_MIRRORS = [
    'https://raw.kgithub.com/namewyf/Campus2027/main/README.md',
    'https://ghproxy.com/https://raw.githubusercontent.com/namewyf/Campus2027/main/README.md',
]

_MD_LINK_RE = re.compile(r'\[([^\]]+)\]\((https?://[^\)]+)\)')


def _parse_campus_md(md_text):
    """解析 Campus20xx 汇总 markdown：批次(校招提前批/校招正式批/实习) + 行业类别 + 公司行"""
    import html as _html
    items = []
    batch = ''
    category = ''
    for line in md_text.split('\n'):
        line = line.strip()
        if line.startswith('## '):
            title = line.lstrip('#').strip()
            if '提前批' in title:
                batch = '校招提前批'
            elif '正式批' in title:
                batch = '校招正式批'
            elif '实习' in title:
                batch = '实习'
            # 二级标题如 "## 校招篇" 清空类别，避免串行
            if title in ('校招篇', '实习篇'):
                category = ''
        elif line.startswith('### '):
            category = line.lstrip('#').strip()
        elif line.startswith('|') and '[' in line:
            cols = [c.strip() for c in line.strip('|').split('|')]
            if len(cols) < 3 or '---' in cols[1] or '公司' in cols[0]:
                continue
            company = cols[0]
            m = _MD_LINK_RE.search(cols[1])
            if not m or not company or not batch:
                continue
            status_text = _html.unescape(m.group(1))
            url = m.group(2)
            update_date = cols[2] if len(cols) > 2 else ''
            items.append({
                'company': _html.unescape(company),
                'category': category,
                'batch': batch,
                'url': url,
                'status_text': status_text,
                'update_date': update_date,
            })
    return items


# ===== API: 聚合岗位 - 刷新（从数据源拉取并入库） =====
def _fetch_with_retry(url, tries=3):
    """带重试的拉取（GitHub 国内访问偶发断连）"""
    import requests
    import time as _time
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, timeout=20, headers={'User-Agent': 'qiuzhao-tracker/1.0'})
            if r.ok:
                return r.text
            last = Exception(f'HTTP {r.status_code}')
        except Exception as e:
            last = e
        _time.sleep(1.5 * (i + 1))
    raise last


@app.route('/api/aggregate/refresh', methods=['POST'])
def api_aggregate_refresh():
    db = get_db()
    added, updated = 0, 0
    sources = list(AGG_SOURCES.items())
    if DEPLOY_TOKEN:  # 服务器环境 → 优先镜像
        for m in AGG_MIRRORS:
            sources.append(('Campus2027_mirror', m))
    for source_name, url in sources:
        try:
            items = _parse_campus_md(_fetch_with_retry(url))
            break  # 成功就跳出
        except Exception as e:
            last_err = str(e)
            continue
    else:
        return jsonify({'error': f'所有数据源均失败: {last_err}'}), 500

    for it in items:
        it['directions'] = _infer_directions(it['company'], it['category'])
        it['city'] = _infer_city(it['company'])
        cur = db.execute(
            "SELECT id, url, status_text, update_date, category FROM aggregated_jobs WHERE company=? AND batch=? AND source=?",
            (it['company'], it['batch'], source_name)
        ).fetchone()
        if cur:
            if (cur['url'] != it['url'] or cur['status_text'] != it['status_text']
                    or cur['update_date'] != it['update_date'] or cur['category'] != it['category']):
                db.execute("UPDATE aggregated_jobs SET url=?, status_text=?, update_date=?, category=?, directions=?, city=? WHERE id=?",
                           (it['url'], it['status_text'], it['update_date'], it['category'], it['directions'], it['city'], cur['id']))
                updated += 1
            else:
                db.execute("UPDATE aggregated_jobs SET directions=?, city=? WHERE id=?", (it['directions'], it['city'], cur['id']))
        else:
            db.execute(
                "INSERT INTO aggregated_jobs (company, category, batch, url, status_text, update_date, source, directions, city) VALUES (?,?,?,?,?,?,?,?,?)",
                (it['company'], it['category'], it['batch'], it['url'], it['status_text'], it['update_date'], source_name, it['directions'], it['city']))
            added += 1
    db.commit()
    total = db.execute("SELECT COUNT(*) FROM aggregated_jobs").fetchone()[0]
    return jsonify({
        'ok': True,
        'added': added,
        'updated': updated,
        'total': total,
        'info': f'刷新完成：新增 {added} 条，更新 {updated} 条，共 {total} 条',
    })


# ===== API: 聚合岗位 - 列表 =====
@app.route('/api/aggregate/jobs')
def api_aggregate_jobs():
    db = get_db()
    batch = request.args.get('batch', '')
    category = request.args.get('category', '')
    direction = request.args.get('direction', '')
    search = request.args.get('search', '').strip()
    cities = request.args.get('cities', '').strip()  # 逗号分隔多城市
    fav_only = request.args.get('fav', '')

    sql = "SELECT * FROM aggregated_jobs WHERE 1=1"
    params = []
    if batch:
        sql += " AND batch=?"
        params.append(batch)
    if category:
        sql += " AND category=?"
        params.append(category)
    if direction:
        sql += " AND directions LIKE ?"
        params.append(f'%{direction}%')
    if search:
        sql += " AND company LIKE ?"
        params.append(f'%{search}%')
    if fav_only:
        sql += " AND favorite=1"
    if cities:
        city_list = [c.strip() for c in cities.split(',') if c.strip()]
        known = [c for c in city_list if c != '其他']
        has_other = '其他' in city_list
        conds = []
        if known:
            # 多值城市字段（"北京/上海/成都"）：任一命中即显示
            like_conds = " OR ".join(["city LIKE ?"] * len(known))
            conds.append(f"({like_conds})")
            params.extend([f'%{c}%' for c in known])
        if has_other:
            conds.append("(city IS NULL OR city='')")
        if conds:
            sql += " AND (" + " OR ".join(conds) + ")"
    sql += " ORDER BY favorite DESC, batch, category, company"

    rows = db.execute(sql, params).fetchall()
    categories = [r[0] for r in db.execute("SELECT DISTINCT category FROM aggregated_jobs WHERE category != '' ORDER BY category").fetchall()]

    dir_set = set()
    all_dirs = [r['directions'] for r in db.execute("SELECT DISTINCT directions FROM aggregated_jobs WHERE directions IS NOT NULL AND directions != ''").fetchall()]
    for dirs in all_dirs:
        for d in dirs.split('/'):
            if d:
                dir_set.add(d)

    # 所有出现过的城市（按常用度排）
    city_order = ['北京', '上海', '深圳', '杭州', '广州', '成都', '东莞', '西安', '武汉',
                  '南京', '厦门', '苏州', '合肥', '长沙', '珠海', '福州', '惠州']
    return jsonify({
        'items': [dict(r) for r in rows],
        'categories': categories,
        'directions': sorted(dir_set),
        'cities': city_order + ['其他'],
    })


# ===== API: 聚合岗位 - 收藏/取消收藏 =====
@app.route('/api/aggregate/jobs/<int:agg_id>/favorite', methods=['POST'])
def api_aggregate_favorite(agg_id):
    db = get_db()
    row = db.execute("SELECT favorite FROM aggregated_jobs WHERE id=?", (agg_id,)).fetchone()
    if not row:
        return jsonify({'error': '记录不存在'}), 404
    new_val = 0 if row['favorite'] else 1
    db.execute("UPDATE aggregated_jobs SET favorite=? WHERE id=?", (new_val, agg_id))
    db.commit()
    return jsonify({'ok': True, 'favorite': new_val, 'info': '已收藏' if new_val else '已取消收藏'})


# ===== API: 聚合岗位 - 一键加入投递追踪 =====
@app.route('/api/aggregate/jobs/<int:agg_id>/import', methods=['POST'])
def api_aggregate_import(agg_id):
    db = get_db()
    row = db.execute("SELECT * FROM aggregated_jobs WHERE id=?", (agg_id,)).fetchone()
    if not row:
        return jsonify({'error': '记录不存在'}), 404
    if row['imported_job_id']:
        return jsonify({'ok': True, 'job_id': row['imported_job_id'], 'already': True})

    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    position = row['batch']  # 用批次作为默认岗位方向（用户后续可改）
    db.execute('''INSERT INTO jobs (user_id, company, position, jd_url, channel, apply_date, status, match_level, city, salary, notes, created_at, updated_at)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
               (current_user.id, row['company'], position, row['url'], '官网校招', '', '待投递', '', '', '未披露',
                f"{row['category']} · {row['status_text']}（源：{row['source']}）", now, now))
    job_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    db.execute("UPDATE aggregated_jobs SET imported_job_id=? WHERE id=?", (job_id, agg_id))
    db.commit()
    return jsonify({'ok': True, 'job_id': job_id, 'already': False})


# ===== API: 仪表盘统计 =====
@app.route('/api/dashboard')
def api_dashboard():
    db = get_db()
    total = db.execute("SELECT COUNT(*) FROM jobs WHERE user_id=?", (current_user.id,)).fetchone()[0]
    status_count, interview_count, upcoming_count, events = _dashboard_stats()

    match_count = db.execute("SELECT match_level, COUNT(*) FROM jobs WHERE user_id=? GROUP BY match_level", (current_user.id,)).fetchall()
    match_map = {m['match_level']: m[1] for m in match_count if m['match_level']}
    next_interview = _get_next_interview(db, current_user.id)

    return jsonify({
        'total': total,
        'status_count': status_count,
        'match_count': match_map,
        'offer_count': status_count.get('Offer', 0),
        'active_count': sum(v for k, v in status_count.items() if k not in ['Offer', '已拒', '挂']),
        'interview': interview_count,
        'upcoming': upcoming_count,
        'offer': status_count.get('Offer', 0),
        'events': events,
        'next_interview': next_interview,
    })


# ===== API: 获取所有投递记录 =====
@app.route('/api/jobs')
def api_jobs():
    db = get_db()
    rows = db.execute("SELECT * FROM jobs WHERE user_id=? ORDER BY id DESC", (current_user.id,)).fetchall()
    return jsonify([_job_row_to_dict(r) for r in rows])


@app.route('/api/jobs/<int:job_id>')
def api_job_detail(job_id):
    db = get_db()
    row = db.execute("SELECT * FROM jobs WHERE id=? AND user_id=?", (job_id, current_user.id)).fetchone()
    if not row:
        return jsonify({'error': '记录不存在'}), 404
    return jsonify(_job_row_to_dict(row))


# ===== API: 添加投递记录 =====
@app.route('/api/jobs', methods=['POST'])
def api_add_job():
    data = _normalize_job_payload(request.get_json())
    db = get_db()
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    db.execute('''INSERT INTO jobs (user_id, company, position, jd_url, channel, apply_date, status, match_level, city, salary, notes, interview_date, created_at, updated_at)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
               (current_user.id, data['company'], data['position'], data['jd_url'],
                data['channel'], data['apply_date'], data['status'],
                data['match_level'], data['city'], data['salary'],
                data['notes'], data['interview_date'], now, now))
    db.commit()
    return jsonify({'ok': True, 'id': db.execute("SELECT last_insert_rowid()").fetchone()[0]})


# ===== API: 更新投递记录 =====
@app.route('/api/jobs/<int:job_id>', methods=['PUT'])
def api_update_job(job_id):
    data = _normalize_job_payload(request.get_json(), partial=True)
    db = get_db()
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    existing = db.execute(
        "SELECT status, apply_date, interview_date FROM jobs WHERE id=? AND user_id=?", (job_id, current_user.id)
    ).fetchone()
    if not existing:
        return jsonify({'error': '记录不存在'}), 404

    # 记录状态变更
    if data.get('status'):
        old_status = existing['status']
        if old_status and old_status != data['status']:
            db.execute("INSERT INTO status_log (job_id, old_status, new_status, changed_at) VALUES (?,?,?,?)",
                       (job_id, old_status, data['status'], now))

    # 如果状态变为已投递且没有投递时间，自动填入
    if data.get('status') == '已投递':
        if not existing['apply_date']:
            data['apply_date'] = datetime.now().strftime('%Y-%m-%d')

    # 如果状态进入面试环节且没有面试日期，标记空字符串以提醒用户填写
    interview_states = ['一面', '二面', '终面']
    if data.get('status') in interview_states:
        if not existing['interview_date']:
            data['interview_date'] = ''  # 不自动填，留空等用户填

    updates = []
    values = []
    for field in ['company', 'position', 'jd_url', 'channel', 'apply_date', 'status',
                  'match_level', 'city', 'salary', 'notes', 'interview_date']:
        if field in data:
            updates.append(f"{field}=?")
            values.append(data[field])
    updates.append("updated_at=?")
    values.append(now)
    values.extend([job_id, current_user.id])

    db.execute(f"UPDATE jobs SET {', '.join(updates)} WHERE id=? AND user_id=?", values)
    db.commit()
    return jsonify({'ok': True})


# ===== API: 删除记录 =====
@app.route('/api/jobs/<int:job_id>', methods=['DELETE'])
def api_delete_job(job_id):
    db = get_db()
    cur = db.execute("DELETE FROM jobs WHERE id=? AND user_id=?", (job_id, current_user.id))
    db.commit()
    if cur.rowcount == 0:
        return jsonify({'error': '记录不存在'}), 404
    return jsonify({'ok': True})


# ===== API: JD分析 =====
@app.route('/api/analyze', methods=['POST'])
def api_analyze():
    data = request.get_json()
    jd_url = data.get('url', '').strip()
    jd_text = data.get('text', '').strip()

    if not jd_text and jd_url:
        jd_text = _fetch_jd(jd_url)

    if not jd_text:
        return jsonify({'error': '未能获取JD内容，请手动粘贴'}), 400

    # 提取信息
    company, position, city = _extract_meta(jd_text, jd_url)

    # 匹配分析
    match_level, analysis = _match_analysis(jd_text)

    return jsonify({
        'company': company,
        'position': position,
        'city': city,
        'match_level': match_level,
        'analysis': analysis,
        'jd_text': jd_text[:500],
    })


def _fetch_jd(url):
    """抓取JD文本：先 requests 快速尝试；若是 SPA 空壳则用无头浏览器渲染
    （适配 OPPO/大疆/拼多多/科大讯飞等 JS 动态渲染的校招官网）"""
    ua = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
          '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')

    # 1) 先 requests 快速抓（静态官网可直接成功，速度快）
    static_html = ''
    try:
        import requests
        r = requests.get(url, headers={'User-Agent': ua}, timeout=15)
        if r.ok:
            static_html = r.text
    except Exception as e:
        print(f"requests fetch error: {e}")

    static_text = _html_to_text(static_html)
    if _is_meaningful(static_text):
        return static_text

    # 2) 疑似 SPA 动态页 -> 用无头浏览器渲染后再提取
    rendered_text = ''
    try:
        rendered_text = _render_with_browser(url, ua)
    except Exception as e:
        print(f"browser render error: {e}")

    if _is_meaningful(rendered_text):
        return rendered_text
    return rendered_text or static_text


def _html_to_text(html):
    """HTML -> 纯文本（去掉 script/style/nav/footer 等噪音标签）"""
    if not html:
        return ''
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup(['script', 'style', 'nav', 'footer', 'header', 'noscript', 'svg']):
        tag.decompose()
    text = soup.get_text(separator='\n')
    lines = [l.strip() for l in text.split('\n') if l.strip() and len(l.strip()) > 3]
    return '\n'.join(lines[:300])


def _is_meaningful(text):
    """判断提取到的文本是否含有效 JD 内容（而非 SPA 空壳）"""
    if not text or len(text) < 80:
        return False
    lines = [l for l in text.split('\n') if l.strip()]
    if len(lines) < 5:
        return False
    keywords = ['职责', '要求', '任职', '岗位', '工作内容', '优先', '产品', '能力',
                '经验', '学历', 'responsibilit', 'requirement', 'qualification', 'job']
    low = text.lower()
    return any(k.lower() in low for k in keywords)


def _render_with_browser(url, ua):
    """用 Playwright 无头浏览器渲染页面，返回提取后的纯文本"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(user_agent=ua, viewport={'width': 1280, 'height': 900})
            page = ctx.new_page()
            page.goto(url, wait_until='domcontentloaded', timeout=30000)
            try:
                page.wait_for_load_state('networkidle', timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(2500)  # 再等 JS 把 JD 内容渲染出来
            html = page.content()
        finally:
            browser.close()
    return _html_to_text(html)


def _extract_meta(text, url):
    """从JD文本和URL提取公司、岗位、城市"""
    company = ''
    position = ''
    city = ''

    # 从URL推断公司
    domain = urlparse(url).netloc.lower() if url else ''

    company_map = {
        'dji': '大疆（DJI）',
        'pdd': '拼多多（PDD）',
        'pinduoduo': '拼多多（PDD）',
        'bytedance': '字节跳动',
        'meituan': '美团',
        'tencent': '腾讯',
        'alibaba': '阿里巴巴',
        'baidu': '百度',
        'jd.com': '京东',
        'xiaomi': '小米',
        'huawei': '华为',
        'netease': '网易',
        'kuaishou': '快手',
        'douyin': '字节跳动',
        'sina': '新浪/微博',
        'bilibili': '哔哩哔哩',
        'xiecheng': '携程',
        'ctrip': '携程',
        'didiglobal': '滴滴',
        'shopee': 'Shopee',
        'lazada': 'Lazada',
    }
    for key, val in company_map.items():
        if key in domain:
            company = val
            break

    # 从文本提取
    lines = text.split('\n')
    for i, line in enumerate(lines):
        # 岗位名称
        if not position and ('产品' in line or 'PM' in line.upper()) and len(line) < 30:
            if any(kw in line for kw in ['产品经理', '产品管培', '产品实习生', 'PM']):
                position = line.strip()
        # 城市
        if not city:
            for c in ['深圳', '上海', '北京', '广州', '杭州', '成都', '武汉', '南京', '西安']:
                if c in line:
                    city = c
                    break

    if not company:
        for line in lines[:20]:
            if any(kw in line for kw in ['字节', '腾讯', '阿里', '美团', '京东', '拼多多', '百度', '华为', '小米', '大疆', '快手', '网易', '滴滴', '哔哩哔哩']):
                company = line.strip()[:20]
                break

    return company, position, city


def _match_analysis(jd_text):
    """对照简历做匹配分析（运营/营销方向定制规则）"""
    text_lower = jd_text.lower()

    score = 0
    reasons = []

    # 1. 学历/专业门槛
    if any(kw in jd_text for kw in ['本科', '本科及以上', '专业不限', '不限专业']):
        score += 10
        reasons.append(('+', '学历/专业门槛匹配（市场营销本科在读）'))

    # 2. 运营/营销方向直接命中
    if any(kw in jd_text for kw in ['运营', '营销', '市场', '电商', '新媒体']):
        score += 25
        reasons.append(('+', '运营/营销方向直接对口（两段运营实习经历）'))

    # 3. 数据分析
    if any(kw in text_lower for kw in ['数据', '分析', 'sql', 'excel', '统计']):
        score += 15
        reasons.append(('+', '数据分析能力匹配（Excel/SPSS/SQL，搭过运营数据看板）'))

    # 4. 内容/新媒体
    if any(kw in jd_text for kw in ['内容', '新媒体', '小红书', '抖音', '短视频', '文案']):
        score += 15
        reasons.append(('+', '内容运营经验匹配（50+内容产出，8w+曝光）'))

    # 5. 私域/社群/用户运营
    if any(kw in jd_text for kw in ['私域', '社群', '用户运营', '会员', '增长']):
        score += 10
        reasons.append(('+', '私域/用户运营经验匹配（社群400+用户，复购率15%）'))

    # 6. 电商/活动
    if any(kw in text_lower for kw in ['电商', '活动', '大促', '618', '双11', 'shop']):
        score += 10
        reasons.append(('+', '电商活动经验匹配（618/开学季活动执行，曝光提升40%+）'))

    # 7. 接受实习/应届
    if any(kw in jd_text for kw in ['实习', '应届', '在校生', '管培', 'trainee']):
        score += 5
        reasons.append(('+', '接受实习/应届生'))

    # 8. AI 工具
    if any(kw in jd_text for kw in ['AI', '人工智能', '大模型', 'AIGC']):
        score += 5
        reasons.append(('+', 'AI 工具使用经验（Agent 辅助运营提效）'))

    # 不匹配：技术研发岗
    if any(kw in jd_text for kw in ['开发工程师', '算法工程师', 'Java', 'C++', '前端', '后端', '软件工程']):
        score -= 15
        reasons.append(('-', '技术研发岗，方向不匹配'))

    # 经验要求过高
    if any(kw in jd_text for kw in ['3年以上', '5年以上', '社招', '资深']):
        score -= 10
        reasons.append(('-', '要求资深经验，实习/应届不适用'))

    # 判定等级
    if score >= 50:
        match = '高'
    elif score >= 25:
        match = '中'
    else:
        match = '低'

    analysis = {
        'score': max(0, min(100, score)),
        'points': reasons,
        'summary': _generate_summary(match, reasons),
    }
    return match, analysis


def _generate_summary(match, reasons):
    pros = [r[1] for r in reasons if r[0] == '+']
    cons = [r[1] for r in reasons if r[0] == '-']

    templates = {
        '高': '整体匹配度较高。' + '；'.join(pros[:3]) + '。建议优先投递。',
        '中': '有一定匹配度，但存在需要注意的地方。' + '；'.join(pros[:2]) + '。' + ('需注意：' + '；'.join(cons) if cons else ''),
        '低': '匹配度偏低。' + ('；'.join(cons) if cons else '') + '。建议评估后再决定是否投递。',
    }
    return templates.get(match, '')


def _get_next_interview(db, user_id):
    """获取最近一次未过期的面试信息"""
    today = datetime.now().strftime('%Y-%m-%d')
    rows = db.execute(
        "SELECT company, position, interview_date FROM jobs "
        "WHERE user_id=? AND interview_date IS NOT NULL AND interview_date != '' AND interview_date >= ? "
        "ORDER BY interview_date ASC LIMIT 1", (user_id, today)
    ).fetchall()

    if not rows:
        # 也查一下"一面/二面/终面"状态但没有填面试日期的
        pending = db.execute(
            "SELECT COUNT(*) FROM jobs WHERE user_id=? AND status IN ('一面','二面','终面','待面试','面试中') AND (interview_date IS NULL OR interview_date='')",
            (user_id,)).fetchone()[0]
        return {'pending_count': pending, 'next': None}

    r = rows[0]
    days = (datetime.strptime(r['interview_date'], '%Y-%m-%d') - datetime.strptime(today, '%Y-%m-%d')).days
    pending = db.execute(
        "SELECT COUNT(*) FROM jobs WHERE user_id=? AND status IN ('一面','二面','终面','待面试','面试中') AND (interview_date IS NULL OR interview_date='')",
        (user_id,)).fetchone()[0]
    return {
        'pending_count': pending,
        'next': {'company': r['company'], 'position': r['position'],
                 'date': r['interview_date'], 'days': days},
    }


# ===== API: 面试日历 =====
@app.route('/api/calendar')
def api_calendar():
    db = get_db()
    rows = db.execute(
        "SELECT id, company, position, status, interview_date, notes FROM jobs "
        "WHERE user_id=? AND interview_date IS NOT NULL AND interview_date != '' ORDER BY interview_date ASC",
        (current_user.id,)).fetchall()
    return jsonify([dict(r) for r in rows])


# ===== API: 状态变更时间线 =====
@app.route('/api/jobs/<int:job_id>/timeline')
def api_job_timeline(job_id):
    db = get_db()
    owned = db.execute("SELECT id FROM jobs WHERE id=? AND user_id=?", (job_id, current_user.id)).fetchone()
    if not owned:
        return jsonify({'error': '记录不存在'}), 404
    rows = db.execute(
        "SELECT * FROM status_log WHERE job_id=? ORDER BY changed_at ASC", (job_id,)
    ).fetchall()
    return jsonify([dict(r) for r in rows])


# ===== API: 导出 Excel =====
@app.route('/api/export')
def api_export():
    db = get_db()
    rows = db.execute("SELECT * FROM jobs WHERE user_id=? ORDER BY id DESC", (current_user.id,)).fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = '秋招投递记录'

    # Header style
    header_font = Font(name='微软雅黑', bold=True, size=11, color='FFFFFF')
    header_fill = PatternFill(start_color='6366F1', end_color='6366F1', fill_type='solid')
    header_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
    cell_font = Font(name='微软雅黑', size=10)
    cell_align = Alignment(vertical='center', wrap_text=True)
    thin_border = Border(
        left=Side(style='thin', color='E2E8F0'),
        right=Side(style='thin', color='E2E8F0'),
        top=Side(style='thin', color='E2E8F0'),
        bottom=Side(style='thin', color='E2E8F0'),
    )

    # Status colors
    status_colors = {
        'Offer': '10B981', '挂': 'EF4444', '已拒': 'EF4444',
        '一面': '3B82F6', '二面': '3B82F6', '终面': '3B82F6',
        '笔试': '7C3AED', '初筛中': 'F59E0B', '已投递': '6366F1', '待投递': '94A3B8',
    }

    headers = ['序号', '公司', '岗位', '城市', '匹配度', '状态', '投递日期', '面试日期', '渠道', '薪资', '备注', 'JD链接', '创建时间']
    col_widths = [6, 16, 28, 10, 8, 10, 14, 14, 12, 12, 22, 40, 18]

    for col_idx, (h, w) in enumerate(zip(headers, col_widths), 1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align
        cell.border = thin_border
        ws.column_dimensions[cell.column_letter].width = w

    for i, r in enumerate(rows, 1):
        vals = [i, r['company'] or '', r['position'] or '', r['city'] or '',
                r['match_level'] or '', r['status'] or '',
                r['apply_date'] or '', r['interview_date'] or '',
                r['channel'] or '', r['salary'] or '', r['notes'] or '',
                r['jd_url'] or '', r['created_at'] or '']
        for col_idx, v in enumerate(vals, 1):
            cell = ws.cell(row=i + 1, column=col_idx, value=v)
            cell.font = cell_font
            cell.alignment = cell_align
            cell.border = thin_border
            if col_idx == 6:  # status column
                color = status_colors.get(str(v), '64748B')
                cell.font = Font(name='微软雅黑', size=10, bold=True, color=color)

        # Match level color
        ml = r['match_level'] or ''
        if ml == '高':
            ws.cell(row=i + 1, column=5).font = Font(name='微软雅黑', size=10, bold=True, color='10B981')
        elif ml == '中':
            ws.cell(row=i + 1, column=5).font = Font(name='微软雅黑', size=10, bold=True, color='F59E0B')
        elif ml == '低':
            ws.cell(row=i + 1, column=5).font = Font(name='微软雅黑', size=10, bold=True, color='EF4444')

    # Freeze header
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return send_file(output,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True,
                     download_name=f'秋招投递记录_{datetime.now().strftime("%Y%m%d")}.xlsx')
@app.route('/api/shutdown', methods=['POST'])
def api_shutdown():
    """关闭 Flask 服务器，浏览器关闭后自动触发"""
    func = request.environ.get('werkzeug.server.shutdown')
    if func:
        func()
    return jsonify({'ok': True})


# ===== 自动部署更新（生产环境用） =====
import shutil as _shutil, zipfile as _zipfile, subprocess as _sp

DEPLOY_TOKEN = os.environ.get('DEPLOY_TOKEN', '')
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


@app.route('/api/deploy/update', methods=['POST'])
def deploy_update():
    """接收 zip 更新包，解压覆盖项目文件"""
    if not DEPLOY_TOKEN:
        return jsonify({'error': '未配置部署令牌'}), 403
    if request.headers.get('X-Deploy-Token') != DEPLOY_TOKEN:
        return jsonify({'error': '部署令牌无效'}), 403
    if 'file' not in request.files:
        return jsonify({'error': '请上传 zip 文件'}), 400

    zf = request.files['file']
    try:
        with _zipfile.ZipFile(zf) as z:
            # 解压到项目目录（跳过 .env、data/、.venv/、.git/）
            skip_prefixes = ('.env', 'data/', '.venv/', '.git/', '__pycache__/')
            for name in z.namelist():
                # 去掉第一层目录 qiuzhao-tracker/
                if '/' in name:
                    target = name.split('/', 1)[1] if name.startswith('qiuzhao-tracker/') else name
                else:
                    target = name
                if any(target.startswith(p) for p in skip_prefixes):
                    continue
                if not target:
                    continue
                # 解压
                dest = os.path.join(PROJECT_DIR, target)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if not target.endswith('/'):
                    with open(dest, 'wb') as f:
                        f.write(z.read(name))
        return jsonify({'ok': True, 'files': len(z.namelist())})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/deploy/restart', methods=['POST'])
def deploy_restart():
    """重启 Gunicorn（独立进程，不受重启影响）"""
    if not DEPLOY_TOKEN:
        return jsonify({'error': '未配置'}), 403
    if request.headers.get('X-Deploy-Token') != DEPLOY_TOKEN:
        return jsonify({'error': '令牌无效'}), 403
    # 写重启脚本，nohup 脱钩执行
    restart_script = os.path.join(PROJECT_DIR, '.restart.sh')
    with open(restart_script, 'w') as _f:
        _f.write(f'''#!/bin/bash
sleep 2
pkill -9 gunicorn 2>/dev/null
sleep 1
cd {PROJECT_DIR}
export $(grep -v '^#' .env | xargs) 2>/dev/null
nohup .venv/bin/gunicorn -w 1 -b 0.0.0.0:80 app:app --error-logfile /var/log/qz-err.log > /dev/null 2>&1 &
''')
    os.chmod(restart_script, 0o755)
    _sp.Popen(['nohup', 'bash', restart_script],
              stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
              start_new_session=True)
    return jsonify({'ok': True, 'info': '重启指令已发出，5秒后生效'})


# ===== 用户认证 API =====
@app.route('/api/auth/extension-token', methods=['GET', 'POST', 'DELETE'])
def api_extension_token():
    if not current_user.is_authenticated:
        return jsonify({'error': '请先登录'}), 401

    db = get_db()
    if request.method == 'GET':
        exists = db.execute(
            "SELECT created_at FROM extension_tokens WHERE user_id=?", (current_user.id,)
        ).fetchone()
        return jsonify({'exists': bool(exists),
                        'created_at': exists['created_at'] if exists else ''})

    if request.method == 'DELETE':
        db.execute("DELETE FROM extension_tokens WHERE user_id=?", (current_user.id,))
        db.commit()
        return jsonify({'ok': True, 'info': '扩展 Token 已撤销'})

    token = 'qzt_' + secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    db.execute("DELETE FROM extension_tokens WHERE user_id=?", (current_user.id,))
    db.execute("INSERT INTO extension_tokens (user_id, token_hash) VALUES (?,?)",
               (current_user.id, token_hash))
    db.commit()
    return jsonify({'ok': True, 'token': token,
                    'info': 'Token 已生成，请复制到扩展设置中'})


@app.route('/api/auth/register', methods=['POST'])
def api_register():
    data = request.get_json()
    username = (data.get('username') or '').strip()
    password = (data.get('password') or '')
    grade = (data.get('grade') or '').strip()
    job_type = (data.get('job_type') or '').strip()
    target_role = (data.get('target_role') or '').strip()
    major = (data.get('major') or '').strip()
    if not username or not password or len(username) < 2 or len(password) < 3:
        return jsonify({'error': '用户名至少2位，密码至少3位'}), 400
    db = get_db()
    if db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone():
        return jsonify({'error': '用户名已存在'}), 409
    db.execute("INSERT INTO users (username, password_hash, grade, job_type, target_role, major) VALUES (?,?,?,?,?,?)",
               (username, _hash_pw(password), grade, job_type, target_role, major))
    db.commit()
    return jsonify({'ok': True, 'info': '注册成功，请登录'})


@app.route('/api/auth/login', methods=['POST'])
def api_login():
    data = request.get_json()
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    db = get_db()
    user = db.execute("SELECT id, username, password_hash, grade, job_type, target_role, major FROM users WHERE username=?",
                      (username,)).fetchone()
    if not user or user['password_hash'] != _hash_pw(password):
        return jsonify({'error': '用户名或密码错误'}), 401
    login_user(User(user['id'], user['username']))
    return jsonify({'ok': True, 'username': username,
        'grade': user['grade'] or '', 'job_type': user['job_type'] or '',
        'target_role': user['target_role'] or '', 'major': user['major'] or ''})


@app.route('/api/auth/logout', methods=['POST'])
def api_logout():
    logout_user()
    return jsonify({'ok': True})


@app.route('/api/auth/status')
def api_auth_status():
    if current_user.is_authenticated:
        db = get_db()
        u = db.execute("SELECT grade, job_type, target_role, major FROM users WHERE id=?",
                       (current_user.id,)).fetchone()
        return jsonify({'logged_in': True, 'username': current_user.username,
            'grade': (u['grade'] if u else '') or '',
            'job_type': (u['job_type'] if u else '') or '',
            'target_role': (u['target_role'] if u else '') or '',
            'major': (u['major'] if u else '') or ''})
    return jsonify({'logged_in': False})


@app.route('/api/auth/profile', methods=['PUT'])
def api_update_profile():
    username = None
    if current_user.is_authenticated:
        username = current_user.username
    else:
        auth = request.authorization
        if auth and APP_USER and APP_PASSWORD and auth.username == APP_USER and auth.password == APP_PASSWORD:
            username = APP_USER
    if not username:
        return jsonify({'error': 'unauthorized'}), 401
    data = request.get_json() or {}
    fields = {}
    for k in ['grade', 'job_type', 'target_role', 'major']:
        if k in data:
            fields[k] = (data[k] or '').strip()
    if not fields:
        return jsonify({'error': 'nothing to update'}), 400
    db = get_db()
    sets = ', '.join(f"{k}=?" for k in fields)
    db.execute(f"UPDATE users SET {sets} WHERE username=?", list(fields.values()) + [username])
    db.commit()
    return jsonify({'ok': True})


# ===== 页面路由 =====
@app.route('/')
@login_required
def index():
    return render_template('index.html', resume=RESUME, sidebar_name=SIDEBAR_NAME, sidebar_subtitle=SIDEBAR_SUBTITLE)


if __name__ == '__main__':
    init_db()
    _ensure_admin()
    print(f"\n  秋招投递助手已启动")
    print(f"  数据库: {DB_PATH}")
    print(f"  访问: http://localhost:5000\n")
    app.run(host='127.0.0.1', port=5000, debug=False)

