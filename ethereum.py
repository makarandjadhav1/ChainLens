"""Ethereum mainnet RPC, verified-source metadata and historical discovery."""
import json
import os
import re
import threading
import time
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import urlsplit, urlencode

from evm_codec import (EthereumTrieVerifier, Web3, amount, checked, decode, keccak, raw, signature, uint)
from runtime import Configuration, Operation, Storage
from services import time_fields
from tracing import SourceError


class EthereumProvider:
    chain_id = 1
    methods = frozenset(("eth_chainId","eth_blockNumber","eth_getTransactionByHash","eth_getTransactionReceipt",
                         "eth_getBlockByHash","eth_getBlockByNumber","eth_getCode","eth_getLogs","eth_getBalance",
                         "eth_getStorageAt","eth_call","debug_traceTransaction","trace_transaction","eth_getProof"))
    pacing = threading.Lock()
    last = {}

    def __init__(self, choice="rpc"):
        url = os.getenv("CHAINLENS_ETH_RPC","")
        if choice == "geth":
            url = os.getenv("CHAINLENS_GETH_RPC","http://127.0.0.1:8545")
        elif choice in ("alchemy","infura"):
            token = os.getenv("CHAINLENS_"+choice.upper()+"_KEY")
            if not token:
                raise SourceError("The selected Ethereum provider key is not configured.")
            url = ("https://eth-mainnet.g.alchemy.com/v2/" if choice=="alchemy" else
                   "https://mainnet.infura.io/v3/")+token
        elif choice != "rpc":
            raise ValueError("Unsupported Ethereum provider.")
        if not url:
            raise SourceError("Configure CHAINLENS_ETH_RPC or choose a configured Ethereum provider.")
        self.endpoint = urlsplit(url)
        local = self.endpoint.hostname in ("127.0.0.1","localhost","::1")
        if (not self.endpoint.hostname or self.endpoint.username or self.endpoint.password or
                self.endpoint.scheme not in (("https","http") if local else ("https",))):
            raise SourceError("Use a secure HTTPS endpoint or a loopback RPC URL.")
        if not local and (Configuration.local_only or choice=="geth"):
            raise SourceError("A local Ethereum node is required for this selection.")
        self.name = {"rpc":"Ethereum JSON-RPC","geth":"Local Geth","alchemy":"Alchemy","infura":"Infura"}[choice]
        self.indexed = bool(os.getenv("CHAINLENS_ETHERSCAN_KEY")) and not (Configuration.local_only or local)
        self.warnings = []
        self.cache = {}
        self.capabilities = {}
        self.blocked = set()
        if uint(self.call("eth_chainId")) != self.chain_id:
            raise SourceError("Ethereum mainnet required. Chain ID mismatch.")

    def warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def transport(self, endpoint, label, request=None):
        host = endpoint.hostname
        if host in self.blocked:
            raise SourceError("Provider temporarily unavailable for this investigation.")
        uri = endpoint.path or "/"
        if endpoint.query:
            uri += "?"+endpoint.query
        for attempt in range(3):
            delay = 0.4 * (2**attempt)
            with self.pacing:
                interval = 0.52 if host=="api.etherscan.io" else 0.09
                time.sleep(max(0,self.last.get(host,0)+interval-time.monotonic()))
                self.last[host] = time.monotonic()
            conn = (HTTPSConnection if endpoint.scheme=="https" else HTTPConnection)(host,endpoint.port,timeout=8)
            with Operation.request(conn):
                try:
                    conn.request("POST" if request else "GET",uri,request,{"Content-Type":"application/json"})
                    response = conn.getresponse()
                    body = response.read(8_000_001)
                    if len(body)>8_000_000:
                        raise SourceError("Ethereum response exceeded 8 MB.")
                    if response.status==200:
                        # Never persist reflected API credentials or authenticated URLs.
                        for secret in ("CHAINLENS_ALCHEMY_KEY","CHAINLENS_INFURA_KEY","CHAINLENS_ETHERSCAN_KEY","CHAINLENS_ETH_RPC"):
                            token = os.getenv(secret)
                            if token and token.encode() in body:
                                raise SourceError("Provider response redacted for credential safety.")
                        Storage.record(label,body)
                        return json.loads(body)
                    if response.status not in (429,502,503,504):
                        raise SourceError(f"Provider HTTP {response.status}.")
                    retry = response.getheader("Retry-After","")
                    if retry:
                        delay = max(delay,int(retry)) if retry.isdecimal() else 10
                    if delay>5 or attempt==2:
                        self.blocked.add(host)
                        raise SourceError(f"Provider HTTP {response.status}. Retry later.")
                except (HTTPException,OSError):
                    if attempt==2:
                        self.blocked.add(host)
                        raise SourceError("Ethereum provider connection failed or timed out.") from None
                except (ValueError,UnicodeError):
                    raise SourceError("Malformed provider response.") from None
                finally:
                    conn.close()
            time.sleep(delay)

    def call(self, method, *params, fresh=False):
        if method not in self.methods:
            raise ValueError("Unsupported read-only method.")
        request = json.dumps(dict(jsonrpc="2.0",id=1,method=method,params=params),separators=(",",":"))
        if not fresh and request in self.cache:
            return self.cache[request]
        data = self.transport(self.endpoint,self.name+" · "+method+" "+json.dumps(params)[:220], request)
        if not isinstance(data,dict) or data.get("id")!=1 or "result" not in data:
            code = (data.get("error") or {}).get("code") if isinstance(data,dict) else None
            if code == -32601:
                self.capabilities[method]="unsupported"
            raise SourceError(f"{method} failed"+(f" ({code})" if type(code) is int else ""))
        self.capabilities[method]="available"
        if len(self.cache)<512:
            self.cache[request]=data["result"]
        return data["result"]

    def optional(self, method, *args):
        if self.capabilities.get(method)=="unsupported":
            return None
        try:
            return self.call(method,*args)
        except SourceError:
            self.capabilities.setdefault(method,"unavailable for this request")
            return None

    def explorer(self, action, **params):
        if not self.indexed:
            return None
        module = "contract" if action in ("getcontractcreation","getsourcecode") else "account"
        query = dict(chainid=self.chain_id,module=module,action=action,**params)
        label = "Etherscan V2 "+urlencode(query)
        if label in self.cache:
            return self.cache[label]
        query["apikey"] = os.environ["CHAINLENS_ETHERSCAN_KEY"]
        try:
            data = self.transport(urlsplit("https://api.etherscan.io/v2/api?"+urlencode(query)), label)
            if data.get("status")=="1" or data.get("result")==[]:
                self.cache[label] = data["result"]
                return data["result"]
        except SourceError:
            pass
        self.warn("Etherscan V2 "+action+" unavailable or rate limited.")
        return None

    def history(self, address, page, start_block, end_block):
        if not self.indexed:
            self.warn("Address history requires Etherscan V2. RPC alone cannot provide complete history.")
            return []
        hashes = {}
        for action in ("txlist","txlistinternal","tokentx","tokennfttx","token1155tx"):
            rows = self.explorer(action,address=address,page=page,offset=25,sort="desc",
                                 startblock=start_block,endblock=end_block) or []
            if len(rows)==25:
                self.warn("An index page reached 25 records. Query additional pages for more history.")
            for row in rows:
                hashes[checked(row["hash"],64)] = int(row["blockNumber"])
        return sorted(hashes,key=hashes.get,reverse=True)


def storage_slot(name):
    return f"0x{uint(signature('eip1967.proxy.'+name))-1:064x}"


def slot_address(value):
    if not value or not uint(value) or uint(value)>=1<<160:
        return None
    return f"0x{uint(value):040x}"


class SmartContractAnalyzer:
    def __init__(self, provider):
        self.p = provider

    def read(self, address, method, block, arg=""):
        return self.p.optional("eth_call",dict(to=address,data=signature(method)[:10]+arg),block)

    def token(self, addr, tag, detailed=False):
        result = {}
        fields = {"symbol()":"string","decimals()":"uint256"}
        if detailed:
            fields.update({"name()":"string","totalSupply()":"uint256"})
        for method,typ in fields.items():
            data = self.read(addr,method,tag)
            if not data or data=="0x":
                continue
            try:
                buf = raw(data)
                val = (buf.rstrip(bytes(1)).decode() if typ=="string" and len(buf)==32
                       else decode([typ],buf)[0])
                if method=="decimals()" and not 0<=val<=255:
                    continue
                result[method[:-2]] = str(val) if method=="totalSupply()" else val
            except Exception:
                continue
        if detailed:
            standards = []
            for code, name in (("80ac58cd","ERC-721"),("d9b67a26","ERC-1155")):
                data = self.read(addr,"supportsInterface(bytes4)",tag,code+"0"*56)
                if data and data!="0x" and uint(data)==1:
                    standards.append(name+" reported via ERC-165")
            if not standards and "decimals" in result and "totalSupply" in result:
                standards.append("ERC-20 compatible methods observed")
            result["standards"] = standards
        return result

    def proxy(self, address, code, tag):
        match = re.fullmatch("0x363d3d373d3d3d363d73([0-9a-f]{40})5af43d82803e903d91602b57fd5bf3",code.lower())
        if match:
            return dict(pattern="ERC-1167",implementation="0x"+match[1])
        for kind in ("implementation","beacon"):
            value = self.p.optional("eth_getStorageAt",address,storage_slot(kind),tag)
            target = slot_address(value)
            if target and kind=="implementation":
                return dict(pattern="ERC-1967 implementation slot",implementation=target)
            if target:
                return dict(pattern="ERC-1967 beacon slot",beacon=target,
                            implementation=slot_address(self.read(target,"implementation()",tag)))
        return dict(pattern="Unknown",implementation=None)

    def metadata(self, address):
        sources = self.p.explorer("getsourcecode",address=address)
        if not sources:
            return {}
        data = sources[0]
        try:
            abi = json.loads(data.get("ABI",""))
        except (ValueError,TypeError):
            abi = None
        return dict(contract_name=data.get("ContractName") or None,compiler=data.get("CompilerVersion") or None,
                    verified_source_available=bool(data.get("SourceCode")),source=data.get("SourceCode") or None,
                    explorer_proxy=data.get("Proxy"),explorer_implementation=data.get("Implementation") or None,
                    abi=abi if isinstance(abi,list) else None)

    def inspect(self, address: str, block: dict, slots=None):
        address = checked(address)
        tag = block["number"]
        code = self.p.call("eth_getCode",address,tag)
        balance = self.p.call("eth_getBalance",address,tag)
        record = dict(address=address,block=uint(tag),balance_wei=str(uint(balance)),
                      balance_eth=amount(uint(balance),18),bytecode=code,bytecode_hash="0x"+keccak(raw(code)).hex(),
                      type="Contract code observed" if code!="0x" else "No code at selected block")
        if code!="0x":
            record["token"] = self.token(address,tag,True)
            proxy = record["proxy"] = self.proxy(address,code,tag)
            record["metadata"] = self.metadata(address)
            if proxy["implementation"]:
                record["implementation_metadata"] = self.metadata(proxy["implementation"])
            deployments = self.p.explorer("getcontractcreation",contractaddresses=address)
            if deployments:
                row = deployments[0]
                record["creator"] = row.get("contractCreator")
                record["deployment_transaction"] = row.get("txHash")
                receipt = self.p.optional("eth_getTransactionReceipt",row["txHash"])
                if receipt:
                    created = self.p.optional("eth_getBlockByHash",receipt["blockHash"],False)
                    if created:
                        record.update(deployment_block=uint(created["number"]),
                                      deployment_time=time_fields(uint(created["timestamp"])))
            if not self.p.indexed:
                self.p.warn("Verified source, ABI and deployment metadata require Etherscan V2.")
        if slots is None:
            slots = [storage_slot("implementation")] if code!="0x" else []
        proof = self.p.optional("eth_getProof",address,slots,tag)
        record["proof"] = proof
        record["verification"] = (EthereumTrieVerifier.verify(proof,block["stateRoot"],address,slots)
                                  if proof else dict(state="PROOF UNAVAILABLE"))
        if proof and (uint(proof["balance"])!=uint(balance) or proof["codeHash"].lower()!=record["bytecode_hash"]):
            record["verification"] = dict(state="PROOF FAILED",reason="Code or balance disagrees with proof.")
        record["trust"] = "Provider state root only. Transaction and receipt trie membership have not been verified."
        if not Web3:
            self.p.warn("Web3.py unavailable. Only common unverified selector candidates can be decoded.")
        return record



class EthereumInvestigation:
    def __init__(self, provider):
        self.p = provider

    def run(self, action, key, params):
        from funds import TransactionDecoder, FundFlowTracer, FlowLimits
        key = checked(key,64 if len(key)==66 else 40)
        if action=="funds":
            return FundFlowTracer(self.p).run(key,FlowLimits.parse(params))
        entries = params.get("slots","").split(",") if params.get("slots") else []
        if len(entries)>12:
            raise ValueError("Enter at most 12 storage slots.")
        slots = [f"0x{uint(v.strip()):064x}" for v in entries] or None
        if slots and any(len(k)!=66 for k in slots):
            raise ValueError("Storage slots must fit in 32 bytes.")
        if len(key)==66:
            return TransactionDecoder(self.p).inspect(key,slots=slots)
        tag = hex(uint(self.p.call("eth_blockNumber")))
        block = self.p.call("eth_getBlockByNumber",tag,False)
        account = SmartContractAnalyzer(self.p).inspect(key,block,slots)
        current = self.p.call("eth_getBlockByNumber",tag,False,fresh=True)
        if current["hash"]!=block["hash"]:
            raise SourceError("Ethereum block changed during the lookup.")
        return dict(account=account,block={k:v for k,v in block.items() if k!="transactions"},
                    block_number=uint(tag),timestamp=uint(block["timestamp"]),**time_fields(uint(block["timestamp"])))
