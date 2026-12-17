# ChainLens

ChainLens is a read-only Bitcoin and Ethereum investigation dashboard for Python 3.10+. The live workspace opens on the Bitcoin mainnet overview. The existing fictional exercises, Bitcoin history snapshot and Litecoin explorer remain available through the classic dashboard. The image below shows the offline exercise.

## Sender and receiver intelligence

Open [Sender & Receiver Intelligence](http://127.0.0.1:8765/attribution) and enter a Bitcoin or Ethereum mainnet transaction ID. Bitcoin inputs retain their previous outpoints and values; outputs show values and observed spend status. All output change classifications remain undetermined. Ethereum shows the initiator, contract interaction, contract creation when applicable, token transfer participants, and any execution transfers supported by the RPC. Token amounts remain raw when decimals cannot be read.

The page displays address specific evidence. Built in contract labels use exact USDC and Uniswap addresses published by [Circle](https://developers.circle.com/stablecoins/usdc-contract-addresses) and [Uniswap](https://developers.uniswap.org/docs/protocols/v3/deployments/v3-ethereum-deployments). These labels identify contracts, not customers or legal owners. ENS queries are opt in; reverse names are shown as verified only when forward resolution returns the same address. ENS names are public aliases. Identity unavailable from current evidence is the default for unknown addresses.

The upgraded attribution lookup also uses [Sourcify v2 verified contract metadata](https://docs.sourcify.dev/docs/api/) when external identity lookups are enabled. Its contract name describes verified source, not a person or organization. A historical Binance wallet label comes from [Binance's November 2022 address disclosure](https://www.binance.com/en-NG/blog/community/2895840147147652626); current control is not established by that snapshot. Optional [Bitquery address labels](https://docs.bitquery.io/docs/labels/crypto-wallet-address-lookup/) require `CHAINLENS_BITQUERY_TOKEN` and a [plan with the needed dataset](https://bitquery.io/pricing). Those labels are shown as provider assertions requiring analyst confirmation. No Etherscan public name tag API is assumed. The diagnostics panel reports disabled ENS, missing credentials, missing ENS records, verified mappings, mismatches, timeouts and rate limits separately. A checked external lookup preference is saved in the browser after investigator consent.

For transaction `0xc97ee34edda714bdfcf16e9cc05073938689052cc4bcd0b3fd58a49c3b63e31f`, the initiator is `0x690c3eebf6ee237f00fc96f9766282f096c191cc`. The transaction calls `0xce43851485f437005ef3c1821e250c4d3c53b946`, which emits two USDC transfers to `0x5754979019b154ae82257e07db35aff3a3f7c0de` and `0x070894991dfa06b81adee805f0e1b44cf1ab71e9`. Live ENS checks found no reverse primary name for these four addresses. Sourcify verifies the interacting address as `ERC1967Proxy`; Circle documents the USDC token contract. None of those facts establishes a personal identity for the initiator or token recipients.

The redacted report can be exported as JSON or CSV, or printed to PDF from the browser. JSON includes a SHA-256 checksum of its canonical content excluding the checksum field. CSV is a table of address evidence. The page shows UTC and India time. Screenshot: [Bitcoin multi-output example](docs/attribution-bitcoin-live.png).

Case identities are kept in `.chainlens/attribution.sqlite3`, separate from public labels. Set `CHAINLENS_CASE_KEY` to a Fernet key, and `CHAINLENS_CASE_ADMIN_TOKEN` and `CHAINLENS_CASE_READER_TOKEN` to separate random secrets. The dashboard's Add Authorized Label action asks for the admin token and sends it only to the loopback server. CSV or JSON case import is available through `POST /api/case-identities` with `X-ChainLens: local`, `X-Case-Token: <admin token>` and a list of records. `GET /api/case-identities?case_id=...` requires the reader token in the same header and returns redacted records. An authorized attribution request can pass `case_id`, a reader token, and `redacted=0` to include full case records in the report. Case data is encrypted before storage, with duplicate detection, correction links and access audit entries. Protect the key and SQLite file; losing the key makes records unreadable. Case role tokens are local configuration credentials, not a multiuser login system.

Ethereum RPC is required for Ethereum transaction analysis and ENS. Configure `CHAINLENS_ETH_RPC` or an existing Alchemy, Infura or local Geth option. The optional `CHAINLENS_ETHERSCAN_KEY` supports existing contract source and indexed history features, but this attribution module does not use an undocumented Etherscan address label endpoint. The app does not claim exchange names without an exact documented match. Public provider queries can reveal investigated addresses; leave ENS unchecked or use `CHAINLENS_LOCAL_ONLY=1` with local nodes when needed.

![ChainLens flow trace for fictional training case CF-017](docs/flow-trace.png)

## Run the project

Use Python 3.10 or later. Download or clone the project, then open a terminal in the folder containing `app.py`. The Bitcoin modules use the standard library. Install the requirements for full Ethereum ABI and state proof functionality.

On macOS or Linux, run:

```bash
python3 app.py
```

On Windows, run:

```powershell
py app.py
```

For a portable virtual environment, use the commands below. The original `requirement.txt` delegates to `requirements.txt`, which includes Web3.py, trie and RLP. Use a supported Python environment with package index access.

On macOS or Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

On Windows:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

In PyCharm, open the project folder, select a Python 3.10+ interpreter, and run `app.py`. The app opens at [the Bitcoin overview](http://127.0.0.1:8765/overview). Use `--port 8766` to change the port or `--no-browser` to skip opening the browser. Press Ctrl+C or use PyCharm’s Stop button to stop the server.

[Open the briefing slides](ChainLens-Briefing.pptx) in PowerPoint or LibreOffice Impress. The speaker notes include the three exercises and expected results.

## Live Bitcoin investigation

On Linux, start with `.venv/bin/python app.py`. In PyCharm, select the same interpreter and run `app.py`. Use a modern browser with JavaScript enabled. ChainLens binds only to loopback. It does not install Bitcoin Core or download the blockchain.

1. Open [Overview](http://127.0.0.1:8765/overview) and choose Blockstream or your local Core node. The public service can see your IP address and queried identifiers. Select **Offline Training Mode** for a disconnected demonstration. Errors are displayed in the selected mode.
2. Paste a public Bitcoin TXID, address, block hash or height and press **Investigate**. Try `f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16`. The expected block is [170](https://bitref.com/tx/f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16). The block strip follows header links. A transaction graph follows spent outputs. These are separate relationships.
3. Under **Block Explorer**, select a neighboring block or a transaction on any page. Each page contains up to 25 transactions. The tip has no successor. Stale branches have no forward links. An inconsistent chain snapshot requires a fresh lookup.
4. Open **Flow Trace** or **Trace from here** to follow both directions. Each initial search defaults to three hops, 100 transactions and 120 provider calls, subject to a 90-second deadline. Select a node to inspect or expand a branch or particular output. Each expansion has its own bounded request. Manual expansion is marked partial and stops at 500 combined nodes. A paused search can resume within three minutes. Cancellation stops future calls and attempts to interrupt the current connection. DNS and network timeouts can delay termination.
5. Drag the background to pan, drag a node to move it, scroll to zoom, or select the minimap to reposition the view. Hover for identifiers and search inside the graph by address or transaction. The green marker denotes an observed unspent focus output. Multiple input and output amounts cannot establish which specific funds moved to each destination.
6. In **Wallet Analysis**, load older confirmed pages and inspect incoming and outgoing values. The balance chart reconstructs the loaded confirmed history backward from the current balance. Pending records depend on provider limits. The graph starts with one connected component. Use a row's trace link for other components. The screening rules remain in **Review address indicators**. One address alone cannot identify an owner.
7. Under **Investigation Reports** or below the flow graph, enter a case ID and investigator. Export a paginated PDF with a graph, the structured JSON report, CSV of individual spends, graph JSON, SVG or PNG. **Save checksum** downloads the SHA-256 sidecar for the most recent export. Run `sha256sum -c filename.sha256` in the download directory. PDF pages are rendered images. Use JSON for machine-readable fields. Images reflect visible branches, and JSON includes collapsed records.

The overview polls every 60 seconds while visible and displays freshness and refresh latency. Transaction and block pages refresh confirmations. The time displayed for inclusion is the block header timestamp. Creation time cannot be determined from a transaction. Core mempool arrival, when available, is an observation by that node. Mining-pool labels and unavailable fields remain unknown. Esplora provides total fees here only when every fee is available in the retrieved page. Subsidy is computed from Bitcoin height and the reported coinbase output total is shown separately. Open **Merkle Verification** to validate the provider branch against the block header.

### Privacy and local files

Only enter public blockchain identifiers. Never enter a private key, seed phrase or wallet password. ChainLens has no signing or broadcasting functions. The browser's history may retain search URLs. **Settings** can clear recent searches and report fields held in tab session storage. The backend logs routes and HTTP status codes without query strings.

Set environment variables before launch or use the PyCharm run configuration. `.env.example` lists supported values. No automatic dotenv loader is required. Start with `CHAINLENS_LOCAL_ONLY=1 .venv/bin/python app.py` to block public backend requests across both dashboards. Core does not offer an arbitrary address history index through these RPCs. The wallet explorer explains this limitation when Core is selected.

* `CHAINLENS_CACHE_MB=24` limits cached response payloads. Set it to zero to disable caching. Hash-addressed block metadata, transaction IDs, headers and raw transaction hex expire after 24 hours. Live status, transaction spends, tips and balances are queried again.
* `CHAINLENS_EVIDENCE=1` opts into preserving original provider response bodies, including refreshes, with timestamps, source references and SHA-256 digests. Original responses go to `.chainlens/evidence.sqlite3` in the `records` table, separate from `.chainlens/cache.sqlite3`. Evidence capture bypasses cache reads. Stop capture after the case. Both databases contain sensitive data and are excluded from Git. They are unencrypted. Restrict access and retain files according to your evidence procedures.
* `CHAINLENS_EVIDENCE_MB=64` caps evidence payloads. A full evidence store stops accepting additional captures and the workspace shows a warning. SQLite indexes, page allocation and journals use some additional disk space. Protect original files separately. A checksum allows later integrity comparison and cannot establish source truth or a chain of custody by itself.
* `CHAINLENS_REQUESTS=120` sets the per-operation ceiling from 10 to 500. Public requests use a connection pool, bounded retries and a global four-call concurrency limit. Rate limiting or missing data can truncate a trace.

### Tests

Run `.venv/bin/python -m unittest -v` to exercise offline fixtures and regression tests. External integration tests are skipped by default. With Internet access and permission to contact Blockstream, run `CHAINLENS_LIVE_TESTS=1 .venv/bin/python -m unittest -v test_live`. These tests look up the historical transaction, navigate its block, trace both directions, retrieve the current tip and sample a recent mempool transaction. The mempool test can skip if all sampled records have already confirmed. See the [Esplora REST API](https://github.com/Blockstream/esplora/blob/master/API.md) and [Bitcoin Core RPC reference](https://bitcoincore.org/en/doc/31.0.0/).

## Cryptographic investigations

Use **Merkle Verification** to check a Bitcoin TXID through the selected Bitcoin provider. **Smart Contract Analysis** accepts an Ethereum mainnet transaction hash or an address. **Fund Backtracing** covers Ethereum accounts and tokens. **Bitcoin Flow Trace** retains the original UTXO engine. These pages use the same local server, evidence settings and report controls.

### Bitcoin inclusion

Paste the [block 170 transaction](https://explore21.com/block/170) into [Merkle Verification](http://127.0.0.1:8765/merkle?q=f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16). The expected zero-based position is 1 and the expected root is `7dac2c5666815c17a3b36427de37bb9d2e2c5ccec3f8633eb91a4205cb4c10ff`. The test also uses the published [ordered transaction IDs](https://gist.github.com/nullhack/e61eececdd96f032a37f17fa86bb5f40).

* The normal check uses an [Esplora Merkle branch](https://github.com/Blockstream/esplora/blob/master/API.md) or a serialized Bitcoin Core `gettxoutproof`. ChainLens compares the double-SHA256 digest of the 80-byte header against the requested block hash. It extracts the root from header bytes 36 through 67, converts displayed TXIDs to internal byte order, checks the index and tree shape, and combines each pair in left-to-right order. Odd last hashes are duplicated. The standard block commitment uses TXIDs. See the [Bitcoin block reference](https://developer.bitcoin.org/reference/block_chain.html).
* **Replay verification** highlights each step. Select a hash for the complete value. For a non-leaf sibling select **Expand branch**. This fetches the ordered list and rebuilds the tree on the backend, returning only the requested children. **Rebuild from all TXIDs** recalculates the complete root. The default branch check does not need that list.
* A verified branch and matching header prove a mathematical relationship to that header. They cannot establish proof of work, cumulative chainwork, valid signatures, actual block contents beyond the path, or consensus. ChainLens compares the provider's active height mapping before and after calculation. A reorganization can still happen afterward. The separate **HEADER TRUST UNVERIFIED** label remains even for a matching proof.
* The evidence checksum covers the verification result with `evidence_sha256` removed, serialized as UTF-8 JSON with sorted keys, compact separators and unescaped Unicode. Downloaded files have separate checksums. In a Bitcoin trace use **Verify focus inclusion** to attach a fresh result to its JSON and PDF report.

### Ethereum configuration

Set environment variables in the PyCharm run configuration or terminal. No API key belongs in frontend code, a search input or a Git commit. Use a provider you trust. A public endpoint can associate addresses, hashes and contract lookups with your IP address.

| Provider | Configuration |
| --- | --- |
| Ethereum RPC | Set `CHAINLENS_ETH_RPC` to a trusted HTTPS mainnet RPC URL. |
| Local Geth | Choose **Local Geth**. The default is `http://127.0.0.1:8545`. Override with `CHAINLENS_GETH_RPC`. Keep administrative and debug services private. |
| Alchemy or Infura | Set `CHAINLENS_ALCHEMY_KEY` or `CHAINLENS_INFURA_KEY` and choose the matching provider. |
| Etherscan V2 | Add `CHAINLENS_ETHERSCAN_KEY` for indexed history, ABI, verified source and creation metadata alongside a remote RPC provider. |

For example, if you accept the [PublicNode endpoint](https://ethereum.publicnode.com/), run the following on Linux.

```bash
CHAINLENS_ETH_RPC=https://ethereum-rpc.publicnode.com .venv/bin/python app.py
```

On Windows PowerShell use the following.

```powershell
$env:CHAINLENS_ETH_RPC = "https://ethereum-rpc.publicnode.com"
.\.venv\Scripts\python.exe app.py
```

The app checks `eth_chainId` for mainnet. Local-node-only mode blocks public HTTP calls. Selecting a loopback Ethereum endpoint also disables Etherscan queries. A standard node cannot supply complete address history through the RPCs used here. No node download or data indexing starts automatically.

Try [the published USDC transaction](https://etherscan.io/tx/0x72cd9e9e0d53b401ee70f8d5058770e4c39060b66dc2302094da4989c5a53cc9) in **Smart Contract Analysis**. Its input and receipt event 151 report 1,138,361,000 raw units, or 1,138.361 USDC with six decimals. The automated offline test uses those published fields. The live test requests the transaction, receipt, block and logs separately.

* The backend performs allowlisted [JSON-RPC reads](https://ethereum.org/en/developers/docs/apis/json-rpc/). It uses Web3.py for Keccak, ABI handling and decoding when installed. Without these packages a local Keccak implementation and a limited common-method decoder remain available. Selector guesses are unverified. Etherscan source metadata is a provider assertion and may describe a different version than the historical deployment. The code checks for minimal clones, [ERC-1967 implementation and beacon slots](https://eips.ethereum.org/EIPS/eip-1967), and available token methods.
* The inspector shows the provider block's state, transactions and receipts roots. Enter up to 12 comma-separated hex storage keys. The [EIP-1186 account and storage check](https://eips.ethereum.org/EIPS/eip-1186) uses RLP, Keccak and the Ethereum hexary Merkle Patricia trie when the provider and libraries support it. The root comes from the selected provider. Transaction and receipt trie membership are not verified. Historical state may require an archive provider.
* Execution uses [Geth callTracer](https://geth.ethereum.org/docs/developers/evm-tracing/built-in-tracers) or a supported `trace_transaction` response. Failed calls and children of reverted parents are excluded from completed transfers. Delegate calls remain execution relationships. Missing traces do not imply zero internal movements.
* Transfer rows represent receipt events or native value movements. Approvals are permissions. An event can be imitated. The protocol panel recognizes common swap, wrap and [OP bridge initiation](https://specs.optimism.io/protocol/bridges.html) signatures. Swap deltas are per emitting pool in raw units. Multi-pool routing, venue attribution and remote-chain settlement require separate corroboration.
* **Fund Backtracing** uses [Etherscan V2 history](https://docs.etherscan.io/api-reference/endpoint/txlist) for discovery and retrieves receipts before recording transfers. Each index page samples up to 25 entries per activity type and visited address. Choose another page or narrow the search. The default is three hops, 100 nodes, 90 seconds and the configured request ceiling. The graph supports filters, inspection, branch collapse and double-click expansion. Missing decimals prevent normalized amount filtering. A chronological relationship across an account is an inference. Exact provenance after mixing cannot be established from timing and amounts alone.

### Evidence vault and exports

The vault lists local response metadata, supports integrity-checked downloads and shows a rolling audit of up to 5,000 API actions. Audit entries include the action, timestamp, search digest and HTTP status or browser-reported export digest. They persist even when raw capture is off. The log is local and editable. It is not a signed custody record. Search digests can be matched against known public identifiers.

Enter the investigator and case ID on the relevant page. Download the required formats, then select **Save manifest** for the set exported from the current page. Save before navigating away. Keep each case in a separate folder. Reports capture a snapshot and list source timestamps, warnings and response hashes. Export JSON for full raw details, CSV for tabular fields and PDF for a visual summary. PNG and SVG cover the displayed graph. Evidence preservation, cache sizes and privacy controls are described above.

### New modules and tests

* `merkle.py` contains Bitcoin header, branch, partial-tree and full-tree verification.
* `ethereum.py`, `evm_codec.py` and `funds.py` contain provider transport, contract metadata, Ethereum cryptography, decoding, execution trees and traversal.
* `evidence.py` adds vault and audit queries. `analysis.js` extends the existing local SVG graph. The application routes and page shell remain in `app.py` and `workspace.py`.
* Run `.venv/bin/python -m unittest -v test_forensics` for the new offline cases. Web3.py and trie tests skip explicitly if dependencies are missing. Use `CHAINLENS_LIVE_TESTS=1 .venv/bin/python -m unittest -v test_live` with the Ethereum provider environment configured for external checks. Real provider availability, account proof support and debug methods vary by endpoint and plan.


## Classic dashboard

Open [the training case](http://127.0.0.1:8765/?mode=demo) for the three exercises below.

## Practical 1 · Identify suspicious wallet transactions

Open **Wallet review**. Keep **Training case** and select **M-610**. The review covers two transactions and shows three indicators.

| Transaction | Observed wallet activity | Review indicators |
| --- | --- | --- |
| Relay merge | Receives 900 training units at output #0 | Two known input addresses fund a single output |
| Case receipt | Spends all 900 units from that output one block later | Quick onward spend and two distinct output addresses |

The rules report evidence for follow-up. Ordinary payments and change can produce the same patterns. The application records address activity and the individual matches. Attributing identity, ownership, or intent requires independent evidence. ChainLens uses its own documented thresholds for the exercise. [FATF background on virtual-asset red flags](https://www.fatf-gafi.org/en/publications/methodsandtrends/documents/virtual-assets-red-flag-indicators.html)

For a public address, select **Live address**, choose Bitcoin or Litecoin, and enter a transparent mainnet address. The selected explorer receives the address and returns a recent page of up to 25 confirmed and 50 pending records. Previous output data lets ChainLens measure value spent from the selected address and link an incoming output to its exact later spend. Quick-spend matching uses confirmed blocks and the received outputs available in the sample. Each rule and coverage limit appears on the review page. [Blockstream Esplora API](https://github.com/Blockstream/esplora/blob/master/API.md) · [LitecoinSpace API](https://litecoinspace.org/docs/api/rest)

## Practical 2 · Trace flow and identify connected wallets

From the **Case receipt** row, select **Trace transaction**. Select **M-610** under **Flow trace** to see the wallet summary. At three hops, follow the 550- and 350-unit branches backward through Relay merge. Open **Focus transaction and outputs** below the table and click **#0 720 units** to follow the Service deposit branch onward to Deposit split. **Clear filter** puts the separate 180-unit branch back in view.

Select a node or a transaction in the **Transaction details** table to inspect its linked transfers. **Trace from here** makes that transaction the focus. The table lists one row per spend with the destination block and amount. **Export CSV** includes the displayed columns, transaction IDs, and exact input and output references.

For a presentation, use the expand button beside the graph legend. Zoom with **+** and **−**, drag the background to pan, and select **Fit graph** to see the entire trace. Press **Esc** to return. The sun or moon button in the footer switches themes. Blue marks upstream transactions, green marks the focus and purple marks downstream transactions. Each node shows its total output value. When a transaction spends multiple outputs from the same parent, the graph groups them into one arrow and sums their amounts. **Transfer records** and the CSV preserve each separate spend.

Open **Connected addresses** to inspect the roles and exact `TXID:output_index` records for each observed address. The list includes spent outputs in the selected path, selected focus outputs, and outputs of downstream transactions reached by the trace. Select **Review address** to pivot back to Practical 1. A shared transaction is a relationship between recorded outputs and inputs. Establishing a common wallet owner requires separate evidence. [Bitcoin transaction guide](https://developer.bitcoin.org/devguide/transactions.html)

To show a real transaction offline, select **Bitcoin history**. Block 170 spent a 50 BTC mining reward from block 9. Its 10 BTC and 40 BTC outputs were later spent in blocks 92,240 and 181 respectively. The curated exercise includes these four transactions. **Live networks** also accepts a Bitcoin or Litecoin transaction ID. [Historical Bitcoin records](https://utxohub.com/history/first-bitcoin-transaction)

### Live blocks and Bitcoin Core

In **Flow trace**, open the source menu at the top right (initially **Training case · CF-017**) and select **Live networks** for a public explorer lookup or **Bitcoin Core** for a local mainnet node. Paste a 64-character transaction ID and select **Run trace**. Adjust **Direction** or **Depth** beside the transaction field. Both sources have a **Try the block 170 TXID** link.

The containing block and every block reached by the trace appear under **Blocks in this trace**. The section shows the block height, hash, UTC header timestamp, and number of traced transactions found in the block. Open a block for its available metadata, previous and next hashes, and a paginated list of transaction IDs. The **Block-to-block spends** disclosure shows which blocks actually contain transactions joined by a spent output. Unconfirmed transactions have no containing block yet. The JSON investigation report also includes the block records and links. [Bitcoin Core getblock](https://bitcoincore.org/en/doc/31.0.0/rpc/blockchain/getblock/) · [Esplora block API](https://github.com/Blockstream/esplora/blob/master/API.md#blocks)

To use Bitcoin Core, run a mainnet node on the same computer. Enable the following settings in its `bitcoin.conf` and restart Bitcoin Core. Use an unpruned node for these indexes. [Bitcoin Core](https://bitcoin.org/en/bitcoin-core/) · [Bitcoin Core index configuration](https://github.com/bitcoin/bitcoin/blob/v31.0/src/init.cpp)

```ini
server=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
txindex=1
txospenderindex=1
```

Use Bitcoin Core 31.0 or newer for `txospenderindex`, which is needed to find confirmed forward spends directly from the node. For Bitcoin Core 25 through 30, enable `txindex=1` for historical transaction and block lookups and omit `txospenderindex`. Check your enabled indexes with `bitcoin-cli getindexinfo` and wait for them to report `synced: true`. [Bitcoin Core 31.0 release notes](https://bitcoincore.org/en/releases/31.0/) · [Bitcoin Core 25.0 getrawtransaction](https://bitcoincore.org/en/doc/25.0.0/rpc/rawtransactions/getrawtransaction/)

ChainLens reads the local RPC cookie and connects to `127.0.0.1:8332`. For a custom data directory, set `CHAINLENS_BITCOIN_COOKIE` to the full path of the `.cookie` file. Set `CHAINLENS_BITCOIN_RPC_PORT` if the node uses another local RPC port. [Bitcoin Core RPC authentication](https://github.com/bitcoin/bitcoin/blob/master/doc/JSON-RPC-interface.md#security)

Keep the RPC port private and avoid port forwarding. Choose **Local Bitcoin Core** in the provider menu and open **Live Network** to see sync and index status. With limited free disk space, use the public provider or an existing synchronized local node.

## Practical 3 · Generate an investigation report

From Practical 2, select **Investigation report** to preview the case, or **Export report** for a summary followed by **Download report** to save the JSON. The preview includes the selected wallet and its review results, focus transaction, trace settings, connected addresses, exact transfer references, sources, UTC generation time, and coverage limits. **Download report JSON** saves the preview’s structured data. **Print / Save PDF** opens your browser’s print dialog with a report layout. On the trace page, expand **Sources and trace limits** for the separate trace JSON.

The report uses the live explorer response available when you generate it. A wallet lookup failure appears in the report while preserving successful trace results. Training case CF-017 uses fictional addresses and units throughout its history, flow trace, and report.

## Object-oriented design

| Class | Responsibility |
| --- | --- |
| `ChainLens`, `TraceQuery`, `WalletQuery` in `app.py` | Coordinate the workflow with immutable query objects and the selected data source. |
| `TrainingLedger` in `ledger.py` | Build and verify the deterministic fictional ledger. |
| `LocalSource`, `EsploraSource` in `tracing.py` and `chains.py` | Supply normalized transactions, previous outputs, and wallet history. |
| `BitcoinCoreRPC`, `BitcoinCoreSource` in `bitcoin_core.py` | Read transactions, blocks, output spends, and index status from a local Bitcoin Core node. |
| `BlockRecord`, `BlockTrace` in `blocks.py` | Normalize block metadata and derive block-level connections from traced spends. |
| `WalletReview`, `WalletActivity`, and `ReviewRule` subclasses in `investigation.py` | Review activity with rule-specific observations and supporting outpoints. |
| `TransactionTrace` in `tracing.py` | Traverse inputs and spends in either direction and record coverage limits. |
| `AddressConnections`, `InvestigationReport` in `investigation.py` | Record address relationships and assemble the case report. |
| `WalletReviewView`, `TraceView`, `BlockView`, `InvestigationView` in `presentation.py` | Render the practicals and the block inspector from Python data. |

Live tracing has a 1–32 hop selector and bounded provider requests. BTC and LTC amounts are integers in base units in JSON and decimal asset amounts in the browser. The fictional ledger verifies transaction and block hashes, exact outpoint availability, and value conservation before a review or trace.

<<<<<<< HEAD
Run `python3 -m unittest -v` for ledger integrity, both trace directions, wallet-review rules, the practicals workflow, and live adapter fixtures.
# ChainLens

##made with love
=======
The live workspace uses `WorkspaceView` in `workspace.py`, with `SearchService`, `TransactionService`, `BlockService`, `AddressService` and `NetworkMonitor` in `services.py`. The transport, operation controls and SQLite storage live in `runtime.py`. The browser uses `workspace.js`, `graph.js` and `workspace.css` alongside the existing presentation layer. All public API calls and RPC authentication stay in Python.
>>>>>>> 9fadf29 (Initial Commit)
