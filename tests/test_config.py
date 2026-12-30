from pathlib import Path

from ai_signal.config import load_config

ROOT = Path(__file__).resolve().parent.parent


def test_real_configs_load_and_cross_validate() -> None:
    cfg = load_config(ROOT)

    assert cfg.profile.site.custom_domain == "blog.vinividivici.top"
    assert cfg.site_base_url == "https://blog.vinividivici.top"
    assert cfg.profile.selection.daily_target == 6
    assert cfg.profile.selection.min_composite_score >= 7.0
    assert set(cfg.profile.tracks.keys()) == {
        "daily_news",
        "hot_paper",
        "thought_founder",
        "agent_coding",
    }
    assert len(cfg.sources.news_feeds) >= 8

    # Rubric weights derived from quality_definition.dimensions and sum to 1.0
    assert abs(sum(cfg.profile.rubric_weights.values()) - 1.0) < 1e-6
    for dim_key, spec in cfg.profile.quality_definition.dimensions.items():
        assert cfg.profile.rubric_weights[dim_key] == spec.weight

    # Quality definition present with 6 dimensions (including community_citation) and calibration anchors
    qd = cfg.profile.quality_definition
    assert qd.core_principle
    assert len(qd.dimensions) == 6
    assert "community_citation" in qd.dimensions
    assert cfg.profile.selection.max_content_age_days <= 30
    assert len(qd.calibration_anchors.gold_9_5) >= 3
    assert len(qd.calibration_anchors.reject_below_5) >= 3

    # Every source and watchlist track references a valid track in profile.yaml
    valid_tracks = set(cfg.profile.tracks.keys())
    for yt in cfg.sources.youtube_channels:
        assert yt.track in valid_tracks, f"Invalid track for {yt.id}"
        assert yt.channel_id or yt.handle or yt.channel_url
    for pod in cfg.sources.podcasts:
        assert pod.track in valid_tracks, f"Invalid track for {pod.id}"
        assert pod.feed_url or pod.apple_podcast_id
    for person in cfg.watchlist.people_radar.people:
        assert person.track in valid_tracks
        assert person.aliases

    # Lauren Tan (@poteto) is in VIP People Radar
    assert any("poteto" in p.name.lower() for p in cfg.watchlist.people_radar.people)
