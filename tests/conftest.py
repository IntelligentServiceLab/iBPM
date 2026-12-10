"""Existing regression fixtures explicitly exercise loopback legacy compatibility.

Session/ownership tests select session mode themselves; production defaults remain session.
"""
import os

os.environ.setdefault('AUTH_MODE', 'legacy_local')
