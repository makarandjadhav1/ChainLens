import io
import json
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app import ChainLens, Handler
from bitcoin_core import BitcoinCoreRPC, BitcoinCoreSource, RPCError
from chains import EsploraSource
from tracing import SourceError

PARENT, FOCUS, CHILD = ("a" * 64, "b" * 64, "c" * 64)
EARLIER, CONTAINING, LATER, HEADER_NEIGHBOR = ("1" * 64, "2" * 64, "3" * 64, "4" * 64)
BLOCK_TIME = 1_700_000_000


class FixtureNode:
    def __init__(self, indexed=True):
        self.indexed = indexed
        self.calls = []
        self.blocks = {
            EARLIER: self.header(EARLIER, 100, [PARENT]),
            CONTAINING: self.header(CONTAINING, 101, [FOCUS], previous=EARLIER, next_hash=HEADER_NEIGHBOR),
            LATER: self.header(LATER, 103, [CHILD], previous=HEADER_NEIGHBOR),
        }
        self.transactions = {
            PARENT: self.transaction(PARENT, EARLIER, [{"coinbase": "00"}], ["1.00000003"]),
            FOCUS: self.transaction(FOCUS, CONTAINING, [{"txid": PARENT, "vout": 0}], ["0.70000001", "0.30000001"]),
            CHILD: self.transaction(CHILD, LATER, [{"txid": FOCUS, "vout": 0}], ["0.70000000"]),
        }
        self.spenders = {(PARENT, 0): (FOCUS, CONTAINING), (FOCUS, 0): (CHILD, LATER)}

    @staticmethod
    def header(block_hash, height, txids, previous=None, next_hash=None):
        return dict(hash=block_hash, height=height, confirmations=200 - height, time=BLOCK_TIME + height,
                    mediantime=BLOCK_TIME, previousblockhash=previous, nextblockhash=next_hash,
                    merkleroot="e" * 64, version=536870912, bits="17012345", nonce=11, chainwork="0001",
                    difficulty=Decimal("123.45"), nTx=len(txids), size=377, strippedsize=300, weight=1277,
                    tx=txids)

    @staticmethod
    def transaction(txid, block, vin, amounts):
        return dict(txid=txid, blockhash=block, confirmations=2, fee=Decimal("0.00000001"), vin=vin,
                    vout=[dict(n=index, value=Decimal(amount), scriptPubKey=dict(type="pubkeyhash"))
                          for index, amount in enumerate(amounts)])

    def call(self, method, *args):
        self.calls.append((method, args))
        if method == "getblockchaininfo":
            return dict(chain="main", blocks=200, headers=200, initialblockdownload=False)
        if method == "getindexinfo":
            indexes = {"txindex": {"synced": True}}
            if self.indexed:
                indexes["txospenderindex"] = {"synced": True}
            return indexes
        if method == "getrawtransaction":
            return self.transactions[args[0]]
        if method == "getblock":
            return self.blocks[args[0]]
        if method == "getblockheader":
            return {key: val for key, val in self.blocks[args[0]].items()
                    if key not in ("size", "strippedsize", "weight", "tx")}
        if method == "gettxspendingprevout":
            results = []
            for row in args[0]:
                spend = self.spenders.get((row["txid"], row["vout"]))
                results.append(dict(row, spendingtxid=spend[0], blockhash=spend[1])
                               if self.indexed and spend else row)
            return results
        if method == "gettxout":
            return None if args[:2] in self.spenders else {"confirmations": 3}
        raise AssertionError((method, args))


class BitcoinCoreTests(unittest.TestCase):
    def test_trace_and_block_routes_group_actual_spends(self):
        application = ChainLens()
        node = FixtureNode()
        query = application.query({"mode": "core", "target": FOCUS, "depth": "2"})
        with patch("app.BitcoinCoreSource", side_effect=lambda: BitcoinCoreSource(node)):
            trace = application.trace(query)
            status, html = self._get(application, f"/?mode=core&target={FOCUS}")
            block_status, block_html = self._get(application, f"/block?mode=core&hash={CONTAINING}")

        self.assertIn(b"200 OK", status)
        self.assertIn(b"Blocks in this trace", html)
        self.assertIn(b"2023-11-14 22:15:01 UTC", html)
        self.assertIn(b"200 OK", block_status)
        self.assertIn(b"Transactions in this block", block_html)
        self.assertIn(HEADER_NEIGHBOR.encode(), block_html)
        self.assertEqual(trace["edges"][0]["units"], 100_000_003)
        self.assertEqual(trace["transactions"][0]["fee"], 1)
        projected = trace["block_trace"]
        self.assertEqual([block["hash"] for block in projected["records"]], [EARLIER, CONTAINING, LATER])
        self.assertEqual(projected["spend_links"], [
            dict(source=EARLIER, destination=CONTAINING, count=1),
            dict(source=CONTAINING, destination=LATER, count=1),
        ])
        self.assertEqual(projected["records"][1]["next_hash"], HEADER_NEIGHBOR)
        self.assertEqual(projected["records"][1]["difficulty"], "123.45")
        self.assertNotIn("transaction_ids", projected["records"][1])
        self.assertIn(("getrawtransaction", (CHILD, 2, LATER)), node.calls)

    def test_unknown_confirmed_spender_and_verified_unspent_are_distinct(self):
        node = FixtureNode(indexed=False)
        app = ChainLens()
        with patch("app.BitcoinCoreSource", return_value=BitcoinCoreSource(node)):
            report = app.trace(app.query(dict(mode="core", target=FOCUS)))
        self.assertEqual([out["spend_status"] for out in report["focus_outputs"]], ["unknown", "unspent"])
        self.assertIn("missing_data", report["coverage"])
        self.assertFalse(report["node_status"]["spender_index_ready"])

    def test_pending_transaction_has_no_containing_block(self):
        node = FixtureNode()
        node.transactions[FOCUS].pop("blockhash")
        node.transactions[FOCUS]["confirmations"] = 0
        app = ChainLens()
        with patch("app.BitcoinCoreSource", return_value=BitcoinCoreSource(node)):
            report = app.trace(app.query(dict(mode="core", target=FOCUS, direction="backward")))
        self.assertEqual(report["block_trace"]["transactions_without_block"], [FOCUS])
        self.assertEqual(len(report["block_trace"]["records"]), 1)
        self.assertFalse(report["transactions"][0]["confirmed"])

    def test_block_body_failure_preserves_verified_header(self):
        node = FixtureNode()
        original = node.call

        def call(method, *args):
            if method == "getblock":
                raise RPCError(method, -1)
            return original(method, *args)

        with patch.object(node, "call", side_effect=call):
            block = BitcoinCoreSource(node).block(CONTAINING, full=True)
        self.assertEqual(block["height"], 101)
        self.assertIn("without the block body", block["detail_warning"])

    def test_rpc_transport_uses_local_cookie_and_exact_amounts(self):
        with TemporaryDirectory() as directory:
            cookie = Path(directory) / ".cookie"
            cookie.write_text("__cookie__:example-fixture\n", encoding="ascii")
            rpc = BitcoinCoreRPC(port=18332, cookie_file=cookie)
        conn = MagicMock()
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.return_value = b'{"result":{"value":0.00000001},"error":null}'
        with patch("bitcoin_core.HTTPConnection", return_value=conn) as connection:
            result = rpc.call("gettxout", FOCUS, 0, True)
        self.assertEqual(result["value"], Decimal("0.00000001"))
        self.assertEqual(connection.call_args.args[:2], ("127.0.0.1", 18332))
        self.assertTrue(conn.request.call_args.kwargs["headers"]["Authorization"].startswith("Basic "))
        self.assertEqual(json.loads(conn.request.call_args.kwargs["body"])["method"], "gettxout")
        conn.close.assert_called_once()

    def test_other_network_is_rejected_by_core_source(self):
        node = FixtureNode()
        with patch.object(node, "call", return_value={"chain": "regtest"}):
            with self.assertRaisesRegex(SourceError, "mainnet"):
                BitcoinCoreSource(node).transaction(FOCUS)

    @staticmethod
    def _get(application, path):
        stream = io.BytesIO()
        command = io.BytesIO(f"GET {path} HTTP/1.0\r\n\r\n".encode())
        connection = SimpleNamespace(makefile=lambda *args: command, sendall=stream.write)
        with patch.object(Handler, "log_message"):
            Handler(connection, ("127.0.0.1", 9), SimpleNamespace(application=application))
        return stream.getvalue().split(b"\r\n\r\n", 1)


class ExplorerBlockTests(unittest.TestCase):
    def test_live_explorer_block_details_and_active_chain(self):
        response = {
            f"block/{CONTAINING}": dict(id=CONTAINING, height=101, timestamp=BLOCK_TIME, tx_count=1,
                                        size=377, weight=1277, previousblockhash=EARLIER, bits=0x17012345),
            f"block/{CONTAINING}/status": dict(in_best_chain=True, next_best=HEADER_NEIGHBOR),
            f"block/{CONTAINING}/txids": [FOCUS],
            "blocks/tip/height": 200,
        }
        with patch.object(EsploraSource, "_get_json", side_effect=response.__getitem__):
            record = EsploraSource("btc").block(CONTAINING, full=True)
        self.assertEqual(record["bits"], "17012345")
        self.assertEqual(record["confirmations"], 100)
        self.assertEqual(record["transaction_ids"], [FOCUS])
        self.assertEqual(record["previous_hash"], EARLIER)
        self.assertEqual(record["next_hash"], HEADER_NEIGHBOR)

    def test_public_live_trace_also_includes_blocks(self):
        status = dict(confirmed=True, block_hash=CONTAINING, block_height=101, block_time=BLOCK_TIME)
        response = {
            f"tx/{FOCUS}": dict(txid=FOCUS, status=status, fee=0,
                                vin=[dict(is_coinbase=True)], vout=[dict(value=100)]),
            f"tx/{FOCUS}/outspends": [dict(spent=False)],
            f"block/{CONTAINING}": dict(id=CONTAINING, height=101, timestamp=BLOCK_TIME, tx_count=1),
            f"block/{CONTAINING}/status": dict(in_best_chain=True, next_best=HEADER_NEIGHBOR),
            f"block/{CONTAINING}/txids": [FOCUS],
            "blocks/tip/height": 200,
        }
        application = ChainLens()
        with patch.object(EsploraSource, "_get_json", side_effect=response.__getitem__):
            trace = application.trace(application.query(dict(mode="live", target=FOCUS)))
        self.assertEqual(trace["block_trace"]["records"][0]["traced_transactions"], [FOCUS])
        self.assertIn(CONTAINING, trace["sources"]["Containing block API"])
