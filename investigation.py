"""Wallet screening, address relationships, and investigation reports."""

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Protocol

from tracing import WalletHistory

FATF_REFERENCE = "https://www.fatf-gafi.org/en/publications/methodsandtrends/documents/virtual-assets-red-flag-indicators.html"
INTERPRETATION = (
    "These screening indicators also occur in ordinary wallet activity. "
    "Identity, ownership, and intent require independent corroboration."
)


class WalletSource(Protocol):
    def wallet_history(self, wallet: str) -> WalletHistory: ...


@dataclass(frozen=True)
class Outpoint:
    txid: str
    index: int
    units: int


@dataclass(frozen=True)
class WalletActivity:
    transaction: dict
    address: str
    received: tuple[Outpoint, ...]
    spent: tuple[Outpoint, ...]
    funding_addresses: frozenset[str]
    other_output_addresses: frozenset[str]

    @classmethod
    def from_transaction(cls, tx, address):
        previous = tx["previous_outputs"]
        received = tuple(Outpoint(tx["id"], i, out["units"]) for i, out in enumerate(tx["outputs"])
                         if out.get("address") == address)
        spent = tuple(Outpoint(parent, index, out["units"])
                      for (parent, index), out in zip(tx["inputs"], previous)
                      if out and out.get("address") == address)
        funders = frozenset(out["address"] for out in previous
                            if out and out.get("address") and out["units"] > 0)
        other_outputs = frozenset(out["address"] for out in tx["outputs"]
                                  if out.get("address") and out["address"] != address and out["units"] > 0)
        return cls(tx, address, received, spent, funders, other_outputs)


@dataclass(frozen=True)
class Finding:
    rule: str
    label: str
    observation: str
    evidence: dict


class ReviewRule(ABC):
    code: str
    label: str
    description: str

    def finding(self, observation, **evidence):
        return Finding(self.code, self.label, observation, evidence)

    @abstractmethod
    def evaluate(self, activity, transactions) -> Finding | None:
        """Return an evidence-backed observation when the rule matches."""


class ConsolidationRule(ReviewRule):
    code = "multi_source_consolidation"
    label = "Multiple funding addresses"
    description = "The reviewed address receives the sole output funded by at least two observed input addresses."

    def evaluate(self, activity, transactions):
        tx = activity.transaction
        if activity.received and len(tx["outputs"]) == 1 and len(activity.funding_addresses) >= 2:
            return self.finding(f"{len(activity.funding_addresses)} observed input addresses funded one output.",
                                funding_addresses=sorted(activity.funding_addresses),
                                received_output=asdict(activity.received[0]))
        return None


class OutputSplitRule(ReviewRule):
    code = "multiple_output_addresses"
    label = "Multiple output addresses"
    description = "A transaction spending an output at the reviewed address creates value at two or more other addresses."

    def evaluate(self, activity, transactions):
        if activity.spent and len(activity.other_output_addresses) >= 2:
            return self.finding(
                f"The spend created value at {len(activity.other_output_addresses)} other addresses. "
                "An output may be change.",
                output_addresses=sorted(activity.other_output_addresses),
                spent_outputs=[asdict(outpoint) for outpoint in activity.spent])
        return None


class RapidSpendRule(ReviewRule):
    code = "quick_onward_spend"
    label = "Quick onward spend"
    max_blocks = 2
    description = f"An exact received output is spent within {max_blocks} blocks, including within the same block."

    def evaluate(self, activity, transactions):
        block = activity.transaction.get("block")
        if block is None or not activity.transaction.get("confirmed", True):
            return None
        matches = []
        for outpoint in activity.spent:
            previous = transactions.get(outpoint.txid)
            if previous is None or previous.get("block") is None or not previous.get("confirmed", True):
                continue
            elapsed = block - previous["block"]
            if 0 <= elapsed <= self.max_blocks:
                matches.append(dict(asdict(outpoint), blocks_elapsed=elapsed))
        if matches:
            if len(matches) == 1:
                elapsed = matches[0]["blocks_elapsed"]
                interval = "in the same block" if elapsed == 0 else f'{elapsed} block{"s" if elapsed != 1 else ""} later'
                return self.finding(f"The received output was spent {interval}.", spent_outputs=matches)
            return self.finding(f"{len(matches)} received outputs were spent within {self.max_blocks} blocks.",
                                spent_outputs=matches)
        return None


class WalletReview:
    """Screen observed address activity using explicit and reproducible rules."""

    def __init__(self, source: WalletSource):
        self.source = source
        self.rules = (ConsolidationRule(), OutputSplitRule(), RapidSpendRule())

    def analyze(self, address):
        history = self.source.wallet_history(address)
        index = {tx["id"]: tx for tx in history.transactions}
        records = []
        incomplete_inputs = 0
        for tx in history.transactions:
            activity = WalletActivity.from_transaction(tx, address)
            if any(out is None for out in tx["previous_outputs"]):
                incomplete_inputs += 1
            matches = [match for rule in self.rules if (match := rule.evaluate(activity, index))]
            records.append(dict(
                txid=tx["id"], label=tx["label"], block=tx.get("block"), block_time=tx.get("block_time"),
                received_units=sum(out.units for out in activity.received),
                spent_units=sum(out.units for out in activity.spent),
                received_outputs=[asdict(out) for out in activity.received],
                spent_outputs=[asdict(out) for out in activity.spent],
                findings=[asdict(match) for match in matches],
            ))

        limitations = list(history.limitations)
        if incomplete_inputs:
            limitations.append(f"{incomplete_inputs} transaction(s) had unavailable previous outputs. "
                               "Input totals and rule results may be partial.")
        return dict(
            address=address, scope=history.scope, source_url=history.source_url,
            generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            rule_version="1", rules=[dict(code=r.code, label=r.label, description=r.description) for r in self.rules],
            transactions=records, flagged_transactions=sum(bool(record["findings"]) for record in records),
            indicators=sum(len(record["findings"]) for record in records), limitations=limitations,
            interpretation=INTERPRETATION, background_reference=FATF_REFERENCE,
        )


class AddressConnections:
    """Index literal addresses by their observed roles and supporting outpoints."""

    def __init__(self, trace):
        self.trace = trace
        self.observations = {}

    def _record(self, txid, index, output, role, spend=None):
        key = (txid, index)
        observation = self.observations.setdefault(
            key, dict(txid=txid, output_index=index, units=output["units"], address=output.get("address"),
                      script_type=output.get("script_type"), roles=[]))
        if role not in observation["roles"]:
            observation["roles"].append(role)
        if spend is not None:
            observation.update(spending_txid=spend[0], spending_input_index=spend[1])

    def report(self):
        trace = self.trace
        target = trace["target"]
        branch = {tx["id"]: tx["branch"] for tx in trace["transactions"]}
        for edge in trace["edges"]:
            role = "Upstream spend" if branch[edge["source"]] == "backward" else "Downstream spend"
            self._record(edge["source"], edge["output"], edge, role, (edge["destination"], edge["input"]))
        for out in trace["focus_outputs"]:
            if trace["selected_output"] in (None, out["index"]):
                self._record(target, out["index"], out, "Focus output")
        for tx in trace["transactions"]:
            if tx["branch"] == "forward":
                for index, out in enumerate(tx["outputs"]):
                    self._record(tx["id"], index, out, "Downstream output")

        addresses = {}
        unidentified = []
        for observation in self.observations.values():
            address = observation["address"]
            if address:
                addresses.setdefault(address, []).append(observation)
            else:
                unidentified.append(observation)
        return dict(addresses=[dict(address=address, observations=observations)
                               for address, observations in sorted(addresses.items())],
                    outputs_without_address=unidentified)


@dataclass(frozen=True)
class InvestigationReport:
    trace: dict
    review: dict | None
    review_issue: str | None = None

    def build(self):
        trace = self.trace
        review = self.review
        sources = dict(trace.get("sources", {}))
        if review:
            if review["source_url"]:
                sources["Wallet history API"] = review["source_url"]
            sources["FATF background on virtual-asset indicators"] = review["background_reference"]
        coverage = trace["coverage"]
        assessment = self.review_issue or ("Wallet activity reviewed." if review else
                                           "Open a trace from Practical 1 to include a wallet review.")
        return dict(
            schema_version=1, title="Cryptocurrency investigation report",
            generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            network=trace["network"], case=trace.get("case"), asset=trace["asset"],
            wallet=trace.get("wallet"), target=trace["target"], assessment=assessment,
            focus_in_wallet_history=any(row["txid"] == trace["target"] for row in review["transactions"])
            if review else None,
            summary=dict(
                transactions=len(trace["transactions"]), links=len(trace["edges"]),
                connected_addresses=len(trace["connections"]["addresses"]),
                reviewed_transactions=len(review["transactions"]) if review else None,
                flagged_transactions=review["flagged_transactions"] if review else None,
                coverage="Partial" if coverage else "Complete for selected trace",
            ),
            wallet_review=review, trace=trace, sources=sources, interpretation=INTERPRETATION,
        )
