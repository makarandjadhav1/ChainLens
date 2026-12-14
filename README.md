# ChainLens

ChainLens is an object-oriented Python application for three cryptocurrency investigation practicals. Use the fictional case to run the full workflow offline, then use the optional live modes to examine public Bitcoin or Litecoin records.

## Run the project

Use Python 3.10 or later. Download or clone the project, then open a terminal in the folder containing `app.py`. The application uses the Python standard library, so you can run it directly.

On macOS or Linux, run:

```bash
python3 app.py
```

On Windows, run:

```powershell
py app.py
```

If your setup expects an installation step, create a virtual environment and use its pip with `requirement.txt`. The file lists zero third-party packages.

On macOS or Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirement.txt
```

On Windows:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirement.txt
```

In PyCharm, open the project folder, select a Python 3.10+ interpreter, and run `app.py`. The app opens at [localhost:8765](http://127.0.0.1:8765). Use `--port 8766` to change the port or `--no-browser` to skip opening the browser. Press Ctrl+C or use PyCharm’s Stop button to stop the server.

[Open the briefing slides](ChainLens-Briefing.pptx) in PowerPoint or LibreOffice Impress. The speaker notes include the three exercises and expected results.

## Practical 1 · Identify suspicious wallet transactions

Open **1 Wallet review**. Keep **Training case** and select **M-610**. The review covers two transactions and shows three indicators.

| Transaction | Observed wallet activity | Review indicators |
| --- | --- | --- |
| Relay merge | Receives 900 training units at output #0 | Two known input addresses fund a single output |
| Case receipt | Spends all 900 units from that output one block later | Quick onward spend and two distinct output addresses |

The rules report evidence for follow-up. Ordinary payments and change can produce the same patterns. The application records address activity and the individual matches. Attributing identity, ownership, or intent requires independent evidence. ChainLens uses its own documented thresholds for the exercise. [FATF background on virtual-asset red flags](https://www.fatf-gafi.org/en/publications/methodsandtrends/documents/virtual-assets-red-flag-indicators.html)

For a public address, select **Live address**, choose Bitcoin or Litecoin, and enter a transparent mainnet address. The selected explorer receives the address and returns a recent page of up to 25 confirmed and 50 pending records. Previous output data lets ChainLens measure value spent from the selected address and link an incoming output to its exact later spend. Quick-spend matching uses confirmed blocks and the received outputs available in the sample. Each rule and coverage limit appears on the review page. [Blockstream Esplora API](https://github.com/Blockstream/esplora/blob/master/API.md) · [LitecoinSpace API](https://litecoinspace.org/docs/api/rest)

## Practical 2 · Trace flow and identify connected wallets

From the **Case receipt** row, select **Trace transaction**. At three hops, follow the 550- and 350-unit branches backward through Relay merge. Then click **#0 720 units** in the inspector to follow the Service deposit branch onward to Deposit split. **Clear filter** puts the separate 180-unit branch back in view.

Open **Connected addresses** to inspect the roles and exact `TXID:output_index` records for each observed address. The list includes spent outputs in the selected path, selected focus outputs, and outputs of downstream transactions reached by the trace. Select **Review address** to pivot back to Practical 1. A shared transaction is a relationship between recorded outputs and inputs. Establishing a common wallet owner requires separate evidence. [Bitcoin transaction guide](https://developer.bitcoin.org/devguide/transactions.html)

To show a real transaction offline, select **Bitcoin history**. Block 170 spent a 50 BTC mining reward from block 9. Its 10 BTC and 40 BTC outputs were later spent in blocks 92,240 and 181 respectively. The curated exercise includes these four transactions. **Live networks** also accepts a Bitcoin or Litecoin transaction ID. [Historical Bitcoin records](https://utxohub.com/history/first-bitcoin-transaction)

## Practical 3 · Generate an investigation report

From Practical 2, select **Build investigation report**. The preview includes the selected wallet and its review results, focus transaction, trace settings, connected addresses, exact transfer references, sources, UTC generation time, and coverage limits. **Download report JSON** saves the preview’s structured data. **Print / Save PDF** opens your browser’s print dialog with a report layout. Practical 2 also has a separate **Export CSV** for its transfer records.

The report uses the live explorer response available when you generate it. A wallet lookup failure appears in the report while preserving successful trace results. Training case CF-017 uses fictional addresses and units throughout its history, flow trace, and report.

## Object-oriented design

| Class | Responsibility |
| --- | --- |
| `ChainLens`, `TraceQuery`, `WalletQuery` in `app.py` | Coordinate the workflow with immutable query objects and the selected data source. |
| `TrainingLedger` in `ledger.py` | Build and verify the deterministic fictional ledger. |
| `LocalSource`, `EsploraSource` in `tracing.py` and `chains.py` | Supply normalized transactions, previous outputs, and wallet history. |
| `WalletReview`, `WalletActivity`, and `ReviewRule` subclasses in `investigation.py` | Review activity with rule-specific observations and supporting outpoints. |
| `TransactionTrace` in `tracing.py` | Traverse inputs and spends in either direction and record coverage limits. |
| `AddressConnections`, `InvestigationReport` in `investigation.py` | Record address relationships and assemble the case report. |
| `WalletReviewView`, `TraceView`, `InvestigationView` in `presentation.py` | Render the practicals from their Python data. |

Live tracing has a 1–6 hop selector and bounded provider requests. BTC and LTC amounts are integers in base units in JSON and decimal asset amounts in the browser. The fictional ledger verifies transaction and block hashes, exact outpoint availability, and value conservation before a review or trace.

Run `python3 -m unittest -v` for ledger integrity, both trace directions, wallet-review rules, the practicals workflow, and live adapter fixtures.
# ChainLens

##made with love
