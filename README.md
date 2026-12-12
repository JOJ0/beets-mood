# beets-mood

A [beets](https://beets.io/) plugin that derives a human-readable `mood` tag
from acoustic-analysis fields that other beets plugins (and beets itself)
already store.

It blends the available fields into a small set of **canonical features** and
turns those features into a mood label, either per track or per album. The
plugin does not analyse audio itself. Its job is to resolve the data you
already have from [xtractor](https://github.com/adamjakab/BeetsPluginXtractor),
[vibenet](https://github.com/jaeheonshim/vibenet), and beets' own fields, then
make a consistent decision about the mood.

## Why

AcousticBrainz and the Spotify audio-features API are gone, but the data they
left behind is still useful. Modern analysis plugins provide similar signals.
`beets-mood` is a source-agnostic layer on top of them:

- xtractor and vibenet contribute equally by default.
- When one source is missing, the remaining sources are renormalised instead
  of counting missing data as zero.
- Per-field weights, per-source weights, and priorities are configurable.
- The same engine supports per-track and per-album moods.
- The default taxonomy matches Essentia's seven binary moods, so it fits
  libraries that already use those labels.

## Installation

```console
pip install beets-mood
```

Enable the plugin in your beets configuration:

```yaml
plugins:
    - mood
```

You will normally also want at least one analysis plugin:

```yaml
plugins:
    - xtractor
    - vibenet
    - mood
```

## Usage

```console
beet mood [OPTIONS] [QUERY...]
```

Without `--album`, the command works one track at a time. With `--album` it
computes one mood per album from the average of its tracks.

```console
$ beet mood
$ beet mood -a
$ beet mood -f -w artist:Aphex Twin
$ beet mood -p year:2024
```

| Option | Description |
| --- | --- |
| `-a`, `--album` | Compute one mood per album and write it to the album and (by default) every track. |
| `-A`, `--items` | Compute a mood per track, overriding `album: yes`. |
| `-f`, `--force` | Recompute the mood even if it already exists. |
| `-F`, `--no-force` | Keep an existing mood, overriding `force: yes`. |
| `-p`, `--pretend` | Show what would be written without changing anything. |
| `-w`, `--write` | Write the mood to the media file tag as well as the database. |
| `-W`, `--no-write` | Update only the beets database. |
| `-l`, `--limit LIMIT` | Process at most `LIMIT` items or albums. |

The plugin writes the standard `mood` tag:

- ID3v2.4: `TMOO` (and `TXXX:MOOD` as a compatibility fallback)
- Vorbis/APE: `MOOD`
- MP4: `----:com.apple.iTunes:MOOD`
- ASF: `WM/Mood`

Use `-w` to write the media tag as well as the beets database. `beet -w` and
the `write` configuration option also enable it globally.

## Sources and precedence

| Source | Fields |
| --- | --- |
| `xtractor` | Essentia's seven binary moods, `danceability`, `average_loudness`, `timbre`, `voice_instrumental`, and key information. |
| `vibenet` | `valence`, `energy`, `danceability`, `acousticness`, `instrumentalness`, `liveness`, and `speechiness`. |
| `core` | Built-in beets fields, currently `bpm` and `initial_key`. |

Lower `priority` wins. Sources with the same priority are blended. By default
`xtractor` and `vibenet` both have priority `0`, so when both provide a value
for a feature they contribute equally. `core` is priority `1`.

Only fields that are actually present are used. If xtractor is missing a
value, the plugin falls back to vibenet and then to core fields. The blend is
renormalised, so missing sources do not silently count as zero.

> **xtractor prefixes:** xtractor can be configured with
> `field_prefix: xtractor_` (recommended when several plugins provide similar
> field names) or with an empty prefix. The plugin detects the configured
> prefix automatically. When xtractor is not enabled, only `xtractor_<field>`
> names are read. This avoids treating legacy unprefixed `mood_*` fields or
> vibenet's `danceability` as xtractor data.

## Canonical features

Each mood is scored from one or more canonical features. A feature is a
weighted blend of source fields. Negative weights invert a source: the feature
rises when the field is low.

| Feature | Meaning |
| --- | --- |
| `acoustic` | Acoustic, organic, non-electronic character. |
| `aggressive` | Harsh, intense, high-energy negative valence. |
| `electronic` | Electronic, synthetic character. |
| `happy` | Positive valence and upbeat character. |
| `party` | Danceable, celebratory, social character. |
| `relaxed` | Calm, low-energy, acoustic character. |
| `sad` | Negative valence and low-energy character. |
| `danceable` | Rhythmic suitability for dancing. |
| `energetic` | Overall intensity from energy, loudness, and tempo. |
| `dark` | Dark timbre and minor-key character. |
| `instrumental` | Instrumental character. |
| `vocal` | Presence of vocals. |

The default bindings are intentionally simple. For example, `happy` is the
blend of `xtractor.mood_happy` and `vibenet.valence`.

## Taxonomies

### `essentia` (default)

The seven binary Essentia moods: `Acoustic`, `Aggressive`, `Electronic`,
`Happy`, `Party`, `Relaxed`, and `Sad`. These are the labels most likely to
match existing Essentia-based tags. The default output keeps only positive
labels.

### `dj`

A DJ-oriented vocabulary: `Dark`, `Uplifting`, `Euphoric`, `Energetic`,
`Chill`, `Groovy`, `Melancholic`, `Hypnotic`, `Aggressive`, and `Party`. It is
inspired by the MyTag categories used in Rekordbox/Lexicon workflows.

### `all`

The union of the `essentia` and `dj` vocabularies.

### `custom`

Start from an empty vocabulary and define every mood yourself with the `moods`
option.

By default the plugin emits up to three labels whose score is at least
`threshold`. With `style: binary` it instead emits every Essentia label,
prefixing labels below the threshold with `Not `. This is the legacy binary tag
format used by existing Navidrome libraries, e.g. `Happy; Not Sad; Party`. It
only affects the output format and does not contact any API.

## Configuration

Add a `mood:` section to your beets configuration. The defaults are:

```yaml
mood:
    auto: no
    write: no
    comments: no
    force: no
    pretend: no
    album: no
    album_items: yes
    taxonomy: essentia
    style: positive
    threshold: 0.5
    max_moods: 3
    separator: "; "
    negative_prefix: "Not "
    min_coverage: 0.0
    fallback: ""
    bpm_range: [60.0, 180.0]
    loudness_range: [-60.0, 0.0]
    sources: {}
    features: {}
    moods: {}
```

### General options

`auto`
: Compute moods automatically during import, after the import stages have
  run. This is off by default because analysis plugins such as xtractor and
  vibenet need to run first. If you enable it, make sure their import stages
  are enabled as well.

`write`
: Write the mood to the media file tag in addition to the database. The `-w`
  command-line flag enables this for one run; `beet -w` also enables writing
  globally.

`comments`
: Also add the mood to each track's comments, for players such as Rekordbox
  that do not support the mood tag. The plugin puts the mood at the beginning,
  followed by ` || ` and the existing comment. When recomputing, a leading
  section matching the previous mood is replaced. If that mood has been
  changed separately, the old section is kept as part of the comment.
  Newlines in the mood and comment are replaced with spaces.
  Comments are updated in the database; use `-w` or `write: yes` to update
  media files too. Existing moods are skipped unless `force` is enabled. In
  album mode, track comments are updated only when `album_items` is enabled.

`force`
: Overwrite an existing mood. Without this option, items and albums that
  already have a non-empty `mood` are skipped.

`pretend`
: Show what would be written without modifying the database or files.

`album`
: Make `beet mood` operate on albums by default, as if `-a` were given.

`album_items`
: In album mode, also write the album's mood to every track in the album. Set
  this to `no` to update only the album record.

`taxonomy`
: The mood vocabulary: `essentia`, `dj`, `all`, or `custom`.

`style`
: How labels are selected. `positive` emits the highest-scoring labels that
  reach `threshold`, up to `max_moods`. `binary` emits all seven Essentia
  labels and uses `negative_prefix` for low scores.

`threshold`
: Minimum score for a label in `positive` style, and the cutoff between
  positive and negative labels in `binary` style.

`max_moods`
: Maximum number of labels emitted in `positive` style. `1` is useful for a
  single-valued mood tag; larger values work well as a list.

`separator`
: String used to join multiple labels.

`negative_prefix`
: Prefix for labels below the threshold in `binary` style.

`min_coverage`
: Minimum fraction of a mood's configured features that must be present
  before the mood is scored. Raise this if you want to avoid weak guesses when
  only a single source field is available.

`fallback`
: Label to use when no mood reaches the threshold. An empty string means that
  no mood is written.

`bpm_range`
: Range used to normalise `bpm` to a 0-1 energy hint. Values outside the range
  are clamped.

`loudness_range`
: Range used to normalise a `loudness` field to a 0-1 energy hint. This is
  used only if you bind such a field yourself; the built-in xtractor field
  `average_loudness` is already in the 0-1 range.

### Sources, features, and moods

`sources`
: Override source settings. Each source accepts `priority`, `weight`, and
  `prefix`. A source `weight` of `0` disables that source without removing its
  bindings.

  ```yaml
  mood:
      sources:
          vibenet:
              weight: 0.5
          core:
              priority: 0
  ```

`features`
: Override or add canonical features. Each entry maps a `source.field`
  binding to a weight. A negative weight means "use one minus the field".
  Setting an existing feature to an empty mapping removes it.

  ```yaml
  mood:
      features:
          danceable:
              xtractor.danceability: 0.5
              vibenet.danceability: 0.5
  ```

`moods`
: Override or add moods. Each entry maps a feature name to a weight. Setting
  an existing mood to an empty mapping removes it. Together with
  `taxonomy: custom` this gives you complete control.

  ```yaml
  mood:
      taxonomy: custom
      moods:
          Chill:
              relaxed: 0.7
              energetic: -0.3
          Peak Time:
              energetic: 0.6
              danceable: 0.4
  ```

  Negative feature weights invert the feature, so `energetic: -0.3` rewards
  lower energy.

## Source precedence and the 50/50 default

The default bindings already give xtractor and vibenet equal weight. For
example, `danceable` is:

```yaml
mood:
    features:
        danceable:
            xtractor.danceability: 0.5
            vibenet.danceability: 0.5
```

If you want to make xtractor's danceability twice as important as vibenet's,
set the source weights:

```yaml
mood:
    features:
        danceable:
            xtractor.danceability: 1.0
            vibenet.danceability: 1.0
    sources:
        xtractor:
            weight: 2.0
        vibenet:
            weight: 1.0
```

The source `weight` multiplies every binding from that source. The binding
weight controls the balance inside one feature. Both are renormalised, so only
relative values matter.

## Album mode

`beet mood -a` computes each track's features, averages the features across
the album, and then scores the album's mood once. Averaging features rather
than tags means a single outlier track does not dominate the album's label.
With `album_items: yes` (the default) the resulting mood is also written to
every track, which makes the album consistent in players that only display
track tags.

## Rekordbox and other DJ software

The plugin writes the standard `MOOD` tag listed above, but Rekordbox does not
read it. As a workaround, enable `comments: yes` to include the mood labels in
the track's comments, and use `-w` to write them to the file.

This does not populate Rekordbox's *MyTag* or configure its Related Tracks
`Moods` criterion. It is not clear what Rekordbox uses for that criterion, so
do not assume it uses the standard mood tag or the comment text.

For DJ use, `taxonomy: dj` with `max_moods: 3` is a good starting point. If you
prefer one label, set `max_moods: 1`.

## Other useful sources

The plugin intentionally keeps the source list focused, but these fields are
also available in many libraries and can be added as custom bindings:

- `xtractor.mood_mirex` and `xtractor.mood_mirex_cluster_*`: the MIREX mood
  clusters. They are useful if you want a more granular taxonomy than the
  seven Essentia labels.
- `xtractor.tonal_atonal`, `xtractor.key_edma_scale`, and
  `xtractor.key_edma`: tonal and key information.
- `vibenet.liveness` and `vibenet.speechiness`: useful for separating live
  recordings and spoken-word tracks from studio music.
- `lastgenre`: genre tags can be a useful tie-breaker, but they are not
  acoustic measurements and are not used by default.
- `autobpm`, `keyfinder`, and `replaygain`: tempo, key, and loudness data that
  can feed the `energetic` and `dark` features.
- `beatport`: Beatport metadata does not include a mood field, but its genre
  and release metadata can be combined with the features above.

To use any of these, add a feature or bind it in `moods` via the `features`
option.

## Development

```console
python -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"
pytest
```

The tests create their own temporary beets library and audio fixtures.

## License

MIT. See [LICENSE](LICENSE).
