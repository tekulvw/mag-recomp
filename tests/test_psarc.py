import hashlib
import struct
import unittest
import zlib
from tools import psarc


def archive():
    chunks=[b'/settings.lua\n/asset.bin\n', b'UseNPTicket = true\n'*30, bytes(range(200))]
    stored=[min((c,zlib.compress(c)),key=len) for c in chunks]
    toc=32+30*len(chunks)+2*len(chunks)
    data=bytearray(struct.pack('>4sI4sIIIII',b'PSAR',0x10003,b'zlib',toc,30,len(chunks),65536,2))
    offset=toc
    for i,(raw,encoded) in enumerate(zip(chunks,stored)):
        data+=bytes(16)+i.to_bytes(4,'big')+len(raw).to_bytes(5,'big')+offset.to_bytes(5,'big')
        offset+=len(encoded)
    data+=b''.join(len(c).to_bytes(2,'big') for c in stored)+b''.join(stored)
    return bytes(data)


def multiblock_archive():
    chunks = [b'/large.bin\n/asset.bin\n', b'a' * 65536 + bytes(range(251)) * 9,
              b'unrelated asset']
    encoded, rows, index = [], [], 0
    toc = 32 + 30 * len(chunks) + 2 * 4
    offset = toc
    for raw in chunks:
        blocks = [raw[i:i + 65536] for i in range(0, len(raw), 65536)]
        stored = [min((block, zlib.compress(block)), key=len) for block in blocks]
        rows.append(bytes(16) + index.to_bytes(4, 'big') + len(raw).to_bytes(5, 'big') + offset.to_bytes(5, 'big'))
        index += len(blocks); offset += sum(map(len, stored)); encoded.extend(stored)
    sizes = b''.join((len(block) if len(block) < 65536 else 0).to_bytes(2, 'big') for block in encoded)
    return (struct.pack('>4sI4sIIIII', b'PSAR', 0x10003, b'zlib', toc, 30, len(chunks), 65536, 2)
            + b''.join(rows) + sizes + b''.join(encoded))


class PsarcTests(unittest.TestCase):
    def test_multiblock_same_size_append_preserves_every_unrelated_member(self):
        source = multiblock_archive()
        entries, names, extract, start, width, bs = psarc.parse(source)
        original = [extract(i) for i in range(len(entries))]
        payload = b'b' * len(original[1])
        result, report = psarc.replace_same_size_blocks(source, '/large.bin', payload)
        after_entries, after_names, after_extract, *_ = psarc.parse(result)
        self.assertEqual(after_names, names)
        self.assertEqual(after_entries[1][:2], entries[1][:2])
        self.assertEqual(after_entries[1][2], len(source))
        self.assertEqual(after_entries[1][3], 2)
        self.assertEqual([after_extract(i) for i in range(3)], [original[0], payload, original[2]])
        self.assertEqual(report['members_verified'], 3)
        self.assertEqual(report['unrelated_members_unchanged'], 2)
        self.assertEqual(report['blocks_replaced'], 2)
        self.assertEqual(source, multiblock_archive())
        allowed = set(range(32 + 30 + 25, 32 + 60)) | set(range(start + width, start + 3 * width))
        self.assertTrue(all(result[i] == byte for i, byte in enumerate(source) if i not in allowed))

    def test_multiblock_rejects_resize_missing_member_and_shared_index(self):
        source = multiblock_archive(); entries, names, extract, *_ = psarc.parse(source)
        with self.assertRaises(ValueError): psarc.replace_same_size_blocks(source, '/large.bin', extract(1)[:-1])
        with self.assertRaises(ValueError): psarc.replace_same_size_blocks(source, '/missing', extract(1))
        shared = bytearray(source)
        shared[32 + 2 * 30 + 16:32 + 2 * 30 + 20] = (2).to_bytes(4, 'big')
        shared[32 + 2 * 30 + 25:32 + 2 * 30 + 30] = entries[1][2].to_bytes(5, 'big')
        with self.assertRaisesRegex(ValueError, 'shares'):
            psarc.replace_same_size_blocks(bytes(shared), '/large.bin', extract(1))

    def test_multiblock_verifies_unrelated_decoding_and_raw_full_blocks(self):
        source = multiblock_archive(); entries, names, extract, *_ = psarc.parse(source)
        # Deterministic incompressible bytes force the full-block size-table sentinel.
        data = bytearray(); counter = 0
        while len(data) < len(extract(1)):
            data.extend(hashlib.sha256(str(counter).encode()).digest()); counter += 1
        payload = bytes(data[:len(extract(1))])
        result, _ = psarc.replace_same_size_blocks(source, '/large.bin', payload)
        self.assertEqual(psarc.parse(result)[2](1), payload)
        corrupt = bytearray(source); corrupt[entries[0][2]] ^= 0xff
        with self.assertRaises((ValueError, zlib.error, UnicodeError)):
            psarc.replace_same_size_blocks(bytes(corrupt), '/large.bin', payload)

    def test_original_one_block_replacer_still_rejects_multiblock_target(self):
        source = multiblock_archive(); payload = psarc.parse(source)[2](1)
        with self.assertRaisesRegex(ValueError, 'one block'):
            psarc.replace(source, '/large.bin', payload)

    def test_replace_preserves_unrelated_members_and_records_identity(self):
        source=archive(); payload=b'UseNPTicket = false\n'
        result,report=psarc.replace(source,'/settings.lua',payload)
        entries,names,extract,*_=psarc.parse(result)
        self.assertEqual(extract(1),payload)
        self.assertEqual(extract(2),bytes(range(200)))
        self.assertEqual(extract(0),b'/settings.lua\n/asset.bin\n')
        self.assertEqual(report['source_sha256'],hashlib.sha256(source).hexdigest())
        self.assertEqual(report['unrelated_members_unchanged'],2)
        self.assertEqual(source,archive())

    def test_reject_missing_oversize_and_shared_blocks(self):
        with self.assertRaises(ValueError):psarc.replace(archive(),'/missing',b'x')
        with self.assertRaises(ValueError):psarc.replace(archive(),'/settings.lua',b'x'*65537)
        data=bytearray(archive());data[32+2*30+16:32+2*30+20]=(1).to_bytes(4,'big')
        with self.assertRaises(ValueError):psarc.replace(bytes(data),'/settings.lua',b'x')

    def test_reject_truncation_and_bad_header(self):
        for source in [archive()[:31],archive()[:100],b'NPD '+archive()[4:]]:
            with self.subTest(size=len(source)):
                with self.assertRaises(ValueError):psarc.parse(source)
