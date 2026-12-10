# 部署方案：腾讯云轻量应用服务器

> 目标：将秋招助手部署为正经网站，24/7 在线，国内直连，全功能可用。

## 架构

```
浏览器 → https://你的域名.com → 腾讯云轻量服务器
                                    ├── Nginx（反向代理 + HTTPS）
                                    ├── Gunicorn（生产级 WSGI）
                                    ├── Flask app.py
                                    ├── DeepSeek API（云端）
                                    └── SQLite data.db（持久存储）
```

## 成本

| 项目 | 价格 | 备注 |
|------|------|------|
| 腾讯云轻量 2核2G 50GB | ¥13/月 | 学生价，新用户更便宜 |
| 域名（可选） | ¥30/年 | .xyz / .top 等便宜域名 |
| 合计 | **¥186/年** | 每天约 5 毛钱 |

## 部署前需改动的代码

### 1. 加 Gunicorn（生产级 Flask 服务器）

```bash
pip install gunicorn
```

启动命令：
```bash
gunicorn -w 2 --timeout 120 -b 127.0.0.1:8000 app:app
```

### 2. 配置从环境变量读取（不再用 config_local.py）

`app.py` 顶部改为：

```python
# AI 配置：优先从环境变量读取
AI_CONFIG = {
    'api_key': os.environ.get('DEEPSEEK_API_KEY', ''),
    'base_url': os.environ.get('DEEPSEEK_BASE_URL', 'https://api.deepseek.com'),
    'model': os.environ.get('DEEPSEEK_MODEL', 'deepseek-chat'),
}
```

`.env` 文件（服务器上创建，不上传 git）：
```
DEEPSEEK_API_KEY=sk-你的key
```

### 3. 加简单密码保护（防陌生人翻你简历）

`app.py` 加：

```python
from flask_httpauth import HTTPBasicAuth

auth = HTTPBasicAuth()

@auth.verify_password
def verify_password(username, password):
    return username == os.environ.get('APP_USER', 'admin') and \
           password == os.environ.get('APP_PASSWORD', 'qiuzhao123')

# 在需要保护的路由前加 @auth.login_required
```

### 4. 简历信息环境变量化

原 `config_local.py` 的 RESUME/SIDEBAR 配置搬到环境变量：

```
SIDEBAR_NAME=你的名字
SIDEBAR_SUBTITLE=2028届·运营方向实习
```

## 部署步骤

### Step 1：买服务器（5 分钟）

1. 打开 [腾讯云轻量应用服务器](https://cloud.tencent.com/product/lighthouse)
2. 选「2核2G」+「Ubuntu 22.04」+「北京/上海」
3. 学生认证后 ¥13/月，点购买

### Step 2：初始化环境（15 分钟）

```bash
# SSH 登入
ssh root@你的IP

# 安装依赖
apt update && apt install python3 python3-pip python3-venv nginx -y

# 创建项目目录
mkdir -p /opt/qiuzhao-tracker && cd /opt/qiuzhao-tracker

# 上传项目（从本地 scp 或 git clone）
# scp -r ./qiuzhao-tracker root@IP:/opt/
# 或: git clone https://github.com/你的仓库/qiuzhao-tracker.git .

# 创建虚拟环境
python3 -m venv .venv
.venv/bin/pip install flask gunicorn openpyxl requests beautifulsoup4 pdfplumber python-docx flask-httpauth

# 创建 .env
cat > .env << EOF
DEEPSEEK_API_KEY=sk-你的key
APP_USER=admin
APP_PASSWORD=你的密码
SIDEBAR_NAME=你的名字
SIDEBAR_SUBTITLE=2028届·运营方向实习
EOF
```

### Step 3：配置 Nginx + Gunicorn（10 分钟）

Nginx 配置 `/etc/nginx/sites-available/qiuzhao`：

```nginx
server {
    listen 80;
    server_name 你的域名.com;
    
    client_max_body_size 10M;
    
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_read_timeout 125s;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

启用：
```bash
ln -s /etc/nginx/sites-available/qiuzhao /etc/nginx/sites-enabled/
nginx -t && systemctl restart nginx
```

简历优化遇到超时会重试一次。已部署实例升级时，需同步确认 Nginx 的读取超时和 Gunicorn 的 worker 超时；只替换代码不会自动更新这两项配置。

### Step 4：Systemd 保持 Flask 永远在线

`/etc/systemd/system/qiuzhao.service`：
```
[Unit]
Description=Qiuzhao Tracker
After=network.target

[Service]
User=root
WorkingDirectory=/opt/qiuzhao-tracker
EnvironmentFile=/opt/qiuzhao-tracker/.env
ExecStart=/opt/qiuzhao-tracker/.venv/bin/gunicorn -w 2 --timeout 120 -b 127.0.0.1:8000 app:app
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload
systemctl enable --now qiuzhao.service
```

### Step 5：HTTPS 证书（5 分钟）

```bash
apt install certbot python3-certbot-nginx -y
certbot --nginx -d 你的域名.com
```

### Step 6：数据备份策略

SQLite 单文件，直接 cron 定期备份：

```bash
# 每天凌晨 2 点备份
0 2 * * * cp /opt/qiuzhao-tracker/data/data.db /opt/backups/data-$(date +\%Y\%m\%d).db
```

## 文件清单（部署时需要排除的）

| 文件 | 原因 |
|------|------|
| `config_local.py` | 改为环境变量 .env |
| `*.bat` | Windows 启动脚本 |
| `.venv/` | 服务器上重建 |
| `data/` | 保留本地版，部署用新数据 |
| 验证截图 | 不需要 |

## 注意事项

1. **调试 Chrome（9222）相关功能**：服务器没有 Chrome，小红书 CDP 检索功能在部署后不可用（仅本地可用）
2. **职位信息刷新**：`/api/aggregate/refresh` 拉 GitHub 数据，服务器上正常
3. **简历上传文件大小**：已设 `client_max_body_size 10M`，够用
4. **首次启动需初始化数据库**：Flask 首次请求自动 `init_db()`
