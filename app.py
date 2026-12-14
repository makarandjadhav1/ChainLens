"""Run ChainLens from a terminal or directly in PyCharm."""

import argparse
import json
import webbrowser
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from chains import HISTORIC, HISTORY_SOURCES, NETWORKS, EsploraSource, historical_source
from investigation import AddressConnections, InvestigationReport, WalletReview
from ledger import TrainingLedger
from presentation import DATASETS, DIRECTIONS, InvestigationView, TraceView, WalletReviewView, flow_columns
from tracing import LocalSource, SourceError, TransactionTrace, UnknownTransaction

ROOT = Path(__file__).resolve().parent
STATIC = {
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
        target = params.get("target", {"demo": self.default_target, "history": HISTORIC, "live": ""}[mode])
        direction = params.get("direction", "backward" if path == "/report" and mode == "demo" else "both")
        if direction not in DIRECTIONS:
            raise ValueError("Choose a valid trace direction.")
        try:
            depth = int(params.get("depth", "3" if mode == "demo" else "1"))
            output = int(params["output"]) if params.get("output") and direction != "backward" else None
        except ValueError as error:
            raise ValueError("Enter a valid trace depth and output number.") from error
        if depth not in range(1, 7):
            raise ValueError("Choose a depth from 1 to 6 hops.")
        wallet = params.get("wallet", "").strip() if mode != "history" else ""
        if wallet:
            wallet = self._address(WalletQuery(mode, network, wallet))
        return TraceQuery(mode, network, target.strip().lower(), depth, direction, output, wallet or None)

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

    def trace(self, settings):
        mode, network = settings.mode, settings.network
        args = (settings.target, settings.depth, settings.direction, settings.output)
        if mode == "demo":
            report = self.training.trace(*args)
        elif mode == "history":
            report = TransactionTrace(self.history, *args).report()
            report.update(dataset="Bitcoin block 170 walkthrough", provenance="Curated Bitcoin mainnet records",
                          sources=HISTORY_SOURCES)
        else:
            explorer = EsploraSource(network)
            report = TransactionTrace(explorer, *args, limit=24).report()
            retrieved = f"{explorer.base}/api/tx/{settings.target}"
            report.update(dataset=f"{explorer.name} mainnet",
                          provenance=f"{explorer.name} mainnet · public explorer response",
                          sources={"Focus transaction API": retrieved,
                                   "Focus output status API": retrieved + "/outspends"})
        if mode == "demo":
            report.update(network="synthetic", base_unit="training unit", base_units_per_asset=1)
        else:
            report.update(asset=network.upper(), network=f"{network}-mainnet", base_units_per_asset=100_000_000,
                          base_unit="satoshi" if network == "btc" else "litoshi")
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
        return TraceView(settings, choices, report, error).render()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in STATIC:
            filename, mime = STATIC[url.path]
            path = ROOT / filename
            if not path.is_file():
                return self.send_error(404)
            return self.reply(path.read_bytes(), mime, filename=filename if path.suffix == ".pptx" else None)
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
        return {key: values[0] for key, values in parse_qs(query, max_num_fields=16).items()}

    @staticmethod
    def error_status(error):
        if isinstance(error, SourceError):
            return 502
        if isinstance(error, UnknownTransaction):
            return 404
        return 400

    def trace_or_report(self, path, query):
        application = self.server.application
        settings = application.query({})
        investigation = path in ("/practical/3", "/investigation.json")
        json_download = path in ("/report", "/investigation.json")
        try:
            settings = application.query(self.params(query), path)
            if settings.mode == "live" and not settings.target:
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with ChainLensServer(("127.0.0.1", args.port), ChainLens()) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"ChainLens is running at {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
