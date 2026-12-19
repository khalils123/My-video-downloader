#!/usr/bin/env python3
"""Remove expired completed and failed Media Tools jobs."""

from media_tools import cleanup_old


if __name__ == "__main__":
    cleanup_old()
