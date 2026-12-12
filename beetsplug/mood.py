"""Derive a ``mood`` tag from acoustic-analysis fields.

The plugin gathers the mood-related fields that other plugins (and beets
itself) already provide, blends them into a small set of canonical features,
and turns those features into a human-readable mood tag.

The default mood vocabulary is the seven binary moods used by Essentia.  A
DJ-oriented vocabulary and a freely configurable one are available as well.
See ``README.md`` for the full story.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Protocol

import beets
import confuse
import mediafile
from beets import plugins, ui
from beets.dbcore import types
from beets.exceptions import UserError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from beets.importer import ImportSession, ImportTask
    from beets.library import Album, Item, Library


# ---------------------------------------------------------------------------
# Media tag mapping
# ---------------------------------------------------------------------------

# The same mapping is used by Kodi and other players:
#   ID3v2.4: TMOO (or TXXX:MOOD), Vorbis/APE: MOOD,
#   MP4: ----:com.apple.iTunes:MOOD, ASF: WM/Mood.
MOOD_MEDIA_FIELD = mediafile.MediaField(
    mediafile.MP3StorageStyle("TMOO"),
    mediafile.MP3DescStorageStyle(desc="MOOD"),
    mediafile.MP4StorageStyle("----:com.apple.iTunes:MOOD"),
    mediafile.StorageStyle("MOOD"),
    mediafile.ASFStorageStyle("WM/Mood"),
)


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

#: Sources are resolved in priority order.  Lower numbers win.  Sources with
#: the same priority are blended together, which is why xtractor and vibenet
#: both default to priority 0: when both are present they contribute equally.
DEFAULT_SOURCES: dict[str, dict[str, Any]] = {
    "xtractor": {"priority": 0, "weight": 1.0, "prefix": "auto"},
    "vibenet": {"priority": 0, "weight": 1.0, "prefix": ""},
    "core": {"priority": 1, "weight": 1.0, "prefix": ""},
}

#: Canonical features.  Each feature is a weighted blend of source fields.
#: Negative weights mean "the opposite of the field": they contribute
#: ``1 - value`` and make the resulting feature high when the field is low.
DEFAULT_FEATURES: dict[str, dict[str, float]] = {
    "acoustic": {"xtractor.mood_acoustic": 0.5, "vibenet.acousticness": 0.5},
    "aggressive": {
        "xtractor.mood_aggressive": 0.6,
        "vibenet.energy": 0.25,
        "vibenet.valence": -0.25,
    },
    "electronic": {
        "xtractor.mood_electronic": 0.5,
        "vibenet.acousticness": -0.5,
    },
    "happy": {"xtractor.mood_happy": 0.5, "vibenet.valence": 0.5},
    "party": {"xtractor.mood_party": 0.5, "vibenet.danceability": 0.5},
    "relaxed": {
        "xtractor.mood_relaxed": 0.5,
        "vibenet.energy": -0.25,
        "vibenet.acousticness": 0.25,
    },
    "sad": {"xtractor.mood_sad": 0.5, "vibenet.valence": -0.5},
    "danceable": {"xtractor.danceability": 0.5, "vibenet.danceability": 0.5},
    "energetic": {
        "vibenet.energy": 0.5,
        "xtractor.average_loudness": 0.5,
        "core.bpm": 0.5,
    },
    "dark": {
        "xtractor.timbre": 0.5,
        "vibenet.valence": -0.5,
        "core.initial_key": 0.5,
    },
    "instrumental": {
        "vibenet.instrumentalness": 0.5,
        "xtractor.is_instrumental": 0.5,
    },
    "vocal": {"vibenet.instrumentalness": -0.5, "xtractor.is_voice": 0.5},
}

#: Essentia's seven binary moods, in their traditional order.
ESSENTIA_MOODS: dict[str, dict[str, float]] = {
    "Acoustic": {"acoustic": 1.0},
    "Aggressive": {"aggressive": 1.0},
    "Electronic": {"electronic": 1.0},
    "Happy": {"happy": 1.0},
    "Party": {"party": 1.0},
    "Relaxed": {"relaxed": 1.0},
    "Sad": {"sad": 1.0},
}

#: A DJ-oriented vocabulary inspired by the way Rekordbox/Lexicon users tag
#: MyTags (mood categories such as Dark, Uplifting, Hypnotic and Groovy), plus
#: an energy dimension.  It is intentionally small; ``max_moods`` keeps the
#: output useful as a Track Filter.
DJ_MOODS: dict[str, dict[str, float]] = {
    "Dark": {"dark": 0.6, "happy": -0.2, "energetic": -0.2},
    "Uplifting": {"happy": 0.5, "energetic": 0.3, "danceable": 0.2},
    "Euphoric": {"happy": 0.4, "energetic": 0.35, "danceable": 0.25},
    "Energetic": {"energetic": 0.7, "danceable": 0.3},
    "Chill": {"relaxed": 0.6, "energetic": -0.25, "acoustic": 0.15},
    "Groovy": {"danceable": 0.7, "energetic": 0.3},
    "Melancholic": {"sad": 0.6, "energetic": -0.2, "dark": 0.2},
    "Hypnotic": {"electronic": 0.5, "danceable": 0.3, "energetic": 0.2},
    "Aggressive": {"aggressive": 0.8, "energetic": 0.2},
    "Party": {"party": 0.6, "danceable": 0.3, "happy": 0.1},
}

TAXONOMIES: dict[str, dict[str, dict[str, float]]] = {
    "essentia": ESSENTIA_MOODS,
    "dj": DJ_MOODS,
    # The union keeps the Essentia definition for labels that occur in both
    # vocabularies (Aggressive, Party), so ``all`` remains consistent with
    # the default taxonomy.
    "all": {**DJ_MOODS, **ESSENTIA_MOODS},
}

DEFAULT_CONFIG: dict[str, Any] = {
    "auto": False,
    "write": False,
    "comments": False,
    "force": False,
    "pretend": False,
    "album": False,
    "album_items": True,
    "taxonomy": "essentia",
    "style": "positive",
    "threshold": 0.5,
    "max_moods": 3,
    "separator": "; ",
    "negative_prefix": "Not ",
    "min_coverage": 0.0,
    "fallback": "",
    "bpm_range": [60.0, 180.0],
    "loudness_range": [-60.0, 0.0],
    "sources": {},
    "features": {},
    "moods": {},
}


class MoodCLIOpts(Protocol):
    album: bool | None
    force: bool | None
    pretend: bool | None
    write: bool | None
    limit: int | None


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class MoodData:
    """Everything the plugin learned about one item or one album.

    ``raw`` contains the actual beets field names and numeric values that were
    used, which is useful for debugging and for tests.  ``features`` contains
    the blended canonical features, ``moods`` the final mood scores.
    """

    raw: dict[str, float] = field(default_factory=dict)
    features: dict[str, float] = field(default_factory=dict)
    feature_coverage: dict[str, float] = field(default_factory=dict)
    moods: dict[str, float] = field(default_factory=dict)
    mood_coverage: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceConfig:
    name: str
    priority: int
    weight: float
    prefix: str


# ---------------------------------------------------------------------------
# Plugin
# ---------------------------------------------------------------------------


class MoodPlugin(plugins.BeetsPlugin):
    """Write a mood tag derived from acoustic-analysis metadata."""

    item_types: ClassVar[dict[str, types.Type]] = {"mood": types.STRING}
    album_types: ClassVar[dict[str, types.Type]] = {"mood": types.STRING}

    def __init__(self) -> None:
        super().__init__()

        self.config.add(DEFAULT_CONFIG)

        # Add the standard mood tag to MediaFile.  Be defensive so that a
        # second plugin instance (or another plugin that already defined the
        # field) does not make loading fail.
        if "mood" not in mediafile.MediaFile.__dict__:
            self.add_media_field("mood", MOOD_MEDIA_FIELD)

        try:
            enabled_plugins = beets.config["plugins"].as_str_seq()
        except (confuse.NotFoundError, confuse.ConfigError):
            enabled_plugins = []
        self._enabled_plugins = set(enabled_plugins or [])
        self.sources = self._compile_sources()
        self.features = self._compile_features()
        self.taxonomy = self._compile_taxonomy()
        self.moods = self._compile_moods()
        self.mood_order = {label: index for index, label in enumerate(self.moods)}

        self.style = self.config["style"].as_str()
        if self.style not in {"positive", "binary"}:
            raise UserError("mood.style must be 'positive' or 'binary'")
        if self.style == "binary" and self.config["taxonomy"].as_str() not in {
            "essentia",
            "all",
        }:
            raise UserError("mood.style 'binary' requires taxonomy 'essentia' or 'all'")

        self.threshold = self._number("threshold", 0.0, 1.0)
        self.min_coverage = self._number("min_coverage", 0.0, 1.0)
        self.max_moods = self.config["max_moods"].get(int)
        if self.max_moods < 1:
            raise UserError("mood.max_moods must be at least 1")
        self.separator = self.config["separator"].as_str()
        self.negative_prefix = self.config["negative_prefix"].as_str()
        self.fallback = self.config["fallback"].as_str()
        self.album_items = self.config["album_items"].get(bool)
        self.bpm_range = self._float_range("bpm_range")
        self.loudness_range = self._float_range("loudness_range")

        if self.config["auto"].get(bool):
            self.import_stages = [self.imported]

    # -- configuration -----------------------------------------------------

    def _number(self, key: str, minimum: float, maximum: float) -> float:
        value = self.config[key].get(float)
        if not minimum <= value <= maximum:
            raise UserError(f"mood.{key} must be between {minimum} and {maximum}")
        return value

    def _float_range(self, key: str) -> tuple[float, float]:
        values = self.config[key].get(list)
        if not isinstance(values, list) or len(values) != 2:
            raise UserError(f"mood.{key} must be a two-element list")
        try:
            low, high = (float(value) for value in values)
        except (TypeError, ValueError) as exc:
            raise UserError(f"mood.{key} must contain numbers") from exc
        if low >= high:
            raise UserError(f"mood.{key} must be in ascending order")
        return low, high

    def _compile_sources(self) -> dict[str, SourceConfig]:
        configured = self.config["sources"].get() or {}
        if not isinstance(configured, dict):
            raise UserError("mood.sources must be a mapping")

        sources: dict[str, SourceConfig] = {}
        for name in sorted({*DEFAULT_SOURCES, *configured}):
            defaults = DEFAULT_SOURCES.get(
                name, {"priority": 99, "weight": 1.0, "prefix": ""}
            )
            override = configured.get(name) or {}
            if not isinstance(override, dict):
                raise UserError(f"mood.sources.{name} must be a mapping")
            merged = {**defaults, **override}
            try:
                priority = int(merged["priority"])
                weight = float(merged["weight"])
                prefix = str(merged.get("prefix") or "")
            except (TypeError, ValueError) as exc:
                raise UserError(
                    f"invalid configuration for mood.sources.{name}"
                ) from exc
            if weight < 0:
                raise UserError(f"mood.sources.{name}.weight must not be negative")
            if prefix == "auto" and name != "xtractor":
                raise UserError(
                    f"mood.sources.{name}.prefix 'auto' is only valid for xtractor"
                )
            sources[name] = SourceConfig(name, priority, weight, prefix)
        return sources

    def _compile_features(self) -> dict[str, dict[str, float]]:
        features = copy.deepcopy(DEFAULT_FEATURES)
        configured = self.config["features"].get() or {}
        if not isinstance(configured, dict):
            raise UserError("mood.features must be a mapping")

        for name, definition in configured.items():
            if not definition:
                features.pop(name, None)
                continue
            if not isinstance(definition, dict):
                raise UserError(f"mood.features.{name} must be a mapping")
            features[name] = {
                str(binding): self._weight(weight, f"mood.features.{name}.{binding}")
                for binding, weight in definition.items()
            }

        for name, definition in features.items():
            if not definition:
                raise UserError(
                    f"mood.features.{name} must contain at least one source"
                )
            for binding in definition:
                self._parse_binding(binding)

        return features

    def _compile_taxonomy(self) -> str:
        taxonomy = self.config["taxonomy"].as_str()
        if taxonomy not in {*TAXONOMIES, "custom"}:
            choices = ", ".join(sorted({*TAXONOMIES, "custom"}))
            raise UserError(f"mood.taxonomy must be one of: {choices}")
        return taxonomy

    def _compile_moods(self) -> dict[str, dict[str, float]]:
        if self.taxonomy == "custom":
            moods: dict[str, dict[str, float]] = {}
        else:
            moods = copy.deepcopy(TAXONOMIES[self.taxonomy])

        configured = self.config["moods"].get() or {}
        if not isinstance(configured, dict):
            raise UserError("mood.moods must be a mapping")

        for name, definition in configured.items():
            if not definition:
                moods.pop(name, None)
                continue
            if not isinstance(definition, dict):
                raise UserError(f"mood.moods.{name} must be a mapping")
            moods[name] = {
                str(feature): self._weight(weight, f"mood.moods.{name}.{feature}")
                for feature, weight in definition.items()
            }

        if not moods:
            raise UserError("mood.moods must define at least one mood")

        for name, definition in moods.items():
            if not definition:
                raise UserError(f"mood.moods.{name} must contain at least one feature")
            for feature in definition:
                if feature not in self.features:
                    raise UserError(
                        f"mood.moods.{name} references unknown feature {feature!r}"
                    )

        return moods

    @staticmethod
    def _weight(value: Any, where: str) -> float:
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise UserError(f"{where} must be a number") from exc

    def _parse_binding(self, binding: str) -> tuple[str, str]:
        source, separator, field_name = binding.partition(".")
        if not separator or not source or not field_name:
            raise UserError(
                f"invalid source binding {binding!r}; expected 'source.field'"
            )
        if source not in self.sources:
            raise UserError(
                f"source binding {binding!r} uses unknown source {source!r}"
            )
        return source, field_name

    # -- source resolution -------------------------------------------------

    def _xtractor_active(self) -> bool:
        return "xtractor" in self._enabled_plugins

    def _xtractor_prefix(self) -> str | None:
        """Return the prefix xtractor is using, or None if it is unknown."""
        try:
            configured = beets.config["xtractor"]["field_prefix"].get(str)
        except (confuse.NotFoundError, confuse.ConfigError):
            configured = None

        if configured:
            return configured
        if self._xtractor_active():
            return ""
        return None

    def _candidate_fields(self, source: SourceConfig, field_name: str) -> list[str]:
        prefix = source.prefix
        if prefix == "auto":
            # xtractor can be configured with an empty prefix (its default)
            # or with the recommended "xtractor_" prefix.
            xtractor_prefix = self._xtractor_prefix()
            if xtractor_prefix is not None:
                if not xtractor_prefix:
                    return [field_name]
                return [f"{xtractor_prefix}{field_name}"]
            # The plugin is not active and no prefix is configured.  Only
            # look at namespaced fields: unprefixed names such as
            # ``mood_happy`` may have been written by an older plugin and
            # must not be mistaken for xtractor data.
            return [f"xtractor_{field_name}"]

        if prefix:
            if field_name.startswith(prefix):
                return [field_name]
            return [f"{prefix}{field_name}"]
        return [field_name]

    def _resolve_field(
        self, item: Item, source: SourceConfig, field_name: str
    ) -> tuple[str, float] | None:
        for candidate in self._candidate_fields(source, field_name):
            value = item.get(candidate)
            if value is None or value == "":
                continue
            number = self._coerce_value(field_name, value)
            if number is not None:
                return candidate, number
        return None

    def _coerce_value(self, field_name: str, value: Any) -> float | None:
        if isinstance(value, bool):
            return float(value)
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            lowered = text.lower()
            try:
                number = float(text)
            except ValueError:
                special = self._special_string(field_name, lowered)
                if special is not None:
                    return special
                return None
        else:
            return None

        if field_name in {"bpm", "tempo"}:
            return self._scale(number, self.bpm_range)
        if field_name == "loudness":
            return self._scale(number, self.loudness_range)
        if field_name == "mode":
            # Common convention: 0 = minor, 1 = major.  Return "minorness".
            return 1.0 - max(0.0, min(1.0, number))
        if field_name == "average_loudness":
            return max(0.0, min(1.0, number))
        return max(0.0, min(1.0, number))

    def _special_string(self, field_name: str, value: str) -> float | None:
        if field_name == "timbre":
            if value == "dark":
                return 1.0
            if value == "bright":
                return 0.0
        if field_name in {"key_edma_scale", "chords_scale", "scale"}:
            if value == "minor":
                return 1.0
            if value == "major":
                return 0.0
        if field_name == "voice_instrumental":
            if value == "instrumental":
                return 1.0
            if value in {"voice", "vocal"}:
                return 0.0
        if field_name == "tonal_atonal":
            if value == "tonal":
                return 1.0
            if value == "atonal":
                return 0.0
        if field_name == "initial_key":
            return self._minorness(value)
        if field_name.startswith("mood_"):
            if value.startswith("not"):
                return 0.0
            return 1.0
        return None

    @staticmethod
    def _minorness(value: str) -> float | None:
        text = value.strip().lower()
        if not text:
            return None
        if "minor" in text or text.endswith("min"):
            return 1.0
        if "major" in text or text.endswith("maj"):
            return 0.0
        # Camelot wheel: 8A = A minor, 8B = C major.
        camelot = re.fullmatch(r"\d+([ab])", text)
        if camelot:
            return 1.0 if camelot.group(1) == "a" else 0.0
        # Open Key: 1m = minor, 1d = major.
        open_key = re.fullmatch(r"\d+([md])", text)
        if open_key:
            return 1.0 if open_key.group(1) == "m" else 0.0
        if text.endswith("m"):
            return 1.0
        return None

    @staticmethod
    def _scale(value: float, limits: tuple[float, float]) -> float:
        low, high = limits
        return max(0.0, min(1.0, (value - low) / (high - low)))

    # -- feature and mood calculation -------------------------------------

    def _feature_value(
        self, item: Item, name: str
    ) -> tuple[float | None, float, dict[str, float]]:
        bindings = self.features[name]
        resolved: list[tuple[SourceConfig, str, float, float]] = []
        for binding, weight in bindings.items():
            source_name, field_name = self._parse_binding(binding)
            source = self.sources[source_name]
            if source.weight == 0 or weight == 0:
                continue
            result = self._resolve_field(item, source, field_name)
            if result is None:
                continue
            actual_field, value = result
            resolved.append((source, actual_field, value, weight))

        if not resolved:
            return None, 0.0, {}

        # If two bindings resolve to the same tag, do not count it twice.
        # Keep the highest-priority binding (and, on a tie, the first one).
        unique: dict[str, tuple[SourceConfig, str, float, float]] = {}
        for entry in resolved:
            source, actual_field, value, weight = entry
            previous = unique.get(actual_field)
            if previous is None or source.priority < previous[0].priority:
                unique[actual_field] = entry

        best_priority = min(entry[0].priority for entry in unique.values())
        selected = [
            entry for entry in unique.values() if entry[0].priority == best_priority
        ]

        total = 0.0
        numerator = 0.0
        raw: dict[str, float] = {}
        for source, actual_field, value, weight in selected:
            magnitude = abs(weight) * source.weight
            if magnitude == 0:
                continue
            total += magnitude
            if weight >= 0:
                numerator += magnitude * value
            else:
                numerator += magnitude * (1.0 - value)
            raw[actual_field] = value

        if total == 0:
            return None, 0.0, {}

        all_weight = sum(
            abs(weight) * self.sources[self._parse_binding(binding)[0]].weight
            for binding, weight in bindings.items()
        )
        coverage = total / all_weight if all_weight else 0.0
        return numerator / total, coverage, raw

    def _score_moods(
        self, features: Mapping[str, float]
    ) -> tuple[dict[str, float], dict[str, float]]:
        scores: dict[str, float] = {}
        coverages: dict[str, float] = {}
        for name, definition in self.moods.items():
            total = 0.0
            numerator = 0.0
            configured = 0.0
            for feature, weight in definition.items():
                configured += abs(weight)
                value = features.get(feature)
                if value is None:
                    continue
                total += abs(weight)
                if weight >= 0:
                    numerator += abs(weight) * value
                else:
                    numerator += abs(weight) * (1.0 - value)
            if total == 0:
                continue
            coverage = total / configured if configured else 0.0
            if coverage < self.min_coverage:
                continue
            scores[name] = numerator / total
            coverages[name] = coverage
        return scores, coverages

    def analyze_item(self, item: Item) -> MoodData:
        data = MoodData()
        for name in self.features:
            value, coverage, raw = self._feature_value(item, name)
            if value is None:
                continue
            data.features[name] = value
            data.feature_coverage[name] = coverage
            data.raw.update(raw)
        data.moods, data.mood_coverage = self._score_moods(data.features)
        return data

    def analyze_album(
        self, album: Album, items: Sequence[Item] | None = None
    ) -> MoodData:
        if items is None:
            items = list(album.items())
        item_data = [self.analyze_item(item) for item in items]
        data = MoodData()
        for name in self.features:
            values = [
                analysis.features[name]
                for analysis in item_data
                if name in analysis.features
            ]
            if not values:
                continue
            coverages = [
                analysis.feature_coverage.get(name, 0.0)
                for analysis in item_data
                if name in analysis.features
            ]
            data.features[name] = sum(values) / len(values)
            data.feature_coverage[name] = (
                sum(coverages) / len(coverages) if coverages else 0.0
            )
        data.moods, data.mood_coverage = self._score_moods(data.features)
        return data

    def select_moods(self, data: MoodData) -> list[str]:
        if self.style == "binary":
            labels = []
            for label in ESSENTIA_MOODS:
                score = data.moods.get(label)
                if score is None:
                    continue
                if score >= self.threshold:
                    labels.append(label)
                else:
                    labels.append(f"{self.negative_prefix}{label}")
            if labels:
                return labels

        ranked = sorted(
            data.moods.items(),
            key=lambda pair: (
                -pair[1],
                self.mood_order.get(pair[0], len(self.mood_order)),
            ),
        )
        labels = [label for label, score in ranked if score >= self.threshold][
            : self.max_moods
        ]
        if not labels and self.fallback:
            labels = [self.fallback]
        return labels

    def format_moods(self, labels: Iterable[str]) -> str:
        return self.separator.join(labels)

    def _set_item_mood(self, item: Item, mood: str) -> None:
        item["mood"] = mood
        if self.config["comments"].get(bool):
            separator = " || "
            comments = " ".join((item.comments or "").splitlines())
            old_mood = item.get("mood")
            old_prefix = " ".join(old_mood.splitlines()) if old_mood else ""
            if old_prefix and (
                comments == old_prefix
                or comments.startswith(old_prefix + separator)
            ):
                comments = comments[len(old_prefix) :].removeprefix(separator)
            section = " ".join(mood.splitlines())
            item.comments = separator.join(filter(None, (section, comments)))

    # -- command -----------------------------------------------------------

    def commands(self) -> list[ui.Subcommand]:
        cmd = ui.Subcommand(
            "mood", help="derive and write mood tags from analysis data"
        )
        cmd.parser.add_option(
            "-a",
            "--album",
            action="store_true",
            dest="album",
            default=None,
            help="compute one mood per album (default: per item)",
        )
        cmd.parser.add_option(
            "-A",
            "--items",
            action="store_false",
            dest="album",
            default=None,
            help="compute a mood per item",
        )
        cmd.parser.add_option(
            "-f",
            "--force",
            action="store_true",
            dest="force",
            default=None,
            help="overwrite existing mood tags",
        )
        cmd.parser.add_option(
            "-F",
            "--no-force",
            action="store_false",
            dest="force",
            default=None,
            help="keep existing mood tags",
        )
        cmd.parser.add_option(
            "-p",
            "--pretend",
            action="store_true",
            dest="pretend",
            default=None,
            help="show what would be written without changing anything",
        )
        cmd.parser.add_option(
            "-w",
            "--write",
            action="store_true",
            dest="write",
            default=None,
            help="write the mood tag to the media file",
        )
        cmd.parser.add_option(
            "-W",
            "--no-write",
            action="store_false",
            dest="write",
            default=None,
            help="only update the beets database",
        )
        cmd.parser.add_limit_option()
        cmd.func = self._run_cmd
        return [cmd]

    def _run_cmd(self, lib: Library, opts: MoodCLIOpts, args: list[str]) -> None:
        album_mode = (
            self.config["album"].get(bool) if opts.album is None else opts.album
        )
        force = self.config["force"].get(bool) if opts.force is None else opts.force
        pretend = (
            self.config["pretend"].get(bool) if opts.pretend is None else opts.pretend
        )
        if opts.write is None:
            write = self.config["write"].get(bool) or ui.should_write()
        else:
            write = opts.write

        if album_mode:
            self._process_albums(
                lib.albums(args, limit=opts.limit),
                write=write,
                force=force,
                pretend=pretend,
            )
        else:
            self._process_items(
                lib.items(args, limit=opts.limit),
                write=write,
                force=force,
                pretend=pretend,
            )

    def _process_items(
        self, items: Iterable[Item], *, write: bool, force: bool, pretend: bool
    ) -> None:
        for item in items:
            existing = item.get("mood")
            if existing and not force:
                self._log.info("mood already set for {}: {}", item, existing)
                continue

            data = self.analyze_item(item)
            labels = self.select_moods(data)
            if not labels:
                self._log.warning("could not determine a mood for {}", item)
                continue

            mood = self.format_moods(labels)
            self._log.debug("mood scores for {}: {}", item, data.moods)
            if pretend:
                self._log.info("would set mood for {} to {}", item, mood)
                continue

            self._set_item_mood(item, mood)
            item.store()
            if write:
                item.try_write()
            self._log.info("set mood for {} to {}", item, mood)

    def _process_albums(
        self,
        albums: Iterable[Album],
        *,
        write: bool,
        force: bool,
        pretend: bool,
    ) -> None:
        for album in albums:
            existing = album.get("mood")
            if existing and not force:
                self._log.info("mood already set for album {}: {}", album, existing)
                continue

            items = list(album.items())
            if not items:
                continue
            data = self.analyze_album(album, items)
            labels = self.select_moods(data)
            if not labels:
                self._log.warning("could not determine a mood for album {}", album)
                continue

            mood = self.format_moods(labels)
            self._log.debug("mood scores for album {}: {}", album, data.moods)
            if pretend:
                self._log.info("would set mood for album {} to {}", album, mood)
                continue

            album["mood"] = mood
            album.store()
            if self.album_items:
                for item in items:
                    self._set_item_mood(item, mood)
                    item.store()
                    if write:
                        item.try_write()
            self._log.info("set mood for album {} to {}", album, mood)

    def imported(self, _: ImportSession, task: ImportTask) -> None:
        self._process_items(
            task.imported_items(),
            write=ui.should_write() or self.config["write"].get(bool),
            force=self.config["force"].get(bool),
            pretend=False,
        )
