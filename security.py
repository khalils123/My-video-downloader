"""Shared boundary checks for legacy downloader inputs and local files."""

import ipaddress
import os
from pathlib import Path
import re
import socket
from urllib.parse import urlsplit


def public_url(url):
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\x00-\x20\\]", url):
        return False
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 80, 443)
        ):
            return False
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443)
        return bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses)
    except (ValueError, OSError):
        return False


def contained(path, root):
    try:
        resolved = Path(path).resolve()
        return resolved.is_relative_to(Path(root).resolve()) and resolved != Path(root).resolve()
    except (ValueError, OSError):
        return False


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
