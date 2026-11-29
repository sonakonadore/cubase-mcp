"""Adapters for Cubase transport and exchange-file clip previews."""

import math
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
import shutil
from pathlib import Path
from typing import Optional
from .. import server as native
from .archive import operation
from .clips import notes_of


def _playback(playing):
    b = native.bridge()
    state = native.get_transport_state.__wrapped__()
    if state["playing"] == playing:
        return state
    native.transport.__wrapped__("play" if playing else "stop")
    confirmed = b.wait_for(
        lambda: native._flag(b, "transport.play") == playing, timeout=3
    )
    if not confirmed:
        b.refresh()
    state = native.get_transport_state.__wrapped__()
    if state["playing"] != playing:
        raise ValueError("Cubase did not confirm the requested transport state")
    return state


def start_playback() -> dict:
    """Start the active Cubase transport and wait for host feedback."""
    return _playback(True)


def stop_playback() -> dict:
    """Stop the active Cubase transport and wait for host feedback."""
    _stop_previews()
    return _playback(False)


def set_arrangement_time(time: float, numerator: int = 4, denominator: int = 4) -> dict:
    """Set the cursor at a quarter-note offset in a constant meter. Use the project's numerator and denominator."""
    if (
        not math.isfinite(time)
        or time < 0
        or numerator < 1
        or denominator not in (1, 2, 4, 8, 16)
    ):
        raise ValueError("Invalid beat offset or time signature")
    bridge = native.bridge()
    formats = bridge.transport
    if native._is_musical(formats.get("cursor_format")):
        display = "primary"
    elif formats.get("cursor2_format") and native._is_musical(
        formats["cursor2_format"]
    ):
        display = "secondary"
    else:
        raise ValueError(
            "Set either Cubase time display to Bars+Beats for absolute beat positioning"
        )
    quarters_in_ticks = 480
    ticks_per_beat = 4 * quarters_in_ticks // denominator
    bar, remainder = divmod(round(time * quarters_in_ticks), numerator * ticks_per_beat)
    beat, remainder = divmod(remainder, ticks_per_beat)
    sixteenth, ticks = divmod(remainder, quarters_in_ticks // 4)
    position = f"{bar + 1}.{beat + 1}.{sixteenth + 1}.{ticks}"
    bridge.request("time", locator="cursor", value=position, display=display)
    return {"set": position, "quarter_notes": time, "display": display}


def switch_to_arrangement_view() -> dict:
    """Raise the frontmost Cubase project window on macOS."""
    script = """
    tell application "System Events" to tell (first application process whose bundle identifier is "com.steinberg.cubase14")
        set projects to every window whose name starts with "Cubase Pro Project - "
        if (count projects) is 0 then error "Open a Cubase project first"
        set targetWindow to item 1 of projects
        set frontmost to true
        perform action "AXRaise" of targetWindow
        return name of targetWindow
    end tell"""
    run = subprocess.run(
        ["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=12
    )
    if run.returncode:
        raise ValueError(run.stderr.strip())
    return {"window": run.stdout.strip()}


@dataclass
class _Preview:
    slot: int
    stop: threading.Event = field(default_factory=threading.Event)
    worker: Optional[threading.Thread] = None
    error: Optional[str] = None
    state: str = "queued"


_preview_lock = threading.RLock()
_previews = {}
_clocks = {}


def _stop_previews():
    with _preview_lock:
        running = [preview for track in _previews.values() for preview in track]
        for preview in running:
            preview.stop.set()
    for preview in running:
        if preview.worker:
            preview.worker.join(timeout=3)


def _launch_time(path, tempo, grid):
    now = time.perf_counter()
    active = any(
        preview.state in ("queued", "playing")
        for (project, _), track in _previews.items()
        if project == path
        for preview in track
    )
    if not active:
        _clocks[path] = (now, tempo)
    origin, clock_tempo = _clocks[path]
    if clock_tempo != tempo:
        raise ValueError("Stop this file's previews before changing its launch tempo")
    if grid == 0:
        return now
    period = 60 * grid / tempo
    return origin + math.ceil((now - origin) / period) * period


@operation()
def fire_clip(
    doc,
    track_index: int,
    clip_index: int,
    live_midi_channel: Optional[int] = None,
    loop: bool = False,
    quantization_beats: float = 0,
):
    """Launch a file slot once or loop it on a local shared beat grid. Set quantization_beats=4 for four-beat changes.
    MIDI uses a monitored track on NeoCP Notes. Audio plays on macOS. The preview clock runs at the file tempo."""
    from ..performer import play_notes

    if not math.isfinite(quantization_beats) or quantization_beats < 0:
        raise ValueError("Quantization must be a finite nonnegative number of beats")
    if live_midi_channel is not None and not 0 <= live_midi_channel <= 15:
        raise ValueError("MIDI channel must be 0–15")
    clip = doc.clip(track_index, clip_index)
    duration = float(clip.attrib["duration"]) / doc.units_per_beat(clip)
    tempo = float(doc.root.find("Transport/Tempo").attrib["value"])
    if (
        not math.isfinite(duration)
        or not math.isfinite(tempo)
        or min(duration, tempo) <= 0
    ):
        raise ValueError("The clip length and tempo must be positive")
    key = (doc.path, track_index)
    preview = _Preview(clip_index)
    audio = clip.find("Audio/File")
    temp = None
    if audio is None:
        sequence = [
            {
                "pitch": n["pitch"],
                "start": n["start_time"],
                "duration": min(n["duration"], duration - n["start_time"]),
                "velocity": n["velocity"],
                "channel": n["channel"]
                if live_midi_channel is None
                else live_midi_channel,
            }
            for n in notes_of(doc, clip)
            if not n["mute"] and n["start_time"] < duration
        ]
        link = native.bridge().link
        if not link.describe().get("notes"):
            raise ValueError("NeoCP Notes is unavailable")

        def play(start):
            play_notes(link, sequence, tempo, stop=preview.stop, t0=start)

        route = "NeoCP Notes"
    else:
        if audio.get("external") == "true":
            raise ValueError("Embed the audio in the project before previewing")
        path = audio.attrib["path"]
        temp = tempfile.TemporaryDirectory()
        media = Path(temp.name) / ("audio" + Path(path).suffix)
        with doc.source.open(path) as src, media.open("wb") as dst:
            shutil.copyfileobj(src, dst)

        def play(start):
            with subprocess.Popen(
                ["/usr/bin/afplay", str(media)], stderr=subprocess.DEVNULL
            ) as proc:
                deadline = start + duration * 60 / tempo
                while proc.poll() is None:
                    if preview.stop.wait(0.01) or time.perf_counter() >= deadline:
                        proc.terminate()
                        return
                if proc.poll() not in (None, 0) and not preview.stop.is_set():
                    raise ValueError("The macOS audio preview player failed")

        route = "macOS audio output"

    with _preview_lock:
        start = _launch_time(doc.path, tempo, quantization_beats)
        entries = _previews.setdefault(key, [])
        prior = [entry for entry in entries if entry.state in ("queued", "playing")]
        for entry in prior:
            if entry.state == "queued":
                entry.stop.set()
        entries[:] = prior + [preview]

        def run():
            try:
                if preview.stop.wait(max(0, start - time.perf_counter())):
                    return
                with _preview_lock:
                    if preview.stop.is_set():
                        return
                    for old in prior:
                        old.stop.set()
                    preview.state = "playing"
                for old in prior:
                    old.worker.join(timeout=2)
                    if old.worker.is_alive():
                        raise RuntimeError("The previous preview did not finish")
                beat_zero = start
                period = duration * 60 / tempo
                while not preview.stop.is_set():
                    play(beat_zero)
                    if not loop:
                        break
                    beat_zero += period
                    if beat_zero < time.perf_counter() - period:
                        beat_zero += (
                            math.floor((time.perf_counter() - beat_zero) / period)
                            * period
                        )
                    preview.stop.wait(max(0, beat_zero - time.perf_counter()))
            except Exception as exc:
                preview.error = str(exc)
            finally:
                preview.state = "failed" if preview.error else "stopped"
                if temp is not None:
                    temp.cleanup()

        preview.worker = threading.Thread(target=run, daemon=True)
        preview.worker.start()
    return {
        "route": route,
        "clip_index": clip_index,
        "loop": loop,
        "quantization_beats": quantization_beats,
        "tempo": tempo,
        "clock": "exchange project preview",
        "starts_in_seconds": max(0, start - time.perf_counter()),
    }


@operation()
def stop_clip(doc, track_index: int, clip_index: int) -> dict:
    """Stop a queued or playing preview in this file and release its sounding notes."""
    with _preview_lock:
        entries = [
            p
            for p in _previews.get((doc.path, track_index), [])
            if p.slot == clip_index and p.state in ("queued", "playing")
        ]
        for preview in entries:
            preview.stop.set()
    for preview in entries:
        preview.worker.join(timeout=3)
        if preview.worker.is_alive():
            raise RuntimeError("The clip preview is still stopping")
    return {"stopped": bool(entries)}


@operation()
def get_clip_playback_state(doc, track_index: int) -> dict:
    """Read the most recent preview status or playback error for this track."""
    with _preview_lock:
        return {
            "clips": [
                {"clip_index": p.slot, "state": p.state, "error": p.error}
                for p in _previews.get((doc.path, track_index), [])
            ]
        }
