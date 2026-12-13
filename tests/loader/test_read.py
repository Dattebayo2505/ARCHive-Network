import json
from datetime import datetime, timezone
from pathlib import Path

from archivenetwork.loader.read import read_ready


def test_reads_albums_and_media_from_the_ready_folder_alone(ready_root: Path):
    r = read_ready(ready_root)

    # grouping fixture: derived caption-albums (g01, g03) + one named FB album (111)
    by_id = {a.fb_album_id: a for a in r.albums}
    assert "g01" in by_id and "111" in by_id

    # a derived caption-album: synthetic id, headline title, is_derived True
    assert by_id["g01"].title == "HEADLINE ONE"
    assert by_id["g01"].is_derived is True

    # a named FB album: real FB id from the PATH (not the "1.json" filename), is_derived False
    assert by_id["111"].is_derived is False


def test_album_id_comes_from_the_path_and_non_album_media_is_absent(ready_root: Path):
    media = {m.fbid: m for m in read_ready(ready_root).media}

    assert media["g01"].fb_album_id == "g01"  # derived album, path-derived synthetic id
    assert media["a01"].fb_album_id == "111"  # named FB album
    # `s01` is a loose singleton: disregarded by the builder, so it never reaches the ETL.
    assert "s01" not in media


def test_the_hoisted_post_body_lands_on_the_album_not_each_photo(ready_root: Path):
    """Every photo in an album shares one caption, so it is stored once — on the album.

    Verified on the real 2026-07-03 build: 137 photos carried just 22 distinct captions,
    exactly one per album. `media.caption` is now an *override*, left NULL whenever the
    photo is album-anchored; a consumer reads COALESCE(media.caption, album.caption).
    """
    r = read_ready(ready_root)
    by_id = {a.fb_album_id: a for a in r.albums}
    media = {m.fbid: m for m in r.media}

    assert by_id["g01"].caption == "HEADLINE ONE\n\nBody one."
    assert media["g01"].caption is None  # inherited, never duplicated
    assert media["g02"].caption is None


def test_media_no_longer_carries_a_description(ready_root: Path):
    """`media.description` only ever duplicated `caption` (0 photos had one; every video's
    matched its caption byte-for-byte), so it is gone rather than kept as dead weight."""
    assert not hasattr(next(iter(read_ready(ready_root).media)), "description")


def test_an_edited_album_caption_wins_over_the_hoisted_post_body(
    grouping_export_root: Path, tmp_path: Path
):
    """The caption editor's override is the album's caption — not a separate `description`.

    It rides into the ready folder as the album JSON's `description` key (the FB-shaped wire
    name the builder writes), but in Postgres it *is* the caption: one field, one meaning.
    """
    from archivenetwork.inventory.parser import build_inventory
    from archivenetwork.transform.builder import build_ready_folder

    inv = build_inventory(grouping_export_root)
    dest = tmp_path / "edited-ready"
    build_ready_folder(
        grouping_export_root,
        dest,
        {p.fbid for p in inv.all_photos() if p.exists},
        captions={"g01": "Fixed headline\n\nFixed body. #ARCHEVT"},
    )

    by_id = {a.fb_album_id: a for a in read_ready(dest).albums}
    assert by_id["g01"].caption == "Fixed headline\n\nFixed body."  # override, tags stripped
    assert by_id["g01"].hashtag == "ARCHEVT"  # still the tag source


def test_an_album_less_video_keeps_its_own_caption(tmp_path: Path):
    """The reason caption is *not* moved wholesale onto `photo_album`.

    Videos are never album-anchored (all 21 in the real build had `fb_album_id` NULL — they
    key into `fb-exports/<tag>/videos/`, outside any album slug). With no album to inherit
    from, the per-media override is their only home.
    """
    posts = tmp_path / "posts"
    (posts / "album").mkdir(parents=True)
    (posts / "media" / "videos").mkdir(parents=True)
    (posts / "media" / "videos" / "v01.jpg").write_bytes(b"\xff\xd8\xff\xdbJPEG")
    (posts / "videos.json").write_text(
        json.dumps(
            {
                "videos_v2": [
                    {
                        "uri": "posts/media/videos/v01.jpg",
                        "creation_timestamp": 1_700_000_500,
                        "description": "Watch this clip #ARCHENT",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    media = {m.fbid: m for m in read_ready(tmp_path).media}
    assert media["v01"].media_type == "video"
    assert media["v01"].fb_album_id is None  # no album to inherit a caption from
    assert media["v01"].caption == "Watch this clip"
    assert media["v01"].hashtag == "ARCHENT"


def test_source_creation_at_is_set_and_utc_aware(ready_root: Path):
    media = {m.fbid: m for m in read_ready(ready_root).media}
    assert media["g01"].source_creation_at is not None
    assert media["g01"].source_creation_at.tzinfo is not None


def test_source_creation_at_prefers_the_post_timestamp_over_the_album(tmp_path: Path):
    """COALESCE(post.timestamp, album.creation_timestamp) — the post wins when both exist.

    Hand-built rather than using `ready_root`: the shared grouping fixture's posts carry no
    top-level `timestamp`, so it can only exercise the album fallback, never the preference.
    """
    posts = tmp_path / "posts"
    (posts / "album").mkdir(parents=True)
    (posts / "media" / "Album_777").mkdir(parents=True)
    (posts / "media" / "Album_777" / "p01.jpg").write_bytes(b"\xff\xd8\xff\xdbJPEG")

    album_ts, post_ts = 1_700_000_000, 1_700_086_400  # a day apart
    (posts / "album" / "0.json").write_text(
        json.dumps(
            {
                "name": "Album",
                "photos": [
                    {
                        "uri": "posts/media/Album_777/p01.jpg",
                        "creation_timestamp": album_ts,
                        "title": "T",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (posts / "profile_posts_1.json").write_text(
        json.dumps(
            [
                {
                    "timestamp": post_ts,
                    "data": [{"post": "Body"}],
                    "attachments": [
                        {"data": [{"media": {"uri": "posts/media/Album_777/p01.jpg"}}]}
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )

    media = {m.fbid: m for m in read_ready(tmp_path).media}
    assert media["p01"].source_creation_at == datetime.fromtimestamp(post_ts, tz=timezone.utc)


def test_never_posted_unanchored_media_is_still_read(legacy_unanchored_ready_root: Path):
    """A pre-existing build's `posts/unanchored.json` must still load.

    New builds never write it (non-album media is disregarded), but a folder built before
    that rule still has one, and re-loading it must not silently drop those rows. `n01` has
    no caption and no post, so the manifest is its *only* route into the ETL.
    """
    media = {m.fbid: m for m in read_ready(legacy_unanchored_ready_root).media}

    assert "n01" in media
    assert media["n01"].fb_album_id is None  # belongs to no album
    assert media["n01"].caption is None  # never posted -> no body to hoist
    assert media["n01"].uri == "posts/media/n01.jpg"


def test_unanchored_manifest_does_not_clobber_a_feed_caption(legacy_unanchored_ready_root: Path):
    """`s01` is in BOTH the feed and unanchored.json; the feed's caption must survive."""
    media = {m.fbid: m for m in read_ready(legacy_unanchored_ready_root).media}
    assert media["s01"].caption == "Solo headline\n\nSolo body."


def test_archived_media_never_appears(ready_root: Path):
    fbids = {m.fbid for m in read_ready(ready_root).media}
    assert "t01" not in fbids  # BREAKING: news-tagged -> archived out by the builder


def test_every_uri_is_prefix_stripped(ready_root: Path):
    assert all(m.uri.startswith("posts/") for m in read_ready(ready_root).media)


def test_captions_reach_the_rows_with_hashtags_stripped(ready_root: Path):
    data = read_ready(ready_root)
    g01 = next(a for a in data.albums if a.fb_album_id == "g01")
    assert g01.caption == "HEADLINE ONE\n\nBody one."
    assert "#" not in g01.caption


def test_album_hashtag_is_derived_from_its_photos_captions(ready_root: Path):
    data = read_ready(ready_root)
    by_title = {a.title: a for a in data.albums}
    assert by_title["HEADLINE ONE"].hashtag == "ARCHEVT"
    assert by_title["HEADLINE TWO"].hashtag == "ARCHSPORTS"
    assert by_title["Animo Fest"].hashtag == "ARCHEVT"


def test_media_inherits_its_albums_hashtag_and_slug_group(ready_root: Path):
    data = read_ready(ready_root)
    g01 = next(m for m in data.media if m.fbid == "g01")
    assert g01.hashtag == "ARCHEVT"
    assert g01.group == "headline-one"


def test_unanchored_media_has_no_tag_and_the_unanchored_group(
    legacy_unanchored_ready_root: Path,
):
    data = read_ready(legacy_unanchored_ready_root)
    s01 = next(m for m in data.media if m.fbid == "s01")
    assert s01.fb_album_id is None
    assert s01.hashtag is None
    assert s01.group == "unanchored"


def test_album_carries_every_tag_in_written_order(ready_root: Path):
    by_title = {a.title: a for a in read_ready(ready_root).albums}
    assert by_title["HEADLINE ONE"].hashtags == ["ARCHEVT", "ArchersNetwork"]
    assert by_title["HEADLINE TWO"].hashtags == ["ARCHSports"]


def test_album_media_inherits_the_albums_tag_list(ready_root: Path):
    g01 = next(m for m in read_ready(ready_root).media if m.fbid == "g01")
    assert g01.hashtags == ["ARCHEVT", "ArchersNetwork"]


def test_album_rows_never_share_one_mutable_tag_list(ready_root: Path):
    r = read_ready(ready_root)
    g01 = next(m for m in r.media if m.fbid == "g01")
    g02 = next(m for m in r.media if m.fbid == "g02")
    album = next(a for a in r.albums if a.fb_album_id == "g01")
    assert g01.hashtags is not g02.hashtags and g01.hashtags is not album.hashtags


def test_untagged_unanchored_media_has_no_tags(legacy_unanchored_ready_root: Path):
    s01 = next(m for m in read_ready(legacy_unanchored_ready_root).media if m.fbid == "s01")
    assert s01.hashtags == []


def test_an_album_less_video_keeps_its_own_tag_list(tmp_path: Path):
    posts = tmp_path / "posts"
    (posts / "album").mkdir(parents=True)
    (posts / "media" / "videos").mkdir(parents=True)
    (posts / "media" / "videos" / "v01.jpg").write_bytes(b"\xff\xd8\xff\xdbJPEG")
    (posts / "videos.json").write_text(
        json.dumps(
            {
                "videos_v2": [
                    {
                        "uri": "posts/media/videos/v01.jpg",
                        "creation_timestamp": 1_700_000_500,
                        "description": "Watch this clip #ArchersAfterDark #ARCHENT",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    v01 = {m.fbid: m for m in read_ready(tmp_path).media}["v01"]
    assert v01.hashtags == ["ArchersAfterDark", "ARCHENT"]
    assert v01.hashtag == "ARCHENT"
