"""Bounded event history with a single asynchronous SQLite writer."""

import asyncio
import json
import logging
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_COUNT = 500
MAX_BYTES = 64 * 1024 * 1024


class History:
    def __init__(self, path: Path):
        self.path = path
        self.index = {}
        self.pending = {}
        self.queue = asyncio.Queue(maxsize=16)
        self.worker = None
        self.revision = 0
        self.failures = 0

    def _read_index(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            self.path.chmod(0o600)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, started REAL,"
                " summary TEXT NOT NULL, payload BLOB NOT NULL)"
            )
            return {
                key: json.loads(summary)
                for key, summary in conn.execute(
                    "SELECT id, summary FROM events ORDER BY started DESC"
                )
            }

    async def start(self):
        self.index = await asyncio.to_thread(self._read_index)
        self.worker = asyncio.create_task(self._write_loop())

    def enqueue(self, trace):
        if self.queue.full():
            self.failures += 1
            return
        self.pending[trace.id] = trace
        self.index[trace.id] = trace.summary()
        self.revision += 1
        self.queue.put_nowait(trace)

    def _save(self, trace):
        export = trace.export()
        payload = zlib.compress(
            json.dumps(export, ensure_ascii=False, separators=(",", ":")).encode(), 3
        )
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO events VALUES (?,?,?,?)",
                (
                    trace.id,
                    trace.started,
                    json.dumps(export["info"], ensure_ascii=False),
                    payload,
                ),
            )
            obsolete = []
            size = 0
            for i, (key, length) in enumerate(
                conn.execute(
                    "SELECT id, length(payload) FROM events ORDER BY started DESC"
                )
            ):
                size += length
                if size > MAX_BYTES or i >= MAX_COUNT:
                    obsolete.append((key,))
            conn.executemany("DELETE FROM events WHERE id=?", obsolete)
            return obsolete

    async def _write_loop(self):
        while True:
            trace = await self.queue.get()
            try:
                if trace is None:
                    return
                for (key,) in await asyncio.to_thread(self._save, trace):
                    self.index.pop(key, None)
                    self.revision += 1
            except Exception:
                self.index.pop(trace.id, None)
                self.revision += 1
                self.failures += 1
                logger.exception("Could not store event history")
            finally:
                if trace is not None:
                    self.pending.pop(trace.id, None)
                self.queue.task_done()

    def read(self, key):
        with closing(sqlite3.connect(self.path)) as conn:
            row = conn.execute(
                "SELECT payload FROM events WHERE id=?", (key,)
            ).fetchone()
            if row:
                return json.loads(zlib.decompress(row[0]))

    def _delete_all(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("DELETE FROM events")

    async def clear(self):
        await self.queue.join()
        await asyncio.to_thread(self._delete_all)
        self.index.clear()
        self.revision += 1
        self.failures = 0

    async def close(self):
        if self.worker:
            await self.queue.put(None)
            await self.worker
            self.worker = None
