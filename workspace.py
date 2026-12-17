"""Shared navigation and investigation workspace for the existing HTTP application."""
from urllib.parse import urlencode
import os

from chains import HISTORIC
from interface import icon
from presentation import PageView, esc
from runtime import Configuration

PAGES = {
    "/overview": ("Overview", "box"), "/network": ("Live Blockchain", "live"),
    "/transactions": ("Transaction Explorer", "search"), "/blocks": ("Block Explorer", "links"),
    "/address": ("Wallet Analysis", "wallet"), "/merkle": ("Merkle Verification", "complete"),
    "/contract": ("Smart Contract Analysis", "scan"), "/funds": ("Fund Backtracing", "flow"),
    "/flow": ("Bitcoin Flow Trace", "flow"), "/vault": ("Evidence Vault", "folder"),
    "/reports": ("Investigation Reports", "report"),
    "/attribution": ("Sender & Receiver Intelligence", "wallet"),
    "/settings": ("Settings", "fit")
}


class WorkspaceView(PageView):
    def __init__(self, path, params):
        self.path = path
        self.params = params
        self.mode = params.get("mode", "core" if Configuration.local_only else "live")

    def render(self):
        mode, path = self.mode, self.path
        if mode == "demo":
            return self.document("Offline training", "Synthetic ledger · CF-017",
                                 '<a class="button" href="/">Open training case</a>', 2)
        if mode not in ("core", "live"):
            raise ValueError("Invalid provider.")
        title = PAGES[path][0]
        nav = []
        for route, (label, symbol) in PAGES.items():
            query = dict(mode=mode)
            if route in ("/flow", "/reports", "/transactions") and path in ("/flow", "/reports", "/transactions"):
                query.update({k:v for k,v in self.params.items() if k in ("q","target","depth","direction","output")})
            if route in ("/contract","/funds") and path in ("/contract","/funds"):
                query.update({k:v for k,v in self.params.items() if k in ("q","evm")})
            if route=="/merkle" and path in ("/transactions","/flow","/reports"):
                query["q"]=self.params.get("q","")
            current = ' aria-current="page"' if route == path else ""
            nav.append(f'<a href="{route}?{esc(urlencode(query))}"{current}>{icon(symbol)}{label}</a>')
        providers = {"live": "Live Bitcoin Mainnet · Blockstream", "core": "Local Bitcoin Core",
                     "demo": "Offline Training Mode"}
        choices = "".join(f'<option value="{k}"{" selected" if mode==k else ""}>{v}</option>'
                          for k,v in providers.items() if k!="live" or mode=="live" or not Configuration.local_only)
        source = f'<select id="provider" aria-label="Data provider">{choices}</select>'
        note = ("Public API · Blockstream receives requested addresses and IDs." if mode=="live" else
                "Local RPC only · Bitcoin mainnet")
        settings = f"""<section class="panel pad"><h2>Privacy and storage</h2>
        <p>Public providers can observe searches and your IP address. Local-only mode blocks public provider requests.
        Set the environment variables below in PyCharm and restart ChainLens to change these limits.</p>
        <pre>CHAINLENS_LOCAL_ONLY={int(Configuration.local_only)}
CHAINLENS_EVIDENCE={int(Configuration.evidence)}
CHAINLENS_CACHE_MB={Configuration.cache_mb}
CHAINLENS_EVIDENCE_MB={Configuration.evidence_mb}
CHAINLENS_REQUESTS={Configuration.budget}</pre>
        <p>SQLite files are in .chainlens. Saved responses can contain sensitive search data.
        Use only public blockchain identifiers. Never enter secrets.</p>
        <button class="quiet" id="forget">Clear recent searches and report fields</button></section>"""
        tracing = path in ("/flow", "/reports","/funds")
        params = self.params
        value = esc(params.get("q", params.get("target", ""))[:100])
        controls = f"""<label>Direction<select id="direction"><option value="both">Both directions</option>
        <option value="backward">Upstream</option><option value="forward">Downstream</option></select></label>
        <label>Depth<input id="depth" type="number" min="1" max="32" value="3"></label>
        <label>Nodes<input id="limit" type="number" min="1" max="250" value="100"></label>
        <label>Requests<input id="budget" type="number" min="1" max="{Configuration.budget}" value="{Configuration.budget}"></label>"""
        search = f"""<section class="panel pad"><form id="lookup">
        <label class="query">{'Focus transaction' if tracing else 'Search Bitcoin mainnet'}
        <input id="query" autocomplete="off" list="recent" maxlength="100" required value="{value}"
        placeholder="{'Transaction ID' if tracing else 'Transaction ID, address, block hash or height'}"><datalist id="recent"></datalist></label>
        {controls if tracing else ''}
        <button class="button" type="submit">{icon("scan" if tracing else "search")}{'Run trace' if tracing else 'Investigate'}</button>
        </form><div class="inline hint"><a href="{path if tracing else '/transactions'}?mode={mode}&amp;q={HISTORIC}">Try the block 170 transaction</a>
        <a href="/?mode={mode}">Classic flow dashboard</a>
        {'<a href="/practical/1?mode=live">Review address indicators</a>' if mode=='live' else ''}</div></section>"""
        if path=="/merkle":
            search = (search.replace("Search Bitcoin mainnet","Bitcoin transaction ID")
                      .replace("Transaction ID, address, block hash or height","64-character TXID")
                      .replace("Investigate","Verify inclusion").replace("/transactions?","/merkle?"))
        if path in ("/contract","/funds"):
            selected = params.get("evm") or ("geth" if Configuration.local_only else
                       "rpc" if os.getenv("CHAINLENS_ETH_RPC") else
                       "alchemy" if os.getenv("CHAINLENS_ALCHEMY_KEY") else
                       "infura" if os.getenv("CHAINLENS_INFURA_KEY") else "rpc")
            providers = {"rpc":"Ethereum RPC","geth":"Local Geth","alchemy":"Alchemy","infura":"Infura"}
            choices = "".join(f'<option value="{k}"{" selected" if k==selected else ""}>{v}</option>'
                              for k,v in providers.items() if k in ("geth","rpc") or not Configuration.local_only)
            source = f'<select id="provider" aria-label="Ethereum provider">{choices}</select>'
            note = "Ethereum mainnet · Read-only · Providers may observe searches"
            fields = """<label>Storage slots (optional)<input id="slots" placeholder="0x0,0x1"></label>"""
            if tracing:
                fields = controls+"""<label>Time budget (s)<input id="seconds" type="number" value="90" min="1" max="180"></label>
                <label>Index page<input type="number" min="1" id="page" value="1"></label>
                <label>From UTC<input type="datetime-local" id="since"></label><label>To UTC<input type="datetime-local" id="until"></label>
                <label>Asset<input id="asset" placeholder="ETH, ERC-20 or contract"></label>
                <label>Minimum<input id="minimum" inputmode="decimal"></label><label>Maximum<input id="maximum" inputmode="decimal"></label>"""
            search = f"""<section class="panel pad"><form id="lookup">
              <label class="query">Ethereum transaction or address<input id="query" required autocomplete="off" maxlength="66"
               placeholder="0x…" value="{value}"><datalist id="recent"></datalist></label>{fields}
              <button class="button" type="submit">{icon("scan")}Investigate</button></form>
              <div class="inline hint"><a href="/flow?mode={mode}">Bitcoin UTXO trace</a>
              <span>Address history and verified source metadata require Etherscan V2.</span></div></section>"""
        if path=="/vault":
            note = "Local audit and response integrity · No blockchain requests"
            search = '<form id="lookup" hidden><input id="query"><datalist id="recent"></datalist></form>'
            source = '<span id="provider">Local SQLite</span>'
        if path=="/attribution":
            note = "Address scoped attribution · public aliases are not legal identities"
            source = '<span id="provider">Bitcoin / Ethereum mainnet</span>'
            search = f'''<section class="panel pad"><form id="identity-search">
              <label>Network<select id="identity-network"><option value="bitcoin">Bitcoin</option>
              <option value="ethereum">Ethereum</option></select></label>
              <label>Provider<select id="identity-provider"><option value="live">Blockstream / configured Ethereum RPC</option>
              <option value="core">Local Bitcoin Core / Geth</option></select></label>
              <label class="query">Transaction ID<input id="identity-query" maxlength="66" required
              autocomplete="off" value="{value}" placeholder="64-character transaction ID"></label>
              <label><input type="checkbox" id="identity-external"> Enable external identity lookups (ENS, Sourcify, licensed labels)</label>
              <label>Case ID (optional)<input id="identity-case" maxlength="64" autocomplete="off"></label>
              <label>Case reader or admin token (optional)<input id="identity-case-token" type="password" autocomplete="off"></label>
              <button class="button">Resolve Identity</button></form>
              <input id="identity-file" type="file" accept=".csv,.json" hidden>
              <p>External providers can observe queried addresses. Your lookup preference is saved locally after you enable it.
              Case tokens stay in this page's memory and are required to view authorized records.</p></section>'''
        if path=="/reports":
            search += f"""<div class="inline"><a href="/merkle?mode={mode}">Bitcoin verification report</a>
            <a href="/contract?mode={mode}">Ethereum analysis report</a>
            <a href="/funds?mode={mode}">Fund backtracing report</a></div>"""
        content = f"""<div id="work" data-mode="{mode}" data-path="{path}">
        {settings if path=='/settings' else search}
        <div class="inline" id="progress" hidden><span class="spin"></span><span id="operation">Retrieving data…</span>
        <button class="quiet" id="pause">Pause</button><button class="quiet" id="cancel">Cancel</button></div>
        <p id="notice" role="status"></p><div id="results"></div><div id="network"></div></div>"""
        html = self.document(title, note, content, 0, source=source)
        if path=="/attribution":
            html = html.replace("</body>",'<script src="/attribution.js" defer></script></body>')
        a = html.index('<nav class="practical-nav"')
        b = html.index('</nav>', a)+6
        return (html[:a]+html[b:]).replace('<main>', '<main><nav class="worknav">'+''.join(nav)+'</nav>', 1)
