"""Tests for helper utilities."""

import tempfile
from pathlib import Path

from idrac_automation.utils.helpers import (
    ensure_dir,
    sanitize_filename,
    timestamp_str,
)


class TestTimestampStr:
    def test_returns_string(self):
        ts = timestamp_str()
        assert isinstance(ts, str)

    def test_iso_format(self):
        ts = timestamp_str()
        assert "T" in ts or "-" in ts


class TestSanitizeFilename:
    def test_basic_sanitization(self):
        result = sanitize_filename("my file/name:test")
        assert "/" not in result
        assert ":" not in result

    def test_preserves_valid_chars(self):
        result = sanitize_filename("valid-name_123")
        assert result == "valid-name_123"

    def test_empty_string(self):
        result = sanitize_filename("")
        assert isinstance(result, str)

    def test_special_chars(self):
        result = sanitize_filename('<test>"file"?*.txt')
        assert "<" not in result
        assert ">" not in result
        assert "?" not in result
        assert "*" not in result


class TestEnsureDir:
    def test_creates_directory(self):
        tmpdir = Path(tempfile.mkdtemp()) / "sub" / "dir"
        assert not tmpdir.exists()
        ensure_dir(str(tmpdir))
        assert tmpdir.exists()

    def test_existing_directory(self):
        tmpdir = Path(tempfile.mkdtemp())
        assert tmpdir.exists()
        ensure_dir(str(tmpdir))
        assert tmpdir.exists()
