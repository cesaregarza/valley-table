#!/usr/bin/env python3
"""Offline builder for the Valley Table semantic menu index.

Embeds the exact ordered texts that discovery.corpus() derives from data.json
and writes menu.idx beside it. The key comes only from the environment variable
VALLEY_TABLE_OPENAI_API_KEY, and only when building. --check needs no key and
no network: it verifies that the existing index matches the current corpus.

    python3 -IB research/build_index.py --root site
    python3 -IB research/build_index.py --root site --check

An existing index is replaced only after the new one is complete and reads back.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import pathlib
import sys

# The reviewed site modules sit in ../site. --root only names where the data
# and index live, never an import path.
SITE_DIR = str(pathlib.Path(__file__).resolve().parent.parent / "site")
if SITE_DIR not in sys.path:
    sys.path.insert(0, SITE_DIR)

import discovery  # noqa: E402
import semantic  # noqa: E402
import server  # noqa: E402

KEY_ENV = "VALLEY_TABLE_OPENAI_API_KEY"
BATCH = 128
BATCH_TIMEOUT = 60.0
MAX_DATA_BYTES = 4_000_000
MAX_TEXT_CHARS = 2000


class BuildError(Exception):
    """A refusal. Messages never carry the key or provider text."""


def fail(message: str):
    raise BuildError(message)


def load_corpus(root: str) -> list[str]:
    try:
        with open(os.path.join(root, "data.json"), "rb") as fh:
            raw = fh.read(MAX_DATA_BYTES + 1)
    except OSError:
        fail("data.json: cannot read")
    if len(raw) > MAX_DATA_BYTES:
        fail("data.json: too large")
    try:
        guide = server.Guide(json.loads(raw), "")
    except (ValueError, TypeError, AttributeError):
        fail("data.json: not a valid guide")
    texts = discovery.corpus(guide)
    if not isinstance(texts, list) or not texts or not all(
        isinstance(t, str) and t.strip() and len(t) <= MAX_TEXT_CHARS for t in texts
    ):
        fail("corpus: expected a nonempty list of short texts")
    return texts


def index_path(root: str) -> str:
    return os.path.join(root, semantic.INDEX_NAME)


def check(root: str) -> str:
    texts = load_corpus(root)
    try:
        semantic.unpack(semantic.read_index(index_path(root)), texts)
    except OSError:
        fail("index: cannot read")
    except ValueError as exc:
        fail("index: %s" % exc)
    return "index matches %d texts" % len(texts)


def build(root: str) -> str:
    key = os.environ.get(KEY_ENV, "").strip()
    if not semantic.valid_key(key):
        fail("%s is missing or malformed" % KEY_ENV)
    texts = load_corpus(root)
    distinct = semantic.unique(texts)
    vectors: list = []
    for start in range(0, len(distinct), BATCH):
        try:
            vectors += semantic.request_embeddings(key, distinct[start : start + BATCH], timeout=BATCH_TIMEOUT)
        except semantic.Limited:
            fail("embedding request was rate limited")
        except semantic.Unavailable:
            fail("embedding request failed")
    try:
        blob = semantic.pack(texts, vectors)
        semantic.unpack(blob, texts)
    except ValueError as exc:
        fail("index: %s" % exc)
    write_index(index_path(root), blob)
    return "wrote %d bytes, %d vectors for %d texts" % (len(blob), len(distinct), len(texts))


def write_index(path: str, blob: bytes) -> None:
    """Write beside the target, read it back, then swap it in."""
    temp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(temp, "xb") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())
        with open(temp, "rb") as fh:
            if fh.read() != blob:
                raise OSError("read back differs")
        os.replace(temp, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        fail("index: cannot write")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build or check the Valley Table semantic menu index.")
    parser.add_argument("--root", required=True, help="site folder holding data.json and the index")
    parser.add_argument("--check", action="store_true", help="verify the index against the corpus, offline")
    args = parser.parse_args(argv)
    try:
        message = check(args.root) if args.check else build(args.root)
    except BuildError as exc:
        print("build_index: refused, %s" % exc, file=sys.stderr)
        return 1
    print("build_index: %s" % message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
