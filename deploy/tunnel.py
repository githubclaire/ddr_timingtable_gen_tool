#!/usr/bin/env python3
"""Run a localhost.run HTTPS reverse tunnel for the DDR timing web service.

The web service remains local (127.0.0.1:5010); this process exposes it at an
HTTPS URL.  The current URL is written to
``~/.local/share/ddr-timing-tool/current_url.txt`` (override with
DDR_TUNNEL_STATE_DIR) and all ssh output is stored in tunnel.log.

For a permanent customer URL with your own domain, replace this with a
Cloudflare named tunnel / company reverse proxy and keep the same local port.
"""
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

PORT = int(os.environ.get('DDR_GUI_PORT', '5010'))
STATE = Path(os.environ.get(
    'DDR_TUNNEL_STATE_DIR',
    str(Path.home() / '.local' / 'share' / 'ddr-timing-tool')))
URL_FILE = STATE / 'current_url.txt'
LOG_FILE = STATE / 'tunnel.log'
URL_RE = re.compile(r'https://[A-Za-z0-9.-]+\.app\.lhr\.life')


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        URL_FILE.unlink()
    except FileNotFoundError:
        pass
    cmd = [
        'ssh', '-T',
        '-o', 'StrictHostKeyChecking=no',
        '-o', 'UserKnownHostsFile=/dev/null',
        '-o', 'ServerAliveInterval=30',
        '-o', 'ServerAliveCountMax=3',
        '-o', 'ExitOnForwardFailure=yes',
        '-R', '80:localhost:%d' % PORT,
        'nokey@localhost.run',
    ]
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, bufsize=1)

    def handle_signal(signum, frame):
        try:
            proc.terminate()
        except Exception:
            pass

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)
    with open(LOG_FILE, 'w') as logf:
        for line in proc.stdout:
            logf.write(line)
            logf.flush()
            match = URL_RE.search(line)
            if match:
                url = match.group(0)
                URL_FILE.write_text(url + '\n')
                print('PUBLIC_URL=%s' % url, flush=True)
            elif any(tok in line.lower() for tok in (
                    'error', 'denied', 'failed', 'closed', 'warning')):
                print(line.rstrip(), flush=True)
    rc = proc.wait()
    return rc if rc else 1


if __name__ == '__main__':
    sys.exit(main())
