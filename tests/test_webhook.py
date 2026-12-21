"""The webhook receiver only listens to callers who know the secret."""
import json
import queue
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from verifygate.__main__ import MAX_BODY, main, make_server

SECRET = "test-only-secret-not-a-real-one"
SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "monday_webhook.json"


@pytest.fixture
def server(tmp_path):
    # Built inside the serving thread, as in `serve`: SQLite objects can't cross threads.
    ready: queue.Queue = queue.Queue()

    def run():
        s = make_server("127.0.0.1", 0, SECRET, tmp_path, "template")
        ready.put(s)
        s.serve_forever()

    threading.Thread(target=run, daemon=True).start()
    s = ready.get(timeout=10)
    yield s, tmp_path
    s.shutdown()
    s.server_close()


def post(server, path, body):
    req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_right_secret_prepares_a_packet(server):
    s, out = server
    code, reply = post(s, f"/{SECRET}", SAMPLE.read_bytes())
    assert code == 200 and reply["gate_passed"] is True
    assert (out / reply["request_id"]).is_dir()


@pytest.mark.parametrize("path", ["/", "/wrong", f"/{SECRET}x", f"/{SECRET[:-1]}"])
def test_wrong_secret_writes_nothing(server, path):
    s, out = server
    assert post(s, path, SAMPLE.read_bytes())[0] == 404
    assert list(out.iterdir()) == []


def test_malformed_and_oversized_bodies_are_refused(server):
    s, _ = server
    assert post(s, f"/{SECRET}", b"not json")[0] == 400
    assert post(s, f"/{SECRET}", b"[]")[0] == 400
    req = urllib.request.Request(f"http://127.0.0.1:{s.server_port}/{SECRET}", data=b"{}", method="POST",
                                 headers={"Content-Length": str(MAX_BODY + 1)})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=20)
    assert e.value.code == 413


def test_the_secret_is_not_logged(server, capsys):
    s, _ = server
    post(s, f"/{SECRET}", b"not json")
    assert SECRET not in "".join(capsys.readouterr())


@pytest.mark.parametrize("secret", [None, "short"])
def test_serve_will_not_start_without_a_real_secret(monkeypatch, secret):
    if secret is None:
        monkeypatch.delenv("VERIFYGATE_WEBHOOK_SECRET", raising=False)
    else:
        monkeypatch.setenv("VERIFYGATE_WEBHOOK_SECRET", secret)
    assert main(["serve", "--port", "0"]) == 1
