"""Object-oriented HTML views for the ChainLens workspace."""

import json
from collections import deque
from dataclasses import asdict, replace
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlencode

from chains import HISTORIC, NETWORKS
from investigation import FATF_REFERENCE
from interface import Icons, icon

DIRECTIONS = {"both": "Both directions", "backward": "Trace backward", "forward": "Trace forward"}
DATASETS = {"demo": "Training case", "history": "Bitcoin history", "live": "Live networks", "core": "Bitcoin Core"}
COVERAGE = {
    "missing_spend_data": "The provider did not return complete output spending records.",
    "depth_limit": "Additional links fall beyond the selected depth.",
    "transaction_limit": "The trace reached its transaction limit.",
    "missing_data": "Some links are outside the available data from this source.",
    "inconsistent_reference": "Some spend references could not be matched to a transaction input.",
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


def block_link(mode, network, block_hash, page=None):
    query = dict(mode=mode, network=network, hash=block_hash)
    if page is not None:
        query["page"] = page
    return "/block?" + urlencode(query)


def utc_time(value):
    if type(value) is int and 0 <= value <= 4_294_967_295:
        return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return "—"


def block_label(record):
    height = record.get("height")
    return f"Block {height:,}" if height is not None else "Block " + record["hash"][:12] + "…"


class PageView:
    @staticmethod
    def alert(error):
        return f'<div class="alert" role="alert">{esc(error)}</div>' if error else ""

    @staticmethod
    def json_data(element_id, data):
        embedded = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
        return f'<script id="{element_id}" type="application/json">{embedded}</script>'

    @staticmethod
    def source_menu(mode, *, wallet=False):
        path = "/practical/1" if wallet else "/"
        sources = {"demo": "Training case", "live": "Live address"} if wallet else DATASETS
        choices = "".join(f'<a href="{path}?mode={key}">{label}</a>'
                          for key, label in sources.items() if key != mode)
        label = sources[mode] + (" · CF-017" if mode == "demo" else "")
        return f"""<div class="source-picker"><span class="visually-hidden">Data source</span>
          <details><summary aria-label="Data source, {label}" title="Change data source">{icon("folder")}{label}</summary>
            <nav aria-label="Other data sources">{choices}</nav>
          </details>
        </div>"""

    @staticmethod
    def document(title, description, content, practical, links=None, actions="", source=""):
        nav = []
        links = links or {}
        for index, (url, label) in enumerate((
            ("/practical/1", "Wallet review"), ("/", "Flow trace"), ("/practical/3", "Investigation report")
        ), start=1):
            current = ' aria-current="page"' if index == practical else ""
            symbol = ("wallet", "flow", "report")[index - 1]
            nav.append(f'<a href="{esc(links.get(index, url))}"{current} title="Practical {index}">'
                       f'{icon(symbol)}<span class="visually-hidden">{index} </span>{label}</a>')
        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="color-scheme" content="dark light">
  <script>try {{ if (localStorage.getItem("theme") === "light") document.documentElement.dataset.theme = "light" }} catch {{}}</script>
  <title>ChainLens · {esc(title)}</title>
  <link rel="stylesheet" href="/style.css"><script src="/app.js" defer></script>
  <link rel="stylesheet" href="/workspace.css"><script src="/graph.js" defer></script>
  <script src="/analysis.js" defer></script><script src="/workspace.js" defer></script>
</head>
<body class="practical-{practical}">
  <header class="masthead"><div class="masthead-inner">
    <a class="brand" href="/overview" title="Open Bitcoin overview">{Icons.logo}ChainLens</a>
    <nav class="practical-nav" aria-label="Investigation practicals">{"".join(nav)}</nav>
    <div class="utilities">{source}<span class="avatar" aria-hidden="true">MJ</span></div>
  </div></header>
  <main>
    <div class="intro"><div><h1>{esc(title)}</h1><p>{description}</p></div>{actions}</div>
    {content}
  </main>
  <footer class="site-footer"><a href="/overview">Bitcoin explorer</a><a href="/briefing.pptx" download>{icon("slides")} Download briefing slides</a>
    <button class="icon-button js-only" type="button" data-theme-toggle aria-label="Switch color theme"
      title="Switch color theme">{icon("sun")}{icon("moon")}</button></footer>
</body></html>"""


class FlowGraph:
    """Render scalable spend paths and accessible links from the same coordinates."""

    column_width = 158
    row_height = 106

    def __init__(self, settings, report):
        self.settings = settings
        self.report = report
        self.positions = {}
        self.branches = {}
        groups = {}
        ranks = flow_columns(report)
        for node in report["transactions"]:
            groups.setdefault(ranks[node["id"]], []).append(node)
        self.width = max(460, len(groups) * self.column_width)
        self.height = max(240, max(map(len, groups.values())) * self.row_height + 28)
        self.headings = []
        self.individual_blocks = set()
        start = (self.width - (len(groups) - 1) * self.column_width) / 2
        for index, column in enumerate(sorted(groups)):
            group = groups[column]
            x = start + index * self.column_width
            heights = {self.block_name(node) for node in group}
            if len(heights) == 1:
                self.headings.append(f'<span class="block-name" style="left:{x}px">{heights.pop()}</span>')
            else:
                self.individual_blocks.update(node["id"] for node in group)
            for row, node in enumerate(group):
                y = self.height / 2 + 6 + (row - (len(group) - 1) / 2) * self.row_height
                # Keep a lone continuation on its parent's row after a split.
                if len(group) == 1 and len(node["inputs"]) == 1:
                    parent = self.positions.get(node["inputs"][0][0])
                    if parent and x - parent[0] == self.column_width:
                        y = parent[1]
                self.positions[node["id"]] = (x, y)
                self.branches[node["id"]] = node["branch"]

    @staticmethod
    def block_name(node):
        return f'Block {node["block"]:,}' if node["block"] is not None else (
            "Height unknown" if node.get("block_hash") else "Unconfirmed")

    def node(self, node):
        x, y = self.positions[node["id"]]
        block = self.block_name(node)
        label = esc(node["label"])
        focus = node["branch"] == "focus"
        current = ' aria-current="true"' if focus else ""
        url = "#inspector" if focus else esc(trace_link(self.settings, target=node["id"], output=None))
        value = amount(sum(item["units"] for item in node["outputs"]), self.report["asset"])
        symbol = "merge" if len(node["inputs"]) > 1 else "split" if len(node["outputs"]) > 1 else "wallet"
        if node["label"] == "Service deposit":
            symbol = "bank"
        heading = f'<span class="block-name">{block}</span>' if node["id"] in self.individual_blocks else ""
        return (f'<a href="{url}" class="node {node["branch"]}"{current} data-popup="tx-{esc(node["id"])}" '
                f'style="left:{x}px;top:{y}px" title="{label} · {block} · {esc(node["id"])}" '
                f'aria-label="{label}, {block}, outputs {esc(value)}">{heading}'
                f'<strong>{icon("wallet" if focus else symbol)}{label}</strong><small>{esc(value)}</small></a>')

    def paths(self):
        groups = {}
        for edge in self.report["edges"]:
            groups.setdefault((edge["source"], edge["destination"]), []).append(edge)
        paths = []
        for (source, destination), edges in groups.items():
            x1, y1 = self.positions[source]
            x2, y2 = self.positions[destination]
            color = "backward" if self.branches[source] == "backward" else "forward"
            start = x1 + 62
            end = x2 - 65
            mid = (start + end) / 2
            # A single labelled path represents the sum of parallel spends.
            value = amount(sum(item["units"] for item in edges), self.report["asset"])
            count = "1 link" if len(edges) == 1 else f"{len(edges)} links"
            paths.append(f'<g class="{color}"><title>{esc(value)} · {count}</title>'
                         f'<path d="M{start} {y1}C{mid} {y1} {mid} {y2} {end} {y2}" fill="none" '
                         f'stroke="currentColor" stroke-width="2"/>'
                         f'<path d="M{end + 2} {y2}l-10 -5v10Z" fill="currentColor"/></g>')
        return "".join(paths)

    def render(self):
        nodes = "".join(self.node(node) for node in self.report["transactions"])
        return f"""
        <div class="graph-window" tabindex="0" aria-label="Scrollable transaction graph">
          <div class="graph-area">
            <div class="graph-plane" style="width:{self.width}px;height:{self.height}px">
              <svg class="edges" viewBox="0 0 {self.width} {self.height}" aria-hidden="true">{self.paths()}</svg>
              {"".join(self.headings)}{nodes}
            </div>
          </div>
        </div>"""


class TraceView(PageView):
    def __init__(self, settings, transactions, report=None, error=None, *, review=None):
        self.review = review
        self.settings = settings
        self.transactions = transactions
        self.report = report
        self.error = error

    def inspector(self):
        report, settings = self.report, self.settings
        focus = report["transactions"][0]
        total = sum(value["units"] for value in focus["outputs"])
        block = f'{focus["block"]:,}' if focus["block"] is not None else (
            "Height unknown" if focus.get("block_hash") else "Pending")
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
            timestamp = f'<p class="timestamp">Block header time {utc_time(block_time)}</p>'
        block_hash = focus.get("block_hash")
        if block_hash and settings.mode in ("core", "live"):
            url = block_link(settings.mode, settings.network, block_hash)
            timestamp += f'<a class="text-link" href="{esc(url)}">Inspect containing block →</a>'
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
        if settings.mode in ("live", "history"):
            provider = NETWORKS[settings.network][1]
            explorer = (f'<a class="text-link" href="{provider}/tx/{esc(focus["id"])}" '
                        f'target="_blank" rel="noreferrer">Open in public explorer ↗</a>')
        return f"""
        <details class="fold inspector" id="inspector">
          <summary>Focus transaction and outputs <span>{esc(amount(total, report["asset"]))}</span></summary>
          <div class="inspector-body">
            <strong class="focus-name">{esc(focus["label"])}</strong>
            <div class="hash-row"><code>{esc(focus["id"])}</code>
              <button type="button" class="icon-button js-only" aria-label="Copy TXID" title="Copy TXID"
                data-copy="{esc(focus["id"])}">{icon("copy")}{icon("check")}</button>
            </div>
            <dl>{details}</dl>{timestamp}
            <h3>Outputs <span class="count">{len(output_rows)}</span></h3><ul aria-label="Focus outputs">{"".join(output_rows)}</ul>
            {explorer}
          </div>
        </details>"""


    def transaction_table(self):
        """Show a row per spent output, ordered by the spending block."""
        nodes = {node["id"]: node for node in self.report["transactions"]}
        ranks = flow_columns(self.report)

        def order(edge):
            height = nodes[edge["destination"]]["block"]
            return (height is None, height, ranks[edge["destination"]])

        def link(node):
            url = trace_link(self.settings, target=node["id"], output=None)
            return (f'<a href="{esc(url)}" data-popup="tx-{esc(node["id"])}" '
                    f'title="{esc(node["id"])}">{esc(node["label"])}</a>')

        rows = []
        for index, edge in sorted(enumerate(self.report["edges"]), key=lambda pair: order(pair[1])):
            source, destination = nodes[edge["source"]], nodes[edge["destination"]]
            upstream = source["branch"] == "backward"
            direction, color = ("Upstream", "backward") if upstream else ("Downstream", "forward")
            height = destination["block"]
            block = f"{height:,}" if height is not None else FlowGraph.block_name(destination)
            if destination.get("block_hash") and self.settings.mode in ("live", "core"):
                url = block_link(self.settings.mode, self.settings.network, destination["block_hash"])
                block = f'<a href="{esc(url)}">{block}</a>'
            rows.append(f'<tr data-edge="{index}"><td>{link(source)}</td><td>{link(destination)}</td>'
                        f'<td class="{color}">{direction}</td><td>{block}</td>'
                        f'<td class="number">{esc(amount(edge["units"], self.report["asset"]))}</td></tr>')
        empty = '<tr><td colspan="5">No linked spends in this trace.</td></tr>'
        return f"""
        <section class="panel records transaction-table">
          <div class="panel-title"><h2>Transaction details</h2>
            <button class="quiet js-only" data-export="csv" type="button">{icon("download")} Export CSV</button>
          </div>
          <div class="table-scroll"><table>
            <thead><tr><th>From</th><th>To</th><th>Direction</th><th>Block</th><th class="number">Amount</th></tr></thead>
            <tbody>{"".join(rows) or empty}</tbody>
          </table></div>
        </section>"""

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
        return f"""
        <section class="panel records transfer-records">
          <div class="panel-title"><h2>{icon("links")} {heading} <span class="count">{len(rows)}</span></h2>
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
            if self.settings.mode in ("demo", "live") and not printable:
                url = wallet_link(self.settings.mode, self.settings.network, address)
                review = f'<a class="text-link" href="{esc(url)}">Review address →</a>'
            noun = "outpoint" if len(observations) == 1 else "outpoints"
            detail = f'<details><summary>{len(observations)} {noun}</summary><ul>{entries}</ul></details>'
            if printable:
                detail = str(len(observations))
            rows.append(f'<tr><td><code>{esc(address)}</code>{chip}</td><td>{esc(", ".join(roles))}</td>'
                        f'<td>{detail}</td><td>{review}</td></tr>')
        empty = '<tr><td colspan="4">The traced outputs contain no decodable address.</td></tr>'
        missing = len(connections["outputs_without_address"])
        note = f'<p>{missing} observed output(s) had no address in the source.</p>' if missing else ""
        return f"""
        <section class="panel records connections">
          <div class="panel-title"><div><h2>{icon("wallet")} Connected addresses <span class="count">{len(rows)}</span></h2>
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
        status = "partial" if report["truncated"] else "complete"
        metrics = (
            ("upstream", "Upstream", upstream if settings.direction != "forward" else "—"),
            ("downstream", "Downstream", downstream if settings.direction != "backward" else "—"),
            ("links", "Output links", len(report["edges"])),
            (status, "Trace coverage", status.capitalize()),
        )
        cards = "".join(f'<div class="panel metric {symbol}"><span>{icon(symbol)}</span>'
                        f'<div>{label}<strong>{value}</strong></div></div>'
                        for symbol, label, value in metrics)
        coverage = " ".join(COVERAGE[reason] for reason in report["coverage"])
        if not coverage:
            coverage = "All available links in this trace were followed."
        if settings.mode == "history":
            coverage = "Curated offline snapshot. " + coverage
        node_status = ""
        if status := report.get("node_status"):
            parts = []
            if status["height"] is not None:
                parts.append(f'Node height {status["height"]:,}.')
            if status["initial_block_download"]:
                parts.append("The node is still synchronizing.")
            if not status["txindex_ready"]:
                parts.append("Historical TXID lookups require a synced transaction index.")
            if not status["spender_index_ready"]:
                parts.append("Confirmed forward spends require a synced output-spender index.")
            node_status = f'<p>{esc(" ".join(parts))}</p>' if parts else ""
        block_history = self.blocks()
        filter_text = ""
        if report["selected_output"] is not None:
            clear = esc(trace_link(settings, output=None))
            filter_text = f'<span>Forward branch from output #{report["selected_output"]} · <a href="{clear}">Clear filter</a></span>'
        tip = (f'<details><summary>Verified training ledger tip</summary><code>{report["tip"]}</code></details>'
               if report.get("tip") else "")
        citations = " ".join(f'<a href="{esc(href)}" target="_blank" rel="noreferrer">{esc(label)} ↗</a>'
                             for label, href in report.get("sources", {}).items())
        embedded = self.json_data("report-data", report)
        trace_url = esc(trace_link(settings, path="/report"))
        address_count = len(report["connections"]["addresses"])
        return f"""
        <div class="active-filter">{filter_text}</div>
        <section class="metrics" aria-label="Trace summary">{cards}</section>
        <div class="visuals">
          <section class="panel flow" aria-label="Transaction flow">
            <div class="panel-title">
              <h2>Transaction flow</h2>
              <div class="legend"><span class="key backward">Upstream</span>
                <span class="key focus">Focus</span><span class="key forward">Downstream</span></div>
              <div class="zoom js-only" aria-label="Graph zoom">
                <button type="button" data-zoom="out" aria-label="Zoom out">−</button>
                <button type="button" data-zoom="in" aria-label="Zoom in">+</button>
                <button type="button" data-zoom="fit" aria-label="Fit graph" title="Fit graph">{icon("fit")}</button>
                <button type="button" data-expand title="Expand graph" aria-label="Expand graph">
                  {icon("expand")}{icon("close")}</button>
              </div>
            </div>
            {FlowGraph(settings, report).render()}
            <output class="visually-hidden" aria-label="Zoom level">100%</output>
          </section>
        </div>
        {self.transaction_table()}
        {block_history}
        <div class="details-list">
          {self.inspector()}
          <details class="fold" id="connected-addresses">
            <summary>Connected addresses <span>{address_count}</span></summary>
            {self.connections()}
          </details>
          <details class="fold">
            <summary>Transfer records <span>{len(report["edges"])}</span></summary>
            {self.records()}
          </details>
          <details class="fold" id="evidence">
            <summary>Sources and trace limits</summary>
            <div class="evidence-body">
              <p>{esc(report["provenance"])} · {esc(coverage)}</p>
              {node_status}
              <p>{esc(report["interpretation"])}</p>
              <p class="timestamp">Report generated <time datetime="{esc(report['generated_at'])}">{esc(report['generated_at'].replace('T', ' ').replace('+00:00', ' UTC'))}</time></p>
              {tip}
              <div class="sources">{citations}</div>
              <a class="text-link" href="{trace_url}" data-export="json">Export JSON ↓</a>
            </div>
          </details>
        </div>
        {embedded}"""

    def blocks(self):
        block_trace = self.report.get("block_trace")
        if not block_trace:
            return ""
        return BlockTimeline(self.settings, block_trace, self.report["target"]).render()

    def render(self):
        settings, transactions, report, error = self.settings, self.transactions, self.report, self.error
        mode = settings.mode
        selected = settings.target
        network = settings.network
        network_field = ""
        if mode in ("live", "core"):
            target_field = (f'<input name="target" value="{esc(selected)}" pattern="[a-fA-F0-9]{{64}}" '
                            'maxlength="64" required spellcheck="false" autocomplete="off" '
                            'placeholder="Paste a 64-character transaction ID">')
            if mode == "live":
                networks = {key: f"{name} ({key.upper()})" for key, (name, _) in NETWORKS.items()}
                network_field = f'<label>Network<select name="network">{options(networks, network)}</select></label>'
                context = "Lookups use Blockstream for Bitcoin or LitecoinSpace for Litecoin."
            else:
                context = "Uses your local Bitcoin Core node."
            example = trace_link(settings, network="btc", target=HISTORIC, output=None, wallet=None)
            context += f' <a href="{esc(example)}">Try the block 170 TXID →</a>'
        else:
            target_field = f'<select name="target">{options(transactions, selected)}</select>'
            context = "" if mode == "demo" else "Bitcoin mainnet · four curated transactions available offline"
        depths = {depth: f'{depth} {"hop" if depth == 1 else "hops"}' for depth in range(1, 33)}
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
        wallet = settings.wallet or (self.review["address"] if self.review else None)
        content = f"""
        <section class="panel search trace-search" aria-label="Trace settings">
          <form method="get">
            <input type="hidden" name="mode" value="{mode}">
            {wallet_field}
            {network_field}
            <label class="target-field">{"Transaction ID" if mode in ("live", "core") else "Focus transaction"}{target_field}</label>
            <label>Direction<select name="direction">{options(DIRECTIONS, settings.direction)}</select></label>
            <label>Depth<select name="depth">{options(depths, settings.depth)}</select></label>
            {output_field}
            <button class="button" type="submit">{icon("scan")} Run trace</button>
          </form>
          <p class="context">{context}</p>
        </section>
        {alert}{body}
    """
        network_name = NETWORKS[network][0]
        currency = "₿" if network == "btc" else "Ł"
        description = f'<span class="coin {network}">{currency}</span> {esc(network_name)}'
        links = {}
        if wallet:
            links[1] = wallet_link(mode, network, wallet)
            popup = ' data-popup="wallet-dialog" aria-haspopup="dialog"' if self.review else ""
            description += (f' <span>·</span> Wallet <a class="wallet-name" href="{esc(links[1])}"{popup}>'
                            f'{esc(wallet)}</a>')
        if self.review:
            content += self.wallet_dialog()
        actions = ""
        if report:
            links[3] = trace_link(settings, path="/practical/3")
            export = trace_link(settings, path="/investigation.json")
            actions = (f'<a class="quiet export-report" href="{esc(export)}" data-popup="report-dialog" '
                       f'aria-haspopup="dialog">{icon("download")} Export report</a>')
            content += self.trace_dialogs(network_name, wallet, export)
        return self.document("Flow trace", description, content, 2, links, actions, self.source_menu(mode))

    @staticmethod
    def popup(identifier, title, subtitle, rows, action, href):
        entries = "".join(f'<div><dt>{esc(label)}</dt><dd>{esc(value)}</dd></div>' for label, value in rows)
        return f"""
        <dialog class="summary-dialog" id="{esc(identifier)}" aria-labelledby="{esc(identifier)}-heading">
          <div class="dialog-title"><h2 id="{esc(identifier)}-heading">{esc(title)}</h2>
            <button type="button" aria-label="Close" data-dismiss>{icon("close")}</button></div>
          <p>{esc(subtitle)}</p>
          <dl>{entries}</dl>
          <a class="button" href="{esc(href)}">{esc(action)}</a>
        </dialog>"""

    def trace_dialogs(self, network, wallet, export):
        report, settings = self.report, self.settings
        nodes = {node["id"]: node for node in report["transactions"]}
        links = {txid: [] for txid in nodes}
        for edge in report["edges"]:
            source, destination = edge["source"], edge["destination"]
            value = amount(edge["units"], report["asset"])
            links[source].append(("To " + nodes[destination]["label"], value))
            links[destination].append(("From " + nodes[source]["label"], value))

        source_name = DATASETS[settings.mode]
        if report.get("case"):
            source_name += " " + report["case"]
        dialogs = []
        for txid, node in nodes.items():
            total = sum(output["units"] for output in node["outputs"])
            rows = [("Transaction value", amount(total, report["asset"])), *links[txid]]
            url = trace_link(settings, target=txid, output=None)
            subtitle = f"{network} · {source_name} · {FlowGraph.block_name(node)}"
            dialogs.append(self.popup("tx-" + txid, node["label"], subtitle, rows, "Trace from here", url))

        subtitle = f"{report.get('case') or source_name} · {network}"
        if wallet:
            subtitle += " · Wallet " + wallet
        if settings.mode == "demo":
            subtitle += "\nFictional training data. Coverage applies to the selected direction within this ledger."
        rows = [("Focus", nodes[settings.target]["label"]), ("Direction", DIRECTIONS[settings.direction]),
                ("Depth", f'{settings.depth} {"hop" if settings.depth == 1 else "hops"}'),
                ("Transactions", len(nodes)), ("Output links", len(report["edges"])),
                ("Coverage", "Partial" if report["truncated"] else "Complete")]
        if settings.output is not None:
            rows.insert(3, ("Forward output", f"#{settings.output}"))
        dialogs.append(self.popup("report-dialog", "Investigation report", subtitle, rows, "Download report", export))
        return "".join(dialogs)

    def wallet_dialog(self):
        review = self.review
        address = review["address"]
        rows = []
        net = 0
        txs = {tx["id"]: tx for tx in self.report["transactions"]}
        destinations = {(e["source"], e["output"]): txs[e["destination"]]["label"]
                        for e in self.report["edges"]}
        for item in reversed(review["transactions"]):
            tx = txs.get(item["txid"])
            net += item["received_units"] - item["spent_units"]
            if item["received_units"]:
                rows.append(("From " + item["label"], item["received_units"]))
            if item["spent_units"]:
                # Split a spend only if this address funded the whole transaction.
                if tx and len(tx["inputs"]) == len(item["spent_outputs"]) and not tx["fee"]:
                    for index, output in enumerate(tx["outputs"]):
                        target = destinations.get((tx["id"], index), output["address"])
                        rows.append(("To " + target, output["units"]))
                else:
                    rows.append(("Spent in " + item["label"], item["spent_units"]))
        rows.append(("Net movement", net))
        rows = [(label, amount(value, review["asset"])) for label, value in rows]
        transaction = review["transactions"][0]
        url = trace_link(self.settings, target=transaction["txid"], direction="both", output=None, wallet=address)
        return self.popup("wallet-dialog", f"Wallet {address}",
                          f'Bitcoin · Fictional training ledger {self.report["case"]}', rows,
                          "Trace " + transaction["label"].lower(), url)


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
          <div class="panel-title"><div><h2>{icon("wallet")} Wallet transactions</h2><p>{esc(review["scope"])}</p></div></div>
          <div class="table-scroll"><table>
            <thead><tr><th>Transaction</th><th class="number">Wallet outputs</th><th class="number">Wallet inputs</th>
            <th>Review indicators</th><th><span class="visually-hidden">Action</span></th></tr></thead>
            <tbody>{"".join(rows) or empty}</tbody>
          </table></div>
        </section>"""

    def _results(self):
        review = self.review
        rules = "".join(f'<li><strong>{esc(rule["label"])}</strong><span>{esc(rule["description"])}</span></li>'
                        for rule in review["rules"])
        limitations = "".join(f'<p>{esc(limit)}</p>' for limit in review["limitations"])
        return f"""
        <p class="result-line"><strong>{review["flagged_transactions"]} of {len(review["transactions"])} flagged</strong>
          · {review["indicators"]} indicators matched</p>
        {self.activity_table()}
        <details class="fold rules">
          <summary>How transactions were flagged</summary>
          <div class="evidence-body">
            <ul class="rule-list finding-list">{rules}</ul>
            <p>{esc(review["interpretation"])}</p>{limitations}
            <div class="sources"><a href="{FATF_REFERENCE}" target="_blank" rel="noreferrer">FATF background ↗</a></div>
          </div>
        </details>"""

    def render(self):
        query = self.query
        mode = query.mode
        network_field = ""
        if mode == "demo":
            field = f'<select name="wallet">{options(self.wallets, query.wallet)}</select>'
            context = "Case CF-017 uses fictional addresses."
        else:
            networks = {key: name for key, (name, _) in NETWORKS.items()}
            network_field = f'<label>Network<select name="network">{options(networks, query.network)}</select></label>'
            field = (f'<input name="wallet" value="{esc(query.wallet)}" maxlength="90" required spellcheck="false" '
                     'autocomplete="off" placeholder="Enter a public receiving address">')
            context = "The selected public explorer receives the address and returns a recent page of activity."
        content = f"""
        <section class="search" aria-label="Wallet review settings">
          <form action="/practical/1" method="get">
            <input type="hidden" name="mode" value="{mode}">
            {network_field}
            <label class="target-field">Wallet address{field}</label>
            <button class="button" type="submit">{icon("search")} Review transactions</button>
          </form><p class="context">{context}</p>
        </section>
        {self.alert(self.error)}{self._results() if self.review else ""}
        """
        return self.document("Wallet review", "", content, 1, source=self.source_menu(mode, wallet=True))


class InvestigationView(PageView):
    def __init__(self, settings, report=None, error=None):
        self.settings = settings
        self.report = report
        self.error = error

    def render(self):
        title = "Investigation report"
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
        totals = " · ".join(f"{value} {label.lower()}" for label, value in metrics)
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
          <div class="panel-title"><div><h2>{icon("demo")} Case summary</h2><p>{esc(case + trace["dataset"])}</p></div>
            <div class="actions">
              <button type="button" class="quiet js-only" data-print-report>{icon("print")} Print / Save PDF</button>
              <a class="button" href="{report_url}" data-investigation-export>{icon("download")} Download report JSON</a>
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
          <p class="result-line">{esc(totals)}</p>
        </section>
        {observations}
        {trace_view.blocks()}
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
        return self.document(title, "", content, 3, links, source=self.source_menu(settings.mode))


class BlockView(PageView):
    page_size = 50

    def __init__(self, mode, network, record=None, *, page=1, error=None):
        self.mode = mode
        self.network = network
        self.record = record
        self.page = page
        self.error = error

    @staticmethod
    def fields(record, mode, network):
        facts = (
            ("Height", record.get("height")), ("Header time", utc_time(record.get("time"))),
            ("Median time", utc_time(record.get("median_time"))), ("Confirmations", record.get("confirmations")),
            ("Transactions in block", record.get("transaction_count")), ("Size (bytes)", record.get("size")),
            ("Stripped size (bytes)", record.get("stripped_size")), ("Weight (WU)", record.get("weight")),
            ("Version", record.get("version_hex") or record.get("version")), ("Difficulty", record.get("difficulty")),
            ("Bits", record.get("bits")), ("Nonce", record.get("nonce")),
        )
        cells = [f"<div><dt>{name}</dt><dd>{esc(f'{value:,}' if type(value) is int else value)}</dd></div>"
                 for name, value in facts if value is not None and value != "—"]
        on_chain = record.get("in_best_chain")
        if type(on_chain) is bool:
            state = "Active chain" if on_chain else "Outside the active chain"
            cells.append(f"<div><dt>Chain status</dt><dd>{state}</dd></div>")
        hashes = []
        for name, key in (("Block hash", "hash"), ("Previous block", "previous_hash"),
                          ("Next block", "next_hash"), ("Merkle root", "merkle_root"), ("Chainwork", "chainwork")):
            value = record.get(key)
            if not value:
                continue
            body = f'<code>{esc(value)}</code>'
            if key in ("previous_hash", "next_hash"):
                body = f'<a href="{esc(block_link(mode, network, value))}">{body}</a>'
            hashes.append(f"<div><dt>{name}</dt><dd>{body}</dd></div>")
        return f'<dl class="block-facts">{"".join(cells)}</dl><dl class="block-hashes">{"".join(hashes)}</dl>'

    def _transactions(self):
        ids = self.record.get("transaction_ids")
        if ids is None:
            return ""
        pages = max(1, (len(ids) + self.page_size - 1) // self.page_size)
        current = min(self.page, pages)
        start = (current - 1) * self.page_size
        end = start + self.page_size
        rows = []
        for index, txid in enumerate(ids[start:end], start):
            url = "/?" + urlencode(dict(mode=self.mode, network=self.network, target=txid))
            rows.append(f'<tr><td>{index:,}</td><td><a href="{esc(url)}"><code>{esc(txid)}</code></a></td></tr>')
        links = []
        for page, label in ((current - 1, "← Previous page"), (current + 1, "Next page →")):
            if 1 <= page <= pages:
                url = block_link(self.mode, self.network, self.record["hash"], page)
                links.append(f'<a class="text-link" href="{esc(url)}">{label}</a>')
        return f"""
        <section class="panel records block-transactions">
          <div class="panel-title"><div><h2>Transactions in this block</h2>
            <p>{len(ids):,} transaction {"ID" if len(ids) == 1 else "IDs"} · Page {current} of {pages}</p></div></div>
          <div class="table-scroll"><table>
            <thead><tr><th>Index</th><th>Transaction ID</th></tr></thead><tbody>{"".join(rows)}</tbody>
          </table></div>
          <nav class="block-paging" aria-label="Transaction pages">{"".join(links)}</nav>
        </section>"""

    def render(self):
        source = "Local Bitcoin Core node" if self.mode == "core" else NETWORKS.get(self.network, ("Live source", ""))[0]
        if self.error:
            return self.document("Block details", esc(source), self.alert(self.error), 2)
        record = self.record
        warning = self.alert(record.get("detail_warning"))
        coinbase = ""
        if record.get("coinbase"):
            details = esc(json.dumps(record["coinbase"], indent=2))
            coinbase = f'<details class="block-expansion"><summary>Coinbase metadata</summary><pre>{details}</pre></details>'
        content = f"""
        <section class="panel">
          <div class="panel-title"><h2>{icon("box")} Block details</h2></div>
          <div class="block-fields">{self.fields(record, self.mode, self.network)}{coinbase}</div>
        </section>
        {warning}
        {self._transactions()}
        """
        return self.document(block_label(record), esc(source), content, 2,
                             {2: "/?" + urlencode(dict(mode=self.mode, network=self.network))})


class BlockTimeline:
    def __init__(self, settings, block_trace, target):
        self.settings = settings
        self.trace = block_trace
        self.target = target

    def _link(self, record):
        url = block_link(self.settings.mode, self.settings.network, record["hash"])
        return f'<a href="{esc(url)}">{esc(block_label(record))}</a>'

    def render(self):
        records = self.trace["records"]
        rows = []
        focus = None
        for record in records:
            is_focus = self.target in record["traced_transactions"]
            if is_focus:
                focus = record
            badge = ' <span class="spend spent">Focus</span>' if is_focus else ""
            status = ' <span class="spend">Metadata unavailable</span>' if record.get("metadata_unavailable") else ""
            rows.append(f'<tr><td>{self._link(record)}{badge}{status}</td>'
                        f'<td>{utc_time(record.get("time"))}</td>'
                        f'<td class="number">{len(record["traced_transactions"])}</td>'
                        f'<td><code>{esc(record["hash"])}</code></td></tr>')
        empty = '<tr><td colspan="4">No block hash is available for this selection.</td></tr>'
        nodes = {record["hash"]: record for record in records}
        pairs = []
        for link in self.trace["spend_links"]:
            source, destination = nodes[link["source"]], nodes[link["destination"]]
            same_block = " · Same block" if source is destination else ""
            pairs.append(f'<li>{self._link(source)} → {self._link(destination)}'
                         f' <span class="minor">{link["count"]} spent-output link(s){same_block}</span></li>')
        spends = (f'<details class="block-expansion"><summary>Block-to-block spends ({len(pairs)})</summary>'
                  f'<ul class="block-pairs">{"".join(pairs)}</ul></details>') if pairs else ""
        focus_details = ""
        if focus:
            header = BlockView.fields(focus, self.settings.mode, self.settings.network)
            focus_url = esc(block_link(self.settings.mode, self.settings.network, focus["hash"]))
            focus_details = (f'<details class="block-expansion"><summary>Containing block · {esc(block_label(focus))}</summary>'
                             f'{header}<a class="text-link" href="{focus_url}">See full block and transaction list →</a></details>')
        unconfirmed = len(self.trace["transactions_without_block"])
        note = f'<p>{unconfirmed} traced transaction(s) have no block hash in the source.</p>' if unconfirmed else ""
        return f"""
        <section class="panel records" id="traced-blocks">
          <div class="panel-title"><div><h2>{icon("box")} Blocks in this trace</h2>
            <p>One row per block containing a transaction reached by the selected trace.</p></div></div>
          <div class="table-scroll"><table>
            <thead><tr><th>Block</th><th>Header time (UTC)</th><th class="number">Traced TXs</th><th>Block hash</th></tr></thead>
            <tbody>{"".join(rows) or empty}</tbody>
          </table></div>
          <div class="block-fields">{note}{focus_details}{spends}</div>
        </section>"""
