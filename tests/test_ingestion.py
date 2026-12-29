from datetime import UTC, datetime

from ai_signal.config import PodcastSource, YouTubeChannelSource
from ai_signal.ingestion.podcast import parse_itunes_duration, parse_podcast_rss
from ai_signal.ingestion.transcripts import (
    format_seconds,
    parse_chapters_from_text,
    sample_long_transcript,
)
from ai_signal.ingestion.youtube import extract_youtube_video_id, parse_youtube_atom

SAMPLE_YT_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom">
  <title>GPU MODE</title>
  <entry>
    <yt:videoId>KK6TWf4Pp6A</yt:videoId>
    <title>Lecture 117: Building a GPU Compiler from Scratch</title>
    <link rel="alternate" href="https://www.youtube.com/watch?v=KK6TWf4Pp6A"/>
    <author><name>GPU MODE</name></author>
    <published>2026-12-27T18:00:00+00:00</published>
    <media:group>
      <media:description>00:00 Intro\n14:20 IR Lowering to PTX\n48:00 Warp scheduling</media:description>
      <media:thumbnail url="https://i.ytimg.com/vi/KK6TWf4Pp6A/hqdefault.jpg"/>
      <media:community><media:statistics views="20145"/></media:community>
    </media:group>
  </entry>
  <entry>
    <yt:videoId>Eq_XN1p1MFU</yt:videoId>
    <title>Quick clip #shorts</title>
    <link rel="alternate" href="https://www.youtube.com/shorts/Eq_XN1p1MFU"/>
    <author><name>GPU MODE</name></author>
    <published>2026-12-27T12:00:00+00:00</published>
    <media:group><media:description>Short clip</media:description></media:group>
  </entry>
</feed>
"""

SAMPLE_PODCAST_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:podcast="https://podcastindex.org/namespace/1.0">
  <channel>
    <title>AXRP - the AI X-risk Research Podcast</title>
    <item>
      <title>Episode 47 - David Rein on METR Time Horizons</title>
      <guid>axrp-47</guid>
      <link>https://axrp.net/episode/2026/01/03/episode-47.html</link>
      <pubDate>Sun, 27 Dec 2026 10:00:00 GMT</pubDate>
      <itunes:duration>01:47:00</itunes:duration>
      <enclosure url="https://cdn.example.com/axrp47.mp3" type="audio/mpeg" length="123456"/>
      <podcast:transcript url="https://axrp.net/transcripts/47.vtt" type="text/vtt"/>
      <description><![CDATA[<p>00:05:10 Why static benchmarks fail</p><p>00:38:45 METR calibration</p>]]></description>
    </item>
  </channel>
</rss>
"""


def test_youtube_video_id_extraction() -> None:
    assert extract_youtube_video_id("https://www.youtube.com/watch?v=O_zcc6Xl12g&t=120s") == "O_zcc6Xl12g"
    assert extract_youtube_video_id("https://youtu.be/TZnJYRTSGVk") == "TZnJYRTSGVk"
    assert extract_youtube_video_id("https://www.youtube.com/shorts/Eq_XN1p1MFU") == "Eq_XN1p1MFU"
    assert extract_youtube_video_id("https://example.com/article") is None


def test_parse_youtube_atom_and_shorts_flag() -> None:
    src = YouTubeChannelSource(id="yt_gpu_mode", name="GPU MODE", handle="@GPUMODE", track="ai_infra")
    cutoff = datetime(2026, 12, 26, tzinfo=UTC)
    items = parse_youtube_atom(SAMPLE_YT_ATOM, src, cutoff=cutoff)
    assert len(items) == 2

    lecture = items[0]
    assert lecture.item_id == "yt:KK6TWf4Pp6A"
    assert lecture.external_signals["views"] == 20145
    assert not lecture.external_signals.get("is_short")

    short = items[1]
    assert short.external_signals["is_short"] is True
    assert short.duration_seconds == 60


def test_parse_podcast_rss_and_duration() -> None:
    assert parse_itunes_duration("01:47:00") == 6420
    assert parse_itunes_duration("54:10") == 3250
    assert parse_itunes_duration("1800") == 1800

    src = PodcastSource(id="pod_axrp", name="AXRP", feed_url="https://example.com/rss", track="frontier_thought")
    cutoff = datetime(2026, 12, 26, tzinfo=UTC)
    items = parse_podcast_rss(SAMPLE_PODCAST_RSS, src, cutoff=cutoff)
    assert len(items) == 1
    ep = items[0]
    assert ep.duration_seconds == 6420
    assert ep.audio_url == "https://cdn.example.com/axrp47.mp3"
    assert ep.transcript_url == "https://axrp.net/transcripts/47.vtt"

    chapters = parse_chapters_from_text(ep.description)
    assert len(chapters) == 2
    assert chapters[0].seconds == 310
    assert chapters[1].timestamp == "38:45"


def test_stratified_long_transcript_sampling() -> None:
    # Build a synthetic 2-hour transcript (> 30k chars) and ensure head, middle, and tail are all sampled
    segments = [
        (i * 30, f"segment_{i} discussing GPU warp specialization, Lean 4 formal proofs, and PTX semantics.")
        for i in range(240)
    ]
    sampled, was_sampled = sample_long_transcript(segments, max_chars=4000)
    assert was_sampled is True
    assert "segment_0" in sampled
    assert "片段 4/7" in sampled
    assert "片段 7/7" in sampled
    assert format_seconds(3665) == "01:01:05"
