"""Bitcoin transaction inclusion checks. This module never verifies chain consensus."""
import hashlib
import io
import json
import re
from dataclasses import dataclass

from services import TransactionService, identifier, time_fields
from runtime import now
from tracing import SourceError, UnknownTransaction


def digest(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def binary(value: str) -> bytes:
    return bytes.fromhex(identifier(value))[::-1]


def display(value: bytes) -> str:
    return value[::-1].hex()


def checksum(record: dict) -> str:
    data = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


class MerkleTree:
    """Build only on explicit request, rejecting duplicated real sibling pairs."""
    def __init__(self, ids: list[str]):
        if not ids or len(ids) > 100000:
            raise ValueError("Invalid transaction count.")
        row = [binary(txid) for txid in ids]
        self.levels = [row]
        while len(row) > 1:
            if any(row[i] == row[i+1] for i in range(0, len(row)-1, 2)):
                raise ValueError("Ambiguous tree with duplicate real siblings.")
            row = [digest(row[i] + row[min(i+1, len(row)-1)]) for i in range(0, len(row), 2)]
            self.levels.append(row)

    @property
    def root(self) -> str:
        return display(self.levels[-1][0])

    def branch(self, position: int) -> list[str]:
        if not 0 <= position < len(self.levels[0]):
            raise ValueError("Invalid transaction position.")
        siblings = []
        for row in self.levels[:-1]:
            siblings.append(display(row[min(position ^ 1, len(row)-1)]))
            position //= 2
        return siblings

    def children(self, level: int, index: int) -> list[dict]:
        if not 0 < level < len(self.levels) or index not in range(len(self.levels[level])):
            raise ValueError("Unknown subtree.")
        row = self.levels[level-1]
        return [dict(level=level-1, index=i, hash=display(row[min(i,len(row)-1)]), duplicate=i>=len(row))
                for i in (index*2,index*2+1)]


class BlockHeaderVerifier:
    @staticmethod
    def verify(header: str, expected: str) -> dict:
        if not isinstance(header, str) or not re.fullmatch("[0-9a-fA-F]{160}", header):
            raise ValueError("Expected an 80-byte Bitcoin block header.")
        raw = bytes.fromhex(header)
        computed = display(digest(raw))
        return dict(header=header, calculated_block_hash=computed, header_matches=computed==identifier(expected),
                    recorded_root=display(raw[36:68]), timestamp=int.from_bytes(raw[68:72], "little"))


@dataclass(frozen=True)
class MerkleProofVerifier:
    txid: str
    position: int
    count: int
    siblings: list[str]

    def calculate(self) -> dict:
        n, pos = self.count, self.position
        if type(pos) is not int or type(n) is not int or not 0 <= pos < n <= 100000:
            raise ValueError("Position outside the ordered transaction list.")
        if not isinstance(self.siblings,list) or len(self.siblings) != (n-1).bit_length():
            raise ValueError("Proof depth disagrees with transaction count.")
        current = binary(self.txid)
        steps = []
        for level, sibling in enumerate(self.siblings):
            other = binary(sibling)
            duplicate = (pos ^ 1) >= n
            if duplicate != (current == other):
                raise ValueError("Invalid or ambiguous odd-leaf duplication.")
            left, right = (other,current) if pos & 1 else (current,other)
            parent = digest(left + right)
            steps.append(dict(level=level, index=pos, current=display(current), sibling=sibling,
                              sibling_side="left" if pos & 1 else "right", duplicate=duplicate,
                              left=display(left), right=display(right), internal_bytes=(left+right).hex(),
                              parent=display(parent)))
            current, pos, n = parent, pos//2, (n+1)//2
        return dict(calculated_root=display(current), steps=steps, depth=len(steps), position=self.position)


class CorePartialTree:
    """Extract a single matched leaf from Bitcoin Core's serialized gettxoutproof."""
    def __init__(self, encoded: str):
        self.stream = io.BytesIO(bytes.fromhex(encoded))
        self.header = self.take(80).hex()
        self.count = int.from_bytes(self.take(4), "little")
        size = self.compact()
        if not 1 <= size <= self.count <= 100000:
            raise ValueError("Invalid partial tree size.")
        self.hashes = [self.take(32) for _ in range(size)]
        self.flags = self.take(self.compact())
        if self.stream.read(1):
            raise ValueError("Unexpected bytes after partial tree.")
        self.index = self.bit = 0
        self.matches = []
        self.siblings = []

    def take(self, length):
        data = self.stream.read(min(length, 4000000))
        if len(data) != length:
            raise ValueError("Truncated Core proof.")
        return data

    def compact(self):
        first = self.take(1)[0]
        return first if first < 253 else int.from_bytes(self.take(1 << (first-252)), "little")

    def visit(self, level, index):
        flag = (self.flags[self.bit//8] >> (self.bit%8)) & 1
        self.bit += 1
        if level == 0 or not flag:
            node = self.hashes[self.index]
            self.index += 1
            if flag:
                self.matches.append((index,display(node)))
            return node, bool(flag)
        a, hit_a = self.visit(level-1,index*2)
        b, hit_b = a, False
        if ((index*2+1) << (level-1)) < self.count:
            b, hit_b = self.visit(level-1,index*2+1)
            if a == b:
                raise ValueError("Ambiguous Core proof.")
        if hit_a or hit_b:
            self.siblings.append(display(b if hit_a else a))
        return digest(a+b), hit_a or hit_b

    def proof(self, txid, header, count):
        self.visit((self.count-1).bit_length(),0)
        if (self.header != header or count != self.count or self.index != len(self.hashes)
                or (self.bit+7)//8 != len(self.flags) or len(self.matches)!=1 or self.matches[0][1]!=txid):
            raise ValueError("Core proof does not match the requested transaction and header.")
        return dict(pos=self.matches[0][0], merkle=self.siblings)


class MerkleService(TransactionService):
    def inspect_proof(self, txid: str, full=False, subtree=None) -> dict:
        txid = identifier(txid.lower())
        result = dict(txid=txid, provider="Bitcoin Core" if self.core else "Blockstream Esplora", state="PROVIDER ERROR", header_trust="HEADER TRUST UNVERIFIED",
                      method="Ordered TXID reconstruction" if full else "Bitcoin double-SHA256 branch",
                      limitation="The header and active-chain mapping come from the selected provider. "
                                 "This check does not establish consensus or validate witness data.")
        try:
            self._check(txid, result, full, subtree)
        except (SourceError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            result["reason"] = str(exc) if isinstance(exc,(ValueError,SourceError)) else "Malformed provider data."
        result["verified_at"] = now()
        result["evidence_sha256"] = checksum(result)
        return result

    def _check(self, key, result, full, subtree):
        tx = self.provider.transaction(key)
        status = self.status(key)
        if not status["confirmed"] and not tx["confirmed"]:
            result.update(state="UNCONFIRMED TRANSACTION", confirmations=0)
            return
        block_hash = tx.get("block_hash")
        if not block_hash or status.get("block_hash") != block_hash or not status["confirmed"]:
            result.update(state="STALE BLOCK",reason="Inclusion changed during retrieval.")
            return
        block = self.provider.block(block_hash)
        height, count = block["height"], block["transaction_count"]
        result.update(block_hash=block_hash, height=height, count=count, metadata_root=block.get("merkle_root"))
        tip = self.tip()
        if height > tip or self.at_height(height) != block_hash or status.get("block_height") != height:
            result.update(state="STALE BLOCK", confirmations=0)
            return
        result["confirmations"] = tip-height+1
        header = (self.rpc("getblockheader",block_hash,False) if self.core else
                  self.provider.text(f"block/{block_hash}/header"))
        result.update(BlockHeaderVerifier.verify(header,block_hash))
        result.update(time_fields(result["timestamp"]))
        if not result["header_matches"] or block.get("merkle_root") != result["recorded_root"]:
            result.update(state="MERKLE PROOF FAILED",reason="Header hash or metadata root mismatch.")
            return
        if not count:
            result.update(state="PROOF UNAVAILABLE",reason="Missing transaction count.")
            return
        try:
            if full:
                ids = (self.rpc("getblock",block_hash,1)["tx"] if self.core else
                       self.get(f"block/{block_hash}/txids"))
                if len(ids) != count or ids.count(key) != 1:
                    raise ValueError("The ordered list does not identify a unique transaction.")
                tree = MerkleTree(ids)
                pos = ids.index(key)
                proof = dict(pos=pos, merkle=tree.branch(pos))
                result["full_root"] = tree.root
                if subtree:
                    result["children"] = tree.children(*subtree)
            elif self.core:
                raw = self.rpc("gettxoutproof",[key],block_hash)
                proof = CorePartialTree(raw).proof(key,header,count)
            else:
                proof = self.provider.get(key, "/merkle-proof")
                if proof and proof.get("block_height",height) != height:
                    raise ValueError("Proof height mismatch.")
            if not proof or "merkle" not in proof or "pos" not in proof:
                result.update(state="PROOF UNAVAILABLE")
                return
            result["proof"] = proof
            result.update(MerkleProofVerifier(key,proof["pos"],count,proof["merkle"]).calculate())
        except (UnknownTransaction, LookupError) as exc:
            result.update(state="PROOF UNAVAILABLE",reason=str(exc))
            return
        except SourceError as exc:
            unavailable = getattr(exc,"code",None) in (-5,-32601,-1)
            result.update(state="PROOF UNAVAILABLE" if unavailable else "PROVIDER ERROR",reason=str(exc))
            return
        except (ValueError, TypeError) as exc:
            result.update(state="MERKLE PROOF FAILED",reason=str(exc))
            return
        if self.at_height(height) != block_hash:
            result.update(state="STALE BLOCK",confirmations=0)
        elif result["calculated_root"] != result["recorded_root"] or (full and tree.root != result["recorded_root"]):
            result.update(state="MERKLE PROOF FAILED",reason="Calculated root mismatch.")
        else:
            result["state"] = "MERKLE PROOF VERIFIED"

