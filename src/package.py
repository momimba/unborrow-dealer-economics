"""Bundle only this study, with a reproducible manifest and no parent project files."""

import csv
import hashlib
import re
import subprocess
import sys
import zipfile

from PIL import Image
from pypdf import PdfReader

from market import ROOT, read


def digest(b):
    return hashlib.sha256(b).hexdigest()


def deliver():
    report = ROOT / "output/pdf/unborrow-dealer-economics.pdf"
    pdf = PdfReader(report)
    assert len(pdf.pages) == len(pdf.outline) == 6
    expected = [
        ("Dealer Economics", "60/60", "Indicative quotes only"),
        ("EXACT_OUT", "10,000", "59 of 60", "47 all-routes"),
        (
            "Borrower premium",
            "Median dealer profit",
            "0.50 USDC",
            "+0.345 USDC",
            "1.50 to 2.46",
            "6.51 to 7.47",
        ),
        ("EXACT_IN", "10,000", "55/60", "54/60", "PLUS5"),
        ("AXIS", "unfeasible", "45.77 USDC", "100.00 bp", "18/30"),
        ("12.6-hour", "42/60", "0/540", "trade execution nor borrower demand", "python3 -B verify.py"),
    ]
    for i, (p, phrases) in enumerate(zip(pdf.pages, expected, strict=True), 1):
        text = p.extract_text()
        assert (p.mediabox.width, p.mediabox.height) == (612, 792)
        assert f"{i:02d} / 06" in text
        for phrase in phrases:
            assert phrase in text, (i, phrase)
        assert "NaN" not in text and "None" not in text and "undefined" not in text
        faces = [f.get_object() for f in p["/Resources"]["/Font"].values()]
        assert all("/FontFile2" in face["/FontDescriptor"] for face in faces)
        assert {face["/BaseFont"].split("+")[-1] for face in faces} == {
            "OverusedGrotesk-Regular",
            "OverusedGrotesk-Medium",
            "LTSuperiorMono-Regular",
        }
        for a in p.get("/Annots", []):
            ann = a.get_object()
            assert ann["/A"]["/URI"].startswith("https://")
            x1, y1, x2, y2 = ann["/Rect"]
            assert 0 < x1 < x2 < 612 and 0 < y1 < y2 < 792
    for f in ("route_cost", "dealer_margin"):
        with Image.open(ROOT / "charts" / (f + ".png")) as im:
            assert im.size == (1740, 858)
            im.verify()
    counts = read(ROOT / "checks/replay.json")["counts"]
    for k, n in counts.items():
        with (ROOT / f"data/{k}.csv").open(encoding="utf8") as fp:
            assert len(list(csv.DictReader(fp))) == n
    for f in ROOT.glob("*.md"):
        for link in re.findall(r"\]\(([^)]+)\)", f.read_text()):
            if not link.startswith("https://"):
                assert (ROOT / link.split("#")[0]).is_file(), link
    files = [report, ROOT / "LICENSE", ROOT / "NOTICE", ROOT / ".gitignore", ROOT / ".gitattributes"]
    for pattern in (
        "*.md",
        "verify.py",
        "assumptions.json",
        "data/*.csv",
        "raw/*.json",
        "raw/w??/context.json",
        "raw/w??/constant_product.json",
        "raw/w??/*.json.gz",
        "raw/axis/w??/*.json.gz",
        "raw/staging/w??/*.json.gz",
        "src/*.py",
        "src/*.mjs",
        "src/form.html",
        "charts/*.png",
        "checks/*.json",
        "requirements.txt",
    ):
        files.extend(ROOT.glob(pattern))
    assert all(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(ROOT) for p in files)
    evidence = {}
    for file in sorted(files):
        name = file.relative_to(ROOT).as_posix()
        assert name not in evidence
        b = file.read_bytes()
        if "raw/" in name and name.endswith(".gz"):
            import gzip

            check = gzip.decompress(b)
        else:
            check = b
        for pattern in (
            rb"/Users/[a-zA-Z]",
            rb"Authorization: Bearer [A-Za-z0-9]",
            rb"-{3}BEGIN PRIVATE KEY",
            rb"Cookie: [a-zA-Z]",
            rb"apiKey=[a-zA-Z0-9]",
            rb"\bsk_[A-Za-z0-9]{12,}",
        ):
            assert not re.search(pattern, check), name
        evidence[name] = digest(b)
    for name, h in read(ROOT / "checks/frozen.json")["sha256"].items():
        assert evidence[name] == h, name
    manifest = ROOT / "SHA256SUMS"
    manifest.write_bytes("".join(f"{v}  {k}\n" for k, v in evidence.items()).encode("utf-8"))
    subprocess.run([sys.executable, "-B", "-S", "verify.py"], cwd=ROOT, check=True)
    pack = ROOT.parent / (ROOT.name + ".zip")
    pending = pack.with_suffix(".zip.tmp")
    prefix = ROOT.name + "/"
    with zipfile.ZipFile(pending, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in [*evidence, "SHA256SUMS"]:
            info = zipfile.ZipInfo(prefix + name, date_time=(2026, 12, 30, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            z.writestr(
                info, (ROOT / name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9
            )
    with zipfile.ZipFile(pending) as z:
        assert z.testzip() is None
        for name, h in evidence.items():
            assert digest(z.read(prefix + name)) == h
    pending.replace(pack)
    print(pack.name, len(files) + 1, "files", pack.stat().st_size, "bytes", digest(pack.read_bytes()))


if __name__ == "__main__":
    deliver()
