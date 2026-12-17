"""Evidence based, address scoped attribution for Bitcoin and Ethereum mainnet."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from runtime import Configuration, now
from tracing import SourceError

ETH_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}\Z")
BTC_ADDRESS = re.compile(r"(?:[13][1-9A-HJ-NP-Za-km-z]{25,34}|bc1[ac-hj-np-z02-9]{11,87})\Z", re.I)
TXID = re.compile(r"(?:0x)?[0-9a-fA-F]{64}\Z")
CATEGORIES = {"AUTHORIZED DOCUMENTARY IDENTITY", "PUBLIC ENTITY ATTRIBUTION",
              "VERIFIED ENS MAPPING", "VERIFIED CONTRACT METADATA", "ANALYST-PROVIDED LABEL",
              "UNVERIFIED ATTRIBUTION", "UNKNOWN"}
DISCLAIMER = "Address attribution alone does not establish personal identity or criminal responsibility."


def normalized(network: str, address: str) -> str:
    if network == "ethereum" and ETH_ADDRESS.fullmatch(address):
        return address.lower()
    if network == "bitcoin" and BTC_ADDRESS.fullmatch(address):
        if address.lower().startswith("bc1"):
            if address not in (address.lower(),address.upper()):
                raise ValueError("Mixed-case Bech32 address is invalid.")
            return address.lower()
        return address
    raise ValueError("Invalid mainnet address for the selected network.")


class EntityRegistry:
    """Additive schema; public labels require an address specific source reference."""

    def __init__(self, path: Path | None = None):
        self.path = path or Configuration.directory / "attribution.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS labels (
              id INTEGER PRIMARY KEY, network TEXT NOT NULL, address TEXT NOT NULL,
              display_name TEXT NOT NULL, category TEXT NOT NULL, entity_type TEXT NOT NULL,
              source TEXT NOT NULL, reference TEXT NOT NULL, method TEXT NOT NULL,
              status TEXT NOT NULL, retrieved TEXT NOT NULL, valid_from TEXT, valid_until TEXT,
              limitations TEXT NOT NULL DEFAULT '', case_id TEXT,
              UNIQUE(network,address,display_name,category,reference,case_id));
            CREATE INDEX IF NOT EXISTS labels_address ON labels(network,address,case_id);
            CREATE TABLE IF NOT EXISTS ens_cache (
              network TEXT NOT NULL, address TEXT NOT NULL, payload TEXT NOT NULL,
              expires INTEGER NOT NULL, PRIMARY KEY(network,address));
            CREATE TABLE IF NOT EXISTS case_identities (
              id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, network TEXT NOT NULL,
              address TEXT NOT NULL, encrypted BLOB NOT NULL, fingerprint TEXT NOT NULL,
              created TEXT NOT NULL, supersedes INTEGER, retained_until TEXT,
              UNIQUE(case_id,network,address,fingerprint));
            CREATE INDEX IF NOT EXISTS case_identity_address ON case_identities(case_id,network,address);
            CREATE TABLE IF NOT EXISTS identity_audit (
              id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, action TEXT NOT NULL,
              case_id TEXT NOT NULL, record_id INTEGER, actor TEXT NOT NULL);
            """)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def add_label(self, record: dict) -> int:
        network = record["network"]
        address = normalized(network, record["address"])
        category = record["category"]
        if category not in CATEGORIES - {"UNKNOWN", "AUTHORIZED DOCUMENTARY IDENTITY"}:
            raise ValueError("Invalid public label category.")
        name = str(record["display_name"]).strip()
        reference = str(record["reference"]).strip()
        if not name or len(name) > 160 or not reference or len(reference) > 500:
            raise ValueError("A short name and source URL or evidence reference are required.")
        fields = (network,address,name,category,str(record.get("entity_type","Publicly labelled wallet"))[:100],
                  str(record.get("source","Investigator record"))[:160],reference,
                  str(record.get("method","Direct address match"))[:160],
                  str(record.get("status","Analyst provided"))[:100],now(),
                  record.get("valid_from"),record.get("valid_until"),
                  str(record.get("limitations","Source not independently verified."))[:500],
                  record.get("case_id"))
        with self.connect() as db:
            db.execute("""INSERT OR IGNORE INTO labels
              (network,address,display_name,category,entity_type,source,reference,method,status,
               retrieved,valid_from,valid_until,limitations,case_id)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",fields)
            row = db.execute("""SELECT id FROM labels WHERE network=? AND address=? AND display_name=?
              AND category=? AND reference=? AND case_id IS ?""",
              (network,address,name,category,reference,record.get("case_id"))).fetchone()
            return row[0]

    def labels(self, network: str, address: str, case_id: str | None = None) -> list[dict]:
        address = normalized(network,address)
        with self.connect() as db:
            rows = db.execute("""SELECT * FROM labels WHERE network=? AND address=?
              AND (case_id IS NULL OR case_id=?) ORDER BY id""",(network,address,case_id)).fetchall()
        return [dict(row) for row in rows]

    def cache_get(self, address: str):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM ens_cache WHERE network='ethereum' AND address=? AND expires>?",
                             (address.lower(),int(time.time()))).fetchone()
        return json.loads(row[0]) if row else None

    def cache_put(self, address: str, payload: dict, ttl: int):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO ens_cache VALUES ('ethereum',?,?,?)",
                       (address.lower(),json.dumps(payload),int(time.time())+ttl))

    def seed_official(self):
        for address,name,entity_type,source,reference in (
            ("0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48","USDC Ethereum token contract",
             "Token contract","Circle","https://developers.circle.com/stablecoins/usdc-contract-addresses"),
            ("0x1F98431c8aD98523631AE4a59f267346ea31F984","Uniswap V3 Factory",
             "Decentralized exchange contract","Uniswap","https://developers.uniswap.org/docs/protocols/v3/deployments/v3-ethereum-deployments"),
            ("0xE592427A0AEce92De3Edee1F18E0157C05861564","Uniswap V3 SwapRouter",
             "Decentralized exchange contract","Uniswap","https://developers.uniswap.org/docs/protocols/v3/deployments/v3-ethereum-deployments")):
            self.add_label(dict(network="ethereum",address=address,display_name=name,
                                category="PUBLIC ENTITY ATTRIBUTION",entity_type=entity_type,
                                source=source,reference=reference,method="Exact address in organization deployment documentation",
                                status="Documented direct match",limitations="A contract address does not identify its users or current administrator."))
        # Binance's own November 2022 wallet disclosure is a historical snapshot.
        for address in ("0xbe0eb53f46cd790cd13851d5eff43d12404d33e8",
                        "0x21a31ee1afc51d94c2efccaa2092ad1028285549"):
            self.add_label(dict(network="ethereum",address=address,display_name="Binance disclosed wallet",
                category="PUBLIC ENTITY ATTRIBUTION",entity_type="Centralized exchange wallet",
                source="Binance historical wallet disclosure",
                reference="https://www.binance.com/en-NG/blog/community/2895840147147652626",
                method="Exact address in Binance's November 2022 disclosure",
                status="Historical documented direct match",valid_from="2022-11-10",
                limitations="Snapshot from November 2022; current control and individual customers are unverified."))


def diagnostic(provider: str, address: str | None, *, attempted: bool, found: bool,
               status: str, elapsed: float = 0, error: str = "", required: str = "") -> dict:
    return dict(provider=provider,address=address,connection_status=status,
                lookup_attempted=attempted,result_found=found,response_ms=round(elapsed*1000),
                error=error,required_configuration=required)


class ENSResolver:
    def __init__(self, registry: EntityRegistry, rpc_url: str):
        self.registry, self.rpc_url = registry, rpc_url

    def resolve(self, address: str, *, refresh: bool = False) -> dict:
        address = normalized("ethereum",address)
        if not refresh and (cached := self.registry.cache_get(address)):
            cached["status"] = {"Verified":"ENS_MAPPING_VERIFIED","Mismatch":"ENS_MAPPING_MISMATCH",
                                "No record":"ENS_RECORD_NOT_FOUND"}.get(cached.get("status"),cached.get("status"))
            return dict(cached, cached=True)
        from ens import ENS
        from web3 import Web3
        web3 = Web3(Web3.HTTPProvider(self.rpc_url,request_kwargs={"timeout":6}))
        if web3.eth.chain_id != 1:
            raise SourceError("ENS resolution requires Ethereum mainnet.")
        ns = ENS.from_web3(web3)
        reverse = ns.name(Web3.to_checksum_address(address))
        forward = ns.address(reverse) if reverse else None
        verified = bool(forward and forward.lower() == address)
        unsafe = bool(reverse and (not reverse.isascii() or any(ord(c)<32 for c in reverse)))
        result = dict(address=address,reverse=reverse,forward=forward,status=(
            "ENS_MAPPING_VERIFIED" if verified else "ENS_MAPPING_MISMATCH" if reverse else "ENS_RECORD_NOT_FOUND"),
            name=reverse if verified else None,unicode_warning=unsafe,network="Ethereum mainnet",
            source="Ethereum Name Service",source_url="https://docs.ens.domains/web/reverse/",
            checked_at=now(),legal_identity="Unknown")
        try:
            ttl = min(86400,max(60,int(os.getenv("CHAINLENS_ENS_CACHE_SECONDS","3600"))))
        except ValueError as error:
            raise ValueError("CHAINLENS_ENS_CACHE_SECONDS must be an integer.") from error
        self.registry.cache_put(address,result,ttl if verified else min(ttl,600))
        return result


class ContractIdentityResolver:
    """Sourcify v2 verified source, separate from organization ownership."""
    endpoint = "https://sourcify.dev/server/v2/contract/1/"

    def resolve(self, address: str) -> tuple[dict | None, dict | None]:
        address = normalized("ethereum",address)
        url = self.endpoint + address + "?fields=all"
        try:
            with urlopen(Request(url,headers={"User-Agent":"ChainLens/3"}),timeout=8) as response:
                body=response.read(2_000_001)
            if len(body)>2_000_000:
                raise SourceError("Sourcify response exceeds size limit.")
            payload=json.loads(body)
        except HTTPError as error:
            if error.code==404:
                return None,None
            if error.code==429:
                raise SourceError("PROVIDER_RATE_LIMITED") from error
            raise SourceError(f"Sourcify HTTP {error.code}") from error
        except (URLError,TimeoutError,OSError) as error:
            raise SourceError("RPC_CONNECTION_FAILED" if not isinstance(error,TimeoutError) else "LOOKUP_TIMEOUT") from error
        if not isinstance(payload,dict) or payload.get("chainId") not in (1,"1") or payload.get("address","").lower()!=address:
            raise SourceError("Sourcify returned mismatched contract metadata.")
        match=payload.get("runtimeMatch")
        if match not in ("match","exact_match"):
            return None,None
        name=(payload.get("compilation") or {}).get("name")
        if not isinstance(name,str) or not name.strip():
            return None,None
        metadata=dict(contract_name=name,match=match,verified_at=payload.get("verifiedAt"),
                      deployment=payload.get("deployment"),proxy=payload.get("proxyResolution"))
        evidence=dict(network="ethereum",address=address,display_name=name,
            category="VERIFIED CONTRACT METADATA",entity_type="Smart contract",
            source="Sourcify v2",reference=url,method="Verified runtime bytecode source match",
            status="Verified contract source",retrieved=now(),valid_from=payload.get("verifiedAt"),
            valid_until=None,limitations="Contract name is source metadata, not developer, owner, administrator or beneficiary.")
        return evidence,metadata


class LicensedLabelProvider:
    """Optional Bitquery address labels; assertions remain separate from official evidence."""
    endpoint = "https://streaming.bitquery.io/graphql"

    def __init__(self, token: str):
        self.token=token

    def lookup(self, network: str, address: str) -> list[dict]:
        address=normalized(network,address)
        query='''{ Metadata { Labels(where:{Address:{is:%s}},limitBy:{by:[Chain,Label_Type,Label_Value],count:1},orderBy:{descending:RecordedAt},limit:{count:30}) { Address Chain Label { Type Value } RecordedAt } } }''' % json.dumps(address)
        request=Request(self.endpoint,data=json.dumps({"query":query}).encode(),
                        headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json",
                                 "User-Agent":"ChainLens/3"},method="POST")
        try:
            with urlopen(request,timeout=8) as response:
                body=response.read(1_000_001)
            if len(body)>1_000_000:
                raise SourceError("Licensed label response exceeds size limit.")
            payload=json.loads(body)
        except HTTPError as error:
            if error.code==429: raise SourceError("PROVIDER_RATE_LIMITED") from error
            if error.code in (401,403): raise SourceError("LICENSED_PROVIDER_AUTH_FAILED") from error
            raise SourceError(f"Bitquery HTTP {error.code}") from error
        except (URLError,TimeoutError,OSError) as error:
            raise SourceError("LOOKUP_TIMEOUT" if isinstance(error,TimeoutError) else "RPC_CONNECTION_FAILED") from error
        if not isinstance(payload,dict):
            raise SourceError("Invalid licensed label response.")
        if payload.get("errors"):
            raise SourceError("LICENSED_PROVIDER_QUERY_FAILED")
        rows=((payload.get("data") or {}).get("Metadata") or {}).get("Labels",[])
        if not isinstance(rows,list): raise SourceError("Invalid licensed label response.")
        evidence=[]
        for row in rows:
            if not isinstance(row,dict) or str(row.get("Chain") or "").lower()!=network or str(row.get("Address") or "").lower()!=address.lower():
                continue
            label=row.get("Label") or {}
            value,kind=label.get("Value"),label.get("Type")
            if not isinstance(value,str) or not isinstance(kind,str) or not value.strip(): continue
            evidence.append(dict(network=network,address=address,display_name=value[:160],
                category="UNVERIFIED ATTRIBUTION",entity_type=kind[:100],source="Bitquery address labels",
                reference="https://docs.bitquery.io/docs/labels/crypto-wallet-address-lookup/",
                method="Exact address match in licensed provider dataset",status="Provider asserted; analyst confirmation required",
                retrieved=now(),valid_from=row.get("RecordedAt"),valid_until=None,
                limitations="Provider assertion is not independent ownership proof or customer identification."))
        return evidence


class AttributionVerifier:
    @staticmethod
    def evidence(network: str, address: str, rows: list[dict], ens: dict | None = None) -> dict:
        address = normalized(network,address)
        evidence = [dict(address=address,network=network,display_name=r["display_name"],
                         category=r["category"],entity_type=r["entity_type"],source=r["source"],
                         reference=r["reference"],retrieved=r["retrieved"],method=r["method"],
                         status=r["status"],valid_from=r["valid_from"],valid_until=r["valid_until"],
                         limitations=r["limitations"]) for r in rows]
        if ens and ens.get("status")=="ENS_MAPPING_VERIFIED":
            evidence.append(dict(address=address,network=network,display_name=ens["name"],
                category="VERIFIED ENS MAPPING",entity_type="ENS alias",source="Ethereum Name Service",
                reference=ens["source_url"],retrieved=ens["checked_at"],
                method="Reverse and forward resolution agree",status="Verified mapping",
                valid_from=None,valid_until=None,limitations="ENS is a public alias, not a legal identity."))
        identity_rows=[e for e in evidence if e["category"] not in
                       ("VERIFIED ENS MAPPING","VERIFIED CONTRACT METADATA")]
        names={e["display_name"] for e in identity_rows}
        preferred=next((e for category in ("PUBLIC ENTITY ATTRIBUTION","ANALYST-PROVIDED LABEL",
                  "UNVERIFIED ATTRIBUTION") for e in identity_rows if e["category"]==category),None)
        contract=next((e for e in evidence if e["category"]=="VERIFIED CONTRACT METADATA"),None)
        mapping=next((e for e in evidence if e["category"]=="VERIFIED ENS MAPPING"),None)
        chosen=preferred if len(names)==1 else contract if not names else None
        chosen=chosen or mapping
        display=chosen["display_name"] if chosen else "Identity unavailable from current evidence"
        return dict(address=address,display_name=display,evidence=evidence,
                    conflict=len(names)>1,ens=ens,
                    category=chosen["category"] if chosen else "UNKNOWN")


class ParticipantExtractor:
    @staticmethod
    def bitcoin(tx: dict) -> dict:
        inputs = []
        for item in tx["input_details"]:
            inputs.append(dict(role="coinbase" if item.get("coinbase") else "input",address=item.get("address"),
                amount=item.get("units"),asset="BTC",previous_txid=item.get("txid"),
                previous_vout=item.get("vout"),script_type=item.get("script_type")))
        outputs = [dict(role="output",address=o.get("address"),amount=o.get("units"),asset="BTC",
                        index=o["vout"],spend_status=o["status"],script_type=o.get("script_type"),
                        change="Undetermined; possible change requires independent evidence") for o in tx["output_details"]]
        return dict(network="bitcoin",txid=tx["id"],inputs=inputs,outputs=outputs,
                    fee=tx.get("fee"),status="Confirmed" if tx["confirmed"] else "Pending",
                    block=tx.get("block"),confirmations=tx.get("confirmations"),timestamp=tx.get("block_time"),
                    limitations=["Bitcoin inputs can have different owners.",
                                 "Outputs include potential change; final recipients are not established."])

    @staticmethod
    def ethereum(tx: dict) -> dict:
        transfers = [dict(role="token transfer" if t.get("contract") else "native transfer",
                          address=t.get("source"),counterparty=t.get("destination"),
                          amount=t.get("raw_amount"),normalized=t.get("normalized"),asset=t.get("asset"),
                          symbol=t.get("symbol"),contract=t.get("contract"),
                          evidence=t.get("evidence"),log_index=t.get("log_index")) for t in tx.get("transfers",[])
                     if t.get("source") and t.get("destination")]
        return dict(network="ethereum",txid=tx["hash"],initiator=tx["sender"],
                    fee_payer=tx["sender"],transaction_destination=tx.get("recipient"),
                    interaction=tx.get("recipient"),created_contract=tx.get("receipt",{}).get("contractAddress") if tx.get("receipt") else None,
                    native_value_wei=tx["value_wei"],transfers=transfers,fee_wei=tx.get("fee_wei"),
                    status=tx["status"],block=tx.get("block_number"),timestamp=tx.get("timestamp"),
                    limitations=["Transaction recipient may be a contract, not a final beneficiary.",
                                 "Token events are contract emitted claims; internal transfers depend on trace support."])


class AddressAttributionService:
    def __init__(self, registry: EntityRegistry, *, rpc_url: str = "", external: bool = False):
        self.registry, self.rpc_url, self.external = registry, rpc_url, external

    def address(self, network: str, address: str, *, refresh_ens: bool = False,
                diagnostics: list[dict] | None = None, contract_candidate: bool = False) -> dict:
        address = normalized(network,address)
        diagnostics = diagnostics if diagnostics is not None else []
        rows=self.registry.labels(network,address)
        diagnostics.append(diagnostic("Official and investigator labels",address,attempted=True,
            found=bool(rows),status="LOCAL_MATCH" if rows else "NO_LOCAL_MATCH",
            required="None; only exact sourced addresses are included"))
        ens = None
        if network=="ethereum" and not self.external:
            ens=dict(address=address,status="ENS_LOOKUP_DISABLED",name=None,checked_at=now())
            diagnostics.append(diagnostic("Ethereum Name Service",address,attempted=False,found=False,
                status="ENS_LOOKUP_DISABLED",required="Enable external identity lookups"))
        elif network=="ethereum" and not self.rpc_url:
            ens=dict(address=address,status="RPC_NOT_CONFIGURED",name=None,checked_at=now())
            diagnostics.append(diagnostic("Ethereum Name Service",address,attempted=False,found=False,
                status="RPC_NOT_CONFIGURED",required="CHAINLENS_ETH_RPC or configured Geth/Alchemy/Infura"))
        elif network=="ethereum":
            start=time.monotonic()
            try:
                ens = ENSResolver(self.registry,self.rpc_url).resolve(address,refresh=refresh_ens)
                diagnostics.append(diagnostic("Ethereum Name Service",address,attempted=True,
                    found=ens["status"]=="ENS_MAPPING_VERIFIED",status=ens["status"],
                    elapsed=time.monotonic()-start,required="Ethereum mainnet RPC"))
            except Exception as error:
                message=str(error).lower()
                status=("PROVIDER_RATE_LIMITED" if "429" in message or "rate limit" in message else
                        "LOOKUP_TIMEOUT" if "timed out" in message or isinstance(error,TimeoutError) else
                        "RPC_CONNECTION_FAILED")
                ens = dict(address=address,status=status,name=None,checked_at=now(),
                           limitation=type(error).__name__)
                diagnostics.append(diagnostic("Ethereum Name Service",address,attempted=True,found=False,
                    status=status,elapsed=time.monotonic()-start,error=type(error).__name__,
                    required="Ethereum mainnet RPC"))
        if network=="ethereum" and self.external and contract_candidate:
            start=time.monotonic()
            try:
                source,metadata=ContractIdentityResolver().resolve(address)
                if source: rows.append(source)
                diagnostics.append(diagnostic("Sourcify v2",address,attempted=True,found=bool(source),
                    status="VERIFIED_CONTRACT" if source else "CONTRACT_NOT_VERIFIED",
                    elapsed=time.monotonic()-start,required="Public HTTPS access"))
            except (SourceError,ValueError) as error:
                metadata=None
                diagnostics.append(diagnostic("Sourcify v2",address,attempted=True,found=False,
                    status=str(error) if str(error) in ("PROVIDER_RATE_LIMITED","LOOKUP_TIMEOUT") else "PROVIDER_ERROR",
                    elapsed=time.monotonic()-start,error=type(error).__name__,required="Public HTTPS access"))
        else:
            metadata=None
            if network=="ethereum" and contract_candidate:
                diagnostics.append(diagnostic("Sourcify v2",address,attempted=False,found=False,
                    status="EXTERNAL_LOOKUP_DISABLED",required="Enable external identity lookups"))
        if network=="ethereum" and self.external:
            token=os.getenv("CHAINLENS_BITQUERY_TOKEN","")
            if token:
                start=time.monotonic()
                try:
                    licensed=LicensedLabelProvider(token).lookup(network,address)
                    rows.extend(licensed)
                    diagnostics.append(diagnostic("Bitquery address labels",address,attempted=True,
                        found=bool(licensed),status="PROVIDER_MATCH" if licensed else "NO_PROVIDER_MATCH",
                        elapsed=time.monotonic()-start,required="CHAINLENS_BITQUERY_TOKEN and licensed plan"))
                except (SourceError,ValueError) as error:
                    diagnostics.append(diagnostic("Bitquery address labels",address,attempted=True,found=False,
                        status=str(error) if str(error) in ("PROVIDER_RATE_LIMITED","LOOKUP_TIMEOUT",
                        "LICENSED_PROVIDER_AUTH_FAILED") else "PROVIDER_ERROR",elapsed=time.monotonic()-start,
                        error=type(error).__name__,required="CHAINLENS_BITQUERY_TOKEN and licensed plan"))
            else:
                diagnostics.append(diagnostic("Bitquery address labels",address,attempted=False,found=False,
                    status="API_CREDENTIALS_MISSING",required="CHAINLENS_BITQUERY_TOKEN and licensed plan"))
        result=AttributionVerifier.evidence(network,address,rows,ens)
        if metadata: result["contract_metadata"]=metadata
        return result


class BitcoinLabelProvider:
    @staticmethod
    def address_type(address: str) -> str:
        if address.startswith("1"): return "Legacy P2PKH"
        if address.startswith("3"): return "P2SH (may contain SegWit)"
        if address.lower().startswith("bc1p"): return "Taproot"
        if address.lower().startswith("bc1q"): return "Native SegWit"
        return "Unknown"

    @staticmethod
    def profile(provider, address: str) -> dict:
        address = normalized("bitcoin",address)
        result = dict(address_type=BitcoinLabelProvider.address_type(address),
                      total_received=None,total_spent=None,balance=None,transaction_count=None,
                      first_observed=None,last_observed=None,last_updated=now())
        if not hasattr(provider,"_read"):
            result["limitation"]="Local Core RPC has no arbitrary address index."
            return result
        try:
            data=provider._read("address/"+address)
            confirmed=data.get("chain_stats",{})
            mempool=data.get("mempool_stats",{})
            received=confirmed.get("funded_txo_sum",0)+mempool.get("funded_txo_sum",0)
            spent=confirmed.get("spent_txo_sum",0)+mempool.get("spent_txo_sum",0)
            result.update(total_received=received,total_spent=spent,balance=received-spent,
                          transaction_count=confirmed.get("tx_count",0)+mempool.get("tx_count",0),
                          source=provider.base+"/api/address/"+address,
                          limitation="Explorer reported aggregate; first and last transaction not indexed by this call.")
        except (SourceError,ValueError,KeyError,TypeError):
            result["limitation"]="Address aggregate unavailable from provider."
        return result


class IdentityReportGenerator:
    @staticmethod
    def checksum(report: dict) -> str:
        canonical = json.dumps({k:v for k,v in report.items() if k!="evidence_sha256"},
                               sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
        return hashlib.sha256(canonical).hexdigest()

    @staticmethod
    def build(participants: dict, attributions: dict) -> dict:
        report = dict(section="Transaction Participant Attribution",generated_at=now(),
                      transaction=participants,attributions=attributions,redacted=True,
                      limitations=participants.get("limitations",[])+[DISCLAIMER])
        report["evidence_sha256"] = IdentityReportGenerator.checksum(report)
        return report

    @staticmethod
    def csv(report: dict) -> str:
        output=io.StringIO()
        writer=csv.writer(output)
        writer.writerow(["network","address","display_name","category","source","reference","status"])
        for address,item in report["attributions"].items():
            for row in item["evidence"] or [dict(display_name="Identity unavailable from current evidence",
                                                  category="UNKNOWN",source="",reference="",status="Unknown")]:
                writer.writerow([report["transaction"]["network"],address,row["display_name"],
                                 row["category"],row["source"],row["reference"],row["status"]])
        return output.getvalue()


class AttributionInvestigation:
    def __init__(self, registry: EntityRegistry):
        self.registry = registry

    def run(self, txid: str, network: str, *, mode: str = "live", evm: str = "rpc",
            external_identity: bool = False, refresh_ens: bool = False) -> dict:
        if not TXID.fullmatch(txid):
            raise ValueError("Enter a 64-character transaction ID.")
        txid = txid.lower()
        started=time.monotonic()
        diagnostics=[]
        contract_candidates=set()
        if network == "bitcoin":
            from bitcoin_core import BitcoinCoreSource
            from chains import EsploraSource
            from services import TransactionService
            if Configuration.local_only and mode != "core":
                raise SourceError("Public Bitcoin lookups disabled. Choose Local Bitcoin Core.")
            provider = BitcoinCoreSource() if mode == "core" else EsploraSource("btc")
            detail = TransactionService(provider).inspect(txid.removeprefix("0x"))
            participants = ParticipantExtractor.bitcoin(detail)
            addresses = {x["address"] for x in participants["inputs"]+participants["outputs"] if x["address"]}
            rpc_url = ""
        elif network == "ethereum":
            from ethereum import EthereumProvider
            from funds import TransactionDecoder
            provider = EthereumProvider(evm)
            detail = TransactionDecoder(provider).inspect(txid if txid.startswith("0x") else "0x"+txid,
                                                          detailed=True)
            participants = ParticipantExtractor.ethereum(detail)
            addresses = {a for a in (participants["initiator"],participants["interaction"],
                                      participants["created_contract"]) if a}
            for transfer in participants["transfers"]:
                addresses.update(a for a in (transfer["address"],transfer["counterparty"],
                                             transfer["contract"]) if a)
                if transfer["contract"]: contract_candidates.add(transfer["contract"].lower())
            contract_candidates.update(a.lower() for a in (participants["interaction"],
                    participants["created_contract"]) if a)
            rpc_url = provider.endpoint.geturl()
        else:
            raise ValueError("Choose Bitcoin or Ethereum mainnet.")
        diagnostics.append(diagnostic("Ethereum JSON-RPC" if network=="ethereum" else provider.name,None,
            attempted=True,found=True,status="CONNECTED",elapsed=time.monotonic()-started,
            required="CHAINLENS_ETH_RPC or configured provider" if network=="ethereum" else "Bitcoin provider"))
        ordered = sorted({normalized(network,a) for a in addresses})
        attributions = {}
        for index,address in enumerate(ordered):
            service = AddressAttributionService(self.registry,rpc_url=rpc_url,
                                                external=external_identity and index<8)
            attributions[address] = service.address(network,address,refresh_ens=refresh_ens,
                diagnostics=diagnostics,contract_candidate=address in contract_candidates)
        if network=="ethereum" and external_identity and len(ordered)>8:
            participants["limitations"].append("ENS lookup limited to 8 addresses; other address labels remain local.")
        if network=="bitcoin":
            for address in list(sorted(addresses))[:12]:
                attributions[address]["wallet_stats"] = BitcoinLabelProvider.profile(provider,address)
            if len(addresses)>12:
                participants["limitations"].append("Address aggregate lookups limited to 12 addresses per transaction.")
        report = IdentityReportGenerator.build(participants,attributions)
        if network=="ethereum":
            diagnostics.append(diagnostic("Etherscan V2 contract metadata",None,attempted=provider.indexed,
                found=bool(detail.get("account",{}).get("metadata",{}).get("contract_name")),
                status="CONFIGURED" if provider.indexed else "API_CREDENTIALS_MISSING",
                required="CHAINLENS_ETHERSCAN_KEY; endpoint availability depends on plan"))
        diagnostics.append(diagnostic("Authorized case records",None,attempted=False,found=False,
            status="AUTHORIZATION_REQUIRED",required="Case ID, reader role token and CHAINLENS_CASE_KEY"))
        return dict(participants=participants,attributions=attributions,report=report,
                    provider=provider.name,external_identity=external_identity,
                    diagnostics=diagnostics,warnings=getattr(provider,"warnings",[]),retrieved=now())


class CaseIdentityManager:
    """Encrypted, case isolated records; API callers must pass a server configured role token."""
    FIELDS = {"case_id","network","address","entity_display_name","authorized_account_holder_name",
              "organization_name","exchange_name","evidence_reference_number","evidence_source",
              "verification_date","valid_from","valid_until","investigator_notes","verification_status",
              "registered_account_holder_name","evidence_reference"}

    def __init__(self, registry: EntityRegistry):
        self.registry = registry
        secret = os.getenv("CHAINLENS_CASE_KEY","")
        if not secret:
            raise SourceError("Case identity encryption key is not configured.")
        from cryptography.fernet import Fernet
        try:
            self.cipher = Fernet(secret.encode())
        except (ValueError, TypeError) as error:
            raise SourceError("Invalid case identity encryption key.") from error

    @staticmethod
    def authorize(token: str, role: str):
        import hmac
        accepted = [os.getenv("CHAINLENS_CASE_ADMIN_TOKEN","")]
        if role=="reader": accepted.append(os.getenv("CHAINLENS_CASE_READER_TOKEN",""))
        if not any(secret and hmac.compare_digest(token,secret) for secret in accepted):
            raise PermissionError("Case identity access denied.")

    @classmethod
    def validate(cls, record: dict) -> dict:
        if not isinstance(record,dict) or set(record)-cls.FIELDS:
            raise ValueError("Unsupported case identity fields.")
        record=dict(record)
        for alias,canonical in (("registered_account_holder_name","authorized_account_holder_name"),
                                ("evidence_reference","evidence_reference_number")):
            if alias in record:
                if canonical in record and record[canonical]!=record[alias]:
                    raise ValueError(f"Conflicting {canonical} values.")
                record[canonical]=record.pop(alias)
        for field in ("case_id","network","address","evidence_reference_number","evidence_source"):
            if not isinstance(record.get(field),str) or not record[field].strip():
                raise ValueError(f"{field} is required.")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",record["case_id"]):
            raise ValueError("Invalid case ID.")
        record = {k:v.strip() if isinstance(v,str) else v for k,v in record.items()}
        record["address"] = normalized(record["network"],record["address"])
        if any(not isinstance(v,str) or len(v)>1000 for v in record.values()):
            raise ValueError("Case record values must be short text.")
        for field in ("verification_date","valid_from","valid_until"):
            if record.get(field):
                try: datetime.fromisoformat(record[field])
                except ValueError as error: raise ValueError(f"Invalid {field} date.") from error
        return record

    def add(self, record: dict, actor: str, supersedes: int | None = None) -> int:
        record = self.validate(record)
        plaintext = json.dumps(record,sort_keys=True,separators=(",",":")).encode()
        fingerprint = hashlib.sha256(plaintext).hexdigest()
        with self.registry.connect() as db:
            if supersedes is not None and not db.execute(
                "SELECT 1 FROM case_identities WHERE id=? AND case_id=?",(supersedes,record["case_id"])).fetchone():
                raise ValueError("Correction target not found in this case.")
            prior = db.execute("""SELECT id FROM case_identities WHERE case_id=? AND network=?
                AND address=? AND fingerprint=?""",(record["case_id"],record["network"],record["address"],fingerprint)).fetchone()
            if prior:
                raise ValueError("Duplicate case record.")
            row = db.execute("""INSERT INTO case_identities
               (case_id,network,address,encrypted,fingerprint,created,supersedes,retained_until)
               VALUES (?,?,?,?,?,?,?,?)""",(record["case_id"],record["network"],record["address"],
                 self.cipher.encrypt(plaintext),fingerprint,now(),supersedes,record.get("valid_until")))
            db.execute("INSERT INTO identity_audit(timestamp,action,case_id,record_id,actor) VALUES (?,?,?,?,?)",
                       (now(),"correct" if supersedes else "create",record["case_id"],row.lastrowid,actor[:80]))
            return row.lastrowid

    def list(self, case_id: str, actor: str, *, redacted: bool = True) -> list[dict]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",case_id):
            raise ValueError("Invalid case ID.")
        with self.registry.connect() as db:
            rows = db.execute("SELECT * FROM case_identities WHERE case_id=? ORDER BY id",(case_id,)).fetchall()
            db.execute("INSERT INTO identity_audit(timestamp,action,case_id,record_id,actor) VALUES (?,?,?,?,?)",
                       (now(),"read_redacted" if redacted else "read_full",case_id,None,actor[:80]))
        result=[]
        for row in rows:
            value=json.loads(self.cipher.decrypt(row["encrypted"]))
            today=datetime.now(timezone.utc).date()
            start=datetime.fromisoformat(value["valid_from"]).date() if value.get("valid_from") else None
            end=datetime.fromisoformat(value["valid_until"]).date() if value.get("valid_until") else None
            value["validity_status"]="Historical / expired" if end and end<today else (
                "Not yet valid" if start and start>today else "Within recorded validity period")
            if redacted:
                for key in ("authorized_account_holder_name","investigator_notes"):
                    value.pop(key,None)
            result.append(dict(value,id=row["id"],created=row["created"],supersedes=row["supersedes"]))
        return result

    def import_records(self, body: bytes, media_type: str, actor: str) -> list[int]:
        if len(body)>1_000_000:
            raise ValueError("Case import exceeds 1 MB.")
        if media_type=="application/json":
            records=json.loads(body)
        elif media_type=="text/csv":
            records=list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
        else:
            raise ValueError("Use JSON or CSV case records.")
        if not isinstance(records,list) or len(records)>500:
            raise ValueError("Import requires a list of at most 500 records.")
        return [self.add(record,actor) for record in records]
