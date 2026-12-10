#!/usr/bin/env python3
"""秋招投递助手 - 一键部署脚本
用法: python deploy.py [--token TOKEN]
"""
import zipfile, os, sys, urllib.request, json, argparse

# ===== 配置 =====
SERVER = 'http://81.71.155.202'
TOKEN = sys.argv[1] if len(sys.argv) > 1 else os.environ.get('DEPLOY_TOKEN', '')
PROJECT = r'C:\Users\Lenovo\WorkBuddy\2026-07-27-15-43-09\qiuzhao-tracker'

# 排除项
SKIP = {'.git', '.venv', '__pycache__', 'data', '.env', '*.log'}
SKIP_PREFIX = tuple(SKIP)


def pack():
    """打包项目文件"""
    zip_path = os.path.join(os.path.dirname(__file__), 'qiuzhao-code.zip')
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(PROJECT):
            dirs[:] = [d for d in dirs if d not in SKIP]
            for f in files:
                if f.endswith('.log'):
                    continue
                fp = os.path.join(root, f)
                arc = os.path.relpath(fp, PROJECT)
                zf.write(fp, f'qiuzhao-tracker/{arc}')
    size = os.path.getsize(zip_path) / 1024
    print(f'✅ 打包完成: {size:.0f} KB → {zip_path}')
    return zip_path


def deploy(zip_path):
    """上传并重启"""
    if not TOKEN:
        print('❌ 缺少部署令牌，用法: python deploy.py YOUR_TOKEN')
        sys.exit(1)

    # Step 1: 上传
    with open(zip_path, 'rb') as f:
        data = f.read()

    boundary = '----qzdeploy'
    body = (f'--{boundary}\r\n'
            f'Content-Disposition: form-data; name="file"; filename="update.zip"\r\n'
            f'Content-Type: application/zip\r\n\r\n').encode() + data + f'\r\n--{boundary}--\r\n'.encode()

    req = urllib.request.Request(f'{SERVER}/api/deploy/update', data=body,
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                 'X-Deploy-Token': TOKEN})
    try:
        resp = json.loads(urllib.request.urlopen(req, timeout=30).read())
        if resp.get('ok'):
            print(f'✅ 上传成功 ({resp.get("files", "?")} 文件)')
        else:
            print(f'❌ 上传失败: {resp.get("error")}')
            sys.exit(1)
    except Exception as e:
        print(f'❌ 连接失败: {e}')
        sys.exit(1)

    # Step 2: 重启
    req2 = urllib.request.Request(f'{SERVER}/api/deploy/restart', method='POST',
        headers={'X-Deploy-Token': TOKEN})
    try:
        resp2 = json.loads(urllib.request.urlopen(req2, timeout=10).read())
        print(f'🔄 {resp2.get("info", "重启完成")}')
    except Exception as e:
        print(f'❌ 重启失败: {e}')
        sys.exit(1)

    print(f'\n🚀 部署完成！{SERVER}')


if __name__ == '__main__':
    p = pack()
    deploy(p)
