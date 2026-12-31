"""Local foreground launcher. Runtime state lives outside the application tree."""
from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
import webbrowser

APP = Path(__file__).resolve().parent
DEPENDENCIES = {'streamlit': '1.58.0', 'requests': '2.34.2', 'openpyxl': '3.1.5',
                'pandas': '3.0.3', 'numpy': '2.4.6', 'xlrd': '2.0.2'}


def check_environment():
    if sys.version_info[:2] != (3, 14):
        raise RuntimeError('本版验收环境为 Python 3.14，请安装该版本后运行。')
    problems = []
    for name, expected in DEPENDENCIES.items():
        try:
            actual = importlib.metadata.version(name)
            importlib.import_module(name)
            if actual != expected:
                problems.append(f'{name}: 需要 {expected}，当前 {actual}')
        except (ImportError, importlib.metadata.PackageNotFoundError) as exc:
            problems.append(f'{name}: {type(exc).__name__}')
    if problems:
        raise RuntimeError('依赖未就绪：\n' + '\n'.join(problems) + '\n请先运行 python -m pip install -r app/requirements-stage4-bulk.lock.txt。')


def select_port(requested):
    ports = [requested] if requested else range(8501, 8521)
    for port in ports:
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
    raise RuntimeError('启动端口已占用；请关闭旧窗口后再启动。')


def streamlit_command(port):
    """Launch on loopback with a consistent light theme."""
    return [sys.executable, '-X', 'utf8', '-B', '-m', 'streamlit', 'run',
            str(APP / 'interface/app_workspace.py'),
            '--server.address=127.0.0.1', f'--server.port={port}',
            '--server.headless=true', '--browser.gatherUsageStats=false',
            '--theme.base=light']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--port', type=int)
    args = parser.parse_args()
    check_environment()
    if args.check:
        print('环境检查通过；未打开项目、未启动服务。', flush=True)
        return 0
    port = select_port(args.port)
    data_home = Path(os.environ.get('HYDROCHEM_DATA_HOME') or
                     Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) /
                     'HydroChem' / 'public_1_5_0').resolve()
    logs = data_home / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    logfile = logs / (time.strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:6] + '.log')
    env = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1',
           'PYTHONUNBUFFERED': '1', 'HYDROCHEM_DATA_HOME': str(data_home)}
    cmd = streamlit_command(port)
    url = f'http://127.0.0.1:{port}'
    print('正在启动。请保留此窗口；按 Ctrl+C 可停止。', flush=True)
    print('数据保存位置：' + str(data_home), flush=True)
    print('启动日志：' + str(logfile), flush=True)
    child = None
    try:
        with logfile.open('x', encoding='utf-8') as log:
            child = subprocess.Popen(cmd, cwd=APP, env=env, stdout=log, stderr=subprocess.STDOUT)
            ready = False
            for _ in range(120):
                if child.poll() is not None:
                    raise RuntimeError('服务已退出，请查看上方日志。')
                try:
                    with urllib.request.urlopen(url + '/_stcore/health', timeout=.5) as reply:
                        ready = reply.status == 200 and reply.read().strip() == b'ok'
                except OSError:
                    pass
                if ready:
                    break
                time.sleep(.25)
            if not ready:
                raise RuntimeError('30 秒内未就绪；本次停止，不自动重试。请查看启动日志。')
            print('已就绪：' + url, flush=True)
            if not args.headless:
                try:
                    webbrowser.open(url)
                except Exception:
                    print('浏览器未自动打开，请复制上方地址。', flush=True)
            return child.wait()
    except KeyboardInterrupt:
        print('正在停止服务。', flush=True)
        return 0
    finally:
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=10)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print('启动未完成：' + str(error), file=sys.stderr, flush=True)
        raise SystemExit(1)
