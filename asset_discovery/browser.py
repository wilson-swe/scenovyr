"""Bounded local subprocess protocol, never a shell or page-command interpreter."""
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import tempfile
import time

from scripts import free_audio_library as free

MAX_RESPONSE = 65536
SAFE_PATH = '/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin'
SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/playwright/discover.cjs'


def _exchange(payload, timeout_ms):
    node = shutil.which('node', path=SAFE_PATH)
    if not node:
        raise FileNotFoundError('Node unavailable')
    with tempfile.TemporaryDirectory(prefix='blenderai-discovery-') as folder:
        env = dict(PATH=SAFE_PATH, HOME=folder, TMPDIR=folder,
                   PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD='1')
        process = subprocess.Popen([node, str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, env=env, cwd=SCRIPT.parent,
                                   start_new_session=True)
        try:
            process.stdin.write(payload)
            process.stdin.close()
            deadline = time.monotonic() + timeout_ms / 1000 + 2
            output = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Browser deadline')
                ready, _, _ = select.select([process.stdout], [], [], remaining)
                if not ready:
                    raise TimeoutError('Browser deadline')
                chunk = os.read(process.stdout.fileno(), min(4096, MAX_RESPONSE + 1 - len(output)))
                if not chunk:
                    break
                output.extend(chunk)
                if len(output) > MAX_RESPONSE:
                    raise ValueError('Browser response too large')
            if process.wait(timeout=max(.01, deadline - time.monotonic())) != 0:
                return b''
            return bytes(output)
        finally:
            # Kill the isolated process group, including browser descendants on timeout.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            process.stdout.close()
            if not process.stdin.closed:
                process.stdin.close()


def discover(query, *, max_results, timeout_ms, max_requests):
    try:
        if (not isinstance(query, str) or free.requests_music(query) or not 1 <= len(query) <= 1000
                or not all(c.isprintable() for c in query)
                or type(max_results) is not int or not 1 <= max_results <= 10
                or type(timeout_ms) is not int or not 1000 <= timeout_ms <= 15000
                or type(max_requests) is not int or not 1 <= max_requests <= 30):
            return []
        payload = json.dumps(dict(query=query, maxResults=max_results,
                                  timeoutMs=timeout_ms, maxRequests=max_requests)).encode()
        raw = _exchange(payload, timeout_ms)
        if len(raw) > MAX_RESPONSE:
            return []
        value = json.loads(raw)
        if (set(value) != {'status', 'results'} or value['status'] != 'candidates'
                or not isinstance(value['results'], list) or len(value['results']) > max_results):
            return []
        results = []
        for item in value['results']:
            if (not isinstance(item, dict) or set(item) != {'title', 'source'}
                    or not isinstance(item['title'], str) or not 1 <= len(item['title']) <= 160
                    or not all(c.isprintable() for c in item['title'])
                    or not isinstance(item['source'], str) or len(item['source']) > 1024
                    or not free.allowed_url(item['source'], 'commons.wikimedia.org', '/wiki/File:')):
                return []
            results.append(item)
        return results
    except (OSError, ValueError, TypeError, KeyError, TimeoutError, subprocess.SubprocessError, RecursionError):
        # Never expose raw stderr, page text, paths, environment or exception contents.
        return []
