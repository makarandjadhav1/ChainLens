"""Deterministic network fixtures. No test in this module uses an external service."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app import ChainLens
from bitcoin_core import BitcoinCoreSource
from chains import EsploraSource
from runtime import Cancelled, Configuration, Operation, Storage
from services import BlockService, SearchService, NetworkMonitor
import test_bitcoin_core as fixtures
from test_bitcoin_core import FixtureNode, FOCUS
from tracing import UnknownTransaction, SourceError
from workspace import PAGES

ADDRESS = "1"+"A"*29
TX = "f"*64
PREV = "e"*64
NEXT = "c"*64


def key(n):
    return f"{n+1:064x}"


def header(n):
    return dict(id=key(n), height=n, timestamp=1700000000+n, tx_count=2, difficulty=23,
                previousblockhash=key(n-1) if n else None)


def status(n):
    return dict(confirmed=True, block_hash=key(n), block_height=n, block_time=1700000000+n)


def record(txid, n, parent=None):
    out = dict(value=500, scriptpubkey_address=ADDRESS, scriptpubkey_type="p2pkh")
    vin = dict(txid=parent, vout=0, prevout=out) if parent else dict(is_coinbase=True)
    return dict(txid=txid, status=status(n), fee=0, version=2, weight=501, size=200, locktime=0,
                vin=[dict(vin, sequence=4, witness=["00"])], vout=[out])


class ExplorerFixture(EsploraSource):
    def __init__(self):
        super().__init__("btc")
        self.calls = []
        self.rows = {TX:record(TX,170,PREV), PREV:record(PREV,169), NEXT:record(NEXT,171,TX)}
        self.current = 175

    def text(self, path):
        if path.startswith("block-height/"):
            return key(int(path.split("/")[-1]))
        if path=="blocks/tip/hash":
            return key(self.current)
        return "00"

    def _get_json(self, path):
        self.calls.append(path)
        parts = path.split("/")
        if parts[0]=="block":
            n = int(parts[1],16)-1
            if len(parts)==2:
                return header(n)
            return {"status":dict(in_best_chain=n<=self.current,next_best=key(n+1)),
                    "txids":[PREV,TX], "txs":[self.rows[PREV],self.rows[TX]]}[parts[2]]
        if parts[0]=="tx":
            txid = parts[1]
            if txid not in self.rows:
                raise UnknownTransaction("Unknown test transaction")
            tx = self.rows[txid]
            if len(parts)==2:
                return tx
            dest = {PREV:TX,TX:NEXT}.get(txid)
            spend = dict(spent=True,txid=dest,vin=0,status=self.rows[dest]["status"]) if dest else dict(spent=False)
            return {"status":tx["status"],"outspends":[spend],"outspend":spend,
                    "merkle-proof":dict(pos=1,merkle=[PREV])}[parts[2]]
        stats = dict(funded_txo_sum=500,spent_txo_sum=0,tx_count=1)
        return {"blocks/tip/height":self.current, "blocks":[header(i) for i in range(self.current,165,-1)],
                "mempool":dict(count=23,vsize=12000), "fee-estimates":{"2":12},
                "address/"+ADDRESS:dict(address=ADDRESS,chain_stats=stats,mempool_stats=dict.fromkeys(stats,0)),
                "address/"+ADDRESS+"/txs":[self.rows[PREV]], "address/"+ADDRESS+"/utxo":[{}],
                "address/"+ADDRESS+"/txs/chain/"+PREV:[]}[path]


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.provider = ExplorerFixture()
        self.app = ChainLens()

    def get(self, path):
        with patch("app.EsploraSource",return_value=self.provider):
            return fixtures.BitcoinCoreTests._get(self.app, path)

    def test_pages_and_escaping(self):
        for page in PAGES:
            head,body=self.get(page+"?q=%22%3E%3Cscript%3Ex")
            self.assertIn(b"200 OK",head)
            self.assertNotIn(b'"><script>x',body)
            self.assertIn(b"workspace.js",body)
        self.assertIn(b"400 Bad Request",self.get("/api/search?kind=tx&q=garbage")[0])

    def test_trace_and_output_expansion(self):
        head,body=self.get("/api/trace?mode=live&q="+TX)
        trace=json.loads(body)["result"]
        self.assertEqual(len(trace["edges"]),2)
        self.assertEqual(trace["edges"][0]["btc"],"0.00000500")
        self.assertEqual(trace["edges"][1]["block"],171)
        self.assertEqual(self.provider.calls.count("tx/"+TX),1)
        _,body=self.get("/api/output?q="+TX+"&output=0")
        self.assertEqual(json.loads(body)["result"]["txid"],NEXT)

    def test_transaction_details(self):
        data=SearchService(self.provider).run(TX)["result"]
        self.assertEqual((data["total_input"],data["total_output"],data["fee_rate"]),(500,500,"0.000"))
        self.assertEqual(data["vsize"],126)
        self.assertTrue(data["rbf"] and data["segwit"])
        self.assertEqual(data["input_details"][0]["previous"]["block_height"],169)
        self.assertEqual(data["output_details"][0]["spending"]["block_height"],171)
        self.assertEqual(data["confirmations"],6)
        self.assertIsNone(data["first_seen"])
        self.assertIn("+05:30",data["ist"])

    def test_pending(self):
        self.provider.rows[TX]["status"]=dict(confirmed=False)
        tx=SearchService(self.provider).run(TX)["result"]
        self.assertEqual(tx["confirmations"],0)
        self.assertIsNone(tx["proof"])
        self.assertIsNone(tx["block_time"])

    def test_address_and_cursor(self):
        data=SearchService(self.provider).run(ADDRESS)["result"]
        self.assertEqual((data["confirmed"],data["utxo_count"]),(500,1))
        self.assertEqual(SearchService(self.provider).run(ADDRESS,cursor=PREV)["result"]["history"],[])

    def test_block_hash_height_and_neighbors(self):
        for value in ("170",key(170)):
            data=SearchService(self.provider).run(value)["result"]
            self.assertEqual(data["next_hash"],key(171))
            self.assertEqual(data["previous_hash"],key(169))
            self.assertEqual(len(data["neighborhood"]),11)
        for height in (0,175):
            data=BlockService(self.provider).inspect(str(height))
            self.assertEqual(len(data["neighborhood"]),6)
        self.assertIsNone(data["next_hash"])

    def test_reorg_and_stale(self):
        self.provider.current=169
        stale=BlockService(self.provider).inspect(key(170))
        self.assertFalse(stale["in_best_chain"])
        self.assertIsNone(stale["next_hash"])
        with self.assertRaisesRegex(SourceError,"changed"):
            SearchService(self.provider).run(TX)

    def test_core_transaction_and_privacy(self):
        node=FixtureNode()
        original=node.call
        def call(method,*args):
            if method=="getblockcount":
                return 200
            if method=="getblockhash":
                return next(k for k,v in node.blocks.items() if v["height"]==args[0])
            if method=="gettxoutproof":
                return "abc"
            return original(method,*args)
        node.call=call
        service=SearchService(BitcoinCoreSource(node))
        tx=service.run(FOCUS)["result"]
        self.assertEqual(tx["total_input"],100000003)
        self.assertEqual(tx["proof"],"abc")
        with self.assertRaisesRegex(ValueError,"No public"):
            service.run(ADDRESS)

    def test_network_and_local_only(self):
        self.assertEqual(NetworkMonitor(self.provider).snapshot()["pending"],23)
        with patch.object(Configuration,"local_only",True):
            self.assertIn(b"502 Bad Gateway",self.get("/api/network")[0])
            with self.assertRaisesRegex(SourceError,"disabled"):
                EsploraSource("btc").get(TX)

    def test_budget_pause_and_cancel(self):
        token="0"*32
        with Operation(token,1).run() as job:
            Operation.control(token,"pause")
            self.assertEqual(job.state,"pause")
            Operation.control(token,"resume")
            job.checkpoint()
            with self.assertRaises(SourceError):
                job.checkpoint()
            Operation.control(token,"cancel")
            with self.assertRaises(Cancelled):
                job.checkpoint()
        self.assertNotIn(token,Operation.registry)

    def test_disconnect_and_rate_limiting(self):
        with patch("runtime.HTTPSConnection") as connection, patch("runtime.time.sleep"):
            reply=MagicMock(status=429,reason="Too Many Requests")
            reply.read.return_value=b"rate limit"
            reply.getheader.return_value="0"
            connection.return_value.getresponse.return_value=reply
            with self.assertRaisesRegex(SourceError,"429"):
                EsploraSource("btc").get(TX)
            self.assertEqual(connection.call_count,3)
            connection.return_value.request.side_effect=OSError("offline")
            with self.assertRaisesRegex(SourceError,"could not be reached"):
                EsploraSource("btc").get(TX)

    def test_evidence_integrity_and_expiration(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(Configuration,"directory",Path(directory)), \
                patch.object(Configuration,"evidence",True),Operation().run() as op:
            Storage.record("example",b"raw",5)
            self.assertEqual(Storage.read("example"),b"raw")
            self.assertTrue(op.sources[-1]["cached"])
            with patch("runtime.time.time",return_value=10**12):
                self.assertIsNone(Storage.read("example"))
            db=sqlite3.connect(Path(directory)/"evidence.sqlite3")
            row=db.execute("select body,sha256,retrieved from records").fetchone()
            db.close()
            self.assertEqual(row[:2],(b"raw",hashlib.sha256(b"raw").hexdigest()))
            self.assertIn("+00:00",row[-1])


    def test_block_pagination_uses_esplora_page_offset(self):
        ids = [PREV] + [key(i) for i in range(25)]
        path = "block/" + key(170)
        original = self.provider._get_json

        def page(endpoint):
            if endpoint == path:
                return dict(header(170), tx_count=len(ids))
            if endpoint == path + "/txids":
                return ids
            if endpoint == path + "/txs/25":
                return [dict(txid=ids[25])]
            return original(endpoint)

        with patch.object(self.provider, "_get_json", side_effect=page) as requests:
            block = BlockService(self.provider).inspect("170", page=2)
        self.assertEqual(block["transactions"], ids[25:])
        requests.assert_any_call(path + "/txs/25")

    def test_confirmations_refresh(self):
        for height in (175, 176):
            self.provider.current = height
            for route in ("confirmations?q=" + TX, "blockstatus?q=" + key(170)):
                head, body = self.get("/api/" + route)
                self.assertIn(b"200 OK", head)
                self.assertEqual(json.loads(body)["result"]["confirmations"], height - 169)

    def test_read_only_rpc_allowlist(self):
        from bitcoin_core import BitcoinCoreRPC
        rpc = object.__new__(BitcoinCoreRPC)
        with self.assertRaisesRegex(ValueError, "read-only"):
            rpc.call("sendrawtransaction", "00")

    def test_real_endpoint_shapes_and_no_live_fallback(self):
        with patch("chains.PublicHTTP.get", return_value=b"00") as request:
            client = EsploraSource("btc")
            self.assertEqual(client.text("tx/" + TX + "/hex"), "00")
            self.assertEqual(request.call_args.args[:2], ("blockstream.info", "/api/tx/" + TX + "/hex"))
        with patch("chains.PublicHTTP.get", side_effect=OSError("disconnected")):
            head, body = fixtures.BitcoinCoreTests._get(self.app, "/api/search?mode=live&q=" + TX)
            self.assertIn(b"502 Bad Gateway", head)
            self.assertEqual(set(json.loads(body)), {"error"})
