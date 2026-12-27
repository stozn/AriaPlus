# -*- coding: utf-8 -*-
"""
Pack the AriaPlus Chromium extension into a standard CRX3 package with a persistent
developer RSA key (so extension ID never changes across rebuilds).

Usage: python pack_crx.py
"""
import base64
import hashlib
import io
import json
import os
import struct
import zipfile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
EXT_DIR = os.path.join(BASE, 'extension')
KEY_PATH = os.path.join(BASE, 'local', 'signing', 'crx_private_key.pem')
LEGACY_KEY = os.path.join(BASE, 'crx_private_key.pem')
if not os.path.exists(KEY_PATH) and os.path.exists(LEGACY_KEY):
    KEY_PATH = LEGACY_KEY


def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def pb_field_bytes(field_no, data):
    return varint((field_no << 3) | 2) + varint(len(data)) + data


def load_or_create_key():
    if os.path.exists(KEY_PATH):
        with open(KEY_PATH, 'rb') as f:
            return serialization.load_pem_private_key(f.read(), password=None)
    os.makedirs(os.path.dirname(KEY_PATH), exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with open(KEY_PATH, 'wb') as f:
        f.write(key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ))
    return key


def build_crx():
    key = load_or_create_key()
    pub = key.public_key()
    spki_der = pub.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    b64_key = base64.b64encode(spki_der).decode('ascii')

    # Compute CRX ID (first 16 bytes of SHA256(SPKI), mapped to 'a'..'p')
    id_hex = hashlib.sha256(spki_der).hexdigest()[:32]
    crx_id_hex = id_hex  # hex digits mapped below
    ext_id = ''.join(chr(ord('a') + int(ch, 16)) for ch in crx_id_hex)

    # Inject "key" into manifest.json so unpacked & crx builds share the same ID
    manifest_path = os.path.join(EXT_DIR, 'manifest.json')
    manifest = json.load(open(manifest_path, 'r', encoding='utf-8'))
    manifest['key'] = b64_key
    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # Build clean zip archive in memory (excluding private keys or hidden junk)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(EXT_DIR):
            dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d != '__pycache__')
            for fn in sorted(files):
                if fn.startswith('.') or fn.endswith(('.pem', '.key', '.pyc')):
                    continue
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, EXT_DIR).replace('\\', '/')
                zf.write(full, rel)
    zip_bytes = buf.getvalue()

    # SignedData message: field 1 = crx_id (16 raw bytes)
    crx_id_raw = bytes.fromhex(id_hex)
    signed_data = pb_field_bytes(1, crx_id_raw)

    # CRX3 signature payload (per official crx3.proto: magic is "CRX3 SignedData\x00", no space)
    prefix = b'CRX3 SignedData\x00'
    payload = prefix + struct.pack('<I', len(signed_data)) + signed_data + zip_bytes
    signature = key.sign(payload, padding.PKCS1v15(), hashes.SHA256())

    proof = pb_field_bytes(1, spki_der) + pb_field_bytes(2, signature)
    header = pb_field_bytes(2, proof) + pb_field_bytes(10000, signed_data)

    crx_header = b'Cr24' + struct.pack('<II', 3, len(header)) + header
    os.makedirs(os.path.join(BASE, 'dist'), exist_ok=True)
    out_path = os.path.join(BASE, 'dist', f"AriaPlus_v{manifest.get('version', '1.0.0')}.crx")
    with open(out_path, 'wb') as f:
        f.write(crx_header + zip_bytes)

    # Verify by reading back and cryptographically verifying the actual file's signature
    with open(out_path, 'rb') as f:
        data = f.read()
    assert data[:4] == b'Cr24' and struct.unpack_from('<I', data, 4)[0] == 3
    hlen = struct.unpack_from('<I', data, 8)[0]
    read_hdr = data[12:12 + hlen]
    zip_part = data[12 + hlen:]

    # Re-extract sdata and signature from read_hdr via protobuf wire parser
    def _rv(b, p):
        s = 0
        v = 0
        while True:
            x = b[p]
            p += 1
            v |= (x & 0x7F) << s
            if not (x & 0x80):
                return v, p
            s += 7

    pos = 0
    r_spki = r_sig = r_sdata = None
    while pos < len(read_hdr):
        tag, pos = _rv(read_hdr, pos)
        ln, pos = _rv(read_hdr, pos)
        sub = read_hdr[pos:pos + ln]
        pos += ln
        if tag >> 3 == 2:
            p2 = 0
            while p2 < len(sub):
                t2, p2 = _rv(sub, p2)
                l2, p2 = _rv(sub, p2)
                v2 = sub[p2:p2 + l2]
                p2 += l2
                if t2 >> 3 == 1:
                    r_spki = v2
                elif t2 >> 3 == 2:
                    r_sig = v2
        elif tag >> 3 == 10000:
            r_sdata = sub

    verify_payload = (b'CRX3 SignedData\x00' + struct.pack('<I', len(r_sdata)) + r_sdata + zip_part)
    from cryptography.hazmat.primitives.serialization import load_der_public_key
    load_der_public_key(r_spki).verify(r_sig, verify_payload, padding.PKCS1v15(), hashes.SHA256())

    with zipfile.ZipFile(io.BytesIO(zip_part)) as zf:
        assert zf.testzip() is None
        assert 'manifest.json' in zf.namelist()
        names = zf.namelist()

    print('CRX3 saved to:', out_path)
    print('Size:', os.path.getsize(out_path), 'bytes')
    print('Extension ID:', ext_id)
    print('Files packed:', names)


if __name__ == '__main__':
    build_crx()
