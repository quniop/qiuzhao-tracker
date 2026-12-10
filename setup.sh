#!/bin/bash
# ==============================================
# 秋招投递助手 — 一键部署脚本
# 适用: Ubuntu 22.04
# 用法: sudo bash setup.sh
# ==============================================
set -e

echo "===== 1. 安装系统依赖 ====="
apt update -qq
apt install -y python3 python3-pip python3-venv nginx certbot python3-certbot-nginx

echo "===== 2. 创建项目目录 ====="
mkdir -p /opt/qiuzhao-tracker
cd /opt/qiuzhao-tracker

# 如果代码不在当前目录，从 Git 拉取
if [ ! -f "app.py" ]; then
    echo "请先将项目文件拷贝到 /opt/qiuzhao-tracker/ 或从 Git 拉取"
    echo "git clone https://github.com/quniop/-qiuzhao-tracker-Public.git /opt/qiuzhao-tracker"
    exit 1
fi

echo "===== 3. 创建虚拟环境 ====="
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

echo "===== 4. 配置环境变量 ====="
if [ ! -f ".env" ]; then
    cp .env.example .env
    echo "请编辑 /opt/qiuzhao-tracker/.env 填入你的配置："
    echo "  nano /opt/qiuzhao-tracker/.env"
    exit 1
fi
source .env

echo "===== 5. 创建 systemd 服务 ====="
cat > /etc/systemd/system/qiuzhao.service << 'UNIT'
[Unit]
Description=Qiuzhao Tracker
After=network.target

[Service]
User=root
WorkingDirectory=/opt/qiuzhao-tracker
EnvironmentFile=/opt/qiuzhao-tracker/.env
ExecStart=/opt/qiuzhao-tracker/.venv/bin/gunicorn -w 2 --timeout 120 -b 127.0.0.1:8000 app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now qiuzhao.service

echo "===== 6. 配置 Nginx ====="
cat > /etc/nginx/sites-available/qiuzhao << 'NGINX'
server {
    listen 80;
    server_name _;
    client_max_body_size 10M;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_read_timeout 125s;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
NGINX

ln -sf /etc/nginx/sites-available/qiuzhao /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl restart nginx

echo ""
echo "===== 部署完成！ ====="
IP=$(curl -s ifconfig.me)
echo "访问地址: http://$IP"
echo "用户名密码: 在 .env 中设置"
echo ""
echo "下一步（HTTPS，需域名）:"
echo "  certbot --nginx"
