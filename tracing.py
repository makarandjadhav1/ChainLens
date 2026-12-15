"""Transaction sources and bounded traversal of output references."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol


class UnknownTransaction(ValueError):
    """A transaction is absent from the selected source."""


class SourceError(Exception):
    """A data provider could not supply a usable response."""


class TransactionSource(Protocol):
    """Supply normalized records and output-indexed spend status."""

    def transaction(self, txid: str) -> dict: ...

    def outspends(self, tx: dict) -> list[tuple[str, int] | bool | None]: ...


@dataclass(frozen=True)
class WalletHistory:
    transactions: list[dict]
    scope: str
    limitations: tuple[str, ...] = ()
    source_url: str | None = None


class LocalSource:
    def __init__(self, transactions, *, complete=False):
        self.transactions = {tx["id"]: tx for tx in transactions}
        self.complete = complete
        self.spent = {
            (parent, output): (tx["id"], vin)
            for tx in transactions
            for vin, (parent, output) in enumerate(tx["inputs"])
        }

    def transaction(self, txid):
        if txid not in self.transactions:
            raise UnknownTransaction("Transaction is outside the selected dataset.")
        return self.transactions[txid]

    def outspends(self, tx):
        return [
            self.spent.get((tx["id"], index), False if self.complete else None)
            for index in range(len(tx["outputs"]))
        ]

    def wallet_history(self, wallet):
        transactions = []
        for tx in reversed(self.transactions.values()):
            previous = []
            for parent, index in tx["inputs"]:
                source = self.transactions.get(parent)
                previous.append(source["outputs"][index] if source else None)
            if (any(out.get("address") == wallet for out in tx["outputs"])
                    or any(out and out.get("address") == wallet for out in previous)):
                transactions.append(dict(tx, previous_outputs=previous))
        limitations = () if self.complete else ("The local snapshot contains selected transactions.",)
        return WalletHistory(transactions, "Verified local training ledger" if self.complete else "Local snapshot",
                             limitations)


class TransactionTrace:
    """Run a single trace and retain the records used to construct it."""

    def __init__(self, source: TransactionSource, target, depth, direction="both", output=None, *, limit=48):
        if depth not in range(1, 33):
            raise ValueError("Choose a depth from 1 to 32 hops.")
        if direction not in ("backward", "forward", "both"):
            raise ValueError("Choose a valid trace direction.")
        self.source = source
        self.target = target
        self.depth = depth
        self.direction = direction
        self.output = output
        self.limit = limit
        self.focus = source.transaction(target)
        if output is not None and (direction == "backward" or output not in range(len(self.focus["outputs"]))):
            raise ValueError("Choose an existing focus output for a forward trace.")
        self.nodes = {target: dict(self.focus, hop=0, branch="focus")}
        self.edges = {}
        self.issues = set()
        self.spend_cache = {}
        self.unavailable = set()
        self.inconsistent_outputs = set()

    def _spends(self, tx):
        if tx["id"] not in self.spend_cache:
            try:
                self.spend_cache[tx["id"]] = self.source.outspends(tx)
            except SourceError:
                self.issues.add("missing_spend_data")
                self.spend_cache[tx["id"]] = [None] * len(tx["outputs"])
        return self.spend_cache[tx["id"]]

    def _links(self, tx, backward):
        if backward:
            return [(parent, vout, vin) for vin, (parent, vout) in enumerate(tx["inputs"])]
        links = []
        for vout, spend in enumerate(self._spends(tx)):
            if tx["id"] == self.target and self.output is not None and vout != self.output:
                continue
            if spend is None:
                self.issues.add("missing_data")
            elif spend:
                links.append((spend[0], vout, spend[1]))
        return links

    def _record_link(self, tx, related, vout, vin, backward):
        if related in self.unavailable:
            return None
        if related not in self.nodes and len(self.nodes) >= self.limit:
            self.issues.add("transaction_limit")
            return None
        try:
            neighbor = self.nodes.get(related) or self.source.transaction(related)
            parent, child = (neighbor, tx) if backward else (tx, neighbor)
            value = parent["outputs"][vout]
            if tuple(child["inputs"][vin]) != (parent["id"], vout):
                raise IndexError
        except (UnknownTransaction, SourceError):
            self.unavailable.add(related)
            self.issues.add("missing_data")
            return None
        except IndexError:
            self.issues.add("inconsistent_reference")
            if not backward:
                self.inconsistent_outputs.add((tx["id"], vout))
            return None

        key = (parent["id"], vout, child["id"], vin)
        self.edges[key] = dict(source=parent["id"], output=vout, destination=child["id"], input=vin,
                               block=child.get("block"), timestamp=child.get("block_time"), **value)
        return neighbor

    def _walk(self, branch):
        backward = branch == "backward"
        queue = deque([(self.focus, 0)])
        visited = {self.target}
        while queue:
            tx, hop = queue.popleft()
            for related, vout, vin in self._links(tx, backward):
                if hop == self.depth:
                    self.issues.add("depth_limit")
                    continue
                neighbor = self._record_link(tx, related, vout, vin, backward)
                if neighbor is not None and related not in visited:
                    visited.add(related)
                    self.nodes[related] = dict(neighbor, hop=hop + 1, branch=branch)
                    queue.append((neighbor, hop + 1))

    def _focus_outputs(self):
        outputs = []
        for index, (value, spend) in enumerate(zip(self.focus["outputs"], self._spends(self.focus))):
            if (self.target, index) in self.inconsistent_outputs:
                spend = None
            entry = dict(value, index=index, spend_status="unknown")
            if spend:
                entry.update(spend_status="spent", spending_transaction=spend[0], spending_input=spend[1])
            elif value.get("script_type") == "op_return":
                entry["spend_status"] = "unspendable"
            elif spend is False:
                entry["spend_status"] = "unspent"
            outputs.append(entry)
        return outputs

    def report(self):
        if self.direction in ("backward", "both"):
            self._walk("backward")
        if self.direction in ("forward", "both"):
            self._walk("forward")
        return dict(target=self.target, depth=self.depth, direction=self.direction, selected_output=self.output,
                    generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    transactions=list(self.nodes.values()), edges=list(self.edges.values()),
                    focus_outputs=self._focus_outputs(), coverage=sorted(self.issues), truncated=bool(self.issues),
                    interpretation="Each link identifies a specific spent output. When inputs merge, "
                    "the ledger provides no mapping from individual input funds to later outputs. "
                    "Establishing identity or intent requires independent evidence.")
