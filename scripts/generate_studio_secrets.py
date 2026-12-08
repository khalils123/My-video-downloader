#!/usr/bin/env python3
"""Writes secrets to a new, mode-0600 file; never prints the password or hash."""
import getpass
import os
import secrets
import sys
from werkzeug.security import generate_password_hash

if len(sys.argv) != 2:
    raise SystemExit('Usage: python scripts/generate_studio_secrets.py /outside/repository/studio-secrets.env')
password = getpass.getpass('Private studio password (at least 16 characters): ')
if len(password) < 16 or password != getpass.getpass('Confirm password: '):
    raise SystemExit('Password too short or confirmation did not match.')
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as output:
    output.write('STUDIO_SECRET_KEY=' + secrets.token_hex(32) + '\n')
    output.write('STUDIO_PASSWORD_HASH=' + generate_password_hash(password) + '\n')
print('Secret file created. Merge it into the protected service environment file.')
