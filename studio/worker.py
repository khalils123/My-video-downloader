"""python -m studio.worker --scheduler enables delayed capacity retries."""

from rq import Worker
from .config import connection
from .jobs import queue

if __name__ == "__main__":
    Worker([queue()], connection=connection()).work(with_scheduler=True)
