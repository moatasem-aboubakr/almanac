"""Worker process: claims jobs, runs their handlers, renews leases and shuts down gracefully."""

from __future__ import annotations

import os
import signal
import socket
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import FrameType

import structlog
from sqlalchemy import Engine

from almanac.jobs import queue
from almanac.jobs.queue import ClaimedJob

log = structlog.get_logger(__name__)


class Retryable(Exception):
    """A transient failure (for example SMTP down): the job is retried with backoff."""


class Shutdown(Exception):
    """Raised inside a handler when the worker is stopping; the job is released, not failed."""


class LeaseLost(Exception):
    """Another worker took the job over after this one's lease expired."""


@dataclass(slots=True)
class JobContext:
    """What a handler gets besides the job: a way to check whether it should stop."""

    stop_event: threading.Event
    lease_lost: threading.Event

    def check(self) -> None:
        if self.lease_lost.is_set():
            raise LeaseLost
        if self.stop_event.is_set():
            raise Shutdown


Handler = Callable[[ClaimedJob, JobContext], bool]
"""A handler returns True when the job's payload should be redacted after success."""

DeadHook = Callable[[ClaimedJob, str], None]
"""Called with the job and the reason after a job of its kind is marked dead, whether its handler failed on
the last attempt or the worker died during it (the lease expired and the handler never ran again). It
records the failure on whatever the job was working on, so nothing stays "running" forever."""


class Worker:
    def __init__(
        self,
        engine: Engine,
        handlers: Mapping[str, Handler],
        *,
        lease_seconds: int,
        poll_seconds: float,
        on_dead: Mapping[str, DeadHook] | None = None,
    ) -> None:
        self.engine = engine
        self.handlers = handlers
        self.on_dead = dict(on_dead or {})
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds
        self.name = f"{socket.gethostname()}:{os.getpid()}"
        self.stop_event = threading.Event()

    def install_signal_handlers(self) -> None:
        def _stop(signum: int, frame: FrameType | None) -> None:
            log.info("worker.stopping", signal=signum)
            self.stop_event.set()

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)

    def run(self) -> None:
        log.info("worker.started", worker=self.name, kinds=sorted(self.handlers))
        while not self.stop_event.is_set():
            if not self.run_once():
                self.stop_event.wait(self.poll_seconds)
        log.info("worker.stopped", worker=self.name)

    def run_once(self) -> bool:
        """Claim and run one job. Returns False when the queue was empty."""
        job = queue.claim(self.engine, self.name, lease_seconds=self.lease_seconds)
        if job is None:
            return False
        if job.attempts > job.max_attempts:
            self._fail(job, "lease expired after the last attempt", retryable=False)
            return True
        handler = self.handlers.get(job.kind)
        if handler is None:
            self._fail(job, f"no handler for job kind {job.kind!r}", retryable=False)
            return True

        lease_lost = threading.Event()
        context = JobContext(stop_event=self.stop_event, lease_lost=lease_lost)
        finished = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job, finished, lease_lost), daemon=True)
        beat.start()
        started = time.perf_counter()
        bound = log.bind(job_id=job.id, kind=job.kind, attempt=job.attempts)
        try:
            redact = handler(job, context)
        except Shutdown:
            queue.release(self.engine, job, self.name)
            bound.info("job.released")
        except LeaseLost:
            bound.warning("job.lease_lost")
        except Retryable as exc:
            status = self._fail(job, str(exc))
            bound.warning("job.failed", status=status, error=str(exc))
        except Exception as exc:
            status = self._fail(job, f"{type(exc).__name__}: {exc}")
            bound.exception("job.error", status=status)
        else:
            queue.complete(self.engine, job, self.name, redact_payload=redact)
            bound.info("job.succeeded", seconds=round(time.perf_counter() - started, 3))
        finally:
            finished.set()
            beat.join()
        return True

    def _fail(self, job: ClaimedJob, error: str, *, retryable: bool = True) -> str:
        """Record a failure; when the job is now dead, run its kind's :data:`DeadHook`."""
        status = queue.fail(self.engine, job, self.name, error, retryable=retryable)
        hook = self.on_dead.get(job.kind)
        if status == "dead" and hook is not None:
            try:
                hook(job, error)
            except Exception:
                # The job is dead either way; the hook's failure is logged for an operator.
                log.exception("job.dead_hook_failed", job_id=job.id, kind=job.kind)
        return status

    def _heartbeat(self, job: ClaimedJob, finished: threading.Event, lease_lost: threading.Event) -> None:
        interval = self.lease_seconds / 3
        while not finished.wait(interval):
            try:
                renewed = queue.heartbeat(self.engine, job, self.name, lease_seconds=self.lease_seconds)
            except Exception:
                # A transient database error: keep working and try again; the lease still has 2/3 left.
                log.warning("job.heartbeat_failed", job_id=job.id, exc_info=True)
                continue
            if not renewed:
                lease_lost.set()
                return
