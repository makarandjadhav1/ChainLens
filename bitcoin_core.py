"""Read-only Bitcoin Core RPC over a local, cookie-authenticated connection."""

import json
import os
import sys
from base64 import b64encode
from collections import defaultdict
from decimal import Decimal
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from time import monotonic

from blocks import BLOCK_HASH, BlockRecord, UnknownBlock
from tracing import SourceError, UnknownTransaction
from runtime import Operation, Storage, Configuration

RPC_DOCS = {
    "Bitcoin Core getrawtransaction": "https://bitcoincore.org/en/doc/31.0.0/rpc/rawtransactions/getrawtransaction/",
    "Bitcoin Core getblock": "https://bitcoincore.org/en/doc/31.0.0/rpc/blockchain/getblock/",
    "Bitcoin Core gettxspendingprevout": "https://bitcoincore.org/en/doc/31.0.0/rpc/blockchain/gettxspendingprevout/",
}


class RPCError(SourceError):
    def __init__(self, method, code):
        self.code = code
        super().__init__(f"Bitcoin Core {method} returned RPC error {code}.")


class BitcoinCoreRPC:
    def __init__(self, *, port=None, cookie_file=None):
        try:
            self.port = int(port if port is not None else os.getenv("CHAINLENS_BITCOIN_RPC_PORT", "8332"))
            if not 1 <= self.port <= 65535:
                raise ValueError
        except ValueError as error:
            raise SourceError("Set CHAINLENS_BITCOIN_RPC_PORT to the local Bitcoin Core RPC port.") from error
        path = cookie_file or os.getenv("CHAINLENS_BITCOIN_COOKIE") or self.default_cookie_file()
        try:
            with Path(path).expanduser().open("rb") as file:
                secret = file.read(1024).strip()
        except OSError as error:
            raise SourceError("Bitcoin Core RPC cookie is unavailable. Start Bitcoin Core with server=1 "
                              "or set CHAINLENS_BITCOIN_COOKIE to its .cookie file.") from error
        if b":" not in secret or len(secret) >= 1024:
            raise SourceError("Bitcoin Core RPC cookie has an invalid format.")
        self.authorization = "Basic " + b64encode(secret).decode("ascii")
        self.deadline = monotonic() + 90
        self.remaining_calls = Configuration.budget

    @staticmethod
    def default_cookie_file():
        if sys.platform == "win32":
            return Path(os.getenv("APPDATA", Path.home())) / "Bitcoin" / ".cookie"
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "Bitcoin" / ".cookie"
        return Path.home() / ".bitcoin" / ".cookie"

    def call(self, method, *parameters):
        if method not in {"getblockchaininfo", "getindexinfo", "getnetworkinfo", "getblockcount",
                          "getbestblockhash", "getblockhash", "getblock", "getblockheader",
                          "getrawtransaction", "decoderawtransaction", "gettxout", "getmempoolinfo",
                          "getmempoolentry", "getchaintips", "gettxspendingprevout", "gettxoutproof",
                          "getblockstats", "estimatesmartfee"}:
            raise ValueError("Unsupported read-only RPC.")
        conn = HTTPConnection("127.0.0.1", self.port, timeout=4)
        with Operation.request(conn):
            return self._request(method, parameters, conn)

    def _request(self, method, parameters, conn):
        remaining = 6 if Operation.current.get() else self.deadline - monotonic()
        if self.remaining_calls <= 0 or remaining <= 0:
            raise SourceError("Bitcoin Core trace reached its lookup budget.")
        self.remaining_calls -= 1
        request = json.dumps({"jsonrpc": "1.0", "id": "chainlens", "method": method, "params": parameters})
        try:
            conn.request("POST", "/", body=request, headers={
                "Content-Type": "application/json", "Authorization": self.authorization,
            })
            response = conn.getresponse()
            if response.status in (401, 403):
                raise SourceError("Bitcoin Core denied RPC authentication. Check the local cookie and RPC settings.")
            body = response.read(8_000_001)
            if len(body) > 8_000_000:
                raise SourceError("Bitcoin Core RPC response exceeded the size limit.")
            reference = method + " " + json.dumps(parameters, separators=(",", ":"))[:180]
            Storage.record("Bitcoin Core RPC " + reference, body)
            reply = json.loads(body, parse_float=Decimal)
            if reply["error"] is not None:
                raise RPCError(method, reply["error"]["code"])
            return reply["result"]
        except (OSError, HTTPException) as error:
            raise SourceError("Could not reach Bitcoin Core on the local RPC port.") from error
        except (TypeError, KeyError, ValueError) as error:
            raise SourceError("Bitcoin Core returned an invalid RPC response.") from error
        finally:
            conn.close()


class BitcoinCoreSource:
    name = "Bitcoin Core"

    def __init__(self, rpc=None):
        self.rpc = rpc if rpc is not None else BitcoinCoreRPC()
        self.transactions = {}
        self.headers = {}
        self.raw = {}
        self.block_hints = {}
        self.node_info = None

    def status(self):
        if self.node_info is None:
            chain = self.rpc.call("getblockchaininfo")
            if not isinstance(chain, dict) or chain.get("chain") != "main":
                raise SourceError("ChainLens expects a Bitcoin Core node on Bitcoin mainnet.")
            indexes = self.rpc.call("getindexinfo")
            if not isinstance(indexes, dict):
                raise SourceError("Bitcoin Core returned invalid index status.")
            tx_index = indexes.get("txindex")
            spender_index = indexes.get("txospenderindex")
            self.node_info = {
                "height": chain.get("blocks"), "headers": chain.get("headers"),
                "initial_block_download": chain.get("initialblockdownload"),
                "txindex_ready": isinstance(tx_index, dict) and tx_index.get("synced") is True,
                "spender_index_enabled": isinstance(spender_index, dict),
                "spender_index_ready": isinstance(spender_index, dict) and spender_index.get("synced") is True,
            }
        return self.node_info

    @staticmethod
    def _sats(value):
        satoshis = Decimal(value) * 100_000_000
        if not satoshis.is_finite() or satoshis != satoshis.to_integral_value() or satoshis < 0:
            raise ValueError("Invalid Bitcoin amount")
        return int(satoshis)

    def _output(self, txout):
        script = txout["scriptPubKey"]
        script_type = script.get("type")
        return dict(units=self._sats(txout["value"]), address=script.get("address"),
                    script_type="op_return" if script_type == "nulldata" else script_type,
                    script_pubkey=script.get("hex"))

    def transaction(self, txid):
        if not BLOCK_HASH.fullmatch(txid):
            raise ValueError("Enter a 64-character hexadecimal transaction ID.")
        if txid in self.transactions:
            return self.transactions[txid]
        status = self.status()
        hint = self.block_hints.get(txid)
        try:
            raw = self.rpc.call("getrawtransaction", txid, 2, *([hint] if hint else []))
        except RPCError as error:
            if error.code != -5:
                raise
            detail = "Wait for the node and its txindex=1 to finish syncing." if not status["txindex_ready"] else ""
            raise UnknownTransaction(("Transaction is unavailable on this Bitcoin Core node. " + detail).strip()) from error
        try:
            if raw["txid"] != txid or not raw["vin"] or not raw["vout"]:
                raise ValueError
            block_hash = raw.get("blockhash")
            if block_hash is not None and not BLOCK_HASH.fullmatch(block_hash):
                raise ValueError
            coinbase = "coinbase" in raw["vin"][0]
            inputs = [] if coinbase else [[vin["txid"], vin["vout"]] for vin in raw["vin"]]
            if any(not BLOCK_HASH.fullmatch(parent) or type(index) is not int or index < 0 for parent, index in inputs):
                raise ValueError
            outputs = []
            for index, item in enumerate(raw["vout"]):
                if item["n"] != index:
                    raise ValueError
                outputs.append(self._output(item))
            fee = self._sats(raw["fee"]) if raw.get("fee") is not None and not coinbase else None
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError) as error:
            raise SourceError("Bitcoin Core returned unsupported transaction data.") from error
        header = {}
        if block_hash:
            try:
                header = self.block(block_hash)
            except (SourceError, UnknownBlock):
                pass
        tx = dict(id=txid, label=f"{txid[:10]}…{txid[-6:]}", inputs=inputs, outputs=outputs,
                  confirmed=header.get("in_best_chain", raw.get("confirmations", 0) > 0),
                  block=header.get("height"), block_hash=block_hash,
                  block_time=header.get("time", raw.get("blocktime")), fee=fee, coinbase=coinbase,
                  version=raw.get("version"), weight=raw.get("weight"), size=raw.get("size"),
                  locktime=raw.get("locktime"))
        self.raw[txid] = raw
        self.transactions[txid] = tx
        return tx

    def outspends(self, tx):
        txid = tx["id"]
        outputs = tx["outputs"]
        results = [None] * len(outputs)
        targets = [dict(txid=txid, vout=index) for index, out in enumerate(outputs)
                   if out.get("script_type") != "op_return"]
        for index, out in enumerate(outputs):
            if out.get("script_type") == "op_return":
                results[index] = False
        if not targets:
            return results
        status = self.status()
        indexed = status["spender_index_ready"] and not status["initial_block_download"]
        options = [{"mempool_only": not indexed}] if status["spender_index_enabled"] else []
        try:
            rows = self.rpc.call("gettxspendingprevout", targets, *options)
        except RPCError as error:
            if error.code != -32601:
                raise
            rows = targets
            indexed = False
        if not isinstance(rows, list) or len(rows) != len(targets):
            raise SourceError("Bitcoin Core returned incomplete output spends.")
        spenders = defaultdict(list)
        unlocated = []
        for target, row in zip(targets, rows):
            index = target["vout"]
            if not isinstance(row, dict) or row.get("txid") != txid or row.get("vout") != index:
                continue
            spender = row.get("spendingtxid")
            if spender is None:
                unlocated.append(index)
            elif isinstance(spender, str) and BLOCK_HASH.fullmatch(spender):
                hint = row.get("blockhash")
                if isinstance(hint, str) and BLOCK_HASH.fullmatch(hint):
                    self.block_hints[spender] = hint
                spenders[spender].append(index)
        for spender, indices in spenders.items():
            try:
                child = self.transaction(spender)
            except (SourceError, UnknownTransaction):
                continue
            inputs = {tuple(outpoint): vin for vin, outpoint in enumerate(child["inputs"])}
            for index in indices:
                if (txid, index) in inputs:
                    results[index] = (spender, inputs[txid, index])
        if indexed and tx["confirmed"]:
            for index in unlocated:
                results[index] = False
        else:
            for index in unlocated[:8]:
                try:
                    if isinstance(self.rpc.call("gettxout", txid, index, True), dict):
                        results[index] = False
                except SourceError:
                    break
        return results

    def block(self, block_hash, *, full=False):
        if not BLOCK_HASH.fullmatch(block_hash):
            raise ValueError("Enter a 64-character hexadecimal block hash.")
        self.status()
        if not full and block_hash in self.headers:
            return self.headers[block_hash]
        method = "getblock" if full else "getblockheader"
        try:
            raw = self.rpc.call(method, block_hash, 1 if full else True)
        except SourceError as error:
            if full:
                header = dict(self.block(block_hash))
                return dict(header, detail_warning="The node supplied the header without the block body.")
            if isinstance(error, RPCError) and error.code == -5:
                raise UnknownBlock("Block is unavailable on this Bitcoin Core node.") from error
            raise
        try:
            record = BlockRecord.validate(BlockRecord.core(raw), block_hash)
            if full:
                record["transaction_ids"] = BlockRecord.txids(record["transaction_ids"])
        except (KeyError, AttributeError, TypeError, ValueError) as error:
            raise SourceError("Bitcoin Core returned invalid block data.") from error
        self.headers[block_hash] = {key: value for key, value in record.items() if key != "transaction_ids"}
        return record
