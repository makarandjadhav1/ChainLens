"""Object-oriented HTML views for the ChainLens workspace."""

import json
from collections import deque
from dataclasses import asdict, replace
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlencode

from chains import HISTORIC, NETWORKS
from investigation import FATF_REFERENCE

DIRECTIONS = {"both": "Both directions", "backward": "Trace backward", "forward": "Trace forward"}
DATASETS = {"demo": "Training case", "history": "Bitcoin history", "live": "Live networks"}
COVERAGE = {
    "depth_limit": "Additional links fall beyond the selected depth.",
    "transaction_limit": "The trace reached its transaction limit.",
    "missing_data": "Some links are outside this snapshot or unavailable from the explorer.",
    "inconsistent_reference": "Some explorer references could not be matched to a transaction input.",
}
def esc(value):
    return escape(str(value), quote=True)


def amount(units, asset):
    if units is None:
        return "—"
    if asset == "units":
        return f"{units:,} units"
    whole, fraction = divmod(units, 100_000_000)
    decimals = f"{fraction:08d}".rstrip("0")
    return f"{whole:,}{'.' + decimals if decimals else ''} {asset}"


def options(values, selected):
    return "".join(f'<option value="{esc(value)}"{" selected" if value == selected else ""}>'
                   f'{esc(label)}</option>' for value, label in values.items())


def trace_link(settings, *, path="/", **changes):
    query = asdict(replace(settings, **changes))
    return path + "?" + urlencode({key: value for key, value in query.items() if value is not None})


def flow_columns(report):
    """Keep every spend pointing right, including links within the same hop."""
    incoming = dict.fromkeys((node["id"] for node in report["transactions"]), 0)
    outgoing = {txid: [] for txid in incoming}
    ranks = dict.fromkeys(incoming, 0)
    for edge in report["edges"]:
        outgoing[edge["source"]].append(edge["destination"])
        incoming[edge["destination"]] += 1
    ready = deque(txid for txid, count in incoming.items() if count == 0)
    while ready:
        txid = ready.popleft()
        for child in outgoing[txid]:
            ranks[child] = max(ranks[child], ranks[txid] + 1)
            incoming[child] -= 1
            if incoming[child] == 0:
                ready.append(child)
    return ranks


def wallet_link(mode, network, wallet):
    return "/practical/1?" + urlencode(dict(mode=mode, network=network, wallet=wallet))


class PageView:
    @staticmethod
    def alert(error):
        return f'<div class="alert" role="alert">{esc(error)}</div>' if error else ""

    @staticmethod
    def json_data(element_id, data):
        embedded = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
        return f'<script id="{element_id}" type="application/json">{embedded}</script>'

    @staticmethod
    def document(title, description, content, practical, links=None):
        nav = []
        links = links or {}
        for index, (url, label) in enumerate((
            ("/practical/1", "Wallet review"), ("/", "Flow trace"), ("/practical/3", "Investigation report")
        ), start=1):
            current = ' aria-current="page"' if index == practical else ""
            nav.append(f'<a href="{esc(links.get(index, url))}"{current}><span>{index}</span> {label}</a>')
        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="color-scheme" content="dark"><title>ChainLens · {esc(title)}</title>
  <link rel="stylesheet" href="/style.css"><script src="/app.js" defer></script>
</head>
<body class="practical-{practical}">
  <header class="masthead"><div class="masthead-inner">
    <a class="brand" href="/"><i class="brand-icon" aria-hidden="true"></i>ChainLens</a>
    <a class="briefing-link" href="/briefing.pptx" download>Briefing slides ↓</a>
  </div></header>
  <main>
    <nav class="practical-nav" aria-label="Investigation practicals">{"".join(nav)}</nav>
    <div class="intro"><h1>{esc(title)}</h1><p>{description}</p></div>
    {content}
  </main>
  <footer class="site-footer">ChainLens <span>·</span> Cryptocurrency investigation briefing</footer>
</body></html>"""


class TraceView(PageView):
    def __init__(self, settings, transactions, report=None, error=None):
        self.settings = settings
        self.transactions = transactions
        self.report = report
        self.error = error

    def graph(self):
        report, settings = self.report, self.settings
        groups = {}
        ranks = flow_columns(report)
        for node in report["transactions"]:
            groups.setdefault(ranks[node["id"]], []).append(node)
        columns = sorted(groups)
        width = max(462, len(columns) * 140 + 16)
        height = max(285, max(map(len, groups.values())) * 77 + 60)
        positions = {}
        nodes = []
        offset = (width - (len(columns) - 1) * 140) / 2
        for index, column in enumerate(columns):
            x = offset + index * 140
            group = groups[column]
            for row, node in enumerate(group):
                y = height / 2 + (row - (len(group) - 1) / 2) * 77
                positions[node["id"]] = (x, y)
                block = f'BLOCK {node["block"]:,}' if node["block"] is not None else "UNCONFIRMED"
                label = esc(node["label"])
                url = esc(trace_link(settings, target=node["id"], output=None))
                current = ' aria-current="true"' if node["branch"] == "focus" else ""
                if current:
                    url = "#inspector"
                nodes.append(f'<a href="{url}" class="node {node["branch"]}"{current} '
                             f'style="left:{x}px;top:{y}px" title="{label} · {block}">'
                             f'<small>{block}</small><strong>{label}</strong></a>')
        paths = []
        for edge in report["edges"]:
            value = amount(edge["units"], report["asset"])
            paths.append([*positions[edge["source"]], *positions[edge["destination"]], value.split()[0]])
        edges = esc(json.dumps(paths, separators=(",", ":")))
        return (f'<div class="graph-window" tabindex="0" aria-label="Scrollable transaction graph">'
                f'<div class="graph-plane" style="width:{width}px;height:{height}px">'
                f'<canvas width="{width}" height="{height}" data-edges="{edges}" aria-hidden="true"></canvas>'
                f'{"".join(nodes)}</div></div>')


    def inspector(self):
        report, settings = self.report, self.settings
        focus = report["transactions"][0]
        total = sum(value["units"] for value in focus["outputs"])
        block = f'{focus["block"]:,}' if focus["block"] is not None else "Pending"
        origin = "Allocation" if settings.mode == "demo" else "Mining reward"
        inputs = origin if focus["coinbase"] else str(len(focus["inputs"]))
        cells = [
            ("Block", block), ("Inputs", inputs), ("Output total", amount(total, report["asset"])),
            ("Fee", amount(focus["fee"], report["asset"])),
        ]
        details = "".join(f"<div><dt>{label}</dt><dd>{esc(value)}</dd></div>" for label, value in cells)
        block_time = focus.get("block_time")
        timestamp = ""
        if block_time is not None:
            label = datetime.fromtimestamp(block_time, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            timestamp = f'<p class="timestamp">Block time {label}</p>'
        output_rows = []
        for item in report["focus_outputs"]:
            index = item["index"]
            location = item.get("address") or item.get("script_type") or "Output script"
            status = item["spend_status"]
            active = index == report["selected_output"]
            title = f"Follow output {index}"
            route = settings.direction if settings.direction != "backward" else "both"
            url = trace_link(settings, direction=route, output=None if active else index)
            output_rows.append(
                f'<li><div class="output-summary"><a class="output-link{" selected" if active else ""}" '
                f'href="{esc(url)}" aria-label="{title}{" (selected, show all outputs)" if active else ""}">'
                f'<span>#{index}</span> {esc(amount(item["units"], report["asset"]))}</a>'
                f'<span class="spend {status}">{status.capitalize()}</span></div>'
                f'<code class="output-location">{esc(location)}</code></li>'
            )
        explorer = ""
        if settings.mode != "demo":
            provider = NETWORKS[settings.network][1]
            explorer = (f'<a class="text-link" href="{provider}/tx/{esc(focus["id"])}" '
                        f'target="_blank" rel="noreferrer">Open in public explorer ↗</a>')
        return f"""
        <aside class="panel inspector" id="inspector">
          <div class="panel-title"><h2>Transaction details</h2></div>
          <div class="inspector-body">
            <strong class="focus-name">{esc(focus["label"])}</strong>
            <div class="hash-row"><code>{esc(focus["id"])}</code>
              <button type="button" class="quiet js-only" data-copy="{esc(focus["id"])}">Copy TXID</button>
            </div>
            <dl>{details}</dl>{timestamp}
            <h3>Outputs</h3><ul aria-label="Focus outputs">{"".join(output_rows)}</ul>
            {explorer}
          </div>
        </aside>"""


    def records(self, *, show_ids=False):
        report, settings = self.report, self.settings
        labels = {tx["id"]: tx["label"] for tx in report["transactions"]}
        rows = []
        for edge in report["edges"]:
            source = esc(trace_link(settings, target=edge["source"], output=None))
            destination = esc(trace_link(settings, target=edge["destination"], output=None))
            output = edge.get("address") or edge.get("script_type") or "Output script"
            source_id = f'<code class="evidence-id">{esc(edge["source"])}</code>' if show_ids else ""
            destination_id = f'<code class="evidence-id">{esc(edge["destination"])}</code>' if show_ids else ""
            rows.append(
                f'<tr><td><a href="{source}">{esc(labels[edge["source"]])}</a>{source_id}</td>'
                f'<td><code>#{edge["output"]} · {esc(output)}</code></td>'
                f'<td><a href="{destination}">{esc(labels[edge["destination"]])}</a>{destination_id}</td>'
                f'<td><code>#{edge["input"]}</code></td>'
                f'<td class="number">{esc(amount(edge["units"], report["asset"]))}</td></tr>'
            )
        empty = '<tr><td colspan="5">No linked spends were found in this view.</td></tr>'
        heading = "Transfer evidence" if show_ids else "Transfer records"
        export = "" if show_ids else '<button type="button" class="quiet js-only" data-export="csv">Export CSV</button>'
        return f"""
        <section class="panel records transfer-records">
          <div class="panel-title"><h2>{heading}</h2>{export}
          </div>
          <div class="table-scroll"><table>
            <thead><tr><th>Source transaction</th><th>Spent output</th><th>Destination transaction</th>
              <th>Input</th><th class="number">Value</th></tr></thead>
            <tbody>{"".join(rows) or empty}</tbody>
          </table></div>
        </section>"""

    def connections(self, *, printable=False):
        connections = self.report["connections"]
        selected = self.settings.wallet
        rows = []
        for group in connections["addresses"]:
            address, observations = group["address"], group["observations"]
            roles = sorted({role for item in observations for role in item["roles"]})
            entries = "".join(
                f'<li><code>{esc(obs["txid"])}:{obs["output_index"]}</code>'
                f'<span>{esc(amount(obs["units"], self.report["asset"]))} · {esc(", ".join(obs["roles"]))}</span></li>'
                for obs in observations
            )
            chip = ' <span class="spend spent">Reviewed</span>' if selected == address else ""
            review = ""
            if self.settings.mode != "history" and not printable:
                url = wallet_link(self.settings.mode, self.settings.network, address)
                review = f'<a class="text-link" href="{esc(url)}">Review address →</a>'
            detail = f'<details><summary>{len(observations)} outpoint(s)</summary><ul>{entries}</ul></details>'
            if printable:
                detail = str(len(observations))
            rows.append(f'<tr><td><code>{esc(address)}</code>{chip}</td><td>{esc(", ".join(roles))}</td>'
                        f'<td>{detail}</td><td>{review}</td></tr>')
        empty = '<tr><td colspan="4">The traced outputs contain no decodable address.</td></tr>'
        missing = len(connections["outputs_without_address"])
        note = f'<p>{missing} observed output(s) had no address in the source.</p>' if missing else ""
        return f"""
        <section class="panel records connections" id="connected-addresses">
          <div class="panel-title"><div><h2>Connected addresses</h2>
          <p>Addresses observed in the selected trace. A common owner requires separate evidence.</p></div></div>
          <div class="table-scroll"><table>
            <thead><tr><th>Address</th><th>Observed role</th><th>Output evidence</th><th><span class="visually-hidden">Review</span></th></tr></thead>
            <tbody>{"".join(rows) or empty}</tbody>
          </table></div><div class="case-detail">{note}</div>
        </section>"""

    def results(self):
        report, settings = self.report, self.settings
        upstream = sum(node["branch"] == "backward" for node in report["transactions"])
        downstream = sum(node["branch"] == "forward" for node in report["transactions"])
        stats = [
            ("Upstream transactions", upstream if report["direction"] != "forward" else "—", "backward"),
            ("Downstream transactions", downstream if report["direction"] != "backward" else "—", "forward"),
            ("Spent-output links", len(report["edges"]), "links"),
            ("Trace coverage", "Partial" if report["truncated"] else "Complete", "coverage"),
        ]
        cards = "".join(f'<article class="stat {kind}"><span>{label}</span><strong>{value}</strong></article>'
                        for label, value, kind in stats)
        coverage = " ".join(COVERAGE[reason] for reason in report["coverage"])
        if not coverage:
            coverage = "All available links in this trace were followed."
        if settings.mode == "history":
            coverage = "Curated offline snapshot. " + coverage
        filter_text = ""
        if report["selected_output"] is not None:
            clear = esc(trace_link(settings, output=None))
            filter_text = f'<span>Forward branch from output #{report["selected_output"]} · <a href="{clear}">Clear filter</a></span>'
        tip = (f'<details><summary>Verified training ledger tip</summary><code>{report["tip"]}</code></details>'
               if report.get("tip") else "")
        citations = " ".join(f'<a href="{esc(href)}" target="_blank" rel="noreferrer">{esc(label)} ↗</a>'
                             for label, href in report.get("sources", {}).items())
        embedded = self.json_data("report-data", report)
        report_url = esc(trace_link(settings, path="/report"))
        investigation_url = esc(trace_link(settings, path="/practical/3"))
        return f"""
        <section class="stats" aria-label="Trace summary">{cards}</section>
        <div class="visuals">
          <section class="panel flow">
            <div class="panel-title">
              <div><h2>Transaction flow</h2><p>Arrows show the direction of the spend.</p></div>
              <div class="zoom js-only" aria-label="Graph zoom">
                <button type="button" class="quiet" data-zoom="out" aria-label="Zoom out">−</button>
                <button type="button" class="quiet" data-zoom="fit">Fit</button>
                <button type="button" class="quiet" data-zoom="in" aria-label="Zoom in">+</button>
              </div>
            </div>
            {self.graph()}
            <div class="graph-footer">
              <div class="legend"><span class="key backward">Upstream</span><span class="key focus">Focus</span>
                <span class="key forward">Downstream</span></div>
              {filter_text or '<span>Select a node to trace from it.</span>'}
            </div>
          </section>
          {self.inspector()}
        </div>
        {self.connections()}
        {self.records()}
        <section class="panel evidence">
          <div class="panel-title">
            <div><h2>Evidence &amp; interpretation</h2><p>{esc(report["provenance"])}</p></div>
            <div class="actions"><button class="quiet js-only" type="button" data-export="json">Trace JSON ↓</button>
            <a class="button" href="{investigation_url}">Build investigation report →</a></div>
            <noscript><a class="button" href="{report_url}">Export JSON ↓</a></noscript>
          </div>
          <div class="evidence-body">
            <p>{esc(coverage)}</p>
            <p>{esc(report["interpretation"])}</p>
            <p class="timestamp">Report generated <time datetime="{esc(report['generated_at'])}">{esc(report['generated_at'].replace('T', ' ').replace('+00:00', ' UTC'))}</time></p>
            {tip}
            <div class="sources">{citations}</div>
          </div>
        </section>
        {embedded}"""


    def render(self):
        settings, transactions, report, error = self.settings, self.transactions, self.report, self.error
        mode = settings.mode
        tabs = []
        for key, title in DATASETS.items():
            current = ' aria-current="page"' if key == mode else ""
            tabs.append(f'<a href="/?mode={key}"{current}>{title}</a>')
        selected = settings.target
        network = settings.network
        network_field = ""
        if mode == "live":
            networks = {key: f"{name} ({key.upper()})" for key, (name, _) in NETWORKS.items()}
            network_field = f'<label>Network<select name="network">{options(networks, network)}</select></label>'
            target_field = (f'<input name="target" value="{esc(selected)}" pattern="[a-fA-F0-9]{{64}}" '
                            'maxlength="64" required spellcheck="false" autocomplete="off" '
                            'placeholder="Paste a 64-character transaction ID">')
            context = ("Live lookups send the TXID to Blockstream for Bitcoin or LitecoinSpace for Litecoin."
                       f' <a href="{esc(trace_link(settings, network="btc", target=HISTORIC, output=None, wallet=None))}">'
                       'Try the block 170 TXID ↗</a>')
        else:
            target_field = f'<select name="target">{options(transactions, selected)}</select>'
            context = ("Fictional case CF-017 · offline training ledger" if mode == "demo"
                       else "Bitcoin mainnet · four curated transactions available offline")
        depths = {depth: f'{depth} {"hop" if depth == 1 else "hops"}' for depth in range(1, 7)}
        output_field = ""
        if report and settings.output is not None:
            choices = {"": "All outputs"}
            choices.update({item["index"]: f'Output #{item["index"]}' for item in report["focus_outputs"]})
            output_field = (f'<label>Forward output<select name="output">'
                            f'{options(choices, settings.output)}</select></label>')
        alert = self.alert(error)
        wallet_field = (f'<input type="hidden" name="wallet" value="{esc(settings.wallet)}">'
                        if settings.wallet else "")
        body = self.results() if report else ""
        content = f"""
        <section class="panel search" aria-label="Trace settings">
          <nav class="tabs" aria-label="Data source">{"".join(tabs)}</nav>
          <form method="get">
            <input type="hidden" name="mode" value="{mode}">
            {wallet_field}
            {network_field}
            <label class="target-field">{"Transaction ID" if mode == "live" else "Focus transaction"}{target_field}</label>
            <label>Direction<select name="direction">{options(DIRECTIONS, settings.direction)}</select></label>
            <label>Depth<select name="depth">{options(depths, settings.depth)}</select></label>
            {output_field}
            <button class="button" type="submit">Run trace <span aria-hidden="true">→</span></button>
          </form>
          <p class="context">{context}</p>
        </section>
        {alert}{body}
    """
        if settings.wallet:
            address = esc(settings.wallet)
            review_url = esc(wallet_link(settings.mode, settings.network, settings.wallet))
            description = f'Wallet under review <a href="{review_url}"><code>{address}</code></a>'
        else:
            description = "Trace inputs and outputs, then inspect the addresses that appear in the transaction flow."
        links = {1: wallet_link(settings.mode, settings.network, settings.wallet)} if settings.wallet else {}
        if report:
            links[3] = trace_link(settings, path="/practical/3")
        return self.document("Trace cryptocurrency flow", description, content, 2, links)


class WalletReviewView(PageView):
    def __init__(self, query, wallets, review=None, error=None):
        self.query = query
        self.wallets = wallets
        self.review = review
        self.error = error

    def _trace_url(self, txid):
        query = self.query
        params = dict(mode=query.mode, network=query.network, target=txid, wallet=query.wallet,
                      direction="both", depth=3 if query.mode == "demo" else 1)
        return "/?" + urlencode(params)

    @staticmethod
    def _proof(evidence):
        elements = []
        addresses = evidence.get("funding_addresses") or evidence.get("output_addresses", [])
        if addresses:
            elements.append("<li><code>" + " · ".join(esc(address) for address in addresses) + "</code></li>")
        outputs = evidence.get("spent_outputs", [])
        if "received_output" in evidence:
            outputs = [evidence["received_output"]]
        for output in outputs:
            elements.append(f'<li><code>{esc(output["txid"])}:{output["index"]}</code></li>')
        return f'<details class="finding-proof"><summary>Supporting records</summary><ul>{"".join(elements)}</ul></details>'

    def activity_table(self, *, links=True, evidence_ids=False):
        review = self.review
        rows = []
        for tx in review["transactions"]:
            findings = []
            for item in tx["findings"]:
                evidence = self._proof(item["evidence"]) if links else ""
                findings.append(f'<li><strong>{esc(item["label"])}</strong>'
                                f'<span>{esc(item["observation"])}</span>{evidence}</li>')
            indicator = f'<ul class="finding-list">{"".join(findings)}</ul>' if findings else "No matching indicators"
            actions = (f'<a class="text-link" href="{esc(self._trace_url(tx["txid"]))}">Trace transaction →</a>'
                       if links else "")
            block = f'Block {tx["block"]:,}' if tx["block"] is not None else "Pending"
            txid = f'<code class="evidence-id">{esc(tx["txid"])}</code>' if evidence_ids else ""
            rows.append(f'<tr><td><strong>{esc(tx["label"])}</strong>{txid}<span class="minor">{block}</span></td>'
                        f'<td class="number">{esc(amount(tx["received_units"], review["asset"]))}</td>'
                        f'<td class="number">{esc(amount(tx["spent_units"], review["asset"]))}</td>'
                        f'<td>{indicator}</td><td>{actions}</td></tr>')
        empty = '<tr><td colspan="5">No transactions were returned for this address.</td></tr>'
        return f"""
        <section class="panel records wallet-activity">
          <div class="panel-title"><div><h2>Wallet transactions</h2><p>{esc(review["scope"])}</p></div></div>
          <div class="table-scroll"><table>
            <thead><tr><th>Transaction</th><th class="number">Wallet outputs</th><th class="number">Wallet inputs</th>
            <th>Review indicators</th><th><span class="visually-hidden">Action</span></th></tr></thead>
            <tbody>{"".join(rows) or empty}</tbody>
          </table></div>
        </section>"""

    def _results(self):
        review = self.review
        counts = (("Transactions reviewed", len(review["transactions"])),
                  ("Transactions flagged", review["flagged_transactions"]),
                  ("Indicators matched", review["indicators"]))
        stats = "".join(f'<article class="stat"><span>{label}</span><strong>{value}</strong></article>'
                        for label, value in counts)
        rules = "".join(f'<li><strong>{esc(rule["label"])}</strong><span>{esc(rule["description"])}</span></li>'
                        for rule in review["rules"])
        limitations = "".join(f'<p>{esc(limit)}</p>' for limit in review["limitations"])
        return f"""
        <section class="stats stats-three" aria-label="Wallet review summary">{stats}</section>
        {self.activity_table()}
        <section class="panel evidence">
          <div class="panel-title"><h2>How transactions were flagged</h2></div>
          <div class="evidence-body">
            <ul class="rule-list finding-list">{rules}</ul>
            <p>{esc(review["interpretation"])}</p>{limitations}
            <div class="sources"><a href="{FATF_REFERENCE}" target="_blank" rel="noreferrer">FATF background ↗</a></div>
          </div>
        </section>"""

    def render(self):
        query = self.query
        mode = query.mode
        tabs = []
        for key, label in (("demo", "Training case"), ("live", "Live address")):
            current = ' aria-current="page"' if mode == key else ""
            tabs.append(f'<a href="/practical/1?mode={key}"{current}>{label}</a>')
        network_field = ""
        if mode == "demo":
            field = f'<select name="wallet">{options(self.wallets, query.wallet)}</select>'
            context = "Fictional addresses from case CF-017. Start with M-610 to see all three review indicators."
        else:
            networks = {key: name for key, (name, _) in NETWORKS.items()}
            network_field = f'<label>Network<select name="network">{options(networks, query.network)}</select></label>'
            field = (f'<input name="wallet" value="{esc(query.wallet)}" maxlength="90" required spellcheck="false" '
                     'autocomplete="off" placeholder="Enter a public receiving address">')
            context = "The selected public explorer receives the address and returns a recent page of activity."
        content = f"""
        <section class="panel search" aria-label="Wallet review settings">
          <nav class="tabs" aria-label="Wallet data source">{"".join(tabs)}</nav>
          <form action="/practical/1" method="get">
            <input type="hidden" name="mode" value="{mode}">{network_field}
            <label class="target-field">Wallet address{field}</label>
            <button class="button" type="submit">Review transactions →</button>
          </form><p class="context">{context}</p>
        </section>
        {self.alert(self.error)}{self._results() if self.review else ""}
        """
        return self.document("Identify suspicious transactions",
                             "Review a wallet address and see the evidence behind each transaction flagged for follow-up.",
                             content, 1)


class InvestigationView(PageView):
    def __init__(self, settings, report=None, error=None):
        self.settings = settings
        self.report = report
        self.error = error

    def render(self):
        title = "Cryptocurrency investigation report"
        if self.error:
            content = (f'{self.alert(self.error)}<p class="back-to-trace">'
                       f'<a href="{esc(trace_link(self.settings))}">Open the flow tracer →</a></p>')
            return self.document(title, "Generate a report from a selected transaction trace.", content, 3)
        report, settings = self.report, self.settings
        trace = report["trace"]
        review = report["wallet_review"]
        focus = trace["transactions"][0]
        trace_url = esc(trace_link(settings))
        report_url = esc(trace_link(settings, path="/investigation.json"))
        wallet = report["wallet"] or "—"
        case = f'{report["case"]} · ' if report["case"] else ""
        trace_view = TraceView(settings, {}, trace)
        input_scope = " · ".join((DIRECTIONS[trace["direction"]], f'{trace["depth"]} hop limit'))
        if trace["selected_output"] is not None:
            input_scope += f' · Focus output #{trace["selected_output"]} for forward tracing'
        summary = report["summary"]
        metrics = [("Transactions traced", summary["transactions"]), ("Spent-output links", summary["links"]),
                   ("Connected addresses", summary["connected_addresses"])]
        if review:
            metrics.append(("Transactions flagged", summary["flagged_transactions"]))
        cards = "".join(f'<article class="stat"><span>{label}</span><strong>{value}</strong></article>'
                        for label, value in metrics)
        observations = WalletReviewView(settings, {}, review).activity_table(links=False, evidence_ids=True) if review else ""
        limits = [COVERAGE[reason] for reason in trace["coverage"]]
        if review:
            limits.extend(review["limitations"])
            if not report["focus_in_wallet_history"]:
                limits.append("The focus transaction was outside the wallet-history sample.")
        if settings.mode == "demo":
            limits.append("Case CF-017 uses fictional addresses and training units.")
        limitations = "".join(f'<li>{esc(note)}</li>' for note in limits)
        citations = "".join(f'<li><a href="{esc(url)}" target="_blank" rel="noreferrer">{esc(label)} ↗</a></li>'
                            for label, url in report["sources"].items())
        references = f'<ul class="source-list">{citations}</ul>' if citations else ""
        verified_tip = (f'<p>Verified training ledger tip <code>{esc(trace["tip"])}</code></p>'
                        if trace.get("tip") else "")
        content = f"""
        <section class="panel report-meta">
          <div class="panel-title"><div><h2>Case summary</h2><p>{esc(case + trace["dataset"])}</p></div>
            <div class="actions">
              <button type="button" class="quiet js-only" data-print-report>Print / Save PDF</button>
              <a class="button" href="{report_url}" data-investigation-export>Download report JSON ↓</a>
            </div>
          </div>
          <dl class="report-facts">
            <div><dt>Reviewed address</dt><dd><code>{esc(wallet)}</code></dd></div>
            <div><dt>Source and network</dt><dd>{esc(trace["provenance"])} · {esc(trace["network"])}</dd></div>
            <div><dt>Focus transaction · {esc(focus["label"])}</dt><dd><code>{esc(trace["target"])}</code></dd></div>
            <div><dt>Trace settings</dt><dd>{esc(input_scope)}</dd></div>
            <div><dt>Generated at</dt><dd>{esc(report["generated_at"].replace("T", " ").replace("+00:00", " UTC"))}</dd></div>
            <div><dt>Coverage</dt><dd>{esc(summary["coverage"])}</dd></div>
          </dl>
          <p class="case-detail">{esc(report["assessment"])}</p>
        </section>
        <section class="stats" aria-label="Investigation summary">{cards}</section>
        {observations}
        {trace_view.records(show_ids=True)}
        {trace_view.connections(printable=True)}
        <section class="panel evidence">
          <div class="panel-title"><h2>Interpretation, limitations, and sources</h2></div>
          <div class="evidence-body">
            <p>{esc(report["interpretation"])}</p>
            <p>When a transaction merges inputs, public records leave the allocation to individual outputs unresolved.</p>
            <ul class="source-list">{limitations}</ul>{verified_tip}{references}
          </div>
        </section>
        <p class="back-to-trace"><a href="{trace_url}">← Return to flow trace</a></p>
        {self.json_data("investigation-data", report)}
        """
        links = {2: trace_link(settings)}
        if settings.wallet:
            links[1] = wallet_link(settings.mode, settings.network, settings.wallet)
        return self.document(title, "A case summary with wallet findings, transfer evidence, and trace limits.",
                             content, 3, links)
