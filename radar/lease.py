"""One run at a time, also when a run on this computer and one on GitHub use the same database."""
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import timedelta

from .util import iso, now_utc

MINUTES = 15  # a run that was killed blocks the next one for at most this long


class Busy(Exception):
    """Another run is still writing."""


@contextmanager
def only_run(storage, wait_minutes, log, sleep=time.sleep, clock=now_utc):
    holder, waited = uuid.uuid4().hex, 0
    take = lambda: storage.take_lease(holder, iso(clock()), iso(clock() + timedelta(minutes=MINUTES)))  # noqa: E731
    while not take():
        if waited >= wait_minutes:
            raise Busy(f"Another run was still working after {wait_minutes} minutes, so this one did nothing.")
        if not waited:
            log("Another run is working. Waiting for it to finish.")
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
        yield
    finally:
        over.set()
        storage.end_lease(holder)
