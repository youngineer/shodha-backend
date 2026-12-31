"""One run at a time, also when a run on this computer and one on GitHub use the same database."""
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import timedelta

from .util import iso, now_utc

MINUTES = 15  # a run that was killed blocks the next one for at most this long
QUEUE = "run_waiting"
QUEUE_MINUTES = 3  # longer than the pause between two attempts, so a run that still waits is always in the queue


class Busy(Exception):
    """Another run is still writing."""


@contextmanager
def only_run(storage, wait_minutes, log, sleep=time.sleep, clock=now_utc, gives_way=False):
    """Hold the lease. Yields a function that tells whether another run needs the database.

    A run that `gives_way` lets runs in the queue go first and never queues itself, so two of them cannot stop each other.
    """
    holder, waited = uuid.uuid4().hex, 0
    take = lambda: storage.take_lease(holder, iso(clock()), iso(clock() + timedelta(minutes=MINUTES)))  # noqa: E731

    def others_wait():
        queued = storage.load_doc(QUEUE)
        return queued.get("holder") != holder and queued.get("until", "") > iso(clock())

    while gives_way and others_wait() or not take():
        if waited >= wait_minutes:
            raise Busy(f"Another run was still working after {wait_minutes} minutes, so this one did nothing.")
        if not waited:
            log("Another run is working. Waiting for it to finish.")
        if not gives_way:
            storage.save_doc(QUEUE, {"holder": holder, "until": iso(clock() + timedelta(minutes=QUEUE_MINUTES))})
        sleep(60)
        waited += 1
    over = threading.Event()

    def renew():
        while not over.wait(MINUTES * 60 / 3):
            try:
                take()
            except Exception as exc:  # the next renewal may work, and the run itself reports a lost database
                log(f"The run lease was not renewed ({type(exc).__name__}).")

    threading.Thread(target=renew, daemon=True).start()
    try:
        yield lambda: others_wait() or not take()  # a laptop that slept may have lost the lease
    finally:
        over.set()
        storage.end_lease(holder)
