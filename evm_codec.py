"""Read-only Ethereum data decoding. Web3.py handles arbitrary verified ABIs."""
import re
from functools import lru_cache

try:
    from web3 import Web3
except ImportError:
    Web3 = None

MASK = (1 << 64)-1
ROTATIONS = (0,1,62,28,27,36,44,6,55,20,3,10,43,25,39,41,45,15,21,8,18,2,61,56,14)
ROUNDS = (0x1,0x8082,0x800000000000808a,0x8000000080008000,0x808b,0x80000001,
          0x8000000080008081,0x8000000000008009,0x8a,0x88,0x80008009,0x8000000a,
          0x8000808b,0x800000000000008b,0x8000000000008089,0x8000000000008003,
          0x8000000000008002,0x8000000000000080,0x800a,0x800000008000000a,
          0x8000000080008081,0x8000000000008080,0x80000001,0x8000000080008008)


def rotate(v, n):
    return ((v << n) | (v >> (64-n))) & MASK


def keccak(data: bytes) -> bytes:
    if Web3:
        return bytes(Web3.keccak(data))
    # Keccak-f[1600] with Ethereum padding, distinct from FIPS SHA3-256.
    padded = bytearray(data)
    padded.append(1)
    padded.extend(bytes((-len(padded)) % 136))
    padded[-1] |= 128
    a = [0]*25
    for start in range(0,len(padded),136):
        for i in range(17):
            pos = start+8*i
            a[i] ^= int.from_bytes(padded[pos:pos+8],"little")
        for rc in ROUNDS:
            c = [a[x]^a[x+5]^a[x+10]^a[x+15]^a[x+20] for x in range(5)]
            b = [0]*25
            for i, rot in enumerate(ROTATIONS):
                x, y = i%5, i//5
                v = a[i]^c[x-1]^rotate(c[(x+1)%5],1)
                b[y+5*((2*x+3*y)%5)] = rotate(v,rot)
            for i in range(25):
                row = i-i%5
                a[i] = b[i]^((~b[row+(i+1)%5]) & b[row+(i+2)%5])
            a[0] ^= rc
    return b"".join(v.to_bytes(8,"little") for v in a[:4])


@lru_cache(maxsize=128)
def signature(name):
    return "0x"+keccak(name.encode()).hex()


def uint(v):
    if isinstance(v, str) and re.fullmatch("0x[0-9a-fA-F]+",v):
        return int(v,16)
    if type(v) is int and v>=0:
        return v
    raise ValueError("Invalid Ethereum quantity.")


def checked(value, length=40):
    if not isinstance(value,str) or not re.fullmatch("0x[0-9a-fA-F]{"+str(length)+"}",value):
        raise ValueError("Expected an Ethereum address or transaction hash beginning with 0x.")
    return value.lower()


def raw(data):
    if not isinstance(data,str) or not re.fullmatch("0x(?:[0-9a-fA-F]{2})*",data):
        raise ValueError("Malformed hexadecimal data.")
    return bytes.fromhex(data[2:])


def amount(value, decimals):
    if decimals is None:
        return None
    if not 0 <= decimals <= 255:
        raise ValueError("Invalid token precision.")
    if decimals == 0:
        return str(value)
    digits = str(value).zfill(decimals+1)
    return (digits[:-decimals]+"."+digits[-decimals:]).rstrip("0").rstrip(".")


def word(data, offset):
    if offset < 0 or offset+32 > len(data) or offset%32:
        raise ValueError("Invalid ABI word.")
    return int.from_bytes(data[offset:offset+32],"big")


def decode(types, data):
    if Web3:
        return Web3().codec.decode(types,data)
    result = []
    for i,t in enumerate(types):
        val = word(data,32*i)
        if t=="address":
            if val >= 1<<160:
                raise ValueError("Invalid ABI address.")
            val = f"0x{val:040x}"
        elif t=="bool":
            if val not in (0,1):
                raise ValueError("Invalid boolean.")
            val = bool(val)
        elif t in ("string","bytes","uint256[]","bytes[]"):
            if val < len(types)*32:
                raise ValueError("Invalid ABI offset.")
            n = word(data,val)
            pos = val+32
            if t.endswith("[]"):
                if n>4096 or pos+n*32>len(data):
                    raise ValueError("Array out of bounds.")
                val = decode([t[:-2]]*n,data[pos:])
            else:
                if pos+n>len(data):
                    raise ValueError("Data out of bounds.")
                val = data[pos:pos+n]
                if t=="string":
                    val = val.decode()
        elif t.startswith("int"):
            val = val-(1<<256) if val>>255 else val
        elif not t.startswith("uint"):
            raise ValueError("Web3.py required for this ABI type.")
        result.append(val)
    return result


def portable(value):
    if isinstance(value,bytes):
        return "0x"+value.hex()
    if isinstance(value,dict):
        return {k:portable(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)):
        return [portable(v) for v in value]
    return str(value) if type(value) is int else value


class ContractABIDecoder:
    candidates = ("transfer(address,uint256)", "transferFrom(address,address,uint256)",
                  "approve(address,uint256)", "swap(uint256,uint256,address,bytes)",
                  "swap(address,bool,int256,uint160,bytes)", "deposit()", "deposit(uint256)",
                  "withdraw(uint256)", "mint(address,uint256)", "mint(uint256)", "burn(uint256)",
                  "burn(address,uint256)", "burn(address)", "multicall(bytes[])",
                  "multicall(uint256,bytes[])", "execute(bytes,bytes[])", "execute(bytes,bytes[],uint256)",
                  "safeTransferFrom(address,address,uint256)", "safeTransferFrom(address,address,uint256,uint256,bytes)",
                  "execute(address,uint256,bytes)")

    def parse(self, calldata: str, abi=None):
        raw(calldata)
        selector = calldata[:10].lower() if len(calldata)>=10 else None
        result = dict(selector=selector, name=None, parameters=None, confidence="Unknown", input=calldata)
        if not selector:
            return result
        if abi and Web3:
            try:
                fn, values = Web3().eth.contract(abi=abi).decode_function_input(calldata)
                return dict(result, name=fn.fn_name, parameters=portable(values), confidence="Explorer ABI match")
            except Exception:
                result["abi_warning"] = "Unable to decode with supplied ABI."
        for candidate in self.candidates:
            if signature(candidate)[:10] == selector:
                name, args = candidate[:-1].split("(")
                try:
                    params = decode(args.split(",") if args else [], raw("0x"+calldata[10:]))
                    result.update(name=name, parameters=portable(params), signature=candidate,
                                  confidence="Unverified selector candidate")
                except Exception:
                    result["abi_warning"] = "Arguments inconsistent with candidate."
                break
        return result


class EthereumTrieVerifier:
    """Check EIP-1186 account and storage paths against one provider state root."""
    @staticmethod
    def verify(proof: dict, root: str, address: str, slots: list[str]) -> dict:
        try:
            import rlp
            from trie import HexaryTrie
        except ImportError:
            return dict(state="UNAVAILABLE", reason="Install trie and rlp to verify Ethereum state paths.")
        def path(node_root, key, nodes):
            return HexaryTrie.get_from_proof(node_root,keccak(key),[rlp.decode(raw(n)) for n in nodes])
        try:
            if checked(proof["address"]) != checked(address):
                raise ValueError
            account = path(raw(checked(root,64)),raw(address),proof["accountProof"])
            expected = rlp.encode([uint(proof["nonce"]),uint(proof["balance"]),
                                   raw(checked(proof["storageHash"],64)),raw(checked(proof["codeHash"],64))])
            if account != expected:
                if not account and expected == rlp.encode([0,0,keccak(rlp.encode(b"")),keccak(b"")]):
                    return dict(state="ACCOUNT ABSENCE VERIFIED", storage="Unavailable for absent account")
                raise ValueError
            entries = proof["storageProof"]
            if sorted(uint(x["key"]) for x in entries) != sorted(map(uint,slots)):
                raise ValueError
            for entry in entries:
                value = path(raw(proof["storageHash"]),uint(entry["key"]).to_bytes(32,"big"),entry["proof"])
                number = uint(entry["value"])
                if value != (rlp.encode(number) if number else b""):
                    raise ValueError
            return dict(state="ACCOUNT AND STORAGE PATHS VERIFIED", slots=len(entries))
        except Exception:
            return dict(state="PROOF FAILED",reason="Malformed or inconsistent EIP-1186 state proof.")

