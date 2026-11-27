"""Unit tests for the lab's standard-library tools. Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

import resp  # noqa: E402


class KeySlotTest(unittest.TestCase):
    def test_matches_the_cluster_specification_vectors(self):
        # CRC16/XMODEM("123456789") = 0x31C3; 0x31C3 % 16384 = 12739.
        self.assertEqual(resp.key_slot("123456789"), 12739)
        self.assertEqual(resp.key_slot("foo"), 12182)

    def test_hash_tags_select_the_tagged_part(self):
        self.assertEqual(resp.key_slot("{user1000}.following"), resp.key_slot("user1000"))
        self.assertEqual(resp.key_slot("foo{}{bar}"), resp.key_slot("foo{}{bar}"))
        # An empty tag hashes the whole key.
        self.assertNotEqual(resp.key_slot("foo{}{bar}"), resp.key_slot("bar"))
        self.assertEqual(resp.key_slot("foo{{bar}}zap"), resp.key_slot("{bar"))


class EncodeTest(unittest.TestCase):
    def test_encodes_strings_bytes_and_numbers_as_bulk_strings(self):
        self.assertEqual(
            resp._encode(["SET", b"k", 42]),
            b"*3\r\n$3\r\nSET\r\n$1\r\nk\r\n$2\r\n42\r\n",
        )


class SummarizeTest(unittest.TestCase):
    def test_counts_matches_per_strategy_and_lists_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "matrix.csv"
            rows = [
                ("standalone", "off", "off", "9.2", "native", "MATCH", "20"),
                ("standalone", "off", "off", "9.2", "riot-struct", "MISMATCH", "15"),
                ("cluster", "on", "on", "9.2", "native", "MATCH", "70"),
            ]
            with path.open("w", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["topology", "tls", "acl", "valkey", "strategy", "result", "seconds"])
                writer.writerows(rows)
            (Path(tmp) / "logs").mkdir()
            output = subprocess.run(
                [sys.executable, str(TOOLS / "summarize.py"), str(path)],
                check=True, capture_output=True, text=True,
            ).stdout
        self.assertIn("2 of 3 runs matched", output)
        self.assertIn("| native | 2/2 |", output)
        self.assertIn("| riot-struct | 0/1 |", output)
        self.assertIn("| standalone | off | off | 9.2 | riot-struct | MISMATCH |", output)


if __name__ == "__main__":
    unittest.main()
