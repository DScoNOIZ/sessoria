"""Sidecar cache config: env-driven dir/TTL and pruning of stale sidecars."""

import fcntl
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import fts

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run_with_env(code, **env):
    """Import-time env is cached: probe in a fresh interpreter."""
    e = {k: v for k, v in os.environ.items()
         if not k.startswith("SESSORIA_SIDECAR") and k != "XDG_CACHE_HOME"}
    e.update(env)
    proc = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=e,
                          capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return proc.stdout.strip()


class TestSidecarPathEnv(unittest.TestCase):
    """Case A: SESSORIA_SIDECAR_DIR moves the shared sidecar."""

    def test_sidecar_dir_override(self):
        out = _run_with_env(
            "from src.fts import SIDECAR_PATH; print(SIDECAR_PATH)",
            SESSORIA_SIDECAR_DIR="/tmp/xyz")
        self.assertEqual(out, "/tmp/xyz/search_sidecar.db")

    def test_sidecar_dir_falls_back_to_xdg_cache(self):
        out = _run_with_env(
            "from src.fts import SIDECAR_PATH; print(SIDECAR_PATH)",
            XDG_CACHE_HOME="/tmp/xdgcache")
        self.assertEqual(out, "/tmp/xdgcache/sessoria/search_sidecar.db")


class TestTTLEnv(unittest.TestCase):
    """Case B: SESSORIA_SIDECAR_TTL parsing with safe fallback."""

    def test_invalid_and_negative_ttl_fall_back(self):
        for bad in ("abc", "-5", ""):
            out = _run_with_env(
                "from src.bounds import SIDECAR_TTL_SEC; print(SIDECAR_TTL_SEC)",
                SESSORIA_SIDECAR_TTL=bad)
            self.assertEqual(out, "300", bad)

    def test_valid_ttl_overrides(self):
        out = _run_with_env(
            "from src.bounds import SIDECAR_TTL_SEC; print(SIDECAR_TTL_SEC)",
            SESSORIA_SIDECAR_TTL="42")
        self.assertEqual(out, "42")

    def test_max_age_invalid_falls_back(self):
        out = _run_with_env(
            "from src.bounds import SIDECAR_MAX_AGE_SEC; "
            "print(SIDECAR_MAX_AGE_SEC)",
            SESSORIA_SIDECAR_MAX_AGE="-1")
        self.assertEqual(out, "86400")


class TestPruneSidecars(unittest.TestCase):
    """Case C: old per-DB sidecars pruned; fresh and default kept."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="sessoria_prune_")
        self.dir = self.td.name
        self._orig_max_age = fts.SIDECAR_MAX_AGE_SEC
        fts.SIDECAR_MAX_AGE_SEC = 86400
        self.old = time.time() - (fts.SIDECAR_MAX_AGE_SEC + 100)

    def tearDown(self):
        fts.SIDECAR_MAX_AGE_SEC = self._orig_max_age
        self.td.cleanup()

    def _touch(self, name, age=None):
        path = os.path.join(self.dir, name)
        with open(path, "w") as fh:
            fh.write("x")
        if age is not None:
            os.utime(path, (age, age))
        return path

    def test_prunes_old_keeps_fresh_and_default(self):
        stale = self._touch("search_sidecar_dead.db", self.old)
        stale_lock = self._touch("search_sidecar_dead.db.lock", self.old)
        fresh = self._touch("search_sidecar_live.db")
        default = self._touch("search_sidecar.db", self.old)
        old_tmp = self._touch("search_sidecar.db.tmp.123",
                              time.time() - (fts.TMP_MAX_AGE_SEC + 100))
        fresh_tmp = self._touch("search_sidecar.db.tmp.456")
        fts.prune_sidecars(self.dir)
        self.assertFalse(os.path.exists(stale))
        self.assertFalse(os.path.exists(stale_lock))
        self.assertTrue(os.path.exists(fresh))
        self.assertTrue(os.path.exists(default))
        self.assertFalse(os.path.exists(old_tmp))
        self.assertTrue(os.path.exists(fresh_tmp))

    def test_skips_sidecar_whose_lock_is_held(self):
        db = self._touch("search_sidecar_busy.db", self.old)
        with open(db + ".lock", "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                fts.prune_sidecars(self.dir)
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
        self.assertTrue(os.path.exists(db))

    def test_missing_directory_never_raises(self):
        fts.prune_sidecars(os.path.join(self.dir, "no_such_dir"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
