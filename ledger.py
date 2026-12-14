"""Synthetic UTXO ledger. Values are integer training units."""
import hashlib
import json

from tracing import LocalSource, TransactionTrace


def digest(data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


class TrainingLedger:
    """Build and verify the deterministic UTXO training case."""

    def __init__(self, blocks=None):
        self.blocks = [] if blocks is None else blocks
        self._refs = {}

    def _add_block(self, rows):
        height = len(self.blocks)
        transactions = []
        for label, inputs, outputs in rows:
            body = {
                "label": label,
                "inputs": [[self._refs[name], index] for name, index in inputs],
                "outputs": [{"address": address, "units": units} for address, units in outputs],
            }
            tx = dict(body, id=digest(body))
            self._refs[label] = tx["id"]
            transactions.append(tx)
        previous = self.blocks[-1]["hash"] if self.blocks else "0" * 64
        header = dict(height=height, previous=previous, transactions=transactions)
        self.blocks.append(dict(header, hash=digest(header)))

    @classmethod
    def build(cls, extended=False):
        ledger = cls()
        ledger._add_block([
            ("North allocation", [], [("N-104", 800)]),
            ("West allocation", [], [("W-208", 500)]),
            ("East allocation", [], [("E-312", 250)]),
        ])
        ledger._add_block([
            ("North split", [("North allocation", 0)], [("R-410", 550), ("N-105", 250)]),
            ("West split", [("West allocation", 0)], [("R-520", 350), ("W-209", 150)]),
        ])
        ledger._add_block([
            ("Relay merge", [("North split", 0), ("West split", 0)], [("M-610", 900)]),
            ("East transfer", [("East allocation", 0)], [("E-313", 250)]),
        ])
        ledger._add_block([("Case receipt", [("Relay merge", 0)], [("C-740", 720), ("M-611", 180)])])
        if extended:
            ledger._add_block([
                ("Service deposit", [("Case receipt", 0)], [("D-850", 720)]),
                ("Reserve transfer", [("Case receipt", 1)], [("R-851", 180)]),
            ])
            ledger._add_block([("Deposit split", [("Service deposit", 0)], [("D-960", 600), ("D-961", 120)])])
        return ledger

    @property
    def transactions(self):
        return [dict(block=block["height"], block_hash=block["hash"],
                     coinbase=not tx["inputs"], fee=0, **tx)
                for block in self.blocks for tx in block["transactions"]]

    def verify(self):
        blocks = self.blocks
        if not blocks:
            raise ValueError("Empty ledger")
        previous = "0" * 64
        available, seen = {}, set()
        for height, block in enumerate(blocks):
            header = {k: v for k, v in block.items() if k != "hash"}
            if (height != block["height"] or previous != block["previous"]
                    or digest(header) != block["hash"]):
                raise ValueError(f"Block {height} hash or link mismatch")
            for tx in block["transactions"]:
                body = {k: v for k, v in tx.items() if k != "id"}
                if digest(body) != tx["id"] or tx["id"] in seen:
                    raise ValueError("Invalid or repeated transaction ID")
                seen.add(tx["id"])
                total = 0
                for ref in tx["inputs"]:
                    if tuple(ref) not in available:
                        raise ValueError("Missing or spent output")
                    total += available.pop(tuple(ref))
                outputs = tx["outputs"]
                if not outputs or any(type(o["units"]) is not int or o["units"] <= 0 for o in outputs):
                    raise ValueError("Invalid output")
                if height == 0 and tx["inputs"]:
                    raise ValueError("Genesis must contain allocations")
                if height and (not tx["inputs"] or total != sum(o["units"] for o in outputs)):
                    raise ValueError("Training units must balance")
                for i, out in enumerate(outputs):
                    available[tx["id"], i] = out["units"]
            previous = block["hash"]
        return previous

    def trace(self, target, depth, direction="backward", output=None):
        tip = self.verify()
        source = LocalSource(self.transactions, complete=True)
        report = TransactionTrace(source, target, depth, direction, output).report()
        return dict(report, case="CF-017", dataset="Synthetic UTXO training ledger", tip=tip,
                    asset="units", provenance="Verified local training ledger")


def build(extended=False):
    return TrainingLedger.build(extended).blocks


def verify(blocks):
    return TrainingLedger(blocks).verify()


def trace(blocks, target, depth, direction="backward", output=None):
    return TrainingLedger(blocks).trace(target, depth, direction, output)
