"""Session slots are DAWproject scenes. Copy a slot to the arrangement for Cubase import."""

import copy
from pathlib import Path
from typing import Literal
import soundfile
from pydantic import BaseModel, Field, ConfigDict
from .archive import beats, child, operation, uid


Scope = Literal["session", "arrangement"]


class Note(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pitch: int = Field(ge=0, le=127)
    start_time: float = Field(ge=0)
    duration: float = Field(gt=0)
    velocity: int = Field(default=100, ge=1, le=127)
    mute: bool = False
    channel: int = Field(default=0, ge=0, le=15)


def new_clip(doc, track_index, clip_index, length, name):
    slot = doc.slot(doc.track(track_index), clip_index, create=True)
    if slot.find("Clip") is not None:
        raise ValueError("Clip slot is occupied")
    return child(
        slot, "Clip", name=name, time=0, duration=beats(length, True), playStart=0
    )


@operation(True)
def create_clip(doc, track_index: int, clip_index: int, length: float = 4.0):
    """Create an empty MIDI slot in the exchange file. Length is measured in beats."""
    clip = new_clip(doc, track_index, clip_index, length, "MIDI")
    child(clip, "Notes", timeUnit="beats", id=uid())
    return {"length": length}


@operation(True)
def create_audio_clip(doc, track_index: int, clip_index: int, path: str):
    """Embed the audio file in a session slot."""
    path = Path(path).expanduser().resolve(strict=True)
    info = soundfile.info(path)
    bpm = float(doc.root.find("Transport/Tempo").attrib["value"])
    clip = new_clip(doc, track_index, clip_index, info.duration * bpm / 60, path.stem)
    clip.set("contentTimeUnit", "seconds")
    audio = child(
        clip,
        "Audio",
        duration=info.duration,
        channels=info.channels,
        sampleRate=info.samplerate,
    )
    child(audio, "File", path=doc.attach(path, "audio"))
    return {"duration_seconds": info.duration}


def note_container(clip):
    notes = clip.find("Notes")
    if notes is None:
        raise ValueError("Expected a MIDI clip with a direct Notes lane")
    return notes


def notes_of(doc, clip):
    parent = note_container(clip)
    scale = doc.units_per_beat(parent)
    notes = [
        dict(
            pitch=int(n.attrib["key"]),
            start_time=float(n.attrib["time"]) / scale,
            duration=float(n.attrib["duration"]) / scale,
            velocity=round(float(n.get("vel", "1")) * 127),
            channel=int(n.attrib["channel"]),
            mute=False,
        )
        for n in parent.findall("Note")
    ]
    for index, note in doc.muted.get(parent.get("id"), []):
        notes.insert(index, note)
    return notes


@operation()
def get_clip_notes(doc, track_index: int, clip_index: int, scope: Scope = "session"):
    """Read MIDI notes from a scene slot or an arrangement event with a Notes lane."""
    return notes_of(doc, doc.target_clip(track_index, clip_index, scope))


@operation(True)
def add_notes_to_clip(
    doc, track_index: int, clip_index: int, notes: list[Note], scope: Scope = "session"
):
    """Append notes in beats. Muted notes are kept in this archive for MCP edits and omitted from DAW playback."""
    clip = doc.target_clip(track_index, clip_index, scope)
    parent = note_container(clip)
    scale = doc.units_per_beat(parent)
    index = len(notes_of(doc, clip))
    for offset, note in enumerate(notes):
        if note.mute:
            if "id" not in parent.attrib:
                parent.set("id", uid())
            doc.muted.setdefault(parent.attrib["id"], []).append(
                [index + offset, note.model_dump()]
            )
        else:
            child(
                parent,
                "Note",
                key=note.pitch,
                time=note.start_time * scale,
                duration=note.duration * scale,
                vel=note.velocity / 127,
                channel=note.channel,
            )
    return {"added": len(notes)}


@operation(True)
def clear_notes_from_clip(
    doc, track_index: int, clip_index: int, scope: Scope = "session"
):
    """Clear MIDI notes from the chosen clip."""
    parent = note_container(doc.target_clip(track_index, clip_index, scope))
    items = parent.findall("Note")
    muted = doc.muted.pop(parent.get("id"), [])
    for item in items:
        parent.remove(item)
    return {"cleared": len(items) + len(muted)}


@operation(True)
def set_clip_name(
    doc, track_index: int, clip_index: int, name: str, scope: Scope = "session"
):
    """Rename a scene clip or arrangement event."""
    doc.target_clip(track_index, clip_index, scope).set("name", name)
    return name


@operation(True)
def delete_clip(doc, track_index: int, clip_index: int, scope: Scope = "session"):
    """Remove the selected clip and retain its independent copies."""
    track = doc.track(track_index)
    parent = doc.clips(track) if scope == "arrangement" else doc.slot(track, clip_index)
    parent.remove(doc.target_clip(track_index, clip_index, scope))
    return {"deleted": True}


@operation(True)
def duplicate_to_arrangement(
    doc, track_index: int, clip_index: int, destination_time: float
):
    """Copy a slot into the Cubase-importable timeline at a zero-based beat position."""
    original = doc.clip(track_index, clip_index)
    clip = copy.deepcopy(original)
    remap = {e.attrib["id"]: uid() for e in clip.iter() if "id" in e.attrib}
    for old, new in remap.items():
        if old in doc.muted:
            doc.muted[new] = copy.deepcopy(doc.muted[old])
    for e in clip.iter():
        for key in ("id", "reference", "track", "parameter"):
            if e.get(key) in remap:
                e.set(key, remap[e.attrib[key]])
    clips = doc.clips(doc.track(track_index))
    source_scale = doc.units_per_beat(original)
    dest_scale = doc.units_per_beat(clips)
    clip.set("time", str(beats(destination_time) * dest_scale))
    if source_scale != dest_scale:
        if "contentTimeUnit" not in clip.attrib:
            clip.set("contentTimeUnit", doc.unit(original))
        if "duration" in clip.attrib:
            clip.set(
                "duration",
                str(float(clip.attrib["duration"]) * dest_scale / source_scale),
            )

    clips.append(clip)
    return {"clip_index": doc.events(track_index).index(clip), "time": destination_time}


@operation()
def get_arrangement_clips(doc, track_index: int):
    """List arrangement events ordered by start time, with zero-based indices and beat lengths."""
    events = []
    for index, clip in enumerate(doc.events(track_index)):
        scale = doc.units_per_beat(clip)
        start = float(clip.attrib["time"]) / scale
        length = (
            float(clip.attrib["duration"]) / scale
            if "duration" in clip.attrib
            else None
        )
        kind = (
            "audio"
            if clip.find(".//Audio") is not None
            else "midi"
            if clip.find(".//Notes") is not None
            else "other"
        )
        events.append(
            {
                **clip.attrib,
                "index": index,
                "start_time": start,
                "length": length,
                "end_time": start + length if length is not None else None,
                "type": kind,
            }
        )
    return events


@operation(True)
def set_arrangement_clip_name(doc, track_index: int, clip_index: int, name: str):
    """Rename an arrangement event by its time-ordered index."""
    doc.target_clip(track_index, clip_index, "arrangement").set("name", name)
    return name


@operation(True)
def create_locator(doc, name: str, time: float):
    """Add a named arrangement marker at an absolute beat."""
    arr = doc.root.find("Arrangement")
    markers = arr.find("Markers")
    if markers is None:
        from xml.etree.ElementTree import Element

        markers = Element("Markers", timeUnit="beats")
        arr.insert(1 if arr.find("Lanes") is not None else 0, markers)
    child(markers, "Marker", time=beats(time) * doc.units_per_beat(markers), name=name)
    return {"name": name, "time": time}


@operation()
def get_session_snapshot(doc, include_notes: bool = True, include_params: bool = False):
    """Inspect the full selected exchange project, including arrangement clips and session slots."""
    from .tracks import info

    tracks = []
    for index, track in enumerate(doc.tracks()):
        data = info(track)
        data["index"] = index
        data["arrangement"] = []
        for clip in doc.events(index):
            scale = doc.units_per_beat(clip)
            event = {
                **clip.attrib,
                "time_unit": doc.unit(clip),
                "start_time": float(clip.attrib["time"]) / scale,
            }
            if "duration" in clip.attrib:
                event["length"] = float(clip.attrib["duration"]) / scale
            if include_notes and clip.find("Notes") is not None:
                event["notes"] = notes_of(doc, clip)
            data["arrangement"].append(event)
        data["slots"] = []
        for slot_index, scene in enumerate(doc.root.findall("Scenes/Scene")):
            for slot in scene.findall(".//ClipSlot"):
                clip = slot.find("Clip")
                if slot.get("track") == track.get("id") and clip is not None:
                    entry = {"slot": slot_index, **clip.attrib}
                    if include_notes and clip.find("Notes") is not None:
                        entry["notes"] = notes_of(doc, clip)
                    data["slots"].append(entry)
        if include_params:
            data["device_parameters"] = [
                [dict(p.attrib) for p in d.findall("Parameters/*")]
                for d in track.findall("Channel/Devices/*")
            ]
        tracks.append(data)
    return {
        "tracks": tracks,
        "returns": [info(t) for t in doc.tracks("return")],
        "markers": [
            {**m.attrib, "beat": float(m.attrib["time"]) / doc.units_per_beat(m)}
            for m in doc.root.findall("Arrangement/Markers/Marker")
        ],
        "tempo": doc.root.find("Transport/Tempo").get("value"),
    }
