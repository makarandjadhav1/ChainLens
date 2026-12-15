"""Run explicitly with CHAINLENS_LIVE_TESTS=1 python -m unittest -v test_live."""
import os
import unittest

from app import ChainLens
from chains import EsploraSource, HISTORIC
from runtime import Operation
from services import SearchService, BlockService


@unittest.skipUnless(os.getenv("CHAINLENS_LIVE_TESTS")=="1", "External integration tests are opt-in")
class LiveBitcoinTests(unittest.TestCase):
    def setUp(self):
        self.provider=EsploraSource("btc")
        self.search=SearchService(self.provider)
        context=Operation().run()
        context.__enter__()
        self.addCleanup(context.__exit__,None,None,None)

    def test_historical(self):
        tx=self.search.run(HISTORIC)["result"]
        self.assertEqual(tx["block"],170)
        block=self.search.run(tx["block_hash"])["result"]
        self.assertIn(HISTORIC,block["transactions"])
        self.assertEqual(self.search.run("170")["result"]["hash"],block["hash"])
        for field,height in (("previous_hash",169),("next_hash",171)):
            self.assertEqual(self.provider.block(block[field])["height"],height)
        app=ChainLens()
        trace=app.trace(app.query(dict(mode="live",target=HISTORIC,depth="1")),self.provider)
        self.assertTrue(any(e["source"]==HISTORIC for e in trace["edges"]))
        self.assertTrue(any(e["destination"]==HISTORIC for e in trace["edges"]))

    def test_recent(self):
        key=self.provider.text("blocks/tip/hash")
        block=BlockService(self.provider).inspect(key)
        txid=block["transactions"][0]
        tx=self.search.run(txid)["result"]
        self.assertEqual(tx["block_hash"],key)
        address=next((out["address"] for out in tx["outputs"] if out["address"]),None)
        if address:
            self.assertEqual(self.search.run(address)["result"]["address"],address)

    def test_mempool(self):
        for row in self.provider._get_json("mempool/recent")[:3]:
            if not self.provider.get(row["txid"],"/status")["confirmed"]:
                self.assertFalse(self.search.run(row["txid"])["result"]["confirmed"])
                return
        self.skipTest("No pending transaction available in recent sample")


@unittest.skipUnless(os.getenv("CHAINLENS_LIVE_TESTS")=="1", "External investigation tests are opt-in")
class LiveForensicsTests(unittest.TestCase):
    def test_block_170_proof(self):
        from merkle import MerkleService
        with Operation().run():
            service=MerkleService(EsploraSource("btc"))
            for full in (False,True):
                record=service.inspect_proof(HISTORIC,full=full)
                self.assertEqual(record["state"],"MERKLE PROOF VERIFIED",record.get("reason"))
                self.assertEqual(record["height"],170)
                self.assertEqual(record["block_hash"],"00000000d1145790a8694403d4063f323d499e655c83426834d4ce2f8dd4a2ee")

    def test_usdc_transfer(self):
        from ethereum import EthereumProvider
        from funds import TransactionDecoder,TokenTransferParser
        key="0x72cd9e9e0d53b401ee70f8d5058770e4c39060b66dc2302094da4989c5a53cc9"
        usdc="0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
        if not any(os.getenv(k) for k in ("CHAINLENS_ETH_RPC","CHAINLENS_GETH_RPC","CHAINLENS_ALCHEMY_KEY","CHAINLENS_INFURA_KEY")):
            self.skipTest("Ethereum provider not configured")
        with Operation().run():
            choice=next(k for k,env in [("rpc","CHAINLENS_ETH_RPC"),("geth","CHAINLENS_GETH_RPC"),
                                          ("alchemy","CHAINLENS_ALCHEMY_KEY"),("infura","CHAINLENS_INFURA_KEY")] if os.getenv(env))
            provider=EthereumProvider(choice)
            data=TransactionDecoder(provider).inspect(key)
            self.assertEqual(data["status"],"Success")
            self.assertEqual(data["function"]["name"],"transfer")
            self.assertTrue(any(row["contract"]==usdc and row["raw_amount"]=="1138361000" for row in data["transfers"]))
            logs=provider.call("eth_getLogs",{"blockHash":data["block"]["hash"],"address":usdc,"topics":[TokenTransferParser.transfer]})
            self.assertTrue(any(row["transactionHash"]==key for row in logs))
            if data["trace_method"]:
                self.assertTrue(data["calls"])

