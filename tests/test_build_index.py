"""Tests for research/build_index.py. Run with
python3 -B -m unittest discover -s tests
They build tiny guides in temporary folders against a fake provider. The corpus
function is a stand-in so these tests stay about building and checking.
"""

import contextlib
import hashlib
import http.client
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "site"))

import semantic  # noqa: E402


def load_module():
    spec = importlib.util.spec_from_file_location("valley_build_index", ROOT / "research" / "build_index.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bi = load_module()

KEY = "fixture_" + "b" * 40
DISHES = ["Tacos al Pastor", "Pho Tai", "Tres Leches", "Tacos al Pastor", "Brisket Plate"]


def guide_data(dishes):
    return {
        "updated": "2026-12-01",
        "restaurants": [{
            "id": "R01",
            "name": "Fixture Kitchen",
            "city": "McAllen",
            "menus": [{
                "source": "https://fixture-kitchen.com/menu",
                "channel": "restaurant",
                "checked": "2026-12-01",
                "items": [{"dish": d, "price": None, "methods": []} for d in dishes],
            }],
        }],
    }


def fake_corpus(guide):
    return [it["dish"] for ix in guide.index.values() for it in ix["items"]]


def vector_for(text):
    out = []
    seed = text.encode()
    while len(out) < semantic.DIM:
        seed = hashlib.sha256(seed).digest()
        out += [(b - 127.5) / 127.5 for b in seed]
    return out[: semantic.DIM]


class Provider:
    def __init__(self):
        self.inputs = []
        self.headers = []
        self.status = 200

    def __call__(self, host, port=None, timeout=None, context=None):
        provider = self
        sent = {}

        class Response:
            def __init__(self, status, body):
                self.status, self._body = status, body

            def getheader(self, name, default=None):
                return default

            def read(self, n):
                chunk, self._body = self._body[:n], self._body[n:]
                return chunk

        class Conn:
            def request(self, method, path, body=None, headers=None):
                assert (host, port, method, path) == ("api.openai.com", 443, "POST", "/v1/embeddings")
                sent["input"] = json.loads(body)["input"]
                provider.inputs.append(sent["input"])
                provider.headers.append(headers)

            def getresponse(self):
                rows = [{"object": "embedding", "index": i, "embedding": vector_for(t)}
                        for i, t in enumerate(sent["input"])]
                body = json.dumps({"object": "list", "data": rows, "model": semantic.MODEL}).encode()
                return Response(provider.status, body)

            def close(self):
                pass

        return Conn()


class BuildIndexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.write_data(DISHES)
        self.index = os.path.join(self.root, semantic.INDEX_NAME)
        self.provider = Provider()
        for patcher in (
            mock.patch.object(http.client, "HTTPSConnection", self.provider),
            mock.patch.object(bi.discovery, "corpus", fake_corpus, create=True),
            mock.patch.object(bi, "BATCH", 2),
            mock.patch.dict(os.environ, {bi.KEY_ENV: KEY}, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_data(self, dishes):
        with open(os.path.join(self.root, "data.json"), "w") as fh:
            json.dump(guide_data(dishes), fh)

    def run_main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bi.main(["--root", self.root, *extra])
        self.assertNotIn(KEY, out.getvalue() + err.getvalue())
        return code, out.getvalue() + err.getvalue()

    def test_build_then_check(self):
        code, text = self.run_main()
        self.assertEqual(code, 0, text)
        self.assertEqual(self.provider.inputs, [["Tacos al Pastor", "Pho Tai"], ["Tres Leches", "Brisket Plate"]])
        self.assertEqual(self.provider.headers[0]["Authorization"], "Bearer " + KEY)
        with open(self.index, "rb") as fh:
            vectors = semantic.unpack(fh.read(), DISHES)
        self.assertEqual(len(vectors), 4)
        self.assertEqual(sorted(os.listdir(self.root)), ["data.json", semantic.INDEX_NAME])
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(self.run_main("--check")[0], 0)
        self.assertEqual(len(self.provider.inputs), 2, "--check makes no request")

    def test_check_refuses_changed_corpus_or_missing_index(self):
        self.assertEqual(self.run_main("--check")[0], 1)
        self.assertEqual(self.run_main()[0], 0)
        self.write_data(DISHES + ["Elote"])
        code, text = self.run_main("--check")
        self.assertEqual(code, 1)
        self.assertIn("does not match", text)

    def test_only_the_dedicated_build_key(self):
        for env in ({}, {"OPENAI_API_KEY": KEY}, {"VALLEY_TABLE_OPENAI_KEY_FILE": "/k"}, {bi.KEY_ENV: "short"}):
            with self.subTest(env=sorted(env)), mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(self.provider.inputs, [])
        self.assertFalse(os.path.exists(self.index))

    def test_failure_keeps_existing_index(self):
        self.assertEqual(self.run_main()[0], 0)
        with open(self.index, "rb") as fh:
            before = fh.read()
        self.write_data(DISHES + ["Elote"])
        for status in (500, 429):
            self.provider.status = status
            code, text = self.run_main()
            self.assertEqual(code, 1)
            self.assertNotIn("Elote", text)
        with open(self.index, "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(sorted(os.listdir(self.root)), ["data.json", semantic.INDEX_NAME])

    def test_rebuild_replaces_index(self):
        self.assertEqual(self.run_main()[0], 0)
        self.write_data(DISHES + ["Elote"])
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.run_main("--check")[0], 0)

    def test_bad_data_is_refused(self):
        with open(os.path.join(self.root, "data.json"), "w") as fh:
            fh.write("{not json")
        self.assertEqual(self.run_main()[0], 1)
        self.write_data([])
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(self.provider.inputs, [])


if __name__ == "__main__":
    unittest.main()
