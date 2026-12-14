import unittest
from ledger import build, digest, trace, verify


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.blocks = build()
        self.target = self.blocks[-1]["transactions"][0]["id"]

    def test_case(self):
        result = trace(self.blocks, self.target, 3)
        self.assertEqual([e["units"] for e in result["edges"]], [900, 550, 350, 800, 500])
        self.assertFalse(result["truncated"])
        self.assertEqual(len(result["transactions"]), 6)

    def test_cutoff(self):
        self.assertTrue(trace(self.blocks, self.target, 1)["truncated"])

    def test_tampering(self):
        self.blocks[0]["transactions"][0]["outputs"][0]["units"] += 1
        with self.assertRaisesRegex(ValueError, "hash"):
            verify(self.blocks)

    def test_double_spend_after_rehash(self):
        block = self.blocks[-1]
        tx = block["transactions"][0]
        tx["inputs"] *= 2
        tx["id"] = digest({k:v for k,v in tx.items() if k != "id"})
        block["hash"] = digest({k:v for k,v in block.items() if k != "hash"})
        with self.assertRaisesRegex(ValueError, "spent"):
            verify(self.blocks)


if __name__ == "__main__":
    unittest.main()
