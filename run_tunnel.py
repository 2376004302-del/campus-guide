# -*- coding: utf-8 -*-
"""电脑不在身边时使用：用 localhost.run 的 SSH 反向隧道获取临时公网 HTTPS 地址，
再让本机 Flask 服务以该公网地址作为分享链接前缀运行。

流程：ssh.exe -R 80:localhost:5000 nokey@localhost.run（通过 ConPTY 读取终端里的
https://xxxx.app.lhr.life 地址）→ 以 CAMPUS_GUIDE_APP_BASE_URL=公网地址 启动本机
Flask（HTTP 127.0.0.1:5000，由 localhost.run 在云端做 HTTPS 终止）→ 手机用流量
打开公网地址即可，二维码与分享链接也会指向公网地址。

用法：双击 run_tunnel.bat，或 python run_tunnel.py
需要：系统自带 ssh.exe、本机已安装 pywinpty；电脑保持开机联网；演示期间不要关机。
注意：地址为临时分配，每次启动会变化；拿到链接的任何人都能访问本系统并消耗 API 额度。
"""
from __future__ import print_function

import os
import re
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("CAMPUS_GUIDE_APP_PORT", "5000"))
SSH = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe")
URL_RE = re.compile(r"https://[a-z0-9][a-z0-9.-]*\.lhr\.life")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def clean_text(text):
    return CTRL_RE.sub("", ANSI_RE.sub("", text))


def main():
    if not os.path.exists(SSH):
        print("未找到 ssh.exe: %s" % SSH)
        return 1
    try:
        import winpty
    except Exception as exc:
        print("缺少 pywinpty，请先执行 pip install pywinpty  (%s)" % exc)
        return 1
    known_hosts = os.path.join(HERE, "tools", "known_hosts")
    cmd = (
        '%s -o StrictHostKeyChecking=no -o UserKnownHostsFile=%s '
        '-o BatchMode=yes -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes '
        '-p 22 -R 80:localhost:%d nokey@localhost.run'
        % (SSH, known_hosts, PORT)
    )
    print("建立 localhost.run 隧道: ssh -R 80:localhost:%d nokey@localhost.run" % PORT)
    pty = winpty.PtyProcess.spawn(cmd, dimensions=(30, 120))
    found = {}
    ready = threading.Event()

    def pump():
        buf = ""
        while True:
            try:
                chunk = pty.read(4096)
            except EOFError:
                break
            except Exception:
                break
            if not chunk:
                break
            buf += chunk
            text = clean_text(buf)
            if "lhr.life" in text and not found:
                match = URL_RE.search(text)
                if match:
                    found["url"] = match.group(0)
                    ready.set()
            # 保留滚动窗口，避免缓冲无限增长
            if len(buf) > 8000:
                buf = buf[-2000:]

    thread = threading.Thread(target=pump)
    thread.daemon = True
    thread.start()

    deadline = time.time() + 40
    while not ready.is_set() and time.time() < deadline and pty.isalive():
        time.sleep(0.2)
    if not ready.is_set():
        print("未能从 localhost.run 获取公网地址，请检查网络后重试。")
        try:
            pty.terminate(force=True)
        except Exception:
            pass
        return 1
    public_url = found["url"]
    print("")
    print("=" * 64)
    print("公网访问地址: %s" % public_url)
    print("手机（开流量/任意网络）浏览器直接打开上面的地址即可（有效 HTTPS 证书）。")
    print("电脑需保持开机联网；关闭本窗口即停止隧道。")
    print("=" * 64)
    try:
        with open(os.path.join(HERE, "instance", "tunnel_url.txt"), "w") as fh:
            fh.write(public_url + "\n")
    except Exception:
        pass

    env = dict(os.environ)
    env["CAMPUS_GUIDE_APP_HOST"] = "127.0.0.1"
    env["CAMPUS_GUIDE_APP_PORT"] = str(PORT)
    env["CAMPUS_GUIDE_APP_HTTPS"] = "false"
    env["CAMPUS_GUIDE_APP_BASE_URL"] = public_url
    server = subprocess.Popen([sys.executable, "app.py"], cwd=HERE, env=env)
    print("本机服务启动中，公网地址已指向 127.0.0.1:%d ..." % PORT)

    def stop(*_args):
        for proc in (server,):
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
        try:
            if pty.isalive():
                pty.terminate(force=True)
        except Exception:
            pass

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, stop)
        except Exception:
            pass
    try:
        code = server.wait()
    except KeyboardInterrupt:
        code = 0
    finally:
        stop()
    return code


if __name__ == "__main__":
    sys.exit(main())
