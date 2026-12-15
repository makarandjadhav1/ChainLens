"""Published Bitcoin block 170 vectors and isolated synthetic EVM fixtures."""
import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from app import ChainLens
from chains import EsploraSource, HISTORIC
from ethereum import EthereumProvider, EthereumInvestigation, SmartContractAnalyzer, storage_slot
from evidence import EvidenceManager
from evm_codec import ContractABIDecoder, EthereumTrieVerifier, amount, signature, keccak
from funds import TokenTransferParser, TransactionDecoder, InternalCallTracer, FundFlowTracer, FlowLimits
from merkle import (MerkleService, MerkleProofVerifier, MerkleTree, BlockHeaderVerifier,
                    CorePartialTree, checksum)
from runtime import Configuration, Storage
from tracing import SourceError
import test_bitcoin_core as http

# https://explore21.com/block/170 and https://gist.github.com/nullhack/e61eececdd96f032a37f17fa86bb5f40
BLOCK = "00000000d1145790a8694403d4063f323d499e655c83426834d4ce2f8dd4a2ee"
PREVIOUS = "000000002a22cfee1f2c846adbd12b3e183d4f97683f85dad08a79780a84bd55"
ROOT = "7dac2c5666815c17a3b36427de37bb9d2e2c5ccec3f8633eb91a4205cb4c10ff"
REWARD = "b1fea52486ce0c62bb442b530a3f0132b826c74e473d1f2c220bfa78111c5082"
HEADER = (struct.pack("<I",1)+bytes.fromhex(PREVIOUS)[::-1]+bytes.fromhex(ROOT)[::-1]+
          struct.pack("<III",1231731025,0x1d00ffff,1889418792)).hex()


class BitcoinFixture(EsploraSource):
    def __init__(self):
        super().__init__("btc")
        self.confirmed = True
        self.proof = dict(pos=1,merkle=[REWARD],block_height=170)
        self.header = HEADER

    def transaction(self, key):
        return dict(id=key,block_hash=BLOCK if self.confirmed else None,confirmed=self.confirmed)

    def _get_json(self, path):
        return {"tx/"+HISTORIC+"/status":dict(confirmed=self.confirmed,block_hash=BLOCK,block_height=170),
                "tx/"+HISTORIC+"/merkle-proof":self.proof,"block/"+BLOCK+"/txids":[REWARD,HISTORIC],
                "block/"+BLOCK:dict(id=BLOCK,merkle_root=ROOT,tx_count=2,height=170,timestamp=1231731025),
                "blocks/tip/height":170}[path]

    def text(self, path):
        return BLOCK if path=="block-height/170" else self.header


class BitcoinVerificationTests(unittest.TestCase):
    def setUp(self):
        self.provider=BitcoinFixture()
        self.service=MerkleService(self.provider)

    def test_historical_hash_and_root(self):
        h=BlockHeaderVerifier.verify(HEADER,BLOCK)
        self.assertTrue(h["header_matches"])
        self.assertEqual(h["recorded_root"],ROOT)
        for full in (False,True):
            r=self.service.inspect_proof(HISTORIC,full)
            self.assertEqual(r["state"],"MERKLE PROOF VERIFIED")
            self.assertEqual(r["calculated_root"],ROOT)
            self.assertEqual(r.pop("evidence_sha256"),checksum(r))

    def test_internal_byte_order(self):
        proof=MerkleProofVerifier(HISTORIC,1,2,[REWARD]).calculate()
        self.assertEqual(proof["steps"][0]["internal_bytes"],(bytes.fromhex(REWARD)[::-1]+bytes.fromhex(HISTORIC)[::-1]).hex())
        self.assertEqual(proof["calculated_root"],ROOT)

    def test_core_partial_tree(self):
        data=HEADER+"0200000002"+bytes.fromhex(REWARD)[::-1].hex()+bytes.fromhex(HISTORIC)[::-1].hex()+"0105"
        proof=CorePartialTree(data).proof(HISTORIC,HEADER,2)
        self.assertEqual(proof,dict(pos=1,merkle=[REWARD]))

    def test_wrong_position_depth_and_hash(self):
        for position,branch in [(0,[REWARD]),(2,[REWARD]),(1,[]),(1,["00"*32]),(-1,[REWARD])]:
            self.provider.proof=dict(pos=position,merkle=branch)
            self.assertEqual(self.service.inspect_proof(HISTORIC)["state"],"MERKLE PROOF FAILED")

    def test_bad_header(self):
        self.provider.header="02"+HEADER[2:]
        self.assertEqual(self.service.inspect_proof(HISTORIC)["state"],"MERKLE PROOF FAILED")

    def test_single_and_odd(self):
        for n in [1,3,5,7,9]:
            ids=[hashlib.sha256(str(i).encode()).hexdigest() for i in range(n)]
            tree=MerkleTree(ids)
            if n==1:
                self.assertEqual(tree.root,ids[0])
            for i,txid in enumerate(ids):
                proof=MerkleProofVerifier(txid,i,n,tree.branch(i)).calculate()
                self.assertEqual(proof["calculated_root"],tree.root)
            if n>1:
                self.assertEqual(tree.branch(n-1)[0],ids[-1])
                self.assertTrue(tree.children(1,n//2)[1]["duplicate"])
        with self.assertRaises(ValueError):
            MerkleTree([REWARD,REWARD])

    def test_missing_and_pending(self):
        self.provider.proof=None
        self.assertEqual(self.service.inspect_proof(HISTORIC)["state"],"PROOF UNAVAILABLE")
        self.provider.confirmed=False
        self.assertEqual(self.service.inspect_proof(HISTORIC)["state"],"UNCONFIRMED TRANSACTION")

    def test_stale_chain(self):
        with patch.object(self.service,"at_height",side_effect=[BLOCK,"00"*32]):
            self.assertEqual(self.service.inspect_proof(HISTORIC)["state"],"STALE BLOCK")

    def test_merkle_route(self):
        with patch("app.EsploraSource",return_value=self.provider):
            head,body=http.BitcoinCoreTests._get(ChainLens(),"/api/merkle?q="+HISTORIC)
        self.assertIn(b"200 OK",head)
        self.assertEqual(json.loads(body)["result"]["recorded_root"],ROOT)


A,B,C,D = ["0x"+c*40 for c in "abcd"]
TX,H = ["0x"+c*64 for c in "ef"]


def w(n):
    return f"{n:064x}"


def topic(addr):
    return "0x"+w(int(addr,16))


def event(sig, topics, data="0x", index=1):
    return dict(address=C,topics=[sig]+topics,data=data,logIndex=hex(index),transactionHash=TX,blockHash=H)


class EthereumFixture(EthereumProvider):
    def __init__(self):
        self.capabilities={}
        self.name="Fixture"
        self.indexed=False
        self.warnings=[]
        self.tx=dict(hash=TX,to=C,value="0x1",gas="0x5208",input="0xa9059cbb"+w(int(B,16))+w(72),
                     blockHash=H,transactionIndex="0x0",**{"from":A})
        self.block=dict(number="0x42",hash=H,transactions=[TX],timestamp="0x6655",parentHash=TX,
                        stateRoot=H,transactionsRoot=H,receiptsRoot=TX)
        self.log=event(TokenTransferParser.transfer,[topic(A),topic(B)],"0x"+w(72))
        self.receipt=dict(transactionHash=TX,blockHash=H,blockNumber="0x42",transactionIndex="0x0",status="0x1",
                          logs=[self.log,self.log],gasUsed="0x5208",effectiveGasPrice="0x2")
        self.tree={"type":"CALL","from":A,"to":C,"value":"0x1","calls":[
            {"type":"CALL","from":C,"to":D,"value":"0x6"},
            {"type":"DELEGATECALL","from":C,"to":A,"value":"0x1"},
            {"type":"CALL","from":C,"to":A,"value":"0x8","error":"revert","calls":[
                {"type":"CALL","from":A,"to":B,"value":"0x5"}]}]}
        self.calls=[]

    def call(self, method,*args,**kwargs):
        self.calls.append(method)
        if method=="eth_call":
            return "0x"+w(6) if args[0]["data"]==signature("decimals()")[:10] else "0x"
        return {"eth_getBlockByNumber":self.block,"eth_getBlockByHash":self.block,
                "eth_getTransactionByHash":self.tx,"eth_getTransactionReceipt":self.receipt,
                "eth_blockNumber":"0x42","eth_getBalance":"0x1","eth_getCode":"0x6000",
                "debug_traceTransaction":self.tree,"trace_transaction":None,
                "eth_getStorageAt":"0x"+w(0),"eth_getProof":None, "eth_getLogs":self.receipt["logs"]}[method]

    def history(self, *args):
        return [TX,TX]


class EthereumTests(unittest.TestCase):
    def setUp(self):
        self.p=EthereumFixture()

    def test_keccak_and_amount(self):
        self.assertEqual(keccak(b"").hex(),"c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")
        self.assertEqual(signature("transfer(address,uint256)")[:10],"0xa9059cbb")
        self.assertEqual(amount(1000000000000000001,18),"1.000000000000000001")
        self.assertEqual(storage_slot("implementation"),"0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc")

    def test_missing_abi_and_decode(self):
        call=ContractABIDecoder().parse(self.p.tx["input"])
        self.assertEqual(call["name"],"transfer")
        self.assertEqual(call["parameters"][1],"72")
        self.assertIn("Unverified",call["confidence"])
        self.assertIsNone(ContractABIDecoder().parse("0x12345678")["name"])

    def test_transfer_frames_and_duplicates(self):
        data=TransactionDecoder(self.p).inspect(TX)
        self.assertEqual([e["raw_amount"] for e in data["transfers"]],["1","6","72"])
        self.assertEqual(data["calls"][2]["context"],C)
        self.assertEqual(data["calls"][-1]["status"],"rolled back")
        self.assertEqual(data["transfers"][-1]["normalized"],"0.000072")
        self.assertEqual(data["fee_wei"],"42000")

    def test_approval_is_not_a_transfer(self):
        log=event(TokenTransferParser.approval,[topic(A),topic(B)],"0x"+w(8))
        self.assertFalse(TokenTransferParser().parse(log)[0])

    def test_nft(self):
        log=event(TokenTransferParser.transfer,[topic(A),topic(B),"0x"+w(91)])
        row=TokenTransferParser().parse(log)[0][0]
        self.assertEqual((row["asset"],row["token_id"],row["amount"]),("ERC-721","91",1))

    def test_1155_batch(self):
        data="0x"+"".join(map(w,[64,160,2,77,88,2,3,4]))
        log=event(TokenTransferParser.batch,[topic(D),topic(A),topic(B)],data)
        rows=TokenTransferParser().parse(log)[0]
        self.assertEqual([(r["token_id"],r["amount"]) for r in rows],[("77",3),("88",4)])

    def test_revert_excludes_transfers(self):
        self.p.receipt["status"]="0x0"
        data=TransactionDecoder(self.p).inspect(TX)
        self.assertFalse(data["transfers"])
        self.assertFalse(any(c["transfers_value"] for c in data["calls"]))

    def test_missing_trace(self):
        self.p.tree=None
        data=TransactionDecoder(self.p).inspect(TX)
        self.assertFalse(data["calls"])
        self.assertEqual(len(data["transfers"]),2)
        self.assertIn("trace_transaction",self.p.calls)

    def test_proxy(self):
        code="0x363d3d373d3d3d363d73"+B[2:]+"5af43d82803e903d91602b57fd5bf3"
        self.assertEqual(SmartContractAnalyzer(self.p).proxy(C,code,"latest")["implementation"],B)

    def test_history_dedup_and_depth(self):
        flow=FundFlowTracer(self.p)
        with patch.object(self.p,"history",wraps=self.p.history) as history:
            result=flow.run(A,FlowLimits(depth=1,direction="forward"))
            self.assertEqual(history.call_count,1)
        self.assertEqual(len(result["transfers"]),2)
        self.assertIn("Depth limit",result["limits"])
        self.assertEqual(self.p.calls.count("eth_getTransactionByHash"),1)
        self.assertEqual(len(flow.run(A,FlowLimits(asset="erc-20"))["transfers"]),1)

    def test_capabilities_and_restricted_methods(self):
        with self.assertRaises(ValueError):
            EthereumProvider.call(self.p,"eth_sendTransaction",{})
        with patch.dict("os.environ",{"CHAINLENS_ETH_RPC":"https://example.invalid"}),patch.object(Configuration,"local_only",True):
            with self.assertRaises(SourceError):
                EthereumProvider()

    def test_api_timeout_and_429(self):
        from urllib.parse import urlsplit
        for code in (429,None):
            p=object.__new__(EthereumProvider)
            p.blocked=set()
            with patch("ethereum.HTTPSConnection") as conn,patch("ethereum.time.sleep"):
                if code:
                    conn.return_value.getresponse.return_value.status=code
                    conn.return_value.getresponse.return_value.getheader.return_value="1"
                else:
                    conn.return_value.request.side_effect=TimeoutError()
                with self.assertRaises(SourceError):
                    p.transport(urlsplit("https://example.invalid"),"test")
                self.assertEqual(conn.call_count,3)

    def test_contract_api(self):
        with patch("app.EthereumProvider",return_value=self.p):
            head,body=http.BitcoinCoreTests._get(ChainLens(),"/api/contract?q="+TX)
        self.assertIn(b"200 OK",head)
        self.assertEqual(json.loads(body)["result"]["function"]["name"],"transfer")

    def test_evidence_audit(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(Configuration,"directory",Path(directory)),patch.object(Configuration,"evidence",True):
            Storage.record("test",b"original")
            EvidenceManager.log("merkle",HISTORIC,"200")
            record=EvidenceManager.inventory(1)
            self.assertEqual(len(record["audit"]),1)
            self.assertEqual(EvidenceManager.original(record["evidence"][0]["id"])[1],b"original")
            self.assertNotIn(HISTORIC,json.dumps(record))


    def test_published_usdc_calldata_and_receipt_log_151(self):
        # Etherscan transaction 0x72cd9e9e0d53b401ee70f8d5058770e4c39060b66dc2302094da4989c5a53cc9
        calldata = ("0xa9059cbb0000000000000000000000008e1fd5d2e2ae8b9f63b03494d4182cf39f9877c9"
                    "0000000000000000000000000000000000000000000000000000000043da02a8")
        log = dict(address="0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",logIndex="0x97",
                   topics=["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
                           topic("0xa34d615f888b46e5c4f5fb1e00a2f2189cee2b6e"),
                           topic("0x8e1fd5d2e2ae8b9f63b03494d4182cf39f9877c9")],
                   data="0x0000000000000000000000000000000000000000000000000000000043da02a8")
        call = ContractABIDecoder().parse(calldata)
        row = TokenTransferParser().parse(log)[0][0]
        self.assertEqual(call["parameters"],[row["destination"],str(row["amount"])])
        self.assertEqual(amount(row["amount"],6),"1138.361")

    def test_abi_with_installed_web3(self):
        from evm_codec import Web3
        if not Web3:
            self.skipTest("Web3.py is not installed")
        abi = [{"type":"function","name":"transfer","stateMutability":"nonpayable","outputs":[],
                "inputs":[{"name":"to","type":"address"},{"name":"value","type":"uint256"}]}]
        result = ContractABIDecoder().parse(self.p.tx["input"],abi)
        self.assertEqual(result["confidence"],"Explorer ABI match")
        self.assertEqual(result["parameters"]["value"],"72")

    def test_account_and_storage_mpt(self):
        try:
            import rlp
            from trie import HexaryTrie
        except ImportError:
            self.skipTest("trie and rlp are not installed")
        storage = HexaryTrie(db={})
        slot = keccak(bytes(32))
        storage[slot] = rlp.encode(42)
        state = HexaryTrie(db={})
        key = keccak(bytes.fromhex(C[2:]))
        state[key] = rlp.encode([1,5,storage.root_hash,keccak(b"")])
        def encode(nodes):
            return ["0x"+rlp.encode(n).hex() for n in nodes]
        proof = dict(address=C,nonce="0x1",balance="0x5",codeHash="0x"+keccak(b"").hex(),
                     storageHash="0x"+storage.root_hash.hex(),accountProof=encode(state.get_proof(key)),
                     storageProof=[dict(key="0x0",value="0x2a",proof=encode(storage.get_proof(slot)))])
        root = "0x"+state.root_hash.hex()
        self.assertEqual(EthereumTrieVerifier.verify(proof,root,C,["0x0"])["state"],"ACCOUNT AND STORAGE PATHS VERIFIED")
        proof["balance"]="0x6"
        self.assertEqual(EthereumTrieVerifier.verify(proof,root,C,["0x0"])["state"],"PROOF FAILED")


    def test_fallback_trace_transaction(self):
        provider=MagicMock()
        provider.optional.side_effect=[None,[
            {"traceAddress":[],"type":"call","action":{"callType":"call","from":A,"to":B}},
            {"traceAddress":[0],"type":"call","action":{"callType":"call","from":B,"to":C,"value":"0x7"}}]]
        frames,method=InternalCallTracer(provider).trace(TX,True)
        self.assertEqual(method,"trace_transaction")
        self.assertTrue(frames[1]["transfers_value"])
        self.assertEqual(frames[1]["parent"],"0")

    def test_protocol_signals_do_not_duplicate_movements(self):
        parser=TokenTransferParser()
        swap=event(parser.swap2,[topic(A),topic(B)],"0x"+"".join(map(w,[30,0,0,19])))
        transfers,signals=parser.parse(swap)
        self.assertFalse(transfers)
        self.assertEqual(signals[0]["pool_delta_raw"],["30","-19"])
        wrap=event(parser.deposit,[topic(A)],"0x"+w(21))
        self.assertEqual(parser.parse(wrap)[1][0]["units"],"21")
        bridge=event(parser.eth_bridge,[topic(A),topic(B)],"0x"+w(100)+w(64)+w(0))
        self.assertIn("Unverified",parser.parse(bridge)[1][0]["kind"])

    def test_slot_based_proxy_and_chain_change(self):
        with patch.object(self.p,"optional",return_value=topic(B)):
            proxy=SmartContractAnalyzer(self.p).proxy(A,"0x6060","0x42")
            self.assertEqual(proxy["implementation"],B)
        real=self.p.call
        def changed(method,*args,**kwargs):
            return dict(hash=TX) if method=="eth_getBlockByNumber" else real(method,*args,**kwargs)
        with patch.object(self.p,"call",side_effect=changed):
            with self.assertRaisesRegex(SourceError,"canonical"):
                TransactionDecoder(self.p).inspect(TX)

    def test_time_amount_and_asset_filters(self):
        data=TransactionDecoder(self.p).inspect(TX)
        e=data["transfers"][-1]
        self.assertFalse(FlowLimits.parse(dict(since="50000")).accepts(e))
        self.assertFalse(FlowLimits.parse(dict(minimum="0.01")).accepts(e))
        self.assertTrue(FlowLimits.parse(dict(minimum="0.000072",asset="ERC-20")).accepts(e))
        with self.assertRaises(ValueError):
            FlowLimits.parse(dict(depth="33"))

