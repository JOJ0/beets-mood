"""Tests for the 'mood' plugin."""

import mediafile
import pytest
from beets.exceptions import UserError
from beets.library import Item

from beetsplug.mood import MoodPlugin
from tests.helper import PluginTestHelper


@pytest.fixture(autouse=True)
def _clean_media_field():
    yield
    if "mood" in mediafile.MediaFile.__dict__:
        delattr(mediafile.MediaFile, "mood")
    Item._media_fields.discard("mood")


def _set_xtractor(item, **values):
    for name, value in values.items():
        item[f"xtractor_{name}"] = value


class TestMoodPlugin(PluginTestHelper):
    plugin = "mood"

    def test_defaults_load(self):
        plugin = MoodPlugin()

        assert plugin.threshold == 0.5
        assert plugin.max_moods == 3
        assert "Happy" in plugin.moods
        assert "Aggressive" in plugin.moods
        assert set(plugin.sources) == {"xtractor", "vibenet", "core"}
        assert plugin.sources["xtractor"].priority == 0
        assert plugin.sources["vibenet"].priority == 0
        assert plugin.sources["core"].priority == 1

    def test_feature_blend_is_50_50_by_default(self):
        item = self.add_item_fixture(xtractor_danceability=1.0, danceability=0.0)

        data = MoodPlugin().analyze_item(item)

        assert data.features["danceable"] == pytest.approx(0.5)

    def test_missing_xtractor_falls_back_to_vibenet(self):
        item = self.add_item_fixture(danceability=0.8)

        data = MoodPlugin().analyze_item(item)

        assert data.features["danceable"] == pytest.approx(0.8)

    def test_missing_vibenet_falls_back_to_xtractor(self):
        item = self.add_item_fixture(xtractor_danceability=0.2)

        data = MoodPlugin().analyze_item(item)

        assert data.features["danceable"] == pytest.approx(0.2)

    def test_negative_weights_invert_features(self):
        item = self.add_item_fixture(valence=0.2)

        data = MoodPlugin().analyze_item(item)

        assert data.features["happy"] == pytest.approx(0.2)
        assert data.features["sad"] == pytest.approx(0.8)
        assert data.features["aggressive"] == pytest.approx(0.8)

    def test_legacy_unprefixed_fields_are_ignored(self):
        item = self.add_item_fixture(mood_happy=0.9, mood_sad=0.1)

        data = MoodPlugin().analyze_item(item)

        assert "happy" not in data.features
        assert "sad" not in data.features

    def test_item_command_writes_database(self):
        item = self.add_item_fixture()
        _set_xtractor(
            item,
            mood_happy=0.1,
            mood_sad=0.1,
            mood_relaxed=0.1,
            mood_aggressive=0.1,
            mood_acoustic=0.1,
            mood_electronic=0.1,
            mood_party=0.95,
        )
        item.store()

        self.run_command("mood")

        item.load()
        assert item["mood"] == "Party"

    def test_item_command_writes_media_tag(self):
        item = self.add_item_fixture()
        _set_xtractor(
            item,
            mood_happy=0.1,
            mood_sad=0.1,
            mood_relaxed=0.1,
            mood_aggressive=0.1,
            mood_acoustic=0.1,
            mood_electronic=0.1,
            mood_party=0.95,
        )
        item.store()

        self.run_command("mood", "--write")

        item.load()
        assert item["mood"] == "Party"
        assert mediafile.MediaFile(item.filepath).mood == "Party"

    def test_comments_option_writes_and_replaces_generated_section(self):
        self.config["mood"]["comments"] = True
        item = self.add_item_fixture(comments="DJ note\nAnother note || More")
        _set_xtractor(item, mood_party=0.95)
        item.store()

        self.run_command("mood", "--write")
        item.load()
        assert item.comments == "Party || DJ note Another note || More"
        assert mediafile.MediaFile(item.filepath).comments == item.comments

        _set_xtractor(item, mood_party=0.1, mood_happy=0.95)
        item.store()
        self.run_command("mood", "--force", "--write")
        item.load()
        assert item.comments == "Happy || DJ note Another note || More"
        assert mediafile.MediaFile(item.filepath).comments == item.comments

        self.run_command("mood", "--force", "--write")
        item.load()
        assert item.comments == "Happy || DJ note Another note || More"

    def test_comments_option_respects_pretend_and_database_only(self):
        self.config["mood"]["comments"] = True
        item = self.add_item_fixture(comments="DJ note")
        _set_xtractor(item, mood_party=0.95)
        item.store()

        self.run_command("mood", "--pretend", "--write")
        item.load()
        assert item.comments == "DJ note"
        assert not item.get("mood")

        self.run_command("mood", "--no-write")
        item.load()
        assert item.comments == "Party || DJ note"
        assert not mediafile.MediaFile(item.filepath).comments

    def test_comments_option_album_tracks(self):
        self.config["mood"]["comments"] = True
        album = self.add_album_fixture(track_count=2, comments="DJ note")
        for item in album.items():
            _set_xtractor(item, mood_party=0.95)
            item.store()

        self.run_command("mood", "--album", "--write")

        for item in album.items():
            assert item.comments == "Party || DJ note"
            assert mediafile.MediaFile(item.filepath).comments == item.comments

    def test_comments_option_skips_existing_mood_without_force(self):
        self.config["mood"]["comments"] = True
        item = self.add_item_fixture(mood="Old Mood", comments="DJ note")
        _set_xtractor(item, mood_party=0.95)
        item.store()

        self.run_command("mood")

        item.load()
        assert item.comments == "DJ note"
        assert item.mood == "Old Mood"

    def test_comments_option_empty_comment(self):
        self.config["mood"]["comments"] = True
        item = self.add_item_fixture(
            xtractor_mood_party=0.95, xtractor_mood_happy=0.8
        )

        self.run_command("mood")

        item.load()
        assert item.comments == "Party; Happy"

    def test_comments_option_leaves_other_comment_text_unchanged(self):
        self.config["mood"]["comments"] = True
        item = self.add_item_fixture(
            comments="Before\n[beets-mood] Old [/beets-mood]\nAfter",
            xtractor_mood_party=0.95,
        )

        self.run_command("mood", "--force")

        item.load()
        assert item.comments == (
            "Party || Before [beets-mood] Old [/beets-mood] After"
        )

    def test_comments_option_keeps_multiline_separator_on_one_line(self):
        self.unload_plugins()
        self.config["mood"]["comments"] = True
        self.config["mood"]["separator"] = "\n"
        self.load_plugins()
        item = self.add_item_fixture(
            comments="DJ note", xtractor_mood_party=0.95, xtractor_mood_happy=0.8
        )

        self.run_command("mood")
        self.run_command("mood", "--force")

        item.load()
        assert item.mood == "Party\nHappy"
        assert item.comments == "Party Happy || DJ note"

    def test_comments_option_with_pipe_mood_separator(self):
        self.unload_plugins()
        self.config["mood"]["comments"] = True
        self.config["mood"]["separator"] = " || "
        self.load_plugins()
        item = self.add_item_fixture(
            comments="DJ note || More",
            xtractor_mood_party=0.95,
            xtractor_mood_happy=0.8,
        )

        self.run_command("mood")
        _set_xtractor(item, mood_party=0.1, mood_happy=0.95)
        item.store()
        self.run_command("mood", "--force")

        item.load()
        assert item.comments == "Happy || DJ note || More"

    def test_comments_option_preserves_unrecognized_prefix(self):
        self.config["mood"]["comments"] = True
        item = self.add_item_fixture(
            mood="Old Mood", comments="DJ note || More", xtractor_mood_party=0.95
        )

        self.run_command("mood", "--force")

        item.load()
        assert item.comments == "Party || DJ note || More"

    def test_comments_option_replaces_mood_without_other_comment(self):
        self.config["mood"]["comments"] = True
        item = self.add_item_fixture(xtractor_mood_party=0.95)
        self.run_command("mood")
        item.load()
        _set_xtractor(item, mood_party=0.1, mood_happy=0.95)
        item.store()

        self.run_command("mood", "--force")

        item.load()
        assert item.comments == "Happy"

    def test_comments_option_album_items_disabled(self):
        self.unload_plugins()
        self.config["mood"]["comments"] = True
        self.config["mood"]["album_items"] = False
        self.load_plugins()
        album = self.add_album_fixture(comments="DJ note")
        for item in album.items():
            _set_xtractor(item, mood_party=0.95)
            item.store()

        self.run_command("mood", "--album")

        album.load()
        assert album["mood"] == "Party"
        assert next(iter(album.items())).comments == "DJ note"

    def test_comments_unchanged_by_default(self):
        item = self.add_item_fixture(comments="DJ note")
        _set_xtractor(item, mood_party=0.95)
        item.store()

        self.run_command("mood", "--write")
        item.load()
        assert item.comments == "DJ note"
        assert mediafile.MediaFile(item.filepath).comments == "DJ note"

    def test_item_command_keeps_existing_without_force(self):
        item = self.add_item_fixture(mood="Old Mood")
        _set_xtractor(item, mood_party=0.95)
        item.store()

        self.run_command("mood")

        item.load()
        assert item["mood"] == "Old Mood"

    def test_item_command_force_overwrites(self):
        item = self.add_item_fixture(mood="Old Mood")
        _set_xtractor(item, mood_party=0.95)
        item.store()

        self.run_command("mood", "--force")

        item.load()
        assert item["mood"] == "Party"

    def test_item_command_pretend_does_not_write(self):
        item = self.add_item_fixture()
        _set_xtractor(item, mood_party=0.95)
        item.store()

        self.run_command("mood", "--pretend")

        item.load()
        assert item.get("mood") is None

    def test_album_command_writes_album_and_items(self):
        album = self.add_album_fixture(track_count=2)
        for item in album.items():
            _set_xtractor(item, mood_party=0.95)
            item.store()

        self.run_command("mood", "--album", "--force")

        album.load()
        assert album["mood"] == "Party"
        for item in album.items():
            assert item["mood"] == "Party"

    def test_binary_style_includes_negative_labels(self):
        self.unload_plugins()
        self.config["mood"]["style"] = "binary"
        self.load_plugins()
        item = self.add_item_fixture()
        _set_xtractor(
            item,
            mood_acoustic=0.1,
            mood_aggressive=0.1,
            mood_electronic=0.9,
            mood_happy=0.1,
            mood_party=0.8,
            mood_relaxed=0.1,
            mood_sad=0.1,
        )
        item.store()

        self.run_command("mood", "--force")

        item.load()
        assert item["mood"] == (
            "Not Acoustic; Not Aggressive; Electronic; Not Happy; "
            "Party; Not Relaxed; Not Sad"
        )

    def test_custom_taxonomy_and_mood(self):
        self.unload_plugins()
        self.config["mood"]["taxonomy"] = "custom"
        self.config["mood"]["moods"] = {"Chill": {"relaxed": 0.7, "energetic": -0.3}}
        self.load_plugins()
        item = self.add_item_fixture(valence=0.7, energy=0.1, acousticness=0.9)

        data = MoodPlugin().analyze_item(item)

        assert MoodPlugin().select_moods(data) == ["Chill"]

    def test_custom_feature_binding(self):
        self.unload_plugins()
        self.config["mood"]["features"] = {
            "danceable": {
                "xtractor.danceability": 0.5,
                "vibenet.danceability": 0.5,
            }
        }
        self.load_plugins()
        item = self.add_item_fixture(xtractor_danceability=1.0, danceability=0.0)

        data = MoodPlugin().analyze_item(item)

        assert data.features["danceable"] == pytest.approx(0.5)

    def test_no_data_does_not_write(self):
        item = self.add_item_fixture()

        self.run_command("mood")

        item.load()
        assert item.get("mood") is None

    def test_xtractor_prefix_is_detected(self):
        self.config["xtractor"]["field_prefix"] = "xtractor_"
        item = self.add_item_fixture(xtractor_mood_happy=0.9)

        data = MoodPlugin().analyze_item(item)

        assert data.features["happy"] == pytest.approx(0.9)
        assert data.raw["xtractor_mood_happy"] == 0.9

    def test_xtractor_empty_prefix_is_detected(self):
        self.config["plugins"] = ["mood", "xtractor"]
        self.config["xtractor"]["field_prefix"] = ""
        item = self.add_item_fixture(mood_happy=0.9)

        data = MoodPlugin().analyze_item(item)

        assert data.features["happy"] == pytest.approx(0.9)
        assert data.raw["mood_happy"] == 0.9

    def test_source_weight_can_disable_a_source(self):
        self.config["mood"]["sources"] = {"vibenet": {"weight": 0.0}}
        item = self.add_item_fixture(danceability=0.9)

        data = MoodPlugin().analyze_item(item)

        assert "danceable" not in data.features

    def test_album_mode_averages_features(self):
        album = self.add_album_fixture(track_count=2)
        energies = (0.0, 1.0)
        for item, energy in zip(album.items(), energies):
            item["energy"] = energy
            item.store()

        data = MoodPlugin().analyze_album(album)

        assert data.features["energetic"] == pytest.approx(0.5)

    def test_camelot_key_marks_minor_keys_as_darker(self):
        minor = self.add_item_fixture(initial_key="8A")
        major = self.add_item_fixture(initial_key="8B")

        plugin = MoodPlugin()

        assert plugin.analyze_item(minor).features["dark"] == pytest.approx(1.0)
        assert plugin.analyze_item(major).features["dark"] == pytest.approx(0.0)

    def test_numeric_strings_are_parsed(self):
        item = self.add_item_fixture(xtractor_mood_party="0.9")

        data = MoodPlugin().analyze_item(item)

        assert data.features["party"] == pytest.approx(0.9)

    def test_unknown_feature_is_rejected(self):
        self.config["mood"]["moods"] = {"Bad": {"does_not_exist": 1.0}}
        with pytest.raises(UserError, match="unknown feature"):
            MoodPlugin()
