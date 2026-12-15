"""Normalize block metadata and project transaction traces onto their blocks."""

import re
from collections import Counter
from typing import Protocol

from tracing import SourceError

BLOCK_HASH = re.compile(r"[0-9a-f]{64}")


class UnknownBlock(ValueError):
    """A requested block is absent from the selected source."""


class BlockSource(Protocol):
    def block(self, block_hash: str, *, full: bool = False) -> dict: ...


class BlockRecord:
    """Common metadata shape for Bitcoin Core and public explorer blocks."""

    @staticmethod
    def core(block):
        confirmations = block["confirmations"]
        return {
            "hash": block["hash"], "height": block["height"], "time": block["time"],
            "median_time": block.get("mediantime"), "confirmations": confirmations,
            "in_best_chain": confirmations >= 0, "previous_hash": block.get("previousblockhash"),
            "next_hash": block.get("nextblockhash"), "merkle_root": block.get("merkleroot"),
            "version": block.get("version"), "version_hex": block.get("versionHex"),
            "bits": block.get("bits"), "nonce": block.get("nonce"),
            "difficulty": str(block["difficulty"]) if "difficulty" in block else None,
            "chainwork": block.get("chainwork"), "transaction_count": block.get("nTx"),
            "size": block.get("size"), "stripped_size": block.get("strippedsize"),
            "weight": block.get("weight"), "coinbase": block.get("coinbase_tx"),
            "transaction_ids": block.get("tx"),
        }

    @staticmethod
    def esplora(block):
        bits = block.get("bits")
        return {
            "hash": block["id"], "height": block["height"], "time": block["timestamp"],
            "median_time": block.get("mediantime"), "previous_hash": block.get("previousblockhash"),
            "merkle_root": block.get("merkle_root"), "version": block.get("version"),
            "bits": f"{bits:08x}" if type(bits) is int else bits, "nonce": block.get("nonce"),
            "difficulty": str(block["difficulty"]) if block.get("difficulty") is not None else None,
            "transaction_count": block.get("tx_count"), "size": block.get("size"),
            "weight": block.get("weight"),
        }

    @staticmethod
    def validate(record, expected_hash):
        if (record.get("hash") != expected_hash or type(record.get("height")) is not int
                or record["height"] < 0 or type(record.get("time")) is not int
                or not 0 <= record["time"] <= 4_294_967_295):
            raise ValueError("Invalid block header")
        for name in ("previous_hash", "next_hash"):
            value = record.get(name)
            if value is not None and (not isinstance(value, str) or not BLOCK_HASH.fullmatch(value)):
                raise ValueError("Invalid neighboring block hash")
        return record

    @staticmethod
    def txids(values):
        if not isinstance(values, list) or any(not isinstance(txid, str) or not BLOCK_HASH.fullmatch(txid)
                                               for txid in values):
            raise ValueError("Invalid block transaction IDs")
        return values


class BlockTrace:
    """Group traced transactions by block and summarize exact inter-block spends."""

    def __init__(self, source: BlockSource):
        self.source = source

    def build(self, trace):
        records = {}
        tx_blocks = {}
        without_block = []
        focus = trace["target"]
        for transaction in trace["transactions"]:
            txid = transaction["id"]
            block_hash = transaction.get("block_hash")
            if not block_hash:
                without_block.append(txid)
                continue
            tx_blocks[txid] = block_hash
            if block_hash not in records:
                try:
                    record = dict(self.source.block(block_hash, full=txid == focus))
                    record.pop("transaction_ids", None)
                except (SourceError, UnknownBlock):
                    record = dict(hash=block_hash, height=transaction.get("block"),
                                  time=transaction.get("block_time"), metadata_unavailable=True)
                records[block_hash] = dict(record, traced_transactions=[])
            records[block_hash]["traced_transactions"].append(txid)

        pairs = Counter()
        for edge in trace["edges"]:
            left = tx_blocks.get(edge["source"])
            right = tx_blocks.get(edge["destination"])
            if left and right:
                pairs[left, right] += 1

        ordered = sorted(records.values(), key=lambda item: (item["height"] is None, item["height"] or 0))
        return dict(records=ordered,
                    spend_links=[dict(source=left, destination=right, count=count)
                                 for (left, right), count in pairs.items()],
                    transactions_without_block=without_block)
