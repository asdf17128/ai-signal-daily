from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from pathlib import Path

from ai_signal.config import load_config
from ai_signal.curation.llm_client import UnifiedLLMClient
from ai_signal.curation.pipeline import polish_digest_prose, run_curation_pipeline
from ai_signal.models import DailyDigest, PodcastSegment
from ai_signal.podcast.distribution import generate_and_write_promo_pack
from ai_signal.podcast.scriptwriter import generate_podcast_script_bundle
from ai_signal.podcast.synthesizer import synthesize_and_master_episode
from ai_signal.publishing.feed import write_feeds
from ai_signal.publishing.markdown_archive import write_markdown_archive
from ai_signal.publishing.podcast_feed import write_podcast_feed
from ai_signal.publishing.site_builder import build_static_site
from ai_signal.storage import StateStore


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _deploy_blog(root_dir: Path) -> int:
    script = root_dir / "scripts" / "deploy-blog.sh"
    if not script.exists():
        print(f"Deploy script not found: {script}", file=sys.stderr)
        return 1
    proc = subprocess.run(["bash", str(script)], cwd=root_dir, check=False)
    return int(proc.returncode)


def cmd_deploy(args: argparse.Namespace) -> int:
    config = load_config(args.root)
    return _deploy_blog(config.root_dir)


def cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.root)
    store = StateStore(config.state_dir)
    digest = run_curation_pipeline(
        config,
        store,
        target_date=args.date,
        use_llm=not args.no_llm,
        skip_radar=args.skip_radar,
    )
    digests = store.load_all_digests()
    build_static_site(digests, config)
    write_feeds(digests, config)
    write_podcast_feed(digests, config)
    write_markdown_archive(digests, config.archive_dir)

    print(
        f"✓ Issue #{digest.issue_number:03d} ({digest.date}) built: "
        f"{len(digest.entries)} entries selected "
        f"(ingested={digest.stats.ingested_total}, "
        f"stage1={digest.stats.after_stage1_triage}, "
        f"transcripts={digest.stats.transcripts_fetched}, "
        f"tokens={digest.stats.prompt_tokens}+{digest.stats.completion_tokens})"
    )
    if getattr(args, "deploy", False):
        return _deploy_blog(config.root_dir)
    return 0


def cmd_polish(args: argparse.Namespace) -> int:
    config = load_config(args.root)
    store = StateStore(config.state_dir)
    dig_path = config.state_dir / "digests" / f"{args.date}.json"
    if not dig_path.exists():
        print(f"Digest not found: {dig_path}", file=sys.stderr)
        return 1
    digest = DailyDigest.model_validate(json.loads(dig_path.read_text(encoding="utf-8")))
    polished = polish_digest_prose(digest, config, store)
    digests = store.load_all_digests()
    index_path = build_static_site(digests, config)
    write_feeds(digests, config)
    write_podcast_feed(digests, config)
    write_markdown_archive(digests, config.archive_dir)
    print(f"✓ Polished Issue #{polished.issue_number:03d} ({polished.date}) — site rebuilt at {index_path}")
    if getattr(args, "deploy", False):
        return _deploy_blog(config.root_dir)
    return 0


def _build_llm_client(config) -> UnifiedLLMClient:
    return UnifiedLLMClient(
        provider=config.llm_provider,
        api_key=config.llm_api_key,
        model=config.llm_model,
        base_url=config.llm_base_url,
        timeout=config.llm_timeout,
        use_json_mode=config.llm_use_json_mode,
        extra_body=config.llm_extra_body,
    )


def _build_podcast_editor_client(config) -> UnifiedLLMClient | None:
    if not config.podcast_editor_configured:
        return None
    return UnifiedLLMClient(
        provider=config.podcast_editor_provider,
        api_key=config.podcast_editor_api_key or config.llm_api_key,
        model=config.podcast_editor_model,
        base_url=config.podcast_editor_base_url,
        timeout=config.llm_timeout,
        use_json_mode=True,
    )


def cmd_podcast(args: argparse.Namespace) -> int:
    config = load_config(args.root)
    store = StateStore(config.state_dir)
    dig_path = config.state_dir / "digests" / f"{args.date}.json"
    if not dig_path.exists():
        print(f"Digest not found: {dig_path}", file=sys.stderr)
        return 1
    digest = DailyDigest.model_validate(json.loads(dig_path.read_text(encoding="utf-8")))

    if getattr(args, "promo_only", False):
        if digest.podcast is None:
            print(f"No podcast episode found in {dig_path}; synthesize first.", file=sys.stderr)
            return 1
        llm = _build_llm_client(config) if config.llm_configured else None
        try:
            promo_path = generate_and_write_promo_pack(digest, digest.podcast, config, llm=llm)
        finally:
            if llm is not None:
                llm.close()
        updated_pod = digest.podcast.model_copy(update={"promo_rel_path": f"archive/{promo_path.name}"})
        store.save_digest(digest.model_copy(update={"podcast": updated_pod}))
        print(f"✓ Generated daily growth promo pack -> {promo_path}")
        return 0

    script_cache = config.state_dir / "cache_tmp" / "podcast" / digest.date / "script.json"
    script_cache.parent.mkdir(parents=True, exist_ok=True)

    listener_q = ""
    editorial_audit: dict = {}

    if args.reuse_script and script_cache.exists():
        cached = json.loads(script_cache.read_text(encoding="utf-8"))
        ep_title = str(cached["episode_title"])
        ep_summary = str(cached["episode_summary"])
        listener_q = str(cached.get("listener_question") or "")
        editorial_audit = dict(cached.get("editorial_audit") or {})
        segments = [PodcastSegment.model_validate(s) for s in cached["segments"]]
        print(f"✓ Reusing cached podcast script ({len(segments)} segments, {sum(len(s.text) for s in segments)} chars)")
    else:
        if not config.llm_configured:
            print("LLM is not configured; cannot write podcast script.", file=sys.stderr)
            return 1
        llm = _build_llm_client(config)
        editor_llm = _build_podcast_editor_client(config)
        try:
            bundle = generate_podcast_script_bundle(
                digest,
                config,
                llm,
                editor_llm=editor_llm,
                enable_web_enrichment=not getattr(args, "no_enrich", False),
            )
        finally:
            llm.close()
            if editor_llm is not None:
                editor_llm.close()
        ep_title = bundle.episode_title
        ep_summary = bundle.episode_summary
        listener_q = bundle.listener_question
        editorial_audit = bundle.editorial_audit
        segments = bundle.segments
        script_cache.write_text(
            json.dumps(
                {
                    "episode_title": ep_title,
                    "episode_summary": ep_summary,
                    "listener_question": listener_q,
                    "editorial_audit": editorial_audit,
                    "segments": [s.model_dump(mode="json") for s in segments],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(
            f"✓ Wrote 声动早咖啡-grade podcast script -> {script_cache} "
            f"({len(segments)} segments, {sum(len(s.text) for s in segments)} chars, audit_passed={editorial_audit.get('passed')})"
        )

    if args.script_only:
        return 0

    episode = synthesize_and_master_episode(
        digest,
        ep_title,
        ep_summary,
        segments,
        config,
        listener_question=listener_q,
        editorial_audit=editorial_audit,
    )

    # Strictly sequential (after all TTS worker subprocesses exited): generate multi-channel promo pack
    llm_promo = _build_llm_client(config) if config.llm_configured else None
    try:
        promo_path = generate_and_write_promo_pack(digest, episode, config, llm=llm_promo)
    finally:
        if llm_promo is not None:
            llm_promo.close()
    episode = episode.model_copy(update={"promo_rel_path": f"archive/{promo_path.name}"})

    updated = digest.model_copy(update={"podcast": episode})
    store.save_digest(updated)

    digests = store.load_all_digests()
    build_static_site(digests, config)
    write_feeds(digests, config)
    pod_rss = write_podcast_feed(digests, config)
    write_markdown_archive(digests, config.archive_dir)
    print(
        f"✓ Produced Podcast EP #{digest.issue_number:03d}: {episode.episode_title} "
        f"({episode.duration_seconds // 60}m{episode.duration_seconds % 60:02d}s, "
        f"{episode.audio_bytes / 1024 / 1024:.2f} MB)"
    )
    print(f"  Podcast RSS: {pod_rss}")
    print(f"  Promo pack:  {promo_path}")
    if getattr(args, "deploy", False):
        return _deploy_blog(config.root_dir)
    return 0


def cmd_build_site(args: argparse.Namespace) -> int:
    config = load_config(args.root)
    store = StateStore(config.state_dir)
    digests = store.load_all_digests()
    index_path = build_static_site(digests, config)
    atom_path, rss_path = write_feeds(digests, config)
    pod_path = write_podcast_feed(digests, config)
    write_markdown_archive(digests, config.archive_dir)
    print(f"✓ Built static site ({len(digests)} issues): {index_path}")
    print(f"  Atom feed:    {atom_path}")
    print(f"  RSS feed:     {rss_path}")
    print(f"  Podcast RSS:  {pod_path}")
    if getattr(args, "deploy", False):
        return _deploy_blog(config.root_dir)
    return 0


def cmd_seed_demo(args: argparse.Namespace) -> int:
    config = load_config(args.root)
    store = StateStore(config.state_dir)
    sample_path = config.root_dir / "data" / "sample_digest.json"
    if not sample_path.exists():
        print(f"Sample file not found: {sample_path}", file=sys.stderr)
        return 1
    raw = json.loads(sample_path.read_text(encoding="utf-8"))
    digest = DailyDigest.model_validate(raw)
    store.save_digest(digest)
    store.mark_published(digest.entries, digest.date)
    digests = store.load_all_digests()
    index_path = build_static_site(digests, config)
    write_feeds(digests, config)
    write_markdown_archive(digests, config.archive_dir)
    print(f"✓ Seeded Issue #{digest.issue_number:03d} ({digest.date}) with {len(digest.entries)} entries.")
    print(f"  Site built at: {index_path}")
    return 0


def cmd_validate_config(args: argparse.Namespace) -> int:
    config = load_config(args.root)
    print(f"✓ profile.yaml valid: {len(config.profile.tracks)} tracks, target={config.profile.selection.daily_target}/day")
    print(
        f"✓ sources.yaml valid: {len(config.sources.youtube_channels)} YouTube channels, "
        f"{len(config.sources.podcasts)} podcasts"
    )
    print(
        f"✓ watchlist.yaml valid: {len(config.watchlist.people_radar.people)} VIP people, "
        f"{len(config.watchlist.topic_radar.queries)} topic queries, "
        f"HN enabled={config.watchlist.community_discovery.hacker_news.enabled}"
    )
    print(
        f"✓ LLM config: provider={config.llm_provider}, model={config.llm_model}, "
        f"base_url={config.llm_base_url or '(default)'}, ready={config.llm_configured}, "
        f"json_mode={config.llm_use_json_mode}, extra_body={config.llm_extra_body or {}}"
    )
    print(
        f"✓ Ingestion/ASR: youtube_api_key={bool(config.youtube_api_key)}, "
        f"ytdlp_cookies={config.ytdlp_cookies_file or config.ytdlp_cookies_from_browser or 'none'}, "
        f"audio_asr_backend={config.audio_asr_backend} ({config.audio_asr_model or 'default'})"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-signal",
        description="AI Signal Daily — anti-news, R&D-first daily AI video & podcast curation CLI",
    )
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root directory")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")

    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run full daily ingestion, LLM curation, and site/RSS build")
    p_run.add_argument("--date", type=str, default=None, help="Target digest date (YYYY-MM-DD)")
    p_run.add_argument("--no-llm", action="store_true", help="Run without LLM calls (heuristic fallback)")
    p_run.add_argument("--skip-radar", action="store_true", help="Skip Layer 2/3 radar discovery")
    p_run.add_argument("--deploy", action="store_true", help="Deploy built site/ to blog.vinividivici.top after run")
    p_run.set_defaults(func=cmd_run)

    p_build = sub.add_parser("build-site", help="Rebuild static site, RSS/Atom feeds, and Markdown archive from state/")
    p_build.add_argument("--deploy", action="store_true", help="Deploy built site/ to blog.vinividivici.top after build")
    p_build.set_defaults(func=cmd_build_site)

    p_polish = sub.add_parser("polish", help="Rewrite an existing digest in natural Chinese without AI-ese and rebuild site")
    p_polish.add_argument("--date", type=str, required=True, help="Target digest date (YYYY-MM-DD)")
    p_polish.add_argument("--deploy", action="store_true", help="Deploy built site/ to blog.vinividivici.top after polish")
    p_polish.set_defaults(func=cmd_polish)

    p_deploy = sub.add_parser("deploy", help="Rsync site/ directly to blog.vinividivici.top VPS")
    p_deploy.set_defaults(func=cmd_deploy)

    p_pod = sub.add_parser("podcast", help="Write 声动早咖啡-grade script, synthesize local VoxCPM2 episode, promo pack, and build podcast.xml")
    p_pod.add_argument("--date", type=str, required=True, help="Target digest date (YYYY-MM-DD)")
    p_pod.add_argument("--script-only", action="store_true", help="Only write, enrich, audit, and cache script.json without running TTS")
    p_pod.add_argument("--reuse-script", action="store_true", help="Reuse cached script.json and run TTS synthesis/mastering + promo pack")
    p_pod.add_argument("--promo-only", action="store_true", help="Only generate multi-channel growth promo pack (archive/YYYY-MM-DD-promo.md)")
    p_pod.add_argument("--no-enrich", action="store_true", help="Skip live multi-source web/HN enrichment during script generation")
    p_pod.add_argument("--deploy", action="store_true", help="Deploy built site/ and audio/ to blog.vinividivici.top after mastering")
    p_pod.set_defaults(func=cmd_podcast)

    p_seed = sub.add_parser("seed-demo", help="Seed initial showcase issue from data/sample_digest.json and build site")
    p_seed.set_defaults(func=cmd_seed_demo)

    p_val = sub.add_parser("validate-config", help="Validate YAML configuration files and environment")
    p_val.set_defaults(func=cmd_validate_config)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
