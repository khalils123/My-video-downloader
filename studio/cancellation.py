"""Cooperative cancellation when a distributed processing lease is lost."""
from contextvars import ContextVar

lease_cancelled = ContextVar('studio_lease_cancelled', default=None)


def check():
    event = lease_cancelled.get()
    if event is not None and event.is_set():
        raise ValueError('Processing capacity lease lost. Retry this project.')
