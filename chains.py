"""Read-only Esplora clients and a small, sourced Bitcoin example."""

import json
import re
from datetime import datetime, timezone
from http.client import HTTPException
from time import monotonic
from urllib.error import HTTPError
from runtime import Configuration, Operation, PublicHTTP

from blocks import BLOCK_HASH, BlockRecord, UnknownBlock
from tracing import LocalSource, SourceError, UnknownTransaction, WalletHistory

NETWORKS = {
    "btc": ("Bitcoin", "https://blockstream.info"),
    "ltc": ("Litecoin", "https://litecoinspace.org"),
}
TXID = re.compile(r"[0-9a-f]{64}")
BASE58 = re.compile(r"[1-9A-HJ-NP-Za-km-z]{26,35}")
SEGWIT = re.compile(r"(?:bc|ltc)1[023456789acdefghjklmnpqrstuvwxyz]{11,86}")
HISTORIC = "f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16"
REWARD = "0437cd7f8525ceed2324359c2d0ba26006d92d856a9c20fa0241106ee5a597c9"
CHANGE_SPEND = "a16f3ce4dd5deb92d98ef5cf8afeaf0775ebca408f708b2146c4fb42b41e14be"
PAYMENT_SPEND = "ea44e97271691990157559d0bdd9959e02790c34db6c006d779e82fa5aee708e"

HISTORY_SOURCES = {
    "Block 170 transaction": f"https://www.blockchain.com/explorer/transactions/BTC/{HISTORIC}",
    "Block 9 input and output scripts": "https://data.epo.org/publication-server/rest/v1.2/publication-dates/2026-01-14/patents/EP3420508NWB1/document.pdf#page=7",
    "Block 181 follow-on spend": f"https://utxohub.com/tx/{CHANGE_SPEND}",
    "Block 92,240 follow-on spend": f"https://utxohub.com/tx/{PAYMENT_SPEND}",
}


def historical_source():
    def output(btc):
        return dict(address=None, script_type="p2pk", units=btc * 100_000_000)

    def block_time(value):
        return int(datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp())

    return LocalSource([
        dict(id=REWARD, label="Block 9 mining reward", inputs=[], outputs=[output(50)],
             block=9, confirmed=True, coinbase=True, fee=None),
        dict(id=HISTORIC, label="Block 170 payment", inputs=[[REWARD, 0]],
             outputs=[output(10), output(40)], block=170, block_time=block_time("2009-01-12T03:30:25"),
             confirmed=True, coinbase=False, fee=0),
        dict(id=CHANGE_SPEND, label="Block 181 spend", inputs=[[HISTORIC, 1]],
             outputs=[output(10), output(30)], block=181, confirmed=True, coinbase=False, fee=0),
        dict(id=PAYMENT_SPEND, label="Block 92,240 spend", inputs=[[HISTORIC, 0]],
             outputs=[dict(output(10), address="15kDhRAcpgsugmh6mQsTcCHdvbsuYncEEV", script_type="p2pkh")],
             block=92_240, confirmed=True, coinbase=False, fee=0),
    ])


class EsploraSource:
    def __init__(self, network):
        self.name, self.base = NETWORKS[network]
        self.raw = {}
        self.spending_rows = {}
        self.deadline = monotonic() + 90
        self.requests_remaining = Configuration.budget
        self.transactions = {}

    def get(self, txid, suffix=""):
        if not TXID.fullmatch(txid):
            raise ValueError("Enter a 64-character hexadecimal transaction ID.")
        return self._get_json(f"tx/{txid}{suffix}")

    def _get_json(self, endpoint):
        return self._read(endpoint)

    def text(self, endpoint):
        return self._read(endpoint, text=True)

    def _read(self, endpoint, text=False):
        if not re.fullmatch(r"[a-zA-Z0-9/-]+", endpoint):
            raise ValueError("Invalid explorer path.")
        if not Operation.current.get() and (self.requests_remaining <= 0 or monotonic() >= self.deadline):
            raise SourceError("Explorer lookup budget reached.")
        self.requests_remaining -= 1
        # Only hash-addressed immutable content may survive a chain reorganization.
        immutable = re.fullmatch(r"(block/[0-9a-f]{64}(/header|/txids)?|tx/[0-9a-f]{64}/hex)", endpoint)
        try:
            body = PublicHTTP.get(self.base.split("/")[-1], "/api/" + endpoint, 6, 86400 if immutable else 0)
            return body.decode("ascii").strip() if text else json.loads(body)
        except HTTPError as error:
            error.close()
            if endpoint.startswith("address/") and error.code in (400, 404):
                raise ValueError(f"The {self.name} explorer did not recognize that address.") from error
            if error.code == 404:
                if endpoint.startswith(("block/", "block-height/")):
                    raise UnknownBlock(f"Block data was not found on {self.name}.") from error
                if endpoint.endswith("/outspends"):
                    raise SourceError("Explorer did not return spending records.") from error
                raise UnknownTransaction(f"Transaction was not found on {self.name}.") from error
            if error.code == 429:
                raise SourceError("Explorer rate limit (HTTP 429). Wait before retrying.") from error
            raise SourceError(f"{self.name} explorer returned HTTP {error.code}.") from error
        except (OSError, HTTPException, ValueError) as error:
            raise SourceError(f"{self.name} explorer could not be reached or returned invalid data.") from error

    def transaction(self, txid):
        if txid in self.transactions:
            return self.transactions[txid]
        data = self.get(txid)
        transaction = self._normalize(data, txid)
        self.raw[txid] = data
        self.transactions[txid] = transaction
        return transaction

    @staticmethod
    def _output(data):
        value = data["value"]
        address = data.get("scriptpubkey_address")
        if type(value) is not int or value < 0 or (address is not None and not isinstance(address, str)):
            raise ValueError
        return dict(address=address, script_type=data.get("scriptpubkey_type"),
                    script_pubkey=data.get("scriptpubkey"), units=value)

    def _normalize(self, data, txid):
        try:
            status = data["status"]
            coinbase = bool(data["vin"]) and data["vin"][0].get("is_coinbase") is True
            inputs = [] if coinbase else [[vin["txid"], vin["vout"]] for vin in data["vin"]]
            if data["txid"] != txid or any(
                    not TXID.fullmatch(parent) or type(vout) is not int or vout < 0
                    for parent, vout in inputs):
                raise ValueError
            outputs = [self._output(out) for out in data["vout"]]
            previous = [] if coinbase else [self._output(vin["prevout"]) if vin.get("prevout") else None
                                            for vin in data["vin"]]
            fee = None if coinbase else data.get("fee")
            height = status.get("block_height")
            timestamp = status.get("block_time")
            if (not outputs
                    or type(status["confirmed"]) is not bool
                    or (height is not None and (type(height) is not int or height < 0))
                    or (timestamp is not None and (type(timestamp) is not int or not 0 <= timestamp <= 253_402_300_799))
                    or (fee is not None and (type(fee) is not int or fee < 0))):
                raise ValueError
            tx = dict(id=txid, label=f"{txid[:10]}…{txid[-6:]}", inputs=inputs, outputs=outputs,
                      confirmed=status["confirmed"], block=height,
                      block_time=timestamp, block_hash=status.get("block_hash"),
                      coinbase=coinbase, fee=fee, previous_outputs=previous,
                      version=data.get("version"), weight=data.get("weight"), size=data.get("size"),
                      locktime=data.get("locktime"))
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            raise SourceError("Explorer returned unsupported transaction data.") from error
        return tx

    def wallet_history(self, wallet):
        endpoint = f"address/{self.normalize_address(wallet, self.name)}/txs"
        rows = self._get_json(endpoint)
        if not isinstance(rows, list):
            raise SourceError("Explorer returned unsupported address history.")
        transactions = {}
        unavailable = 0
        for row in rows[:75]:
            txid = row.get("txid") if isinstance(row, dict) else None
            try:
                if not isinstance(txid, str) or not TXID.fullmatch(txid):
                    raise SourceError("Invalid transaction ID in address history.")
                transactions[txid] = self._normalize(row, txid)
            except SourceError:
                unavailable += 1
        limits = ["Live review uses one explorer page of up to 25 confirmed and 50 pending transactions."]
        if unavailable:
            limits.append(f"{unavailable} address-history records had unsupported or incomplete fields.")
        return WalletHistory(list(transactions.values()), f"{self.name} public explorer address history",
                             tuple(limits), f"{self.base}/api/{endpoint}")

    @staticmethod
    def normalize_address(address, network_name):
        if BASE58.fullmatch(address) and address[0] in ("13" if network_name == "Bitcoin" else "LM3"):
            return address
        normalized = address.lower()
        prefix = "bc1" if network_name == "Bitcoin" else "ltc1"
        if (normalized.startswith(prefix) and address in (normalized, address.upper())
                and SEGWIT.fullmatch(normalized)):
            return normalized
        raise ValueError(f"Enter a transparent {network_name} mainnet wallet address.")

    def block(self, block_hash, *, full=False):
        if not BLOCK_HASH.fullmatch(block_hash):
            raise ValueError("Enter a 64-character hexadecimal block hash.")
        endpoint = f"block/{block_hash}"
        data = self._get_json(endpoint)
        try:
            record = BlockRecord.validate(BlockRecord.esplora(data), block_hash)
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise SourceError("Explorer returned unsupported block data.") from error
        if not full:
            return record
        try:
            status = self._get_json(endpoint + "/status")
            record.update(in_best_chain=status.get("in_best_chain"), next_hash=status.get("next_best") if status.get("in_best_chain") is True else None)
            BlockRecord.validate(record, block_hash)
        except (AttributeError, ValueError, SourceError):
            record.pop("next_hash", None)
        if record.get("in_best_chain") is True:
            try:
                tip = self._get_json("blocks/tip/height")
                if type(tip) is int and tip >= record["height"]:
                    record["confirmations"] = tip - record["height"] + 1
            except SourceError:
                pass
        try:
            record["transaction_ids"] = BlockRecord.txids(self._get_json(endpoint + "/txids"))
        except (ValueError, SourceError):
            record["detail_warning"] = "The explorer supplied metadata without the block's transaction list."
        return record

    def outspends(self, tx):
        data = self.get(tx["id"], "/outspends")
        try:
            if not isinstance(data, list) or len(data) != len(tx["outputs"]):
                raise ValueError
            spends = []
            for row in data:
                if row["spent"] is False:
                    spends.append(False)
                elif (row["spent"] is True and TXID.fullmatch(row["txid"])
                      and type(row["vin"]) is int and row["vin"] >= 0):
                    spends.append((row["txid"], row["vin"]))
                else:
                    raise ValueError
            self.spending_rows[tx["id"]] = data
            return spends
        except (KeyError, TypeError, ValueError) as error:
            raise SourceError("Explorer returned incomplete spending records.") from error
