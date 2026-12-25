import http.client
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest

import server


ROOT = Path(__file__).resolve().parent.parent


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def health(port):
    con = http.client.HTTPConnection('127.0.0.1', port, timeout=1)
    try:
        con.request('GET', '/health')
        res = con.getresponse()
        body = res.read().decode('utf-8')
        return res.status, body, res.getheader('X-ExamDuel-Instance') or ''
    except OSError:
        return 0, '', ''
    finally:
        con.close()


def listener_pid(port):
    out = subprocess.check_output(
        ['netstat', '-ano', '-p', 'tcp'],
        encoding='utf-8',
        errors='replace',
        timeout=10,
    )
    suffix = f':{port}'
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(suffix) and parts[3] == 'LISTENING':
            return int(parts[4])
    return None


class LauncherTests(unittest.TestCase):
    def test_cmd_files_are_pure_ascii_crlf(self):
        for name in ('启动游戏.cmd', '启动助手.cmd'):
            with self.subTest(name=name):
                raw = (ROOT / name).read_bytes()
                self.assertFalse(raw.startswith(b'\xef\xbb\xbf'), 'cmd 不应带 BOM')
                self.assertTrue(all(b < 128 for b in raw), 'cmd 内不可含非 ASCII 字符（代码页乱码风险）')
                self.assertNotIn(b'\r', raw.replace(b'\r\n', b''), '不可有孤立 CR')
                self.assertNotIn(b'\n', raw.replace(b'\r\n', b''), '必须使用 CRLF 换行')
                self.assertIn(b'server.py', raw)
                self.assertNotIn(b'18766', raw)

    def test_launchers_start_reuse_and_serve_expected_temp_db(self):
        for name in ('启动游戏.cmd', '启动助手.cmd'):
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                work = Path(tmp) / 'dir with spaces'
                work.mkdir()
                db = work / 'game one.db'
                port = free_port()
                env = {
                    **os.environ,
                    'PYTHONDONTWRITEBYTECODE': '1',
                    'EXAM_DUEL_LEGACY_DB': str(work / 'missing-legacy.db'),
                }
                cmd = [str(ROOT / name), '--no-open', '--port', str(port), '--db', str(db)]
                pid = None
                expected_instance = server.instance_id(db)
                try:
                    first = subprocess.run(
                        ['cmd', '/c', 'call', *cmd],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=20,
                        env=env,
                        cwd=str(work),
                    )
                    self.assertEqual(first.returncode, 0, f'{name} 退出码非 0: {first.stdout}\n{first.stderr}')
                    deadline = time.monotonic() + 12
                    info = (0, '', '')
                    while time.monotonic() < deadline:
                        info = health(port)
                        if info[0] == 200:
                            break
                        time.sleep(0.1)
                    self.assertEqual(info[0], 200, f'{name} 未在限定时间拉起服务: {first.stdout} {first.stderr}')
                    self.assertIn('ExamDuel', info[1])
                    self.assertEqual(info[2], expected_instance, 'X-ExamDuel-Instance 必须匹配本次临时 DB')
                    self.assertTrue(db.is_file() and db.stat().st_size > 0, '必须创建指定的 --db 而非默认库')
                    pid = listener_pid(port)
                    self.assertIsNotNone(pid)

                    second = subprocess.run(
                        ['cmd', '/c', 'call', *cmd],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=20,
                        env=env,
                        cwd=str(work),
                    )
                    self.assertEqual(second.returncode, 0, f'重复启动应复用现有实例: {second.stdout}\n{second.stderr}')
                    time.sleep(0.5)
                    info2 = health(port)
                    self.assertEqual(info2[0], 200)
                    self.assertEqual(info2[2], expected_instance)
                    self.assertEqual(listener_pid(port), pid, '重复启动后仍由同一进程监听')
                finally:
                    pid = listener_pid(port) if health(port)[0] == 200 else pid
                    if pid is not None and health(port)[2] == expected_instance:
                        subprocess.run(
                            ['taskkill', '/PID', str(pid), '/F'],
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            timeout=15,
                        )


if __name__ == '__main__':
    unittest.main()
