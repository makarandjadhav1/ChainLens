"""Ethereum receipt observations, execution contexts and bounded account exploration."""
from collections import deque
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from ethereum import SmartContractAnalyzer
from evm_codec import ContractABIDecoder, amount, checked, decode, raw, signature, uint
from runtime import Operation
from services import time_fields
from tracing import SourceError


def topic_address(topic):
    checked(topic,64)
    if uint(topic)>=1<<160:
        raise ValueError("Invalid indexed address.")
    return checked("0x"+topic[-40:])


class InternalCallTracer:
    def __init__(self, provider):
        self.p = provider

    @staticmethod
    def parity(rows):
        frames = {}
        for row in sorted(rows,key=lambda r:tuple(r["traceAddress"])):
            a, r = row["action"], row.get("result") or {}
            kind = a.get("callType") or a.get("creationMethod") or row["type"]
            frame = dict(type="SELFDESTRUCT" if kind=="suicide" else kind.upper(),
                         to=a.get("to") or a.get("refundAddress") or r.get("address"),
                         value=a.get("value",a.get("balance")), gas=a.get("gas"),gasUsed=r.get("gasUsed"),
                         input=a.get("input",a.get("init")), output=r.get("output",r.get("code")),
                         error=row.get("error"),calls=[], **{"from":a.get("from",a.get("address"))})
            path = tuple(row["traceAddress"])
            if path in frames:
                raise ValueError("Duplicate trace path.")
            if path:
                children = frames[path[:-1]]["calls"]
                if len(children) != path[-1]:
                    raise ValueError("Missing trace parent or sibling.")
                children.append(frame)
            frames[path] = frame
        return frames[()]

    def trace(self, txid, success):
        tree = self.p.optional("debug_traceTransaction",txid,dict(tracer="callTracer",timeout="6s"))
        method = "debug_traceTransaction"
        if not isinstance(tree,dict) or "type" not in tree:
            rows = self.p.optional("trace_transaction",txid)
            method = "trace_transaction"
            if not rows:
                self.p.warn("Execution trace unavailable. Internal movements are unknown.")
                return [],None
            try:
                tree = self.parity(rows)
            except (KeyError,TypeError,IndexError,ValueError):
                self.p.warn("Incomplete trace paths. Internal movements omitted.")
                return [],None
        try:
            return self.flatten(tree,success),method
        except (ValueError,KeyError,TypeError,AttributeError):
            self.p.warn("Malformed execution trace. Internal movements omitted.")
            return [],None

    @staticmethod
    def flatten(tree, success):
        frames = []
        stack = [(tree,"0",None,None,success)]
        while stack:
            item,path,parent,context,committed = stack.pop()
            kind = item["type"].upper()
            caller, target = item.get("from"), item.get("to")
            ctx = context if kind in ("DELEGATECALL","CALLCODE") else target
            error = item.get("error")
            ok = committed and not error and not item.get("revertReason")
            value = uint(item.get("value") or "0x0")
            calls = item.get("calls") or []
            children = [path+"."+str(i) for i in range(len(calls))]
            frame = dict(path=path,parent=parent,children=children,depth=path.count("."),kind=kind,caller=caller,
                         target=target,context=ctx,input=item.get("input"),output=item.get("output"),
                         value_wei=str(value),gas=item.get("gas"),gas_used=item.get("gasUsed"),
                         status="committed" if ok else "reverted" if error or item.get("revertReason") else "rolled back",
                         error=error,reason=item.get("revertReason"),
                         transfers_value=bool(ok and value and caller and target and caller!=target and
                                              kind in ("CALL","CREATE","CREATE2","SELFDESTRUCT")))
            frames.append(frame)
            stack.extend((child,child_path,path,ctx,ok) for child_path,child in reversed(list(zip(children,calls))))
        return frames


class TokenTransferParser:
    transfer = signature("Transfer(address,address,uint256)")
    single = signature("TransferSingle(address,address,address,uint256,uint256)")
    batch = signature("TransferBatch(address,address,address,uint256[],uint256[])")
    approval = signature("Approval(address,address,uint256)")
    deposit = signature("Deposit(address,uint256)")
    withdraw = signature("Withdrawal(address,uint256)")
    swap2 = signature("Swap(address,uint256,uint256,uint256,uint256,address)")
    swap3 = signature("Swap(address,address,int256,int256,uint160,uint128,int24)")
    eth_bridge = signature("ETHBridgeInitiated(address,address,uint256,bytes)")
    token_bridge = signature("ERC20BridgeInitiated(address,address,address,address,uint256,bytes)")

    def parse(self, log):
        if log.get("removed") or not log.get("topics"):
            return [],[]
        topics = [x.lower() for x in log["topics"]]
        sig, data = topics[0], raw(log["data"])
        contract = checked(log["address"])
        base = dict(contract=contract,log_index=uint(log["logIndex"]))
        def event(kind,**extra):
            return [],[dict(base,kind=kind,**extra)]
        if sig==self.approval:
            return event("Approval · permission only")
        if sig==self.transfer and len(topics) in (3,4):
            src,dst = map(topic_address,topics[1:3])
            if len(topics)==4 and not data:
                return [dict(base,source=src,destination=dst,asset="ERC-721",amount=1,
                             token_id=str(uint(topics[3])))],[]
            if len(topics)==3 and len(data)==32:
                return [dict(base,source=src,destination=dst,asset="ERC-20",
                             amount=int.from_bytes(data,"big"))],[]
        if sig in (self.single,self.batch) and len(topics)==4:
            src,dst = map(topic_address,topics[2:4])
            if sig==self.batch:
                ids, values = decode(["uint256[]","uint256[]"],data)
            else:
                token, value = decode(["uint256","uint256"],data)
                ids,values = [token],[value]
            if len(ids)!=len(values) or len(ids)>4096:
                raise ValueError("Malformed batch.")
            return [dict(base,source=src,destination=dst,asset="ERC-1155",token_id=str(i),amount=v,batch_index=n)
                    for n,(i,v) in enumerate(zip(ids,values))],[]
        if sig in (self.deposit,self.withdraw) and len(topics)==2:
            return event("Wrap candidate" if sig==self.deposit else "Unwrap candidate",
                         account=topic_address(topics[1]),units=str(decode(["uint256"],data)[0]))
        if sig in (self.swap2,self.swap3) and len(topics)==3:
            if sig==self.swap2:
                a,b,c,d = decode(["uint256"]*4,data)
                delta = [str(a-c),str(b-d)]
            else:
                a,b,*_ = decode(["int256","int256","uint160","uint128","int24"],data)
                delta = [str(a),str(b)]
            return event("Swap event · pool candidate",pool_delta_raw=delta,
                         sender=topic_address(topics[1]),recipient=topic_address(topics[2]))
        if sig==self.eth_bridge and len(topics)==3:
            return event("Unverified cross-chain relationship",source=topic_address(topics[1]),
                         destination=topic_address(topics[2]),units=str(decode(["uint256"],data)[0]))
        if sig==self.token_bridge and len(topics)==4:
            to,value = decode(["address","uint256"],data)
            return event("Unverified cross-chain relationship",source=topic_address(topics[3]),destination=to,
                         local_token=topic_address(topics[1]),remote_token=topic_address(topics[2]),units=str(value))
        return [],[]


class TransactionDecoder:
    def __init__(self, provider):
        self.p = provider
        self.contracts = SmartContractAnalyzer(provider)
        self.events = TokenTransferParser()

    def inspect(self, txid, detailed=True, slots=None):
        txid = checked(txid,64)
        tx = self.p.call("eth_getTransactionByHash",txid)
        if not tx or checked(tx["hash"],64)!=txid:
            raise SourceError("Transaction not found on Ethereum mainnet.")
        receipt = self.p.call("eth_getTransactionReceipt",txid)
        data = dict(hash=txid, sender=checked(tx["from"]), recipient=tx.get("to"),gas_limit=str(uint(tx["gas"])),
                    value_wei=str(uint(tx["value"])),native_eth=amount(uint(tx["value"]),18),
                    transaction=tx,receipt=receipt,transfers=[],events=[],calls=[],block=None,
                    function=ContractABIDecoder().parse(tx["input"]) if tx.get("to") else None)
        if not receipt:
            data["status"]="Pending" if tx.get("blockHash") is None else "Receipt unavailable"
            return data
        key = checked(receipt["blockHash"],64)
        block = self.p.call("eth_getBlockByHash",key,False)
        index = uint(receipt["transactionIndex"])
        if (receipt["transactionHash"].lower()!=txid or key!=tx["blockHash"].lower()
                or key!=block["hash"].lower() or receipt["blockNumber"]!=block["number"]
                or uint(tx["transactionIndex"])!=index or block["transactions"][index].lower()!=txid):
            raise SourceError("Transaction, receipt and block disagree. Refresh before using this result.")
        tag = block["number"]
        timestamp = uint(block["timestamp"])
        status = receipt.get("status")
        succeeded = status is not None and uint(status)==1
        target = tx.get("to") or receipt.get("contractAddress")
        price = receipt.get("effectiveGasPrice") or tx.get("gasPrice")
        used = uint(receipt["gasUsed"])
        fee = used*uint(price) if price else None
        if fee is not None and receipt.get("blobGasUsed") and receipt.get("blobGasPrice"):
            fee += uint(receipt["blobGasUsed"])*uint(receipt["blobGasPrice"])
        data.update(block={k:v for k,v in block.items() if k!="transactions"},block_number=uint(tag),
                    timestamp=timestamp,**time_fields(timestamp),index=index,contract_address=target,
                    gas_used=used,effective_gas_price=str(uint(price)) if price else None,
                    fee_wei=str(fee) if fee is not None else None,
                    status="Success" if succeeded else "Reverted" if status is not None else "Status unknown")
        if detailed and target:
            try:
                data["account"]=self.contracts.inspect(target,block,slots)
                account = data["account"]
                abi = (account.get("implementation_metadata",{}).get("abi") or account.get("metadata",{}).get("abi"))
                if tx.get("to"):
                    data["function"]=ContractABIDecoder().parse(tx["input"],abi)
            except SourceError:
                self.p.warn("Historical contract state unavailable. Receipt analysis retained.")
        frames,method = InternalCallTracer(self.p).trace(txid,succeeded)
        data.update(calls=frames,trace_method=method,revert_reason=frames[0]["reason"] if frames else None)
        def transfer(source,destination,value,asset="ETH",contract=None,path=None,log_index=None,
                     batch_index=None,token_id=None):
            symbol,decimals = "ETH",18
            if contract:
                info = self.contracts.token(contract,tag)
                symbol = info.get("symbol")
                decimals = info.get("decimals") if asset=="ERC-20" else 0
            data["transfers"].append(dict(network="Ethereum mainnet",source=checked(source),
                destination=checked(destination),transaction=txid,block=uint(tag),transaction_index=index,
                timestamp=timestamp,**time_fields(timestamp),path=path,log_index=log_index,batch_index=batch_index,
                contract=contract,asset=asset,symbol=symbol,raw_amount=str(value),decimals=decimals,
                normalized=amount(value,decimals),token_id=token_id,
                relationship="Token event" if contract else "Native value" if path=="0" else "Internal value",
                evidence="eth_getTransactionReceipt" if contract else
                         "Transaction and receipt" if path=="0" else method))
        if succeeded:
            if uint(tx["value"]) and target and target.lower()!=tx["from"].lower():
                transfer(tx["from"],target,uint(tx["value"]),path="0")
            for call in frames[1:]:
                if call["transfers_value"]:
                    transfer(call["caller"],call["target"],int(call["value_wei"]),path=call["path"])
            seen = set()
            for log in receipt["logs"]:
                if log.get("removed") or log.get("transactionHash",txid).lower()!=txid or log.get("blockHash",key).lower()!=key:
                    raise SourceError("Receipt contains stale or inconsistent logs.")
                if uint(log["logIndex"]) in seen:
                    continue
                seen.add(uint(log["logIndex"]))
                try:
                    movements,events = self.events.parse(log)
                except Exception:
                    self.p.warn("An event could not be decoded. Review the raw receipt.")
                    continue
                for m in movements:
                    transfer(m["source"],m["destination"],m["amount"],m["asset"],m["contract"],
                             log_index=m["log_index"],batch_index=m.get("batch_index"),token_id=m.get("token_id"))
                for event in events:
                    if "pool_delta_raw" in event:
                        for token in ("token0","token1"):
                            value = self.contracts.read(event["contract"],token+"()",tag)
                            if value and len(value)==66:
                                event[token]=topic_address(value)
                    data["events"].append(event)
        if detailed and target and receipt["logs"]:
            logs = self.p.optional("eth_getLogs",{"blockHash":key, "address":target})
            if logs is not None:
                matching = [l for l in logs if l.get("transactionHash","").lower()==txid]
                expected = [l for l in receipt["logs"] if l["address"].lower()==target.lower()]
                def log_key(log):
                    return (uint(log["logIndex"]),tuple(log["topics"]),log["data"])
                consistent = sorted(map(log_key,matching))==sorted(map(log_key,expected))
                data["target_log_crosscheck"] = dict(matches=consistent,provider_records=len(matching))
                if not consistent:
                    self.p.warn("Target logs disagree with the receipt. Investigate before relying on the events.")
        canonical = self.p.call("eth_getBlockByNumber",tag,False,fresh=True)
        if not canonical or canonical["hash"].lower()!=key:
            raise SourceError("Ethereum block is no longer canonical. Repeat the investigation.")
        return data


@dataclass
class FlowLimits:
    depth: int = 3
    nodes: int = 100
    direction: str = "both"
    page: int = 1
    since: int = 0
    until: int = 253402300799
    asset: str = ""
    minimum: Decimal = Decimal(0)
    maximum: Decimal = Decimal("Infinity")

    @classmethod
    def parse(cls, query):
        try:
            limits = cls(int(query.get("depth",3)),int(query.get("limit",100)),query.get("direction","both"),
                         int(query.get("page",1)),int(query.get("since",0)),int(query.get("until",253402300799)),
                         query.get("asset","").lower(),Decimal(query.get("minimum","0")),
                         Decimal(query.get("maximum","Infinity")))
            if (1<=limits.depth<=32 and 1<=limits.nodes<=250 and 1<=limits.page<=10000 and
                    limits.direction in ("forward","backward","both") and limits.until>=limits.since>=0 and
                    0<=limits.minimum<=limits.maximum and limits.minimum.is_finite()):
                return limits
        except (ValueError,InvalidOperation):
            pass
        raise ValueError("Invalid depth, node, time, amount or page limit.")

    def accepts(self,edge):
        if not self.since<=edge["timestamp"]<=self.until:
            return False
        names = [edge.get(k) or "" for k in ("asset","symbol","contract")]
        if self.asset and self.asset not in [a.lower() for a in names]:
            return False
        if edge["normalized"] is None:
            return not self.minimum and self.maximum.is_infinite()
        return self.minimum<=Decimal(edge["normalized"])<=self.maximum


class FundFlowTracer:
    """Walk account relationships in chronological order without assigning coin provenance."""
    def __init__(self, provider):
        self.p=provider
        self.decoder=TransactionDecoder(provider)

    def run(self, key, limits: FlowLimits):
        records, edges, frontier = {}, {}, deque()
        accounts, visited, cutoffs = set(),set(),set()
        self.p.warn("Bounded index sample. Account mixing prevents exact provenance. Interactions do not establish ownership or intent.")
        def include(edge,hop):
            ids = {edge["source"],edge["destination"]}
            if len(ids|accounts)>limits.nodes:
                cutoffs.add("Node limit")
                return False
            accounts.update(ids)
            identity = (edge["transaction"],edge["log_index"],edge["batch_index"],edge["path"])
            edges.setdefault(identity,dict(edge,hop=hop))
            return True
        directions = ["backward","forward"] if limits.direction=="both" else [limits.direction]
        if len(key)==66:
            tx = self.decoder.inspect(key,False)
            records[tx["hash"]]=tx
            for edge in tx["transfers"]:
                if limits.accepts(edge) and include(edge,1):
                    for direction in directions:
                        addr=edge["source" if direction=="backward" else "destination"]
                        frontier.append((addr,direction,1,(edge["block"],edge["transaction_index"])))
        else:
            for direction in directions:
                frontier.append((checked(key),direction,0,None))
        while frontier:
            addr,direction,level,cursor = frontier.popleft()
            if level>=limits.depth:
                cutoffs.add("Depth limit")
                continue
            if int(addr,16)==0 or (addr,direction,cursor) in visited:
                continue
            visited.add((addr,direction,cursor))
            if len(visited)>limits.nodes*2 or len(records)>=limits.nodes:
                cutoffs.add("Address or transaction limit")
                break
            before = direction=="backward"
            start = cursor[0] if cursor and not before else 0
            end = cursor[0] if cursor and before else 99999999
            for txid in self.p.history(addr,limits.page,start,end):
                if txid not in records:
                    if len(records)>=limits.nodes:
                        cutoffs.add("Transaction limit")
                        break
                    try:
                        records[txid]=self.decoder.inspect(txid,False)
                    except SourceError:
                        cutoffs.add("Missing transaction or exhausted request budget")
                        if Operation.current.get() and Operation.current.get().remaining<=0:
                            frontier.clear()
                            break
                        continue
                for e in records[txid]["transfers"]:
                    order = (e["block"],e["transaction_index"])
                    if cursor and (order>=cursor if before else order<=cursor):
                        continue
                    if e["destination" if before else "source"]!=addr or not limits.accepts(e):
                        continue
                    if include(e,level+1):
                        frontier.append((e["source" if before else "destination"],direction,level+1,order))
        if not edges:
            self.p.warn("No matching completed transfers found in the available sample.")
        return dict(target=key,more_pages=any("An index page" in w for w in self.p.warnings), transfers=sorted(edges.values(),key=lambda e:(e["block"],e["transaction_index"])),
                    records=list(records.values()),limits=sorted(cutoffs),page=limits.page,depth=limits.depth,
                    scope="Observed transfers only. Continuity across transactions is an inference.")

