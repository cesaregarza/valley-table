"""Tests for site/semantic.py. Run with
python3 -B -m unittest discover -s tests
The provider is a fake in this file and keys are temporary fixtures. No request
leaves the process.
"""

import hashlib
import http.client
import json
import os
import pathlib
import ssl
import sys
import tempfile
import threading
import time
import traceback
import unittest
from unittest import mock

SITE = pathlib.Path(__file__).resolve().parent.parent / "site"
sys.path.insert(0, str(SITE))

import semantic  # noqa: E402

KEY = "fixture_" + "k" * 40


def vector_for(text: str) -> list[float]:
    """A deterministic pseudo-random DIM vector for a text."""
    out = []
    seed = text.encode()
    while len(out) < semantic.DIM:
        seed = hashlib.sha256(seed).digest()
        out += [(b - 127.5) / 127.5 for b in seed]
    return out[: semantic.DIM]


def reply(inputs, vectors=None, **override):
    data = {
        "object": "list",
        "data": [
            {"object": "embedding", "index": i, "embedding": (vectors or {}).get(t) or vector_for(t)}
            for i, t in enumerate(inputs)
        ],
        "model": semantic.MODEL,
        "usage": {"prompt_tokens": 1, "total_tokens": 1},
    }
    data.update(override)
    return data


class FakeResponse:
    def __init__(self, status, body, headers):
        self.status = status
        self._body = body
        self._headers = headers

    def getheader(self, name, default=None):
        return self._headers.get(name, default)

    def read(self, n=-1):
        n = len(self._body) if n is None or n < 0 else n
        chunk, self._body = self._body[:n], self._body[n:]
        return chunk


class FakeProvider:
    """Stands in for http.client.HTTPSConnection. answer(inputs) returns
    (status, body bytes, headers) or raises."""

    def __init__(self):
        self.calls = []
        self.answer = lambda inputs: (200, json.dumps(reply(inputs)).encode(), {})

    def __call__(self, host, port=None, timeout=None, context=None, **extra):
        provider = self
        call = {"host": host, "port": port, "timeout": timeout, "context": context, "extra": extra}

        class Conn:
            def request(self, method, path, body=None, headers=None):
                call.update(method=method, path=path, body=body, headers=dict(headers or {}))
                provider.calls.append(call)

            def getresponse(self):
                status, body, headers = provider.answer(json.loads(call["body"])["input"])
                return FakeResponse(status, body, headers)

            def close(self):
                call["closed"] = True

        return Conn()


class ProviderCase(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider()
        patcher = mock.patch.object(http.client, "HTTPSConnection", self.provider)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_opaque(self, ctx):
        exc = ctx.exception
        text = "".join(traceback.format_exception(exc))
        self.assertNotIn(KEY, text)
        self.assertNotIn("provider detail", text)
        self.assertIsNone(exc.__cause__)


class IndexTests(unittest.TestCase):
    def test_round_trip_with_duplicates(self):
        texts = ["tacos al pastor", "pho", "tacos al pastor"]
        blob = semantic.pack(texts, [vector_for("tacos al pastor"), vector_for("pho")])
        vectors = semantic.unpack(blob, texts)
        self.assertEqual(len(vectors), 2)
        self.assertEqual(len(blob), semantic.HEAD.size + 2 * semantic.DIM + semantic.SEAL)
        self.assertEqual(max(abs(x) for x in vectors[0]), 127)

    def test_deterministic(self):
        texts = ["a dish", "b dish"]
        vecs = [vector_for(t) for t in texts]
        self.assertEqual(semantic.pack(texts, vecs), semantic.pack(texts, vecs))

    def test_size_budget_at_1400_dishes(self):
        texts = ["dish number %d" % i for i in range(1400)]
        blob = semantic.pack(texts, [vector_for(t) for t in texts])
        self.assertLess(len(blob), 475_000)

    def test_rejects_corrupt_truncated_and_mismatched(self):
        texts = ["one", "two", "three"]
        blob = semantic.pack(texts, [vector_for(t) for t in texts])
        flipped = bytearray(blob)
        flipped[semantic.HEAD.size + 5] ^= 1
        bad = [
            (bytes(flipped), texts),
            (blob[:-1], texts),
            (blob + b"\0", texts),
            (b"", texts),
            (blob, ["one", "three", "two"]),
            (blob, ["one", "two", "three", "one"]),
            (blob, ["one", "two", "Three"]),
            (blob, []),
        ]
        for data, corpus in bad:
            with self.subTest(corpus=corpus, size=len(data)), self.assertRaises(ValueError):
                semantic.unpack(data, corpus)

    def test_rejects_other_model_or_dimensions_even_when_resealed(self):
        texts = ["one", "two"]
        blob = semantic.pack(texts, [vector_for(t) for t in texts])

        def reseal(body):
            return body + hashlib.sha256(body).digest()

        body = blob[: -semantic.SEAL]
        model = body.replace(b"3-small", b"3-smalx", 1)
        head = list(semantic.HEAD.unpack_from(body))
        head[2] = 128
        dims = semantic.HEAD.pack(*head) + body[semantic.HEAD.size :]
        head[2] = semantic.DIM
        head[0] = b"VTMENU2\n"
        magic = semantic.HEAD.pack(*head) + body[semantic.HEAD.size :]
        for data in (model, dims, magic):
            with self.assertRaises(ValueError):
                semantic.unpack(reseal(data), texts)

    def test_quantize_rejects_bad_vectors(self):
        for bad in ([0.0] * semantic.DIM, [1.0] * (semantic.DIM - 1), [float("nan")] + [1.0] * 255,
                    [True] * semantic.DIM, [float("inf")] * semantic.DIM):
            with self.assertRaises(ValueError):
                semantic.quantize(bad)

    def test_pack_needs_one_vector_per_distinct_text(self):
        with self.assertRaises(ValueError):
            semantic.pack(["a", "b", "a"], [vector_for("a")] * 3)


class RequestTests(ProviderCase):
    def test_payload_is_fixed_and_minimal(self):
        out = semantic.request_embeddings(KEY, ["date night"], timeout=3)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(sum(x * x for x in out[0]), 1.0)
        (call,) = self.provider.calls
        self.assertEqual((call["host"], call["port"]), ("api.openai.com", 443))
        self.assertEqual((call["method"], call["path"]), ("POST", "/v1/embeddings"))
        self.assertEqual(call["timeout"], 3)
        self.assertIsInstance(call["context"], ssl.SSLContext)
        self.assertEqual(call["context"].verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(call["context"].check_hostname)
        self.assertEqual(json.loads(call["body"]), {
            "model": "text-embedding-3-small", "input": ["date night"],
            "dimensions": 256, "encoding_format": "float",
        })
        self.assertEqual(call["headers"], {
            "Authorization": "Bearer " + KEY, "Content-Type": "application/json",
            "Accept": "application/json", "User-Agent": "valley-table",
        })
        self.assertTrue(call["closed"])

    def test_rows_come_back_in_index_order(self):
        def answer(inputs):
            data = reply(inputs)
            data["data"].reverse()
            return 200, json.dumps(data).encode(), {}

        self.provider.answer = answer
        out = semantic.request_embeddings(KEY, ["a", "b", "c"], timeout=3)
        self.assertEqual(out, [semantic.unit(vector_for(t)) for t in "abc"])

    def test_bad_responses_are_unavailable(self):
        good = reply(["x"])
        row = good["data"][0]
        cases = {
            "status": lambda i: (500, b'{"error":"provider detail"}', {}),
            "redirect": lambda i: (301, b"", {"Location": "https://elsewhere.test/"}),
            "not json": lambda i: (200, b"provider detail", {}),
            "nan": lambda i: (200, json.dumps(good).replace(str(row["embedding"][0]), "NaN", 1).encode(), {}),
            "model": lambda i: (200, json.dumps(reply(i, model="other")).encode(), {}),
            "count": lambda i: (200, json.dumps(reply(i + ["y"])).encode(), {}),
            "none": lambda i: (200, json.dumps(reply([])).encode(), {}),
            "dims": lambda i: (200, json.dumps(reply(i, {"x": [0.1] * 128})).encode(), {}),
            "zero": lambda i: (200, json.dumps(reply(i, {"x": [0.0] * 256})).encode(), {}),
            "strings": lambda i: (200, json.dumps(reply(i, {"x": ["1"] * 256})).encode(), {}),
            "index": lambda i: (200, json.dumps({**good, "data": [{**row, "index": 1}]}).encode(), {}),
            "bool index": lambda i: (200, json.dumps({**good, "data": [{**row, "index": False}]}).encode(), {}),
            "long header": lambda i: (200, json.dumps(good).encode(), {"Content-Length": "99999999"}),
            "long body": lambda i: (200, b" " * 20_000 + json.dumps(good).encode(), {}),
            "gzip": lambda i: (200, json.dumps(good).encode(), {"Content-Encoding": "gzip"}),
            "list": lambda i: (200, b"[]", {}),
        }
        for name, answer in cases.items():
            self.provider.answer = answer
            with self.subTest(name), self.assertRaises(semantic.Unavailable) as ctx:
                semantic.request_embeddings(KEY, ["x"], timeout=3)
            self.assert_opaque(ctx)

    def test_network_errors_are_unavailable(self):
        def boom(inputs):
            raise OSError("provider detail " + KEY)

        self.provider.answer = boom
        with self.assertRaises(semantic.Unavailable) as ctx:
            semantic.request_embeddings(KEY, ["x"], timeout=3)
        self.assert_opaque(ctx)

    def test_rate_limit_is_limited(self):
        self.provider.answer = lambda i: (429, b'{"error":"provider detail"}', {})
        with self.assertRaises(semantic.Limited) as ctx:
            semantic.request_embeddings(KEY, ["x"], timeout=3)
        self.assert_opaque(ctx)

    def test_bad_key_or_input_never_calls(self):
        for key, texts in ((None, ["x"]), ("short", ["x"]), ("bad key\r\nX: y" + "k" * 30, ["x"]), (KEY, []), (KEY, [""])):
            with self.assertRaises(semantic.Unavailable):
                semantic.request_embeddings(key, texts, timeout=3)
        self.assertEqual(self.provider.calls, [])


class EmbeddingsTests(ProviderCase):
    TEXTS = ["Comfort food: chicken fried steak", "Sweet tooth: tres leches", "Comfort food: chicken fried steak"]

    def setUp(self):
        super().setUp()
        self.clock = 1000.0
        for patcher in (
            mock.patch.object(semantic, "_now", lambda: self.clock),
            mock.patch.object(semantic, "_GATE", semantic.Gate()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.key_file = os.path.join(self.root, "key")
        with open(self.key_file, "w") as fh:
            fh.write(KEY + "\n")
        self.distinct = semantic.unique(self.TEXTS)
        with open(os.path.join(self.root, semantic.INDEX_NAME), "wb") as fh:
            fh.write(semantic.pack(self.TEXTS, [vector_for(t) for t in self.distinct]))
        env = mock.patch.dict(os.environ, {semantic.KEY_FILE_ENV: self.key_file}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def make(self, texts=None):
        return semantic.Embeddings(self.root, self.TEXTS if texts is None else texts)

    def test_scores_every_text_in_order(self):
        self.provider.answer = lambda i: (200, json.dumps(reply(i, {i[0]: vector_for(self.TEXTS[1])})).encode(), {})
        emb = self.make()
        self.assertTrue(emb.available)
        self.assertEqual(self.provider.calls, [], "construction makes no request")
        sims = emb.nearest("  Something   SWEET ")
        self.assertEqual(len(sims), 3)
        self.assertEqual(sims[0], sims[2])
        self.assertAlmostEqual(sims[1], 1.0, places=2)
        self.assertLess(sims[0], 0.5)
        (call,) = self.provider.calls
        self.assertEqual(json.loads(call["body"])["input"], ["something sweet"])

    def test_cache_by_normalized_phrase(self):
        emb = self.make()
        first = emb.nearest("Comfort Food")
        self.assertEqual(emb.nearest("  comfort\tfood "), first)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertNotIn("comfort food", repr(list(emb._cache)))
        self.clock += semantic.CACHE_TTL + 1
        emb.nearest("comfort food")
        self.assertEqual(len(self.provider.calls), 2)

    def test_cache_is_bounded(self):
        emb = self.make()
        for i in range(semantic.CACHE_SIZE + 50):
            emb._store(b"%d" % i, [0.0])
        self.assertEqual(len(emb._cache), semantic.CACHE_SIZE)

    def test_minute_quota_counts_failures(self):
        emb = self.make()
        self.provider.answer = lambda i: (500, b"", {})
        for n in range(semantic.PER_MINUTE):
            with self.assertRaises(semantic.Unavailable):
                emb.nearest("phrase %d" % n)
        with self.assertRaises(semantic.Limited):
            emb.nearest("one more")
        self.assertEqual(len(self.provider.calls), semantic.PER_MINUTE)
        self.clock += 60
        self.provider.answer = FakeProvider().answer
        emb.nearest("one more")
        self.assertEqual(len(self.provider.calls), semantic.PER_MINUTE + 1)

    def test_day_quota(self):
        emb = self.make()
        for n in range(semantic.PER_DAY):
            if n and n % semantic.PER_MINUTE == 0:
                self.clock += 61
            emb.nearest("phrase %d" % n)
        self.clock += 61
        with self.assertRaises(semantic.Limited):
            emb.nearest("over the day")
        self.assertEqual(len(self.provider.calls), semantic.PER_DAY)
        self.clock += 86400
        emb.nearest("next day")

    def test_quota_is_per_process_not_per_instance(self):
        a, b = self.make(), self.make()
        for n in range(semantic.PER_MINUTE):
            (a if n % 2 else b).nearest("phrase %d" % n)
        with self.assertRaises(semantic.Limited):
            a.nearest("another")

    def test_concurrency_cap(self):
        emb = self.make()
        started, release = threading.Semaphore(0), threading.Event()
        normal = self.provider.answer

        def slow(inputs):
            started.release()
            release.wait(5)
            return normal(inputs)

        self.provider.answer = slow
        threads = [threading.Thread(target=emb.nearest, args=("slow %d" % n,)) for n in range(2)]
        for t in threads:
            t.start()
        self.assertTrue(started.acquire(timeout=5) and started.acquire(timeout=5))
        with self.assertRaises(semantic.Limited):
            emb.nearest("third")
        release.set()
        for t in threads:
            t.join(5)
        self.assertEqual(len(self.provider.calls), 2)
        emb.nearest("third")

    def test_stalled_call_is_bounded_and_keeps_its_slot(self):
        emb = self.make()
        release = threading.Event()
        normal = self.provider.answer

        def stalled(inputs):
            release.wait(10)
            return normal(inputs)

        self.provider.answer = stalled
        hook = mock.patch.object(threading, "excepthook")
        excepthook = hook.start()
        self.addCleanup(hook.stop)
        self.addCleanup(release.set)
        with mock.patch.object(semantic, "QUERY_TIMEOUT", 0.2):
            for n in range(semantic.CONCURRENCY):
                started = time.monotonic()
                with self.assertRaises(semantic.Unavailable) as ctx:
                    emb.nearest("stalled %d" % n)
                self.assertLess(time.monotonic() - started, 2)
                self.assert_opaque(ctx)
            with self.assertRaises(semantic.Limited):
                emb.nearest("over the cap")
            self.assertEqual(len(self.provider.calls), semantic.CONCURRENCY)
            release.set()
            deadline = time.monotonic() + 5
            while semantic._GATE._busy and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(semantic._GATE._busy, 0)
            self.assertEqual(len(emb.nearest("after release")), 3)
        self.assertEqual(len(self.provider.calls), semantic.CONCURRENCY + 1)
        excepthook.assert_not_called()

    def test_unusable_queries_never_call(self):
        emb = self.make()
        for query in ("", "   ", "\x00\x01", "x" * (semantic.MAX_QUERY_CHARS + 1), None, 5):
            with self.assertRaises(semantic.Unavailable):
                emb.nearest(query)
        self.assertEqual(self.provider.calls, [])

    def test_key_problems_make_it_unavailable(self):
        def unavailable():
            emb = self.make()
            self.assertFalse(emb.available)
            self.assertEqual(emb.problem, "key")
            with self.assertRaises(semantic.Unavailable) as ctx:
                emb.nearest("tacos")
            self.assert_opaque(ctx)

        cases = [
            {},
            {semantic.KEY_FILE_ENV: "key"},
            {semantic.KEY_FILE_ENV: os.path.join(self.root, "missing")},
            {"VALLEY_TABLE_OPENAI_API_KEY": KEY, "OPENAI_API_KEY": KEY},
        ]
        for env in cases:
            with self.subTest(env=sorted(env)), mock.patch.dict(os.environ, env, clear=True):
                unavailable()
        for content in (b"", b"short", b"has space " + b"k" * 30, b"k" * 600, b"\xff" * 30):
            with self.subTest(content=content[:10]):
                with open(self.key_file, "wb") as fh:
                    fh.write(content)
                unavailable()
        self.assertEqual(self.provider.calls, [])

    def test_index_problems_make_it_unavailable(self):
        path = os.path.join(self.root, semantic.INDEX_NAME)
        with open(path, "rb") as fh:
            blob = fh.read()
        for texts, data in (
            (["Sweet tooth: tres leches"], blob),
            (self.TEXTS, blob[:-3]),
            (self.TEXTS, blob[:100] + bytes([blob[100] ^ 1]) + blob[101:]),
            (self.TEXTS, None),
            ([1, 2], blob),
        ):
            if data is None:
                os.replace(path, path + ".away")
            else:
                with open(path, "wb") as fh:
                    fh.write(data)
            emb = self.make(texts)
            self.assertFalse(emb.available)
            self.assertEqual(emb.problem, "index")
            with self.assertRaises(semantic.Unavailable):
                emb.nearest("tacos")
            if data is None:
                os.replace(path + ".away", path)
        self.assertEqual(self.provider.calls, [])

    def test_key_value_never_in_object_text(self):
        emb = self.make()
        self.assertNotIn(KEY, repr(emb))
        self.assertNotIn(KEY, str(emb.problem))


if __name__ == "__main__":
    unittest.main()
