"""The scrambler's word pools are built once from the Brown corpus, then cached on disk."""
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server import config
from server.privacy import pos_scrambler as ps

ROOT = Path(__file__).resolve().parent.parent
FAKE_POOLS = {"NN": ["radio", "kettle"], "JJ": ["quiet"]}


class CorpusSpy:
    """Stands in for the slow corpus build and counts how often it runs."""

    def __init__(self):
        self.builds = 0

    def __call__(self):
        self.builds += 1
        return {tag: list(words) for tag, words in FAKE_POOLS.items()}


class TestLazyNltk(unittest.TestCase):
    def test_importing_pos_scrambler_does_not_import_nltk(self):
        code = "import sys; import server.privacy.pos_scrambler; print('nltk' in sys.modules)"
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                             check=True)
        self.assertEqual(out.stdout.strip(), "False")

    def test_missing_resource_that_cannot_be_downloaded_names_it_and_the_fix(self):
        import nltk
        with patch.object(nltk.data, "find", side_effect=LookupError("nope")), \
                patch.object(nltk, "download", return_value=False), \
                self.assertLogs("comack.scrambler", level="ERROR") as logs:
            with self.assertRaises(RuntimeError) as raised:
                ps._ensure("corpora/brown", "brown")
        self.assertIn("corpora/brown", str(raised.exception))
        self.assertIn("python -m nltk.downloader brown", str(raised.exception))
        self.assertIn("corpora/brown", logs.output[0])

    def test_download_error_is_reported_the_same_way(self):
        import nltk
        with patch.object(nltk.data, "find", side_effect=LookupError("nope")), \
                patch.object(nltk, "download", side_effect=OSError("offline")), \
                self.assertLogs("comack.scrambler", level="ERROR"):
            with self.assertRaises(RuntimeError) as raised:
                ps._ensure("taggers/averaged_perceptron_tagger_eng", "averaged_perceptron_tagger_eng")
        self.assertIn("averaged_perceptron_tagger_eng", str(raised.exception))
        self.assertIn("offline", str(raised.exception))

    def test_download_error_without_a_message_is_still_reported(self):
        import nltk
        with patch.object(nltk.data, "find", side_effect=LookupError("nope")), \
                patch.object(nltk, "download", side_effect=TimeoutError()), \
                self.assertLogs("comack.scrambler", level="ERROR"):
            with self.assertRaises(RuntimeError) as raised:
                ps._ensure("corpora/brown", "brown")
        self.assertIn("TimeoutError", str(raised.exception))


class TestPoolsCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.corpus = CorpusSpy()
        for target, name, value in ((config, "DATA_DIR", self.data_dir), (ps, "_build_pools", self.corpus)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        ps.pools.cache_clear()
        self.addCleanup(ps.pools.cache_clear)  # later tests get the real pools again

    def fresh_pools(self):
        """What a new server process would get: the in-memory cache is gone."""
        ps.pools.cache_clear()
        return ps.pools()

    def test_second_pools_build_reads_cache_without_touching_the_corpus(self):
        first = self.fresh_pools()
        second = self.fresh_pools()
        self.assertEqual(first, FAKE_POOLS)
        self.assertEqual(second, FAKE_POOLS)
        self.assertEqual(self.corpus.builds, 1)
        self.assertTrue(ps._cache_path().is_file())
        self.assertEqual(ps._cache_path().parent.parent, self.data_dir)

    def test_pools_are_built_once_per_process(self):
        self.assertIs(ps.pools(), ps.pools())
        self.assertEqual(self.corpus.builds, 1)

    def test_cache_is_invalidated_when_blocklist_or_mapping_changes(self):
        self.fresh_pools()
        original = ps._cache_path()
        with patch.object(ps, "BLOCKLIST", ps.BLOCKLIST | {"kettle"}):
            self.assertNotEqual(ps._cache_path(), original)
            self.fresh_pools()
            self.assertEqual(self.corpus.builds, 2)
        with patch.object(ps, "BROWN_TO_PENN", {**ps.BROWN_TO_PENN, "UH": "UH"}):
            self.assertNotEqual(ps._cache_path(), original)
            self.fresh_pools()
            self.assertEqual(self.corpus.builds, 3)
        with patch.object(ps, "AUXILIARIES", ps.AUXILIARIES | {"ought"}):
            self.assertNotEqual(ps._cache_path(), original)
        self.assertEqual(ps._cache_path(), original)
        self.fresh_pools()
        self.assertEqual(self.corpus.builds, 3)  # the unchanged key still hits its file

    def test_corrupt_cache_file_is_rebuilt(self):
        self.fresh_pools()
        for garbage in ("{not json", "[]", '{"NN": "radio"}', "{}"):
            with self.subTest(garbage=garbage):
                builds = self.corpus.builds
                ps._cache_path().write_text(garbage)
                self.assertEqual(self.fresh_pools(), FAKE_POOLS)
                self.assertEqual(self.corpus.builds, builds + 1)
                self.assertEqual(json.loads(ps._cache_path().read_text()), FAKE_POOLS)

    def test_unwritable_data_dir_still_returns_pools(self):
        blocker = self.data_dir / "cache"
        blocker.write_text("a file where the cache directory should go")
        self.assertEqual(self.fresh_pools(), FAKE_POOLS)

    def test_cache_directory_ignores_itself_in_git(self):
        self.fresh_pools()
        self.assertEqual((ps._cache_path().parent / ".gitignore").read_text().strip(), "*")


class TestInjectedRng(unittest.TestCase):
    TEXT = "Upon learning that Marita wants to use it for her radio at 555-1234, the gravity marinated."

    def test_scramble_text_is_deterministic_with_injected_rng(self):
        first = ps.scramble_text(self.TEXT, 1.0, rng=random.Random(7))
        second = ps.scramble_text(self.TEXT, 1.0, rng=random.Random(7))
        self.assertEqual(first, second)
        self.assertNotEqual(first, self.TEXT)
        self.assertNotEqual(first, ps.scramble_text(self.TEXT, 1.0, rng=random.Random(8)))

    def test_scramble_digits_is_deterministic_with_injected_rng(self):
        first = ps.scramble_digits("Call 555-867-5309.", rng=random.Random(3))
        self.assertEqual(first, ps.scramble_digits("Call 555-867-5309.", rng=random.Random(3)))
        self.assertNotEqual(first, "Call 555-867-5309.")

    def test_injected_rng_leaves_the_module_random_state_alone(self):
        random.seed(11)
        expected = random.random()
        random.seed(11)
        ps.scramble_text(self.TEXT, 1.0, rng=random.Random(7))
        self.assertEqual(random.random(), expected)


if __name__ == "__main__":
    unittest.main()
