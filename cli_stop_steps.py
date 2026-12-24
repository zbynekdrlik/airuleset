"""A program of several steps that a person may stop, but never in the middle of a step (#1434)."""
import contextlib
import signal
import threading

_STOPS = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
_stop = {"came": False, "waiting": False}


def _on_stop(_signum, _frame):
    first, _stop["came"] = not _stop["came"], True
    if first and _stop["waiting"]:
        raise KeyboardInterrupt


@contextlib.contextmanager
def steps():
    """Inside, a stop (Ctrl-C, a closed terminal, a shutdown) ends only a long wait
    (``waiting``): at once, or the next one when it comes between two. So no step is cut
    half done, and a second stop changes nothing. The old handlers come back afterwards:
    an ignored signal would be inherited by every program started later."""
    before = {}
    if threading.current_thread() is threading.main_thread():
        _stop.update(came=False, waiting=False)
        before = {s: signal.signal(s, _on_stop) or signal.SIG_DFL for s in _STOPS}
    try:
        yield
    finally:
        for s, was in before.items():
            signal.signal(s, was)


@contextlib.contextmanager
def waiting():
    _stop["waiting"] = True
    try:
        if _stop["came"]:
            raise KeyboardInterrupt
        yield
    finally:
        _stop["waiting"] = False
