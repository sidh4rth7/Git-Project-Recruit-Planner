import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from interview_coordinator.demo import seed
from interview_coordinator.store import Store

ROOT = Path(__file__).resolve().parents[1]


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        database = str(Path(cls.temp.name) / "web.db")
        store = Store(database)
        seed(store)
        store.close()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.process = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--db", database, "serve", "--port", str(cls.port)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(50):
            try:
                with urlopen(cls.base + "/api/bootstrap", timeout=1) as response:
                    cls.bootstrap = json.load(response)
                return
            except (URLError, ConnectionError):
                if cls.process.poll() is not None:
                    raise RuntimeError(cls.process.stderr.read().decode())
                time.sleep(.02)
        cls.process.terminate()
        raise RuntimeError("Workbench did not start")

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.communicate(timeout=5)
        cls.temp.cleanup()

    def post(self, action, body, token=True, origin=None):
        headers = {"Content-Type":"application/json"}
        if token:
            headers["X-CSRF-Token"] = self.bootstrap["csrf"]
        if origin:
            headers["Origin"] = origin
        request = Request(self.base + "/api/" + action, data=json.dumps(body).encode(), headers=headers)
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def test_html_and_fictional_mode(self):
        with urlopen(self.base, timeout=2) as response:
            self.assertIn("Interview workbench", response.read().decode())
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertIn("Offline simulation", self.bootstrap["mode"])

    def test_no_csrf_no_mutation(self):
        with self.assertRaises(HTTPError) as error:
            self.post("preview", {"role":"ai-engineer"}, token=False)
        self.assertEqual(error.exception.code, 403)

    def test_foreign_origin_rejected(self):
        with self.assertRaises(HTTPError) as error:
            self.post("preview", {"role":"ai-engineer"}, origin="https://example.com")
        self.assertEqual(error.exception.code, 403)

    def test_workbench_preview_approval_apply(self):
        p = self.post("preview", {"role":"ai-engineer"})
        self.assertEqual(p["scheduled"], 3)
        self.post("approve", {"id":p["id"], "version":p["version"]})
        result = self.post("apply", {"id":p["id"], "version":p["version"]})
        self.assertTrue(result["complete"])
        self.assertEqual(self.post("status", {"role":"ai-engineer"})["counts"]["scheduled"], 3)


if __name__ == "__main__":
    unittest.main()
