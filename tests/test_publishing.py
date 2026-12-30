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
    digest.learning_roadmap = "建议先读 #01 和 #02 建立可验证工程主线，再读 #03 对照单循环 Harness 哲学。"
    from ai_signal.models import (
        CitedReference,
        CommunitySignals,
        ConceptComparison,
        DeepDiveModule,
        MasteryQuestion,
        NewsBriefItem,
        StudyDossier,
    )

    digest.entries[0] = digest.entries[0].model_copy(
        update={
            "news_items": [
                NewsBriefItem(
                    category="开源与工具",
                    headline="Sand.ai 开源视频模型 MAGI-2",
                    summary="放出完整权重和推理代码。",
                    url="https://www.qbitai.com/example",
                    source_name="量子位",
                    heat_label="量子位",
                )
            ],
            "community_signals": CommunitySignals(
                views=18500,
                likes=620,
                comments=45,
                hn_points=142,
                hn_comments=68,
                hn_url="https://news.ycombinator.com/item?id=51089550",
                cited_papers_count=1,
                total_paper_citations=463,
                references=[
                    CitedReference(
                        kind="paper",
                        title="Transformers Learn Shortcuts to Automata",
                        url="https://arxiv.org/abs/2210.10749",
                        metric_label="2023 · 463 学术引用 (OpenAlex)",
                        metric_value=463,
                        year=2023,
                    )
                ],
                discussion_heat_score=8.7,
                proof_summary="YouTube 1.9万 播放 · 620 赞 · 45 评 · HN 142 分 / 68 评 · 关联 1 篇论文 (463 引用)",
            ),
            "study_dossier": StudyDossier(
                problem_context="大规模 AI 编码的核心瓶颈在于验收边界与反馈回路。",
                deep_modules=[
                    DeepDiveModule(
                        heading="按验证成本分层的信任阶梯",
                        timestamp="09:40",
                        seconds=580,
                        core_argument="只有具备确定性校验的变更才进入高自治合并通道。",
                        technical_details=["类型系统与不变量检查前置", "CI 反馈环压缩至分钟级"],
                        evidence_or_numbers="11,000 PR/月，回滚率 0.5%",
                    )
                ],
                tradeoff_matrix=[
                    ConceptComparison(
                        topic="代码审查模式",
                        approach_a="逐行人工 Review",
                        approach_b="契约/不变量自动验收",
                        tradeoff_verdict="高吞吐 AI 代码必须把品味前移到不变量与验证器。",
                    )
                ],
                pitfalls_and_antipatterns=["盲目提升自治度而不建确定性测试"],
                engineering_playbook=["为关键模块引入确定性静态检查与契约测试"],
                mastery_checks=[
                    MasteryQuestion(
                        question="为何 'All code is slop' 反而有助于提升交付质量？",
                        answer_key="迫使团队不再寄希望于单次生成完美，而是把质量保障收进自动化验证闭环。",
                    )
                ],
                glossary=["Software Factory: 以反馈闭环为核心的规模化 AI 交付体系"],
                estimated_study_minutes=15,
            )
        }
    )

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
    assert len(site_data["quality_definition"]["dimensions"]) == 6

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
    assert "深度研学讲义" in md_text
    assert "今日学习路线图" in md_text
    assert "引证来源与社区讨论" in md_text
    assert "463 学术引用" in md_text
    assert "今日要闻明细" in md_text
    assert "MAGI-2" in md_text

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
