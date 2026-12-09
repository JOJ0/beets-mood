"""Small, self-contained test harness for the mood plugin.

The beets test helper lives in the beets source distribution and depends on
beets' own audio fixtures.  This module provides just enough of the same
behaviour to keep the plugin's tests independent of the beets checkout.
"""

from __future__ import annotations

import os
import shutil
import sys
import wave
from copy import deepcopy
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import Mock, patch

import beets
import beets.plugins
import beets.ui
import pytest
from beets.library import Album, Item, Library


def _write_silence(path: Path, seconds: float = 0.1) -> None:
    """Write a tiny valid WAV file that mediafile can tag."""
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(b"\x00\x00" * int(44100 * seconds))


class PluginTestHelper:
    """Minimal pytest helper for a single beets plugin."""

    plugin = "mood"

    @pytest.fixture(autouse=True)
    def _plugin_setup(self):
        self.setup_beets()
        try:
            yield
        finally:
            self.teardown_beets()

    def setup_beets(self) -> None:
        self.temp_path = Path(mkdtemp(prefix="beets-mood-"))
        self.lib_path = self.temp_path / "library"
        self.lib_path.mkdir()

        self.env_patcher = patch.dict(
            os.environ,
            {
                "BEETSDIR": str(self.temp_path),
                "HOME": str(self.temp_path),
            },
        )
        self.env_patcher.start()

        baseline = beets.IncludeLazyConfig("beets", beets.__name__)
        baseline.read(user=False, defaults=True)
        baseline["plugins"] = []
        baseline["verbose"] = 2
        baseline["ui"]["color"] = False
        baseline["threaded"] = False
        baseline["create_backup_before_migrations"] = False

        self.config = beets.config
        self.config.clear()
        self.config._materialized = True
        self.config.sources.extend(deepcopy(baseline.sources))
        self.config["directory"] = str(self.lib_path)

        self.lib = Library(":memory:", self.lib_path)
        self._item_count = 0
        self.load_plugins()

    def teardown_beets(self) -> None:
        self.unload_plugins()
        self.lib._close()
        self.env_patcher.stop()
        shutil.rmtree(self.temp_path, ignore_errors=True)

    def load_plugins(self, *plugins: str) -> None:
        names = plugins or (self.plugin,)
        self.config["plugins"] = names
        beets.plugins.load_plugins()

    def unload_plugins(self) -> None:
        beets.plugins.BeetsPlugin.listeners.clear()
        beets.plugins.BeetsPlugin._raw_listeners.clear()
        self.config["plugins"] = []
        beets.plugins._instances.clear()

    def run_command(self, *args: str, lib: Library | None = None) -> None:
        sys.argv = ["beet", *args]
        lib = lib or self.lib
        with (
            patch.object(lib, "_close", Mock()),
            patch("beets.ui._open_library", return_value=lib),
        ):
            beets.ui._raw_main(list(args))

    def add_item_fixture(self, **values) -> Item:
        self._item_count += 1
        values.setdefault("title", f"title {self._item_count}")
        values.setdefault("artist", "the artist")
        values.setdefault("album", "the album")
        values.setdefault("track", self._item_count)
        values.setdefault("format", "WAV")
        values["db"] = self.lib

        path = self.temp_path / f"item-{self._item_count}.wav"
        _write_silence(path)
        values.setdefault("path", path)

        item = Item(**values)
        item.mtime = 12345
        item.add(self.lib)
        item.store()
        return item

    def add_album_fixture(self, track_count: int = 1, **values) -> Album:
        items = [
            self.add_item_fixture(track=track, **values)
            for track in range(1, track_count + 1)
        ]
        return self.lib.add_album(items)
