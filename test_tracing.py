import io
import json
import re
import unittest
from html import unescape
from types import SimpleNamespace
from unittest.mock import patch

from app import ChainLens, Handler, flow_columns
from chains import CHANGE_SPEND, HISTORIC, PAYMENT_SPEND, REWARD, EsploraSource
from presentation import FlowGraph, PageView
from tracing import SourceError


class TracingTests(unittest.TestCase):
    def setUp(self):
        self.app = ChainLens()

    def test_selecting_receipt_output_keeps_upstream_and_filters_downstream(self):
        report = self.app.trace(self.app.query({"output": "0"}))
        self.assertEqual(report["selected_output"], 0)
        self.assertEqual([tx["label"] for tx in report["transactions"] if tx["branch"] == "forward"],
                         ["Service deposit", "Deposit split"])
        upstream = [tx for tx in report["transactions"] if tx["branch"] == "backward"]
        self.assertEqual(len(upstream), 5)
        self.assertEqual(len(report["edges"]), 7)

    def test_forward_depth_cutoff(self):
        query = self.app.query({"direction": "forward", "depth": "1", "output": "0"})
        report = self.app.trace(query)
        self.assertEqual([tx["label"] for tx in report["transactions"]], ["Case receipt", "Service deposit"])
        self.assertEqual(report["coverage"], ["depth_limit"])

    def test_bitcoin_snapshot_preserves_outpoint_indexes(self):
        report = self.app.trace(self.app.query({"mode": "history"}))
        links = {(edge["source"], edge["output"], edge["destination"], edge["input"]): edge["units"]
                 for edge in report["edges"]}
        self.assertEqual(links, {
            (REWARD, 0, HISTORIC, 0): 5_000_000_000,
            (HISTORIC, 0, PAYMENT_SPEND, 0): 1_000_000_000,
            (HISTORIC, 1, CHANGE_SPEND, 0): 4_000_000_000,
        })
        self.assertIn("missing_data", report["coverage"])
        leaf = self.app.trace(self.app.query({"mode": "history", "target": PAYMENT_SPEND}))
        self.assertEqual(leaf["focus_outputs"][0]["spend_status"], "unknown")

    def test_live_adapter_cross_checks_spending_input(self):
        focus, child, other = "a" * 64, "b" * 64, "c" * 64
        status = {"confirmed": True, "block_height": 40}
        txout = {"value": 123, "scriptpubkey_type": "p2pkh"}
        responses = {
            (focus, ""): {"txid": focus, "status": status, "fee": 0, "vout": [txout],
                          "vin": [{"txid": other, "vout": 0}]},
            (child, ""): {"txid": child, "status": status, "fee": 27, "vout": [dict(txout, value=200)],
                          "vin": [{"txid": other, "vout": 1}, {"txid": focus, "vout": 0}]},
            (focus, "/outspends"): [{"spent": True, "txid": child, "vin": 1}],
            (child, "/outspends"): [{"spent": False}],
        }
        for network in ("btc", "ltc"):
            with self.subTest(network=network), patch.object(
                    EsploraSource, "get", side_effect=lambda txid, suffix="": responses[(txid, suffix)]):
                query = self.app.query({"mode": "live", "network": network, "target": focus, "direction": "forward"})
                report = self.app.trace(query)
                self.assertEqual(report["asset"], network.upper())
                self.assertEqual(report["edges"][0]["input"], 1)
                self.assertEqual(report["edges"][0]["units"], 123)
                self.assertEqual(report["coverage"], [])

        responses[(focus, "/outspends")][0]["vin"] = 0
        with patch.object(EsploraSource, "get", side_effect=lambda txid, suffix="": responses[(txid, suffix)]):
            report = self.app.trace(query)
            self.assertEqual(report["edges"], [])
            self.assertEqual(report["coverage"], ["inconsistent_reference"])
            self.assertEqual(report["focus_outputs"][0]["spend_status"], "unknown")

    def test_graph_orders_transactions_that_share_a_hop(self):
        nodes = [{"id": "focus"}, {"id": "upstream-a", "hop": 1}, {"id": "upstream-b", "hop": 1}]
        edges = [{"source": "upstream-a", "destination": "focus"},
                 {"source": "upstream-b", "destination": "focus"},
                 {"source": "upstream-a", "destination": "upstream-b"}]
        self.assertEqual(flow_columns({"transactions": nodes, "edges": edges}),
                         {"upstream-a": 0, "upstream-b": 1, "focus": 2})

    def request(self, path):
        stream = io.BytesIO()
        request = io.BytesIO(f"GET {path} HTTP/1.0\r\n\r\n".encode())
        connection = SimpleNamespace(makefile=lambda *args: request, sendall=stream.write)
        with patch.object(Handler, "log_message"):
            Handler(connection, ("127.0.0.1", 9), SimpleNamespace(application=self.app))
        header, body = stream.getvalue().split(b"\r\n\r\n", 1)
        return header, body

    def test_graph_renders_spend_amounts_and_preserves_full_transfer_records(self):
        query = self.app.query({})
        report = self.app.trace(query)
        graph = FlowGraph(query, report).render()
        self.assertEqual(graph.count('class="node '), len(report["transactions"]))
        self.assertEqual(graph.count("<title>"), len(report["edges"]))
        self.assertIn('class="node focus" aria-current="true"', graph)
        self.assertIn("720 units · 1 link", graph)

        # Distinct outputs spent by the same transaction share one visual path.
        first = report["edges"][0]
        report["edges"] = [dict(first, output=0, units=350), dict(first, output=1, units=550)]
        graph = FlowGraph(query, report).render()
        self.assertEqual(graph.count("<title>"), 1)
        self.assertIn("900 units · 2 links", graph)
        self.assertEqual([edge["units"] for edge in report["edges"]], [350, 550])

    def test_report_and_live_start_do_not_initialize_trace_controls(self):
        for path in ("/practical/3", "/?mode=live", "/?mode=core"):
            with self.subTest(path=path):
                header, page = self.request(path)
                self.assertIn(b"200 OK", header)
                self.assertIn(b"data-theme-toggle", page)
                self.assertNotIn(b'class="panel flow"', page)
                if "mode=" in path:
                    self.assertIn(b"Try the block 170 TXID", page)

    def test_trace_disclosures_preserve_settings_and_evidence(self):
        header, page = self.request("/?depth=2&direction=forward&output=0")
        self.assertIn(b"200 OK", header)
        self.assertIn(b'<option value="forward" selected>Trace forward', page)
        self.assertIn(b'<option value="2" selected>2 hops', page)
        self.assertIn(b'<option value="0" selected>Output #0', page)
        self.assertIn(b'<details class="fold inspector" id="inspector">', page)
        self.assertIn(b'<details class="fold" id="connected-addresses">', page)
        self.assertIn(b'data-export="csv"', page)
        self.assertIn(b'data-export="json"', page)
        for mode in ("live", "core", "history"):
            self.assertIn(f'href="/?mode={mode}"'.encode(), page)

    def test_dashboard_wallet_and_export_use_ledger_values(self):
        _, page = self.request("/")
        self.assertIn(b"Wallet M-610", page)
        self.assertIn(b"To Service deposit</dt><dd>720 units", page)
        self.assertIn(b"To Reserve transfer</dt><dd>180 units", page)
        self.assertIn(b"Net movement</dt><dd>0 units", page)
        self.assertIn(b"Upstream<strong>5", page)
        self.assertIn(b"Downstream<strong>3", page)
        self.assertIn(b"Output links<strong>8", page)
        url = re.search(r'class="quiet export-report" href="([^"]+)"', page.decode())
        _, body = self.request(unescape(url.group(1)))
        self.assertEqual(json.loads(body)["wallet"], "M-610")
        _, page = self.request("/?mode=history")
        self.assertNotIn(b'id="wallet-dialog"', page)
        self.assertIn(b"Trace coverage<strong>Partial", page)

    def test_flow_table_and_dialogs_follow_the_active_trace(self):
        _, body = self.request("/")
        page = body.decode()
        table = page.split('class="panel records transaction-table"', 1)[1].split('</section>', 1)[0]
        self.assertEqual(table.count('<tr data-edge='), 8)
        self.assertEqual(table.count('>Upstream</td>'), 5)
        self.assertEqual(table.count('>Downstream</td>'), 3)
        self.assertLess(table.index("North allocation"), table.index("Relay merge"))
        targets = set(re.findall('data-popup="([^"]+)"', page))
        for target in targets:
            self.assertEqual(page.count(f'id="{target}"'), 1)
        self.assertEqual(page.count(">Trace from here</a>"), 9)
        self.assertIn('From Relay merge</dt><dd>900 units', page)
        self.assertIn('Transactions</dt><dd>9', page)
        self.assertIn('>Download report</a>', page)

        _, filtered = self.request("/?direction=forward&depth=1&output=0")
        self.assertEqual(filtered.count(b'<tr data-edge='), 1)
        self.assertIn(b'Forward output</dt><dd>#0', filtered)
        self.assertIn(b'Transactions</dt><dd>2', filtered)
        self.assertIn(b'Coverage</dt><dd>Partial', filtered)

    def test_reports_and_offline_routes(self):
        header, body = self.request("/")
        self.assertIn(b"200 OK", header)
        self.assertIn(b"Transaction flow", body)
        header, body = self.request("/report?mode=history&direction=backward")
        self.assertIn(b"application/json", header)
        self.assertEqual(json.loads(body)["edges"][0]["source"], REWARD)
        header, body = self.request("/briefing.pptx")
        self.assertIn(b"200 OK", header)
        self.assertTrue(body.startswith(b"PK"))
        header, _ = self.request("/report?depth=0")
        self.assertIn(b"400 Bad Request", header)

    def test_live_error_leaves_query_available_on_page(self):
        target = "f" * 64
        with patch.object(EsploraSource, "get", side_effect=SourceError("Provider unavailable.")):
            header, body = self.request(f"/?mode=live&target={target}")
        self.assertIn(b"502 Bad Gateway", header)
        self.assertIn(b"Provider unavailable.", body)
        self.assertIn(target.encode(), body)

    def test_training_review_links_the_exact_spent_receipt(self):
        review = self.app.review(self.app.wallet_query({}))
        self.assertEqual(review["address"], "M-610")
        self.assertEqual((review["flagged_transactions"], review["indicators"]), (2, 3))
        spend, receipt = review["transactions"]
        self.assertEqual(receipt["received_units"], 900)
        self.assertEqual(spend["spent_outputs"], [{"txid": receipt["txid"], "index": 0, "units": 900}])
        quick = next(finding for finding in spend["findings"] if finding["rule"] == "quick_onward_spend")
        self.assertEqual(quick["evidence"]["spent_outputs"][0]["blocks_elapsed"], 1)
        ordinary = self.app.review(self.app.wallet_query({"wallet": "E-313"}))
        self.assertEqual(ordinary["flagged_transactions"], 0)

    def test_address_evidence_respects_the_selected_branch(self):
        query = self.app.query({"wallet": "M-610", "output": "0"})
        trace = self.app.trace(query)
        addresses = {row["address"]: row["observations"] for row in trace["connections"]["addresses"]}
        self.assertNotIn("M-611", addresses)
        self.assertNotIn("E-312", addresses)
        self.assertIn("D-960", addresses)
        self.assertEqual(len(addresses["C-740"]), 1)
        output = addresses["C-740"][0]
        self.assertEqual((output["txid"], output["output_index"]), (query.target, 0))
        self.assertEqual(set(output["roles"]), {"Focus output", "Downstream spend"})

    def test_live_address_history_uses_previous_outputs_and_reports_sample_limit(self):
        for network, address in (("btc", "1BoatSLRHtKNngkdXEeobR76b53LETtpyT"), ("ltc", "L" + "a" * 30)):
            with self.subTest(network=network):
                received, spent = "a" * 64, "b" * 64
                wallet_output = {"value": 123, "scriptpubkey_address": address}
                rows = [
                    {"txid": spent, "status": {"confirmed": True, "block_height": 101}, "fee": 1,
                     "vin": [{"txid": received, "vout": 0, "prevout": wallet_output}],
                     "vout": [{"value": 122, "scriptpubkey_address": "recipient"}]},
                    {"txid": received, "status": {"confirmed": True, "block_height": 100}, "fee": 0,
                     "vin": [{"txid": "c" * 64, "vout": 0}], "vout": [wallet_output]},
                    {"unsupported": "record"},
                ]
                with patch.object(EsploraSource, "_get_json", return_value=rows) as lookup:
                    review = self.app.review(self.app.wallet_query(dict(mode="live", network=network, wallet=address)))
                lookup.assert_called_once_with(f"address/{address}/txs")
                self.assertEqual(review["asset"], network.upper())
                self.assertEqual(review["transactions"][0]["spent_units"], 123)
                self.assertEqual(review["transactions"][0]["findings"][0]["rule"], "quick_onward_spend")
                self.assertEqual(len(review["limitations"]), 3)

    def test_practical_routes_carry_wallet_and_filtered_trace_into_report(self):
        header, page = self.request("/practical/1")
        self.assertIn(b"200 OK", header)
        review_link = re.search(r'href="([^"]+)">Trace transaction', page.decode())
        trace_path = unescape(review_link.group(1)) + "&output=0"
        header, page = self.request(trace_path)
        self.assertIn(b"200 OK", header)
        self.assertIn(b"Connected addresses", page)
        report_link = re.search(r'href="(/practical/3\?[^"]+)"', page.decode())
        report_path = unescape(report_link.group(1))
        header, page = self.request(report_path)
        self.assertIn(b"200 OK", header)
        self.assertIn(b"Print / Save PDF", page)
        section = re.search(rb'id="investigation-data" type="application/json">(.*?)</script>', page)
        preview = json.loads(section.group(1))
        header, data = self.request(report_path.replace("/practical/3", "/investigation.json", 1))
        self.assertIn(b'filename="CF-017-investigation.json"', header)
        downloaded = json.loads(data)
        self.assertEqual(downloaded["wallet"], "M-610")
        self.assertEqual(downloaded["trace"]["selected_output"], 0)
        self.assertEqual(downloaded["trace"]["edges"], preview["trace"]["edges"])
        self.assertEqual(downloaded["summary"]["flagged_transactions"], 2)

    def test_report_preserves_successful_trace_if_wallet_review_fails(self):
        with patch.object(ChainLens, "review", side_effect=SourceError("Provider unavailable.")):
            report = self.app.investigation(self.app.query({"wallet": "M-610", "depth": "1"}))
        self.assertIsNone(report["wallet_review"])
        self.assertTrue(report["trace"]["edges"])
        self.assertEqual(report["summary"]["coverage"], "Partial")
        self.assertIn("Wallet review unavailable", report["assessment"])

    def test_application_json_embedding_keeps_values_in_the_script_element(self):
        document = PageView.json_data("data", {"text": "</script>"})
        self.assertEqual(document.count("</script>"), 1)
        self.assertEqual(json.loads(document.split(">", 1)[1].removesuffix("</script>")), {"text": "</script>"})


if __name__ == "__main__":
    unittest.main()
