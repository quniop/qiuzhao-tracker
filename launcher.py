"""
Launcher - 静默启动秋招助手
1. 检测/关闭端口5000上的旧服务
2. 用 pythonw.exe 启动 Flask（无窗口）
3. 等待就绪后打开浏览器
4. 自身退出（服务在后台继续运行）
"""
import subprocess, webbrowser, time, os, sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))
port = 5000

# Kill any existing server on port 5000
try:
    r = subprocess.run(['netstat','-ano'], capture_output=True, timeout=5)
    for line in r.stdout.decode('gbk', errors='ignore').split('\n'):
        if f':{port}' in line and 'LISTENING' in line:
            parts = line.strip().split()
            if parts:
                subprocess.run(['taskkill','/F','/PID',parts[-1]], capture_output=True)
                time.sleep(0.3)
except:
    pass

# Start Flask with pythonw.exe (no console window)
pythonw = sys.executable.replace('python.exe', 'pythonw.exe')
subprocess.Popen([pythonw, 'app.py'],
                 creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# Wait for server
for _ in range(40):
    time.sleep(0.3)
    try:
        import urllib.request
        urllib.request.urlopen(f'http://localhost:{port}/api/dashboard', timeout=1)
        break
    except:
        pass

# Open browser
webbrowser.open(f'http://localhost:{port}')

# Self-exit (server runs in background, no UI to keep)
# This script returns to desktop immediately
