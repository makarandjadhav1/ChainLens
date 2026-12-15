"""Bitcoin investigation queries. Providers are scoped to one investigation request."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import monotonic

from bitcoin_core import BitcoinCoreSource, RPCError
from blocks import BlockRecord, UnknownBlock
from chains import TXID, EsploraSource
from tracing import SourceError, UnknownTransaction


def identifier(value: str) -> str:
    if not isinstance(value, str) or not TXID.fullmatch(value):
        raise ValueError("Expected a 64-character hexadecimal identifier.")
    return value


def time_fields(timestamp: int | None) -> dict[str, str]:
    if timestamp is None:
        return {}
    utc = datetime.fromtimestamp(timestamp, timezone.utc)
    return dict(utc=utc.isoformat(), ist=utc.astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat())


class BlockchainService:
    def __init__(self, provider: BitcoinCoreSource | EsploraSource):
        self.provider = provider
        self.core = isinstance(provider, BitcoinCoreSource)
        self.warnings = []
        if self.core:
            self.rpc = provider.rpc.call
            status = provider.status()
            if status["initial_block_download"] or status["height"] != status["headers"]:
                self.warnings.append("Node synchronization incomplete. Results reflect the local chain only.")
            if not status["txindex_ready"]:
                self.warnings.append("Transaction index unavailable or syncing. Historical lookups may fail.")
        else:
            self.get = provider._get_json

    def optional(self, name, method, *args):
        try:
            return method(*args)
        except (ValueError, SourceError, KeyError, TypeError, IndexError) as exc:
            message = f"{name} unavailable"
            if isinstance(exc, SourceError):
                message += f" · {exc}"
            if message not in self.warnings:
                self.warnings.append(message)
            return None

    def tip(self) -> int:
        return self.rpc("getblockcount") if self.core else self.get("blocks/tip/height")

    def at_height(self, height: int) -> str:
        if type(height) is not int or not 0 <= height <= 2147483647:
            raise ValueError("Invalid block height.")
        try:
            return identifier(self.rpc("getblockhash", height) if self.core else
                              self.provider.text(f"block-height/{height}"))
        except RPCError as exc:
            if exc.code == -8:
                raise UnknownBlock("Height outside the local chain.") from exc
            raise

    def recent(self, height: int | None = None) -> list[dict]:
        if self.core:
            height = self.tip() if height is None else height
            return [self.provider.block(self.at_height(i)) for i in range(height, max(-1, height-10), -1)]
        rows = self.get("blocks" if height is None else f"blocks/{height}")
        return [BlockRecord.validate(BlockRecord.esplora(row), identifier(row["id"])) for row in rows]


class BlockService(BlockchainService):
    def neighborhood(self, record: dict) -> list[dict]:
        before, after = [], []
        here = record
        for _ in range(5):
            if not here.get("previous_hash"):
                break
            prev = self.optional("Previous block", self.provider.block, here["previous_hash"])
            if not prev or prev["height"] + 1 != here["height"]:
                break
            before.insert(0, prev)
            here = prev
        here = record
        if record.get("in_best_chain") is True:
            for _ in range(5):
                height = here["height"] + 1
                if height > record["tip_height"]:
                    break
                block_hash = self.optional("Successor", self.at_height, height)
                nxt = block_hash and self.optional("Successor", self.provider.block, block_hash)
                if not nxt or nxt.get("previous_hash") != here["hash"] or nxt["height"] != height:
                    self.warnings.append("Successor link unavailable or chain changed. Refresh before relying on it.")
                    break
                after.append(nxt)
                here = nxt
        record["next_hash"] = after[0]["hash"] if after else None
        return [{k: b.get(k) for k in ("hash", "height", "time", "transaction_count")}
                for b in [*before, record, *after]]

    def inspect(self, value: str, page: int = 1) -> dict:
        if page < 1:
            raise ValueError("Page must be positive.")
        key = self.at_height(int(value)) if len(value) < 11 and value.isdecimal() else identifier(value.lower())
        block = self.provider.block(key, full=True)
        ids = block.pop("transaction_ids", None) or []
        height = block["height"]
        tip = self.tip()
        current = self.at_height(height) if height <= tip else None
        active = current == key
        if block.get("in_best_chain") is not None and active != block["in_best_chain"]:
            raise SourceError("Active chain changed during lookup. Refresh this block.")
        block.update(in_best_chain=active, confirmations=tip-height+1 if active else 0, tip_height=tip,
                     **time_fields(block["time"]))
        if not active:
            self.warnings.append("Stale block. Forward navigation is disabled for this branch.")
        strip = self.neighborhood(block)
        start = (page-1)*25
        if start and start >= (block.get("transaction_count") or len(ids)):
            raise ValueError("Page outside the transaction list.")
        page_ids = ids[start:start+25]
        reward = fees = None
        subsidy = 5_000_000_000 >> (height // 210000)
        if self.core:
            header = self.optional("Header", self.rpc, "getblockheader", key, False)
            stats = self.optional("Block statistics", self.rpc, "getblockstats", key, ["subsidy", "totalfee"])
            if stats:
                fees, subsidy = stats.get("totalfee"), stats.get("subsidy", subsidy)
            if ids:
                self.provider.block_hints[ids[0]] = key
                coin = self.optional("Coinbase", self.provider.transaction, ids[0])
                if coin and coin["coinbase"]:
                    reward = sum(out["units"] for out in coin["outputs"])
        else:
            header = self.optional("Header", self.provider.text, f"block/{key}/header")
            rows = self.optional("Block transactions", self.get, f"block/{key}/txs/{start}")
            if rows:
                loaded = BlockRecord.txids([row["txid"] for row in rows])
                if page_ids and loaded != page_ids:
                    raise SourceError("Block transaction pages disagree.")
                page_ids = loaded
                if not start and len(rows) == block.get("transaction_count"):
                    if all(type(row.get("fee")) is int for row in rows[1:]):
                        fees = sum(row["fee"] for row in rows[1:])
            coin = rows[0] if rows and not start else self.optional("Coinbase", self.provider.get, ids[0]) if ids else None
            if coin and coin["vin"][0].get("is_coinbase"):
                reward = sum(self.provider._output(o)["units"] for o in coin["vout"])
        if active and self.at_height(height) != key:
            raise SourceError("Block was reorganized during retrieval. Refresh to retry.")
        block.update(header=header, subsidy=subsidy, fees=fees, miner_reward=reward,
                     coinbase=ids[0] if ids else page_ids[0] if page_ids and not start else None,
                     mining_pool=None, transactions=page_ids, page=page, neighborhood=strip)
        last = strip[-1]
        if active and last["height"] > height and self.at_height(last["height"]) != last["hash"]:
            raise SourceError("Successor chain changed during lookup. Refresh this block.")
        if block.get("detail_warning"):
            self.warnings.append(block["detail_warning"])
        return block


class TransactionService(BlockchainService):
    def status(self, key: str) -> dict:
        if self.core:
            tx = self.provider.transaction(key)
            return dict(confirmed=tx["confirmed"], block_hash=tx["block_hash"],
                        block_height=tx["block"], block_time=tx["block_time"])
        return self.provider.get(key, "/status")

    def confirmations(self, key: str) -> dict:
        status = self.status(identifier(key))
        count = 0
        if status["confirmed"]:
            height = status["block_height"]
            tip = self.tip()
            if tip < height or self.at_height(height) != status["block_hash"]:
                raise SourceError("Transaction block changed. Repeat the search.")
            count = tip-height+1
        return dict(status, confirmations=count)

    def inspect(self, key: str) -> dict:
        tx = self.provider.transaction(identifier(key))
        raw = self.provider.raw[key]
        status = self.confirmations(key)
        if status.get("block_hash") != tx.get("block_hash") or status["confirmed"] != tx["confirmed"]:
            raise SourceError("Transaction status changed during lookup. Repeat the search.")
        pending = None
        proof = None
        decoded = raw
        if self.core:
            hex_data = raw.get("hex")
            if hex_data:
                decoded = self.optional("Decoded hex", self.rpc, "decoderawtransaction", hex_data) or raw
            if tx["confirmed"]:
                proof = self.optional("Merkle proof", self.rpc, "gettxoutproof", [key], tx["block_hash"])
            else:
                pending = self.optional("Mempool arrival", self.rpc, "getmempoolentry", key)
        else:
            hex_data = self.optional("Raw transaction", self.provider.text, f"tx/{key}/hex")
            if tx["confirmed"]:
                proof = self.optional("Merkle proof", self.provider.get, key, "/merkle-proof")
        parents = {}
        # Retrieve spend data before high-fan-in parent lookups can exhaust the budget.
        spends = self.optional("Spend status", self.provider.outspends, tx)
        inputs = []
        for vin in raw["vin"]:
            item = dict(sequence=vin.get("sequence"), coinbase=tx["coinbase"])
            if not tx["coinbase"]:
                parent, n = vin["txid"], vin["vout"]
                if parent not in parents:
                    parents[parent] = self.optional("Previous transaction status", self.status, parent)
                prev = vin.get("prevout")
                if not prev and parent not in self.provider.transactions:
                    self.optional("Previous output", self.provider.transaction, parent)
                if prev:
                    item.update(self.provider._output(prev))
                elif parent in self.provider.transactions:
                    item.update(self.provider.transactions[parent]["outputs"][n])
                else:
                    if "Missing previous output." not in self.warnings:
                        self.warnings.append("Missing previous output.")
                item.update(txid=parent, vout=n, previous=parents[parent])
            inputs.append(item)
        outputs = []
        for n, output in enumerate(tx["outputs"]):
            spend = spends[n] if spends else None
            item = dict(output, vout=n, status="unknown" if spend is None else "spent" if spend else "unspent")
            if output.get("script_type") == "op_return":
                item["status"] = "unspendable"
            if spend:
                info = self.provider.spending_rows[key][n].get("status") if not self.core else None
                item.update(spender=spend[0], vin=spend[1],
                            spending=info or self.optional("Spending block", self.status, spend[0]))
            outputs.append(item)
        if any(item["status"] == "unknown" for item in outputs):
            self.warnings.append("Some spend statuses are unknown. Confirmed Core spends need a synced spender index.")
        weight = raw.get("weight")
        vsize = raw.get("vsize") or ((weight+3)//4 if weight else None)
        rate = str(round(Decimal(tx["fee"])/vsize, 3)) if vsize and tx["fee"] is not None else None
        total = sum(i["units"] for i in inputs) if all("units" in i for i in inputs) else None
        signals = [i["sequence"] for i in inputs if i["sequence"] is not None]
        return dict(tx, **time_fields(tx.get("block_time")), input_details=inputs, output_details=outputs,
                    confirmations=status["confirmations"], total_input=total, total_output=sum(o["units"] for o in outputs),
                    first_seen=pending.get("time") if pending else None, fee_rate=rate, weight=weight,
                    version=raw.get("version"), size=raw.get("size"), vsize=vsize, locktime=raw.get("locktime"),
                    rbf=any(s < 0xfffffffe for s in signals) if len(signals)==len(inputs) else None,
                    segwit=any(v.get("witness") or v.get("txinwitness") for v in raw["vin"]),
                    hex=hex_data, decoded=decoded, proof=proof)

    def output(self, key: str, index: int) -> dict:
        tx = self.provider.transaction(identifier(key))
        if index not in range(len(tx["outputs"])):
            raise ValueError("Output index out of range.")
        if self.core:
            spend = self.provider.outspends(tx)[index]
            return dict(spent=bool(spend) if spend is not None else None, txid=spend[0] if spend else None)
        return self.provider.get(key, f"/outspend/{index}")


class AddressService(BlockchainService):
    def inspect(self, value: str, cursor: str = "") -> dict:
        if self.core:
            raise ValueError("Bitcoin Core has no general address history RPC. No public lookup was made.")
        address = self.provider.normalize_address(value, "Bitcoin")
        path = f"address/{address}"
        info = self.get(path)
        if info["address"] != address:
            raise SourceError("Address response mismatch.")
        stats, pool = info["chain_stats"], info["mempool_stats"]
        rows = self.get(path + ("/txs/chain/" + identifier(cursor) if cursor else "/txs"))
        unspent = self.optional("Unspent outputs", self.get, path + "/utxo") if not cursor else None
        history = []
        confirmed = []
        for row in rows:
            tx = self.provider._normalize(row, identifier(row["txid"]))
            received = sum(o["units"] for o in tx["outputs"] if o["address"] == address)
            prev = tx["previous_outputs"]
            spent = sum(o["units"] for o in prev if o["address"] == address) if all(prev) else None
            if spent is None:
                self.warnings.append("Missing previous output. Balance series may be incomplete.")
            history.append(dict(id=tx["id"], received=received, spent=spent, block=tx["block"],
                                time=tx["block_time"], confirmed=tx["confirmed"], inputs=tx["inputs"],
                                outputs=tx["outputs"], label=tx["label"]))
            if tx["confirmed"]:
                confirmed.append(tx["id"])
        if pool["tx_count"] > 50:
            self.warnings.append("Provider displays at most 50 pending records.")
        kind = ("P2PKH" if address.startswith("1") else "P2SH" if address.startswith("3") else
                "P2TR" if address.startswith("bc1p") and len(address)==62 else
                "P2WPKH" if address.startswith("bc1q") and len(address)==42 else
                "P2WSH" if address.startswith("bc1q") else "Witness program")
        for totals in (stats, pool):
            if any(type(totals[k]) is not int or totals[k] < 0 for k in ("funded_txo_sum", "spent_txo_sum", "tx_count")):
                raise SourceError("Invalid address amounts or count.")
        return dict(address=address, type=kind, confirmed=stats["funded_txo_sum"]-stats["spent_txo_sum"],
                    pending=pool["funded_txo_sum"]-pool["spent_txo_sum"], received=stats["funded_txo_sum"],
                    spent=stats["spent_txo_sum"], count=stats["tx_count"], pending_count=pool["tx_count"],
                    utxo_count=len(unspent) if unspent is not None else None, history=history,
                    cursor=confirmed[-1] if len(confirmed)==25 else None)


class NetworkMonitor(BlockchainService):
    def snapshot(self) -> dict:
        start = monotonic()
        if self.core:
            key = self.rpc("getbestblockhash")
            node = self.provider.status()
            details = self.optional("Network information", self.rpc, "getnetworkinfo") or {}
            tips = self.optional("Chain tips", self.rpc, "getchaintips")
            node = dict(node, version=details.get("subversion"), peers=details.get("connections"),
                        tips=len(tips) if tips is not None else None)
            pool = self.rpc("getmempoolinfo")
            pending, size = pool["size"], pool["bytes"]
            fees = {}
            for n in (2, 6, 12):
                estimate = self.optional("Fee estimate", self.rpc, "estimatesmartfee", n)
                if estimate and "feerate" in estimate:
                    fees[n] = str(Decimal(estimate["feerate"])*100000)
        else:
            key = self.provider.text("blocks/tip/hash")
            pool = self.get("mempool")
            pending, size = pool["count"], pool["vsize"]
            fees = self.optional("Fee estimates", self.get, "fee-estimates") or {}
            node = None
        recent = self.recent()
        if not recent or recent[0]["hash"] != identifier(key):
            raise SourceError("Tip changed during refresh. Retry the network snapshot.")
        return dict(tip=recent[0], recent=recent, pending=pending, vsize=size, fees=fees, node=node,
                    latency_ms=round((monotonic()-start)*1000))


class SearchService:
    def __init__(self, provider: BitcoinCoreSource | EsploraSource):
        self.provider = provider

    def run(self, value: str, kind: str = "auto", page: int = 1, cursor: str = "") -> dict:
        key = value.strip()
        if not key or len(key)>100:
            raise ValueError("Enter a Bitcoin transaction ID, block hash, height or address.")
        if kind == "auto":
            if TXID.fullmatch(key.lower()):
                # A normal block hash has leading zeroes, but that is not a type test.
                try:
                    self.provider.transaction(key.lower())
                    kind = "tx"
                except UnknownTransaction as exc:
                    try:
                        self.provider.block(key.lower())
                    except UnknownBlock:
                        raise exc
                    kind = "block"
            elif key.isdecimal() and len(key)<11:
                kind = "block"
            else:
                kind = "address"
        if kind == "tx":
            service = TransactionService(self.provider)
            result = service.inspect(key.lower())
        elif kind == "block":
            service = BlockService(self.provider)
            result = service.inspect(key, page)
        elif kind == "address":
            service = AddressService(self.provider)
            result = service.inspect(key, cursor)
        else:
            raise ValueError("Unsupported lookup type.")
        return dict(kind=kind, result=result, warnings=service.warnings)
