"""Local limits, cancellation, HTTP pooling and optional byte-for-byte evidence."""
import hashlib
import os
import re
import socket
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from http.client import HTTPSConnection, HTTPException
from pathlib import Path
from queue import Empty, LifoQueue, Full
from urllib.error import HTTPError

from tracing import SourceError


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def setting(name, default, low, high):
    value = int(os.getenv("CHAINLENS_" + name, default))
    if not low <= value <= high:
        raise ValueError(f"CHAINLENS_{name} must be between {low} and {high}.")
    return value


class Configuration:
    local_only = os.getenv("CHAINLENS_LOCAL_ONLY") == "1"
    evidence = os.getenv("CHAINLENS_EVIDENCE") == "1"
    budget = setting("REQUESTS", 120, 10, 500)
    cache_mb = setting("CACHE_MB", 24, 0, 512)
    evidence_mb = setting("EVIDENCE_MB", 64, 1, 2048)
    directory = Path(__file__).resolve().parent / ".chainlens"


class Cancelled(Exception):
    pass


class Operation:
    current = ContextVar("operation", default=None)
    registry = {}
    lock = threading.Lock()
    slots = threading.BoundedSemaphore(4)

    def __init__(self, token="", budget=None):
        if token and not re.fullmatch("[0-9a-f]{32}", token):
            raise ValueError("Invalid operation identifier.")
        self.token = token
        self.remaining = Configuration.budget if budget is None else budget
        if not 1 <= self.remaining <= Configuration.budget:
            raise ValueError(f"Choose a request budget from 1 to {Configuration.budget}.")
        self.state = "resume"
        self.condition = threading.Condition()
        self.connection = None
        self.sources = []
        self.issues = set()
        self.deadline = time.monotonic() + 90

    @contextmanager
    def run(self):
        with self.lock:
            if self.token and self.token in self.registry:
                raise ValueError("Operation already running.")
            if self.token:
                self.registry[self.token] = self
        key = self.current.set(self)
        try:
            yield self
        finally:
            self.current.reset(key)
            with self.lock:
                self.registry.pop(self.token, None)

    @classmethod
    def control(cls, token, action):
        with cls.lock:
            job = cls.registry.get(token)
        if not job or action not in ("pause", "resume", "cancel"):
            raise ValueError("No matching active operation.")
        with job.condition:
            if job.state != "cancel":
                job.state = action
            if action == "cancel" and job.connection is not None:
                sock = job.connection.sock
                if sock:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
            job.condition.notify_all()

    def checkpoint(self):
        with self.condition:
            start = time.monotonic()
            if not self.condition.wait_for(lambda: self.state != "pause", timeout=180):
                self.state = "cancel"
            self.deadline += time.monotonic() - start
            if self.state == "cancel":
                raise Cancelled("Operation cancelled.")
        if self.remaining <= 0 or time.monotonic() >= self.deadline:
            self.issues.add("Request budget or deadline reached. Results may be partial.")
            raise SourceError("Request budget or deadline reached.")
        self.remaining -= 1

    @classmethod
    @contextmanager
    def request(cls, connection=None):
        job = cls.current.get()
        if job:
            job.checkpoint()
        if not cls.slots.acquire(timeout=5):
            raise SourceError("Provider busy. Retry shortly.")
        try:
            if job:
                with job.condition:
                    if job.state == "cancel":
                        raise Cancelled("Operation cancelled.")
                    job.connection = connection
            yield job
        finally:
            if job:
                with job.condition:
                    job.connection = None
            cls.slots.release()


class Storage:
    lock = threading.RLock()

    @classmethod
    @contextmanager
    def database(cls, kind):
        with cls.lock:
            folder = Configuration.directory
            folder.mkdir(mode=0o700, exist_ok=True)
            with closing(sqlite3.connect(folder / (kind + ".sqlite3"))) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS records (source TEXT, retrieved TEXT, "
                           "expires REAL, sha256 TEXT, body BLOB)")
                db.execute("CREATE INDEX IF NOT EXISTS lookup ON records(source)")
                yield db

    @classmethod
    def read(cls, key):
        if not Configuration.cache_mb:
            return None
        with cls.database("cache") as db:
            row = db.execute("SELECT retrieved,sha256,body FROM records WHERE source=? AND expires>?",
                             (key, time.time())).fetchone()
            if row and hashlib.sha256(row[2]).hexdigest() == row[1]:
                cls.record(key, row[2], cached=row[0])
                return row[2]

    @classmethod
    def record(cls, key, body, ttl=0, cached=None):
        job = Operation.current.get()
        stamp = cached or now()
        digest = hashlib.sha256(body).hexdigest()
        if job:
            job.sources.append(dict(source=key, retrieved=stamp, sha256=digest, cached=bool(cached)))
        if cached:
            return
        for kind, enabled, capacity in (("evidence", Configuration.evidence, Configuration.evidence_mb),
                                         ("cache", ttl and Configuration.cache_mb, Configuration.cache_mb)):
            if not enabled:
                continue
            with cls.database(kind) as db:
                if kind == "cache":
                    db.execute("DELETE FROM records WHERE expires<=? OR source=?", (time.time(), key))
                used = db.execute("SELECT coalesce(sum(length(body)+length(source)+200),0) FROM records").fetchone()[0]
                room = capacity * 1048576 - len(body) - len(key) - 200
                if room < 0 or (kind == "evidence" and used > room):
                    if job and kind == "evidence":
                        job.issues.add("Evidence storage full. Original response not saved.")
                    continue
                while used > room:
                    row, size = db.execute("SELECT rowid,length(body)+length(source)+200 FROM records "
                                           "ORDER BY rowid LIMIT 1").fetchone()
                    db.execute("DELETE FROM records WHERE rowid=?", (row,))
                    used -= size
                db.execute("INSERT INTO records VALUES (?,?,?,?,?)", (key, stamp, time.time()+ttl, digest, body))


class PublicHTTP:
    pools = {host: LifoQueue(3) for host in ("blockstream.info", "litecoinspace.org")}

    @classmethod
    def get(cls, host, path, timeout, ttl=0):
        if Configuration.local_only:
            raise SourceError("Public lookups disabled by local-node-only mode.")
        pool = cls.pools[host]
        key = "https://" + host + path
        if ttl and not Configuration.evidence:
            cached = Storage.read(key)
            if cached is not None:
                return cached
        for attempt in range(3):
            wait = 0.4 * 2**attempt
            with Operation.request() as job:
                try:
                    conn = pool.get_nowait()
                except Empty:
                    conn = HTTPSConnection(host, timeout=timeout)
                try:
                    if job:
                        with job.condition:
                            job.connection = conn
                            if job.state == "cancel":
                                raise Cancelled("Operation cancelled.")
                    conn.request("GET", path, headers={"User-Agent": "ChainLens/3"})
                    response = conn.getresponse()
                    body = response.read(8_000_001)
                    if len(body) > 8_000_000:
                        raise SourceError("Explorer response exceeded the size limit.")
                    if job:
                        with job.condition:
                            job.connection = None
                            if job.state == "cancel":
                                raise Cancelled("Operation cancelled.")
                    if response.status == 200:
                        Storage.record(key, body, ttl)
                        if not response.will_close:
                            try:
                                pool.put_nowait(conn)
                                conn = None
                            except Full:
                                pass
                        return body
                    Storage.record(key, body)
                    retry = response.getheader("Retry-After") or ""
                    if retry.isdecimal():
                        wait = max(wait, int(retry))
                    if response.status not in (429, 502, 503, 504) or attempt == 2 or wait > 5 or (retry and not retry.isdecimal()):
                        if job and response.status in (429, 502, 503, 504):
                            job.remaining = 0
                            job.issues.add(f"HTTP {response.status}. Further provider requests stopped.")
                        raise HTTPError(key, response.status, response.reason, response.headers, None)
                except HTTPError:
                    raise
                except (OSError, HTTPException):
                    if attempt == 2:
                        if job:
                            job.remaining = 0
                            job.issues.add("Provider disconnected. Further requests stopped.")
                        raise
                finally:
                    if conn is not None:
                        conn.close()
            time.sleep(wait)
