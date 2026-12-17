"""Run ChainLens from a terminal or directly in PyCharm."""

import argparse
import logging
import re
import sqlite3
import json
import webbrowser
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from bitcoin_core import BitcoinCoreSource, RPC_DOCS
from blocks import BLOCK_HASH, BlockTrace, UnknownBlock
from chains import HISTORIC, HISTORY_SOURCES, NETWORKS, EsploraSource, historical_source
from investigation import AddressConnections, InvestigationReport, WalletReview
from ledger import TrainingLedger
from ethereum import EthereumProvider, EthereumInvestigation
from evidence import EvidenceManager
from merkle import MerkleService
from time import monotonic
from runtime import Cancelled, Configuration, Operation, now
from services import SearchService, NetworkMonitor, TransactionService, BlockService
from workspace import PAGES, WorkspaceView
from presentation import BlockView, DATASETS, DIRECTIONS, InvestigationView, TraceView, WalletReviewView, flow_columns
from tracing import LocalSource, SourceError, TransactionTrace, UnknownTransaction
from attribution import AttributionInvestigation, EntityRegistry, IdentityReportGenerator, CaseIdentityManager, diagnostic

ROOT = Path(__file__).resolve().parent
STATIC = {
    "/analysis.js": ("analysis.js", "text/javascript; charset=utf-8"),
    "/attribution.js": ("attribution.js", "text/javascript; charset=utf-8"),
    "/workspace.css": ("workspace.css", "text/css; charset=utf-8"),
    "/workspace.js": ("workspace.js", "text/javascript; charset=utf-8"),
    "/graph.js": ("graph.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/briefing.pptx": ("ChainLens-Briefing.pptx",
                       "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
}


@dataclass(frozen=True)
class TraceQuery:
    mode: str
    network: str
    target: str
    depth: int
    direction: str
    output: int | None
    wallet: str | None = None
    limit: int = 100


@dataclass(frozen=True)
class WalletQuery:
    mode: str
    network: str
    wallet: str


class ChainLens:
    """Select transaction sources and coordinate workspace requests."""

    default_wallet = "M-610"

    def __init__(self):
        self.training = TrainingLedger.build(extended=True)
        self.training.verify()
        self.history = historical_source()
        self.training_choices = {tx["id"]: tx["label"] for tx in self.training.transactions}
        self.history_choices = {tx["id"]: tx["label"] for tx in self.history.transactions.values()}
        self.training_wallets = dict(sorted(
            (out["address"], out["address"]) for tx in self.training.transactions for out in tx["outputs"]
        ))
        self.default_target = next(key for key, label in self.training_choices.items() if label == "Case receipt")

    def query(self, params, path="/"):
        mode = params.get("mode", "demo")
        if mode not in DATASETS:
            raise ValueError("Choose a valid data source.")
        network = params.get("network", "btc") if mode == "live" else "btc"
        if network not in NETWORKS:
            raise ValueError("Choose Bitcoin or Litecoin.")
        target = params.get("target", {"demo": self.default_target, "history": HISTORIC, "live": "", "core": ""}[mode])
        direction = params.get("direction", "backward" if path == "/report" and mode == "demo" else "both")
        if direction not in DIRECTIONS:
            raise ValueError("Choose a valid trace direction.")
        try:
            depth = int(params.get("depth", "3"))
            output = int(params["output"]) if params.get("output") and direction != "backward" else None
        except ValueError as error:
            raise ValueError("Enter a valid trace depth and output number.") from error
        if depth not in range(1, 33):
            raise ValueError("Choose a depth from 1 to 32 hops.")
        wallet = params.get("wallet", "").strip() if mode in ("demo", "live") else ""
        if wallet:
            wallet = self._address(WalletQuery(mode, network, wallet))
        limit = int(params.get("limit", 100))
        if not 1 <= limit <= 250:
            raise ValueError("Choose 1 to 250 nodes.")
        return TraceQuery(mode, network, target.strip().lower(), depth, direction, output, wallet or None, limit)

    def wallet_query(self, params):
        mode = params.get("mode", "demo")
        if mode not in ("demo", "live"):
            raise ValueError("Choose the training case or a live address.")
        network = params.get("network", "btc") if mode == "live" else "btc"
        if network not in NETWORKS:
            raise ValueError("Choose Bitcoin or Litecoin.")
        address = params.get("wallet", self.default_wallet if mode == "demo" else "").strip()
        return WalletQuery(mode, network, address)

    def _address(self, query):
        if query.mode == "demo":
            wallet = query.wallet.upper()
            if wallet not in self.training_wallets:
                raise ValueError("Choose an address in the training ledger.")
            return wallet
        name = NETWORKS[query.network][0]
        return EsploraSource.normalize_address(query.wallet, name)

    def review(self, query):
        address = self._address(query)
        if query.mode == "demo":
            self.training.verify()
            source = LocalSource(self.training.transactions, complete=True)
        else:
            source = EsploraSource(query.network)
        return dict(WalletReview(source).analyze(address),
                    asset="units" if query.mode == "demo" else query.network.upper())

    def trace(self, settings, provider=None):
        mode, network = settings.mode, settings.network
        args = (settings.target, settings.depth, settings.direction, settings.output)
        if mode == "demo":
            report = self.training.trace(*args)
        elif mode == "history":
            report = TransactionTrace(self.history, *args).report()
            report.update(dataset="Bitcoin block 170 walkthrough", provenance="Curated Bitcoin mainnet records",
                          sources=HISTORY_SOURCES)
        elif mode == "core":
            core = provider or BitcoinCoreSource()
            report = TransactionTrace(core, *args, limit=settings.limit).report()
            report.update(dataset="Bitcoin mainnet", provenance="Local Bitcoin Core node", sources=RPC_DOCS,
                          node_status=core.status(), block_trace=BlockTrace(core).build(report))
        else:
            explorer = provider or EsploraSource(network)
            report = TransactionTrace(explorer, *args, limit=settings.limit).report()
            retrieved = f"{explorer.base}/api/tx/{settings.target}"
            sources = {"Focus transaction API": retrieved, "Focus output status API": retrieved + "/outspends"}
            if focus_block := report["transactions"][0].get("block_hash"):
                sources["Containing block API"] = f"{explorer.base}/api/block/{focus_block}"
            report.update(dataset=f"{explorer.name} mainnet",
                          provenance=f"{explorer.name} mainnet · public explorer response",
                          sources=sources,
                          block_trace=BlockTrace(explorer).build(report))
        if mode == "demo":
            report.update(network="synthetic", base_unit="training unit", base_units_per_asset=1)
        else:
            report.update(asset=network.upper(), network=f"{network}-mainnet", base_units_per_asset=100_000_000,
                          base_unit="satoshi" if network == "btc" else "litoshi")
        if network == "btc" and mode != "demo":
            for edge in report["edges"]:
                sats = edge["units"]
                edge.update(satoshis=sats, btc=f"{sats // 100000000}.{sats % 100000000:08}")
        return dict(report, source_mode=mode, wallet=settings.wallet, connections=AddressConnections(report).report())

    def investigation(self, settings):
        if not settings.wallet and settings.mode == "demo" and settings.target == self.default_target:
            settings = replace(settings, wallet=self.default_wallet)
        trace = self.trace(settings)
        review = None
        issue = None
        if settings.wallet:
            try:
                review = self.review(WalletQuery(settings.mode, settings.network, settings.wallet))
            except (SourceError, ValueError) as error:
                issue = f"Wallet review unavailable. {error}"
        return InvestigationReport(trace, review, issue).build()

    def page(self, settings, report=None, error=None):
        choices = self.history_choices if settings.mode == "history" else self.training_choices
        review = None
        if report and settings.mode == "demo":
            wallet = settings.wallet or (self.default_wallet if settings.target == self.default_target else None)
            if wallet:
                review = self.review(WalletQuery("demo", settings.network, wallet))
        return TraceView(settings, choices, report, error, review=review).render()

    @staticmethod
    def block(mode, network, block_hash):
        if not BLOCK_HASH.fullmatch(block_hash):
            raise ValueError("Enter a 64-character hexadecimal block hash.")
        if mode == "core":
            return BitcoinCoreSource().block(block_hash, full=True)
        if mode == "live" and network in NETWORKS:
            return EsploraSource(network).block(block_hash, full=True)
        raise ValueError("Choose Bitcoin Core or a live network to inspect a block.")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        logging.info(json.dumps({"route": self.path.split("?")[0][:50] if hasattr(self,"path") else "-",
                                 "status": getattr(self, "result_status", None)}))

    def send_response(self, code, message=None):
        self.result_status = code
        super().send_response(code, message)

    def do_GET(self):
        host = self.headers.get("Host", "localhost" if self.request_version=="HTTP/1.0" else "")
        if not re.fullmatch(r"(localhost|127[.]0[.]0[.]1)(:[0-9]{1,5})?", host) or (
                self.headers.get("Sec-Fetch-Site") == "cross-site" and self.headers.get("Sec-Fetch-Mode") != "navigate"):
            return self.send_error(403)
        try:
            url = urlsplit(self.path)
            if url.path.startswith("/api/"):
                action, params = url.path[5:], self.params(url.query)
                try:
                    return self.api(action, params)
                finally:
                    if getattr(self.server, "server_port", None) and action not in ("vault","network","confirmations","blockstatus","export"):
                        status = str(getattr(self, "result_status", "failed"))
                        EvidenceManager.log(action, params.get("q",""), status)
            if url.path in PAGES:
                return self.reply(WorkspaceView(url.path, self.params(url.query)).render().encode(), "text/html; charset=utf-8")
            with Operation().run():
                return self.legacy(url)
        except (ValueError, SourceError, Cancelled, PermissionError, sqlite3.Error, OSError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as problem:
            known = isinstance(problem, (SourceError, ValueError, Cancelled))
            message = str(problem) if known else "Provider data or local storage could not be read."
            return self.json_reply({"error": message}, 403 if isinstance(problem,PermissionError) else self.error_status(problem) if known else 502)

    def do_POST(self):
        if urlsplit(self.path).path != "/api/case-identities" or self.headers.get("X-ChainLens") != "local":
            return self.send_error(403)
        origin = self.headers.get("Origin","")
        if origin and not re.fullmatch(r"http://(?:localhost|127[.]0[.]0[.]1):[0-9]{1,5}",origin):
            return self.send_error(403)
        try:
            CaseIdentityManager.authorize(self.headers.get("X-Case-Token",""),"admin")
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= 1_000_000:
                raise ValueError("Case import must be at most 1 MB.")
            manager = CaseIdentityManager(EntityRegistry())
            media = self.headers.get("Content-Type","").split(";",1)[0]
            ids = manager.import_records(self.rfile.read(size),media,self.headers.get("X-Case-Actor","local investigator"))
            return self.json_reply({"created":ids})
        except PermissionError:
            return self.json_reply({"error":"Case identity access denied."},403)
        except (ValueError,SourceError,ImportError) as error:
            return self.json_reply({"error":str(error)},400)

    def json_reply(self, result, status=200):
        self.reply(json.dumps(result, default=str, allow_nan=False).encode(), "application/json", status)

    def api(self, action, params):
        if action == "control":
            if self.headers.get("X-ChainLens") != "local":
                return self.send_error(403)
            Operation.control(params.get("job"), params.get("action"))
            return self.json_reply({"ok": True})
        if action in ("vault","original","export"):
            if self.headers.get("X-ChainLens") != "local":
                return self.send_error(403)
            if action=="vault":
                return self.json_reply(EvidenceManager.inventory(int(params.get("page",1))))
            if action=="original":
                digest, body = EvidenceManager.original(int(params["id"]))
                return self.reply(body,"application/octet-stream",filename=digest+".bin")
            if not re.fullmatch("[0-9a-f]{64}",params.get("digest","")):
                raise ValueError("Invalid file checksum.")
            EvidenceManager.log("export",params.get("q",""),params["digest"])
            return self.json_reply({"ok":True})
        if action == "attribution":
            network = params.get("network","bitcoin")
            registry = EntityRegistry()
            registry.seed_official()
            with Operation(params.get("job",""),int(params.get("budget",Configuration.budget))).run() as job:
                try:
                    record = AttributionInvestigation(registry).run(
                        params.get("q", "").strip(),network,mode=params.get("mode","live"),
                        evm=params.get("evm","rpc"),external_identity=params.get("external") == "1",
                        refresh_ens=params.get("refresh") == "1")
                except SourceError as error:
                    message=str(error)
                    state=("RPC_NOT_CONFIGURED" if "Configure CHAINLENS_ETH_RPC" in message else
                           "PROVIDER_RATE_LIMITED" if "429" in message or "rate limit" in message.lower() else
                           "LOOKUP_TIMEOUT" if "timed out" in message.lower() else "RPC_CONNECTION_FAILED")
                    return self.json_reply({"error":message,"diagnostics":[diagnostic(
                        "Ethereum JSON-RPC" if network=="ethereum" else "Bitcoin provider",None,
                        attempted=state!="RPC_NOT_CONFIGURED",found=False,status=state,
                        error=message,required="CHAINLENS_ETH_RPC or configured mainnet provider" if
                        network=="ethereum" else "Bitcoin provider")]},502)
                if params.get("case_id"):
                    CaseIdentityManager.authorize(self.headers.get("X-Case-Token",""),"reader")
                    manager = CaseIdentityManager(registry)
                    case_rows = manager.list(params["case_id"],self.headers.get("X-Case-Actor","local investigator"),
                                             redacted=params.get("redacted") != "0")
                    matched = [row for row in case_rows if
                        row["network"] == network and row["address"] in record["attributions"]]
                    record["report"]["case_records"] = matched
                    record["authorized_case_records"] = matched
                    record["report"]["redacted"] = params.get("redacted") != "0"
                    record["report"]["evidence_sha256"] = IdentityReportGenerator.checksum(record["report"])
                    for entry in record["diagnostics"]:
                        if entry["provider"] == "Authorized case records":
                            entry.update(lookup_attempted=True,result_found=bool(matched),
                                         connection_status="AUTHORIZED_MATCH" if matched else "NO_CASE_MATCH")
                if job.state == "cancel":
                    raise Cancelled("Operation cancelled.")
                if params.get("format") == "csv":
                    return self.reply(IdentityReportGenerator.csv(record["report"]).encode(),
                                      "text/csv; charset=utf-8",filename="ChainLens-attribution.csv")
                record["sources"] = job.sources
                return self.json_reply(record)
        if action == "case-identities":
            CaseIdentityManager.authorize(self.headers.get("X-Case-Token",""),"reader")
            manager = CaseIdentityManager(EntityRegistry())
            return self.json_reply({"records":manager.list(params.get("case_id",""),
                self.headers.get("X-Case-Actor","local investigator"),redacted=True)})
        if action == "address-labels":
            from attribution import ETH_ADDRESS, BTC_ADDRESS, AddressAttributionService
            network = params.get("network","")
            addresses = list(dict.fromkeys(params.get("addresses","").split(",")))
            if network not in ("ethereum","bitcoin") or len(addresses)>100 or any(
                not (ETH_ADDRESS if network=="ethereum" else BTC_ADDRESS).fullmatch(a) for a in addresses):
                raise ValueError("Enter up to 100 addresses on one supported network.")
            registry = EntityRegistry()
            registry.seed_official()
            service = AddressAttributionService(registry)
            return self.json_reply({"labels":{a:service.address(network,a) for a in addresses}})
        if action in ("contract","funds"):
            with Operation(params.get("job",""),int(params.get("budget",Configuration.budget))).run() as job:
                seconds = int(params.get("seconds",90))
                if not 1<=seconds<=180:
                    raise ValueError("Choose 1 to 180 seconds.")
                job.deadline = monotonic()+seconds
                provider = EthereumProvider(params.get("evm","geth" if Configuration.local_only else "rpc"))
                record = EthereumInvestigation(provider).run(action,params.get("q","").strip(),params)
                if job.state=="cancel":
                    raise Cancelled("Operation cancelled.")
                return self.json_reply(dict(kind=action,result=record,network="Ethereum mainnet",retrieved=now(),
                    sources=job.sources,provider=provider.name,capabilities=provider.capabilities,
                    warnings=provider.warnings+sorted(job.issues),evidence_enabled=Configuration.evidence))
        mode = params.get("mode", "live")
        if mode not in ("live", "core") or params.get("network", "btc") != "btc":
            raise ValueError("Select a Bitcoin mainnet provider.")
        if mode == "live" and Configuration.local_only:
            raise SourceError("Public lookups disabled. Choose Local Bitcoin Core.")
        value = params.get("q", "").strip()
        app = self.server.application
        with Operation(params.get("job", ""), int(params.get("budget", Configuration.budget))).run() as job:
            provider = BitcoinCoreSource() if mode == "core" else EsploraSource("btc")
            if action == "merkle":
                service = MerkleService(provider)
                subtree = (int(params["level"]),int(params["index"])) if "level" in params else None
                proof = service.inspect_proof(value,params.get("full")=="1" or bool(subtree),subtree)
                result = dict(kind=action,result=proof,warnings=service.warnings)
            elif action == "search":
                result = SearchService(provider).run(value, params.get("kind", "auto"),
                                                     int(params.get("page", 1)), params.get("cursor",""))
            elif action == "trace":
                query = app.query(dict(params, mode=mode, target=value))
                trace = app.trace(query, provider)
                service = TransactionService(provider)
                result = dict(kind="trace", result=trace, warnings=service.warnings)
                if any(b.get("metadata_unavailable") for b in trace["block_trace"]["records"]):
                    service.warnings.append("Some block metadata could not be retrieved.")
                if trace.get("node_status") and not trace["node_status"]["spender_index_ready"]:
                    service.warnings.append("A synced txospenderindex is required for historical spending lookups.")
            elif action == "blockstatus":
                service = BlockService(provider)
                block = provider.block(value)
                height, tip = block["height"], service.tip()
                active = height <= tip and service.at_height(height) == value
                result = dict(kind=action, result=dict(in_best_chain=active,
                              confirmations=tip-height+1 if active else 0), warnings=service.warnings)
            elif action == "network":
                monitor = NetworkMonitor(provider)
                result = dict(kind=action, result=monitor.snapshot(), warnings=monitor.warnings)
            elif action in ("confirmations", "output"):
                service = TransactionService(provider)
                data = service.confirmations(value) if action == "confirmations" else service.output(value, int(params.get("output", -1)))
                result = dict(kind=action, result=data, warnings=service.warnings)
            else:
                raise ValueError("Unsupported lookup.")
            if job.state == "cancel":
                raise Cancelled("Operation cancelled.")
            result.setdefault("warnings", []).extend(sorted(job.issues))
            result.update(retrieved=now(), provider=provider.name if mode == "core" else "Blockstream Esplora",
                          network="Bitcoin mainnet", sources=job.sources, evidence_enabled=Configuration.evidence)
            return self.json_reply(result)

    def legacy(self, url):
        if url.path in STATIC:
            filename, mime = STATIC[url.path]
            path = ROOT / filename
            if not path.is_file():
                return self.send_error(404)
            return self.reply(path.read_bytes(), mime, filename=filename if path.suffix == ".pptx" else None)
        if url.path == "/block":
            return self.block_details(url.query)
        if url.path not in ("/", "/report", "/practical/1", "/practical/3", "/investigation.json"):
            return self.send_error(404)
        if url.path == "/practical/1":
            return self.wallet_review(url.query)
        self.trace_or_report(url.path, url.query)

    def wallet_review(self, query):
        application = self.server.application
        settings = application.wallet_query({})
        review = error = None
        status = 200
        try:
            params = self.params(query)
            settings = application.wallet_query(params)
            if settings.wallet:
                review = application.review(settings)
                settings = replace(settings, wallet=review["address"])
        except (ValueError, SourceError) as problem:
            status = self.error_status(problem)
            error = problem
        view = WalletReviewView(settings, application.training_wallets, review, error)
        self.reply(view.render().encode(), "text/html; charset=utf-8", status)

    @staticmethod
    def params(query):
        return {key: values[0] for key, values in parse_qs(query, max_num_fields=28).items()}

    @staticmethod
    def error_status(error):
        if isinstance(error, SourceError):
            return 502
        if isinstance(error, (UnknownTransaction, UnknownBlock)):
            return 404
        return 400

    def block_details(self, query):
        mode, network = "live", "btc"
        try:
            params = self.params(query)
            mode = params.get("mode", "live")
            network = params.get("network", "btc")
            block_hash = params.get("hash", "").strip().lower()
            page = int(params.get("page", "1"))
            if page < 1:
                raise ValueError("Choose a positive page number.")
            record = self.server.application.block(mode, network, block_hash)
            view = BlockView(mode, network, record=record, page=page)
            return self.reply(view.render().encode(), "text/html; charset=utf-8")
        except (ValueError, SourceError) as error:
            view = BlockView(mode, network, error=error)
            return self.reply(view.render().encode(), "text/html; charset=utf-8", self.error_status(error))

    def trace_or_report(self, path, query):
        application = self.server.application
        settings = application.query({})
        investigation = path in ("/practical/3", "/investigation.json")
        json_download = path in ("/report", "/investigation.json")
        try:
            settings = application.query(self.params(query), path)
            if settings.mode in ("live", "core") and not settings.target:
                if json_download or investigation:
                    raise ValueError("Run a trace for a transaction ID first.")
                report = None
            elif investigation:
                report = application.investigation(settings)
                settings = replace(settings, wallet=report["wallet"])
            else:
                report = application.trace(settings)
        except (ValueError, SourceError) as error:
            status = self.error_status(error)
            if json_download:
                return self.reply(json.dumps({"error": str(error)}).encode(), "application/json", status)
            view = InvestigationView(settings, error=error).render() if investigation else application.page(settings, error=error)
            return self.reply(view.encode(), "text/html; charset=utf-8", status)
        if json_download:
            tag = report.get("case") or "ChainLens"
            suffix = "investigation" if investigation else "trace"
            return self.reply(json.dumps(report, indent=2).encode(), "application/json",
                              filename=f"{tag}-{suffix}.json")
        view = InvestigationView(settings, report).render() if investigation else application.page(settings, report)
        self.reply(view.encode(), "text/html; charset=utf-8")

    def reply(self, data, mime, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; object-src 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


class ChainLensServer(ThreadingHTTPServer):
    def __init__(self, address, application):
        self.application = application
        super().__init__(address, Handler)


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with ChainLensServer(("127.0.0.1", args.port), ChainLens()) as server:
        url = f"http://127.0.0.1:{server.server_port}/overview"
        print(f"ChainLens is running at {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
