import json
import xml.etree.ElementTree as ET
from pathlib import Path

from ai_signal.config import load_config
from ai_signal.models import DailyDigest
from ai_signal.publishing.feed import write_feeds
from ai_signal.publishing.markdown_archive import write_markdown_archive
from ai_signal.publishing.site_builder import build_static_site

ROOT = Path(__file__).resolve().parent.parent


def test_build_site_feeds_and_archive_end_to_end(tmp_path: Path) -> None:
    cfg = load_config(ROOT)
    cfg.site_dir = tmp_path / "site"
    cfg.archive_dir = tmp_path / "archive"

    sample_raw = json.loads((ROOT / "data" / "sample_digest.json").read_text(encoding="utf-8"))
    digest = DailyDigest.model_validate(sample_raw)

    index_path = build_static_site([digest], cfg)
    atom_path, rss_path = write_feeds([digest], cfg)
    md_paths = write_markdown_archive([digest], cfg.archive_dir)

    assert index_path.exists()
    assert (cfg.site_dir / ".nojekyll").exists()
    assert (cfg.site_dir / "CNAME").read_text(encoding="utf-8").strip() == "blog.vinividivici.top"
    assert (cfg.site_dir / "assets" / "styles.css").exists()
    assert (cfg.site_dir / "assets" / "app.js").exists()

    # Validate digests.json includes quality_definition and 10 entries
    site_data = json.loads((cfg.site_dir / "data" / "digests.json").read_text(encoding="utf-8"))
    assert site_data["site"]["custom_domain"] == "blog.vinividivici.top"
    assert len(site_data["digests"][0]["entries"]) == 10
    assert len(site_data["quality_definition"]["dimensions"]) == 5

    # Validate Atom XML
    atom_root = ET.fromstring(atom_path.read_text(encoding="utf-8"))
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    atom_entries = atom_root.findall("atom:entry", ns)
    assert len(atom_entries) == 10
    assert "blog.vinividivici.top" in atom_path.read_text(encoding="utf-8")

    # Validate RSS 2.0 XML
    rss_root = ET.fromstring(rss_path.read_text(encoding="utf-8"))
    rss_items = rss_root.findall("./channel/item")
    assert len(rss_items) == 10

    # Validate Markdown archive
    assert any(p.name == "2026-12-28.md" for p in md_paths)
    assert any(p.name == "README.md" for p in md_paths)
    md_text = (cfg.archive_dir / "2026-12-28.md").read_text(encoding="utf-8")
    assert "Lauren Tan" in md_text
    assert "GPU MODE" in md_text

    # Validate generated JS syntax if node is installed
    import shutil
    import subprocess

    if shutil.which("node"):
        proc = subprocess.run(
            ["node", "--check", str(cfg.site_dir / "assets" / "app.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Generated app.js syntax error: {proc.stderr}"
