"""Local protocol regression tests; no external network and no real API credentials."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/textbook-interactive-courseware/scripts/image_api.py"
FAKE_KEY = "local-test-credential-never-publish-real-secrets"
buffer = io.BytesIO()
Image.new("RGB", (16, 12), "#edf3ff").save(buffer, format="PNG")
PNG = buffer.getvalue()
EVENTS = []


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, body, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        EVENTS.append(("GET", self.path, self.headers.get("Authorization")))
        self.respond(200, PNG, "image/png")

    def do_POST(self):
        EVENTS.append(("POST", self.path, self.headers.get("Authorization")))
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = payload["prompt"]
        if prompt == "unauthorized":
            self.respond(401, json.dumps({"echo": self.headers.get("Authorization")}).encode())
            return
        if prompt == "cross-origin-redirect":
            self.send_response(307)
            self.send_header("Location", self.server.second_origin + "/unexpected")
            self.end_headers()
            return
        if prompt == "malformed-json":
            self.respond(200, b"<not-json>")
            return
        if prompt == "url-only":
            item = {"url": self.server.origin + "/image.png?signed=private-signature"}
        elif prompt == "data-url":
            item = {"url": "data:image/png;base64," + base64.b64encode(PNG).decode()}
        elif prompt == "invalid-image":
            item = {"b64_json": base64.b64encode(b"not an image").decode()}
        else:
            item = {"b64_json": base64.b64encode(PNG).decode()}
        self.respond(200, json.dumps({"data": [item]}).encode())


class ImageApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        cls.other = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        cls.server.origin = f"http://127.0.0.1:{cls.server.server_port}"
        cls.server.second_origin = f"http://127.0.0.1:{cls.other.server_port}"
        for server in (cls.server, cls.other):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.server, cls.other):
            server.shutdown()
            server.server_close()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="courseware-api-test-")
        self.directory = Path(self.temp.name)
        self.jobs = self.directory / "jobs.jsonl"
        EVENTS.clear()

    def tearDown(self):
        self.temp.cleanup()

    def run_jobs(self, jobs, *options, key=True):
        self.jobs.write_text("\n".join(json.dumps(job) for job in jobs), encoding="utf-8")
        environment = os.environ.copy()
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            environment.pop(name, None)
        environment["NO_PROXY"] = "127.0.0.1,localhost"
        environment["PYTHONIOENCODING"] = "utf-8"
        environment.pop("OPENAI_API_KEY", None)
        if key:
            environment["OPENAI_API_KEY"] = FAKE_KEY
        result = subprocess.run([sys.executable, str(SCRIPT), "--jobs", str(self.jobs), "--out-dir", str(self.directory / "images"), "--base-url", self.server.origin + "/v1", "--model", "local-protocol-test", *options], capture_output=True, text=True, encoding="utf-8", env=environment, timeout=20)
        self.assertNotIn(FAKE_KEY, result.stdout + result.stderr)
        self.assertNotIn("private-signature", result.stdout + result.stderr)
        return result

    def job(self, prompt="base64", out="scene.png"):
        return {"out": out, "prompt": prompt, "output_format": "png"}

    def test_url_only_response_is_saved_without_download_auth(self):
        result = self.run_jobs([self.job("url-only")])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.directory / "images/scene.png").read_bytes(), PNG)
        self.assertEqual([event[2] for event in EVENTS if event[0] == "GET"], [None])
        self.assertEqual(sum(event[0] == "POST" for event in EVENTS), 1)
        meta = (self.directory / "images/scene.png.generation.json").read_text()
        self.assertNotIn("private-signature", meta)
        self.assertNotIn(FAKE_KEY, meta)

    def test_base64_response_is_validated_and_records_actual_size(self):
        result = self.run_jobs([self.job()])
        self.assertEqual(result.returncode, 0)
        meta = json.loads((self.directory / "images/scene.png.generation.json").read_text())
        self.assertEqual(meta["actual_size"], [16, 12])

    def test_inline_data_url_is_supported(self):
        self.assertEqual(self.run_jobs([self.job("data-url")]).returncode, 0)
        self.assertEqual(len(EVENTS), 1)

    def test_dry_run_does_not_need_key_or_network(self):
        self.assertEqual(self.run_jobs([self.job()], "--dry-run", key=False).returncode, 0)
        self.assertEqual(EVENTS, [])

    def test_missing_key_does_not_start_generation(self):
        self.assertEqual(self.run_jobs([self.job()], key=False).returncode, 2)
        self.assertEqual(EVENTS, [])

    def test_reuse_does_not_charge_again(self):
        self.assertEqual(self.run_jobs([self.job()]).returncode, 0)
        EVENTS.clear()
        result = self.run_jobs([self.job()], key=False)
        self.assertEqual(result.returncode, 0)
        self.assertIn('"reused"', result.stdout)
        self.assertEqual(EVENTS, [])

    def test_changed_prompt_refuses_silent_stale_reuse(self):
        self.run_jobs([self.job()])
        EVENTS.clear()
        self.assertEqual(self.run_jobs([self.job("changed prompt")]).returncode, 2)
        self.assertEqual(EVENTS, [])

    def test_changed_file_refuses_silent_reuse(self):
        self.run_jobs([self.job()])
        (self.directory / "images/scene.png").write_bytes(b"damaged")
        EVENTS.clear()
        self.assertEqual(self.run_jobs([self.job()]).returncode, 2)
        self.assertEqual(EVENTS, [])

    def test_unauthorized_response_does_not_leak_or_retry(self):
        result = self.run_jobs([self.job("unauthorized")])
        self.assertEqual(result.returncode, 1)
        self.assertIn("HTTP 401", result.stdout)
        self.assertEqual(len(EVENTS), 1)

    def test_cross_origin_redirect_does_not_forward_key(self):
        result = self.run_jobs([self.job("cross-origin-redirect")])
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(EVENTS), 1)

    def test_output_escape_is_rejected_before_any_charge(self):
        result = self.run_jobs([self.job(), self.job(out="../escape.png")])
        self.assertEqual(result.returncode, 2)
        self.assertEqual(EVENTS, [])

    def test_duplicate_output_is_rejected_before_any_charge(self):
        self.assertEqual(self.run_jobs([self.job(), self.job()]).returncode, 2)
        self.assertEqual(EVENTS, [])

    def test_successful_earlier_image_survives_later_failure(self):
        result = self.run_jobs([self.job(), self.job("invalid-image", "broken.png")])
        self.assertEqual(result.returncode, 1)
        self.assertTrue((self.directory / "images/scene.png").is_file())
        self.assertFalse((self.directory / "images/broken.png").exists())
        self.assertEqual(len(EVENTS), 2)

    def test_malformed_service_response_is_not_printed_or_retried(self):
        result = self.run_jobs([self.job("malformed-json")])
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("<not-json>", result.stdout + result.stderr)
        self.assertEqual(len(EVENTS), 1)


if __name__ == "__main__":
    program = unittest.main(verbosity=1, exit=False)
    report = {"passed": program.result.wasSuccessful(), "tests": program.result.testsRun, "failures": len(program.result.failures), "errors": len(program.result.errors), "network": "local mock gateway only; no external generation requests"}
    results = ROOT / "evals/results"
    results.mkdir(exist_ok=True)
    (results / "image-api-tests.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    raise SystemExit(not report["passed"])
