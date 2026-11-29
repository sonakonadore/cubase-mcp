"""Ableton-compatible parameter names for tools with live and file-based Cubase counterparts."""

from typing import Literal
from .. import server as native
from . import devices, tracks


def get_track_info(
    track_index: int | str | None = None, track: int | str | None = None
) -> dict:
    """Inspect an active Cubase mixer channel using its name or zero-based live mixer index."""
    if (track_index is None) == (track is None):
        raise ValueError("Provide one track name or index")
    return native.get_track_info.__wrapped__(
        track if track is not None else track_index
    )


def set_tempo(tempo: float | None = None, bpm: float | None = None) -> dict:
    """Set the tempo in the active Cubase project and read the host tempo."""
    if (tempo is None) == (bpm is None):
        raise ValueError("Provide one tempo in BPM")
    return native.set_tempo.__wrapped__(bpm if bpm is not None else tempo)


def _live_ref(track, kind):
    if kind == "track" or isinstance(track, str):
        return track
    raise ValueError("Use the live mixer index or the exact FX/master channel name")


def get_track_routing(
    track_index: int | str,
    direction: Literal["input", "output"] | None = None,
    track_kind: tracks.Kind = "track",
) -> dict:
    """Supply a direction to inspect a live mixer input/output. Omit direction for the selected exchange file's output and channel IDs."""
    if direction is None:
        if not isinstance(track_index, int):
            raise ValueError("Use a file track index for exchange routing")
        return tracks.get_track_routing(track_index, track_kind)
    actual = devices.get_live_track_routing(_live_ref(track_index, track_kind))
    return {
        "target": "live",
        **actual,
        "direction": direction,
        "current": actual["routes"].get(direction),
    }


def set_track_routing(
    track_index: int | str,
    destination: str | None = None,
    track_kind: tracks.Kind = "track",
    direction: Literal["input", "output"] | None = None,
    selector: Literal["type", "channel"] | None = None,
    choice: str | None = None,
) -> dict:
    """With destination, set the exchange-file channel ID. With direction and choice, request a live Cubase bus by display name and verify it."""
    if direction is None:
        if (
            destination is None
            or choice is not None
            or selector is not None
            or not isinstance(track_index, int)
        ):
            raise ValueError(
                "Use destination and the exchange-file track index, or direction and a live bus choice"
            )
        return tracks.set_track_routing(track_index, destination, track_kind)
    if not choice or destination is not None:
        raise ValueError("Provide one exact live bus name in choice")
    return {
        "target": "live",
        **devices.set_live_track_routing(
            _live_ref(track_index, track_kind), direction, choice
        ),
    }
