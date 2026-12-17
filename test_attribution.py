import os
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from attribution import (AddressAttributionService, AttributionVerifier, CaseIdentityManager,
                         EntityRegistry, IdentityReportGenerator, ParticipantExtractor,
                         ENSResolver, ContractIdentityResolver, LicensedLabelProvider)
from tracing import SourceError


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = EntityRegistry(Path(self.temp.name)/"labels.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_bitcoin_multiple_and_uncertain_change(self):
        tx = dict(id="a"*64,confirmed=True,block=1,confirmations=10,block_time=100,fee=100,
                  input_details=[dict(address="1BoatSLRHtKNngkdXEeobR76b53LETtpyT",units=500,
                                      txid="b"*64,vout=0),
                                 dict(address="1CounterpartyXXXXXXXXXXXXXXXUWLpVr",units=600,
                                      txid="c"*64,vout=1)],
                  output_details=[dict(address="1BoatSLRHtKNngkdXEeobR76b53LETtpyT",units=300,vout=0,status="unspent"),
                                  dict(address=None,units=700,vout=1,status="spent",script_type="p2pk")])
        result=ParticipantExtractor.bitcoin(tx)
        self.assertEqual(len(result["inputs"]),2)
        self.assertEqual(len(result["outputs"]),2)
        self.assertIn("Undetermined",result["outputs"][0]["change"])
        self.assertIsNone(result["outputs"][1]["address"])

    def test_ethereum_transfer_roles(self):
        data=ParticipantExtractor.ethereum(dict(hash="0x"+"a"*64,sender="0x"+"1"*40,
           recipient="0x"+"2"*40,value_wei="0",status="Success",receipt={},
           transfers=[dict(source="0x"+"3"*40,destination="0x"+"4"*40,
                           raw_amount="100",normalized="0.0001",asset="ERC-20",contract="0x"+"5"*40)]))
        self.assertNotEqual(data["initiator"],data["transfers"][0]["address"])
        self.assertNotEqual(data["interaction"],data["transfers"][0]["counterparty"])

    def test_conflict_and_documented_contract(self):
        self.registry.seed_official()
        address="0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
        item=AddressAttributionService(self.registry).address("ethereum",address)
        self.assertEqual(item["display_name"],"USDC Ethereum token contract")
        self.registry.add_label(dict(network="ethereum",address=address,display_name="Conflicting claim",
          category="UNVERIFIED ATTRIBUTION",reference="CASE-1"))
        conflict=AddressAttributionService(self.registry).address("ethereum",address)
        self.assertTrue(conflict["conflict"])
        self.assertEqual(len(conflict["evidence"]),2)

    def test_unknown_and_ens_mismatch(self):
        address="0x"+"1"*40
        unknown=AddressAttributionService(self.registry).address("ethereum",address)
        self.assertEqual(unknown["category"],"UNKNOWN")
        mismatch=AttributionVerifier.evidence("ethereum",address,[],dict(status="Mismatch",name=None))
        self.assertFalse(mismatch["evidence"])

    def test_ens_disabled_and_rpc_missing_diagnostics(self):
        address="0x"+"1"*40
        diagnostics=[]
        disabled=AddressAttributionService(self.registry).address("ethereum",address,diagnostics=diagnostics)
        self.assertEqual(disabled["ens"]["status"],"ENS_LOOKUP_DISABLED")
        self.assertEqual(diagnostics[-1]["connection_status"],"ENS_LOOKUP_DISABLED")
        missing=AddressAttributionService(self.registry,external=True).address("ethereum",address)
        self.assertEqual(missing["ens"]["status"],"RPC_NOT_CONFIGURED")

    def test_ens_verified_and_failed_lookup_status(self):
        address="0x"+"1"*40
        verified=AttributionVerifier.evidence("ethereum",address,[],dict(status="ENS_MAPPING_VERIFIED",
            name="fixture.eth",source_url="https://docs.ens.domains/web/reverse/",checked_at="2026-01-01"))
        self.assertEqual(verified["display_name"],"fixture.eth")
        self.assertEqual(verified["category"],"VERIFIED ENS MAPPING")
        with patch.object(ENSResolver,"resolve",side_effect=TimeoutError):
            failed=AddressAttributionService(self.registry,rpc_url="https://example.org",external=True).address(
                "ethereum",address)
        self.assertEqual(failed["ens"]["status"],"LOOKUP_TIMEOUT")
        with patch.object(ENSResolver,"resolve",side_effect=SourceError("HTTP 429 rate limit")):
            limited=AddressAttributionService(self.registry,rpc_url="https://example.org",external=True).address(
                "ethereum",address)
        self.assertEqual(limited["ens"]["status"],"PROVIDER_RATE_LIMITED")

    def test_cached_ens_mismatch_is_visible(self):
        address="0x"+"1"*40
        self.registry.cache_put(address,dict(address=address,status="ENS_MAPPING_MISMATCH",name=None,
            reverse="wrong.eth",forward="0x"+"2"*40,checked_at="2026-01-01"),600)
        result=ENSResolver(self.registry,"https://example.org").resolve(address)
        self.assertEqual(result["status"],"ENS_MAPPING_MISMATCH")
        self.assertTrue(result["cached"])

    def test_verified_contract_is_not_legal_identity(self):
        address="0x"+"2"*40
        source=dict(address=address,network="ethereum",display_name="FixtureProxy",
            category="VERIFIED CONTRACT METADATA",entity_type="Smart contract",source="Sourcify v2",
            reference="https://sourcify.dev/",method="Verified runtime bytecode source match",
            status="Verified contract source",retrieved="2026-01-01",valid_from=None,valid_until=None,
            limitations="Not a legal identity")
        with patch.object(ContractIdentityResolver,"resolve",return_value=(source,{"contract_name":"FixtureProxy"})):
            result=AddressAttributionService(self.registry,external=True).address(
                "ethereum",address,contract_candidate=True)
        self.assertEqual(result["display_name"],"FixtureProxy")
        self.assertEqual(result["category"],"VERIFIED CONTRACT METADATA")

    def test_documented_exchange_is_historical(self):
        self.registry.seed_official()
        result=AddressAttributionService(self.registry).address("ethereum",
            "0x21a31ee1afc51d94c2efccaa2092ad1028285549")
        self.assertEqual(result["category"],"PUBLIC ENTITY ATTRIBUTION")
        self.assertEqual(result["evidence"][0]["valid_from"],"2022-11-10")
        self.assertIn("current control",result["evidence"][0]["limitations"])

    def test_licensed_label_response_requires_exact_chain_and_address(self):
        address="0x"+"1"*40
        response={"data":{"Metadata":{"Labels":[
            {"Address":address,"Chain":"ethereum","Label":{"Type":"cex-hot-wallet","Value":"fixture-exchange-hot"},
             "RecordedAt":"2026-01-01"},
            {"Address":address,"Chain":"bsc","Label":{"Type":"cex-hot-wallet","Value":"wrong-chain"}}]}}}
        with patch("attribution.urlopen",return_value=io.BytesIO(json.dumps(response).encode())) as request:
            rows=LicensedLabelProvider("fictional-token").lookup("ethereum",address)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["category"],"UNVERIFIED ATTRIBUTION")
        self.assertIn("Bearer fictional-token",request.call_args.args[0].get_header("Authorization"))

    def test_expired_cache(self):
        address="0x"+"1"*40
        self.registry.cache_put(address,{"status":"Verified"},-1)
        self.assertIsNone(self.registry.cache_get(address))

    def test_redacted_report_digest(self):
        report=IdentityReportGenerator.build(dict(network="bitcoin",limitations=[]),{})
        self.assertTrue(report["redacted"])
        self.assertEqual(len(report["evidence_sha256"]),64)

    def test_case_encryption_and_isolation(self):
        from cryptography.fernet import Fernet
        with patch.dict(os.environ,{"CHAINLENS_CASE_KEY":Fernet.generate_key().decode(),
                                 "CHAINLENS_CASE_READER_TOKEN":"reader"}):
            manager=CaseIdentityManager(self.registry)
            record=dict(case_id="CASE-1",network="ethereum",address="0x"+"1"*40,
                        authorized_account_holder_name="Fictional Person",evidence_reference_number="E-1",
                        evidence_source="Authorized case fixture")
            manager.add(record,"test")
            with self.registry.connect() as db:
                self.assertNotIn(b"Fictional Person",db.execute(
                    "SELECT encrypted FROM case_identities WHERE case_id='CASE-1'").fetchone()[0])
            self.assertEqual(manager.list("CASE-2","test"),[])
            self.assertNotIn("authorized_account_holder_name",manager.list("CASE-1","test")[0])
            self.assertEqual(manager.list("CASE-1","test",redacted=False)[0]["authorized_account_holder_name"],"Fictional Person")
            with self.assertRaises(ValueError): manager.add(record,"test")
            with self.assertRaises(PermissionError): manager.authorize("wrong","reader")

    def test_case_alias_fields_and_validity(self):
        from cryptography.fernet import Fernet
        with patch.dict(os.environ,{"CHAINLENS_CASE_KEY":Fernet.generate_key().decode(),
                                 "CHAINLENS_CASE_ADMIN_TOKEN":"admin"}):
            manager=CaseIdentityManager(self.registry)
            manager.add(dict(case_id="FIXTURE",network="ethereum",address="0x"+"1"*40,
                registered_account_holder_name="Fictional Holder",evidence_reference="E-2",
                evidence_source="Authorized fictional fixture",valid_until="2020-01-01"),"tester")
            manager.authorize("admin","reader")
            record=manager.list("FIXTURE","tester",redacted=False)[0]
            self.assertEqual(record["authorized_account_holder_name"],"Fictional Holder")
            self.assertEqual(record["validity_status"],"Historical / expired")

    def test_missing_rpc_credentials_and_wrong_provider(self):
        from ethereum import EthereumProvider
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(SourceError): EthereumProvider("rpc")
            with self.assertRaises(ValueError): EthereumProvider("bitcoin")


if __name__=="__main__": unittest.main()
