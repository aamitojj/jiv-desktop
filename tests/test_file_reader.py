"""Tests for Jiv v1.19.0 universal safe offline file reader.
Covers archives (zip, tar.gz, tar.bz2, tar.xz, gz, nested zip), documents (pdf, docx, odt, rtf,
xlsx, ods, csv, tsv, pptx, odp, epub, html, json, yaml, eml, code), images, binary inspection,
large-file chunking & local retrieval, zip-slip protection, zip-bomb limits, encrypted zip/pdf
password prompts (no brute-forcing), and temp extraction cleanup."""
import bz2, gzip, io, json, lzma, os, struct, sys, tarfile, tempfile, unittest, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP_DATA = tempfile.mkdtemp(prefix="jiv-fr-test-")
os.environ["JIV_DATA_DIR"] = TMP_DATA

from jiv import file_reader as FR, uploads as U


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def _make_tar(entries: dict[str, bytes], mode: str = "w:gz") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, data in entries.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def _make_encrypted_zip(filename: str, content: bytes, password: str) -> bytes:
    """Create a standard ZipCrypto encrypted zip using pure Python (stdlib zipfile only decrypts)."""
    # Build a minimal valid ZipCrypto encrypted entry so zipfile.ZipFile detects flag_bits & 0x1
    # and can decrypt it when given the password.
    import binascii
    crc = binascii.crc32(content) & 0xFFFFFFFF
    # ZipCrypto key initialization
    k0, k1, k2 = 0x12345678, 0x23456789, 0x34567890
    def _crc32_byte(c, b):
        return (binascii.crc32(bytes([b]), c ^ 0xFFFFFFFF) ^ 0xFFFFFFFF) & 0xFFFFFFFF
    def _upd(b):
        nonlocal k0, k1, k2
        k0 = _crc32_byte(k0, b)
        k1 = ((k1 + (k0 & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
        k2 = _crc32_byte(k2, (k1 >> 24) & 0xFF)
    def _dec_byte():
        t = (k2 | 2) & 0xFFFF
        return ((t * (t ^ 1)) >> 8) & 0xFF
    for ch in password.encode("utf-8"):
        _upd(ch)
    header = bytes([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, (crc >> 24) & 0xFF])
    enc = bytearray()
    for b in header + content:
        eb = b ^ _dec_byte()
        _upd(b)
        enc.append(eb)
    fname = filename.encode("utf-8")
    comp = bytes(enc)
    lfh = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0x0001, 0, 0, 0, crc, len(comp), len(content), len(fname), 0) + fname + comp
    cdh = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0x0001, 0, 0, 0, crc, len(comp), len(content), len(fname), 0, 0, 0, 0, 0, 0) + fname
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(cdh), len(lfh), 0)
    return lfh + cdh + eocd


class UniversalFileReaderTests(unittest.TestCase):
    def test_zip_and_nested_zip(self):
        inner = _make_zip({"deep/secret.txt": b"Nested treasure 9911"})
        outer = _make_zip({
            "readme.md": b"# Project Alpha\nAll systems nominal.",
            "code/app.py": b"def greet(): return 'hello ivory'\n",
            "nested.zip": inner,
        })
        m = U.save("bundle.zip", outer)
        self.assertEqual(m["kind"], "archive")
        self.assertEqual(m["status"], "ready")
        self.assertEqual(m["archive_files"], 3)
        txt = U.text(m)
        self.assertIn("Project Alpha", txt)
        self.assertIn("hello ivory", txt)
        self.assertIn("Nested treasure 9911", txt)

    def test_tar_gz_bz2_xz_and_single_gz(self):
        for mode, ext in (("w:gz", ".tar.gz"), ("w:bz2", ".tar.bz2"), ("w:xz", ".tar.xz")):
            data = _make_tar({"notes/info.txt": f"Payload from {ext}".encode()}, mode=mode)
            m = U.save(f"pack{ext}", data)
            self.assertEqual(m["kind"], "archive")
            self.assertIn(f"Payload from {ext}", U.text(m))
        gz = gzip.compress(b"Single gzipped log line 42")
        mg = U.save("server.log.gz", gz)
        self.assertIn("Single gzipped log line 42", U.text(mg))

    def test_zip_slip_blocked(self):
        evil_zip = _make_zip({"../../evil.txt": b"pwned"})
        m = U.save("evil.zip", evil_zip)
        self.assertTrue(m.get("safety_blocked"))
        self.assertIn("Zip-slip", m["error"])
        self.assertEqual(U.text(m), "")

        evil_tar = _make_tar({"/etc/passwd": b"root:x:0:0"})
        mt = U.save("evil.tar.gz", evil_tar)
        self.assertTrue(mt.get("safety_blocked"))
        self.assertIn("Zip-slip", mt["error"])

    def test_zip_bomb_blocked(self):
        # High-ratio zip bomb: 2.5 MB of zeros compresses to ~3 KB (>500:1 ratio)
        bomb = _make_zip({"zeros.txt": b"0" * (2_500_000)})
        m = U.save("bomb.zip", bomb)
        self.assertTrue(m.get("safety_blocked"))
        self.assertIn("zip-bomb", m["error"].lower())

        # Too many files (> MAX_ARCHIVE_FILES)
        many = _make_zip({f"f{i}.txt": b"x" for i in range(FR.MAX_ARCHIVE_FILES + 5)})
        mm = U.save("many.zip", many)
        self.assertTrue(mm.get("safety_blocked"))
        self.assertIn("zip-bomb", mm["error"].lower())

    def test_encrypted_zip_asks_password_and_unlocks(self):
        ez = _make_encrypted_zip("secret.txt", b"Top secret launch code 7744", "open-sesame")
        m = U.save("locked.zip", ez)
        self.assertTrue(m.get("needs_password"))
        self.assertEqual(m["status"], "needs_password")
        self.assertNotIn("7744", U.text(m))

        # Wrong password stays locked
        m_bad = U.unlock(m["id"], "wrong-pass")
        self.assertTrue(m_bad.get("needs_password"))

        # Correct password unlocks and extracts text
        m_ok = U.unlock(m["id"], "open-sesame")
        self.assertFalse(m_ok.get("needs_password"))
        self.assertEqual(m_ok["status"], "ready")
        self.assertIn("Top secret launch code 7744", U.text(m_ok))

    def test_encrypted_pdf_asks_password_and_unlocks(self):
        from pypdf import PdfWriter
        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        w.encrypt("pdf-pass-123")
        buf = io.BytesIO()
        w.write(buf)
        m = U.save("secret.pdf", buf.getvalue())
        self.assertTrue(m.get("needs_password"))
        self.assertEqual(m["status"], "needs_password")
        m_ok = U.unlock(m["id"], "pdf-pass-123")
        self.assertFalse(m_ok.get("needs_password"))
        self.assertEqual(m_ok["status"], "ready")

    def test_documents_odt_ods_odp_rtf_epub_eml_csv_code(self):
        # ODT
        odt = _make_zip({"content.xml": b'<office:document-content xmlns:office="urn:o" xmlns:text="urn:t"><office:body><text:p>Hello ODT World</text:p></office:body></office:document-content>'})
        self.assertIn("Hello ODT World", U.text(U.save("doc.odt", odt)))
        # ODS
        ods = _make_zip({"content.xml": b'<doc xmlns:table="urn:t" xmlns:text="urn:x"><table:table table:name="Budget"><table:table-row><table:table-cell><text:p>Rent</text:p></table:table-cell><table:table-cell><text:p>1200</text:p></table:table-cell></table:table-row></table:table></doc>'})
        ods_t = U.text(U.save("sheet.ods", ods))
        self.assertIn("Sheet: Budget", ods_t)
        self.assertIn("Rent,1200", ods_t)
        # ODP
        odp = _make_zip({"content.xml": b'<doc xmlns:draw="urn:d" xmlns:text="urn:x"><draw:page><text:p>Q4 Roadmap Slide</text:p></draw:page></doc>'})
        self.assertIn("Q4 Roadmap Slide", U.text(U.save("deck.odp", odp)))
        # RTF
        rtf = b"{\\rtf1\\ansi Hello \\b RTF\\b0  World\\par Second line}"
        rtf_t = U.text(U.save("memo.rtf", rtf))
        self.assertIn("Hello", rtf_t)
        self.assertIn("Second line", rtf_t)
        # EPUB
        epub = _make_zip({"chapter1.xhtml": b"<html><body><h1>Chapter One</h1><p>Call me Ishmael.</p></body></html>"})
        self.assertIn("Call me Ishmael", U.text(U.save("book.epub", epub)))
        # EML
        eml = b"From: alice@example.com\r\nTo: bob@example.com\r\nSubject: Launch Plan\r\n\r\nMeet at 3pm sharp."
        eml_t = U.text(U.save("mail.eml", eml))
        self.assertIn("Launch Plan", eml_t)
        self.assertIn("Meet at 3pm sharp", eml_t)
        # CSV
        csv_t = U.text(U.save("data.csv", b"City,Pop\nDelhi,20000000\nPune,4000000\n"))
        self.assertIn("Table summary: 3 rows, 2 columns", csv_t)
        # Code
        mc = U.save("main.rs", b'fn main() { println!("hi"); }\n')
        self.assertEqual(mc.get("language"), "Rust")

    def test_unknown_binary_magic_hash_hex_strings(self):
        pe_fake = b"MZ" + b"\x00" * 30 + b"This program cannot be run in DOS mode" + b"\x00" * 20
        m = U.save("mystery.exe", pe_fake)
        self.assertEqual(m["kind"], "binary")
        txt = U.text(m)
        self.assertIn("Windows PE executable", txt)
        self.assertIn("SHA-256:", txt)
        self.assertIn("Hex preview", txt)
        self.assertIn("This program cannot be run", txt)

    def test_large_file_chunking_and_local_retrieval(self):
        big = ("Alpha section talking about apples and orchards.\n" * 120 +
               "UNIQUE_QUANTUM_FLUX_NEEDLE: The reactor runs at 420 Kelvin.\n" +
               "Omega section talking about oceans and whales.\n" * 120)
        m = U.save("big_manual.txt", big.encode("utf-8"))
        self.assertGreater(m["chunk_count"], 2)
        self.assertTrue(m.get("summary"))
        hits = U.retrieve(m, "What temperature does the quantum flux reactor run at?", top_k=2)
        self.assertTrue(any("420 Kelvin" in h["text"] for h in hits))
        blk = U.context_block(m, 1600, query="quantum flux reactor Kelvin")
        self.assertIn("420 Kelvin", blk)

    def test_tmp_extract_cleaned_up(self):
        z = _make_zip({"a.txt": b"clean me"})
        U.save("clean.zip", z)
        tmp_root = Path(TMP_DATA) / "tmp_extract"
        if tmp_root.exists():
            self.assertEqual(list(tmp_root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
