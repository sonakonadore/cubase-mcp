import re
from typing import Literal
from .archive import channel_of, beats, child, operation, uid
import xml.etree.ElementTree as ET

Kind = Literal["track", "return", "master"]


def create(doc, content, role, name, index):
    structure = doc.root.find("Structure")
    regular = doc.tracks()
    if not -1 <= index <= len(regular):
        raise ValueError("Track index outside project")
    if role == "effect":
        target = channel = child(
            structure, "Channel", name=name, audioChannels=2, role=role, id=uid()
        )
    else:
        target = child(structure, "Track", contentType=content, id=uid(), name=name)
        channel = child(target, "Channel", audioChannels=2, role=role, id=uid())
    master = doc.tracks("master")
    if len(master) == 1:
        channel.set("destination", channel_of(master[0]).attrib["id"])
    if 0 <= index < len(regular):
        before = regular[index]
        parent = next(node for node in structure.iter() if before in list(node))
        structure.remove(target)
        parent.insert(list(parent).index(before), target)
    kind = "return" if role == "effect" else "track"
    return {
        "index": doc.tracks(kind).index(target),
        "id": target.attrib["id"],
        "name": name,
    }


@operation(True)
def create_midi_track(doc, index: int = -1, name: str = "MIDI"):
    """Create a note/instrument track in the exchange file."""
    return create(doc, "notes", "regular", name, index)


@operation(True)
def create_audio_track(doc, index: int = -1, name: str = "Audio"):
    """Create an audio track in the exchange file."""
    return create(doc, "audio", "regular", name, index)


@operation(True)
def create_return_track(doc, name: str):
    """Add an FX return channel."""
    if any(item.get("name") == name for item in doc.tracks("return")):
        raise ValueError("An FX return already has this name")
    return create(doc, "audio", "effect", name, -1)


@operation(True)
def set_return_track_name(doc, return_index: int, name: str):
    """Rename an FX return."""
    doc.track(return_index, "return").set("name", name)
    return name


@operation(True)
def set_track_name(doc, track_index: int, name: str):
    """Rename a track."""
    doc.track(track_index).set("name", name)
    return name


@operation(True)
def set_track_color(doc, track_index: int, color: str, track_kind: Kind = "track"):
    """Set the file track color, for example #4989df."""
    if not re.fullmatch(r"#[a-fA-F0-9]{6}", color):
        raise ValueError("Expected #RRGGBB")
    doc.track(track_index, track_kind).set("color", color)
    return color


def info(track):
    channel = channel_of(track)
    return {
        **track.attrib,
        "channel": dict(channel.attrib),
        "devices": [dict(d.attrib) for d in channel.findall("Devices/*")],
        "sends": [
            {
                **s.attrib,
                "volume": s.find("Volume").get("value")
                if s.find("Volume") is not None
                else None,
            }
            for s in channel.findall("Sends/Send")
        ],
    }


@operation()
def get_track_layout(doc):
    """Read all tracks, FX returns and master channels in the selected file."""
    return {
        kind: [info(track) for track in doc.tracks(kind)]
        for kind in ("track", "return", "master")
    }


@operation(True)
def delete_return_track(doc, return_index: int, expected_name: str):
    """Remove one named return. Its sends are removed and its sources reroute downstream."""
    target = doc.track(return_index, "return")
    if (
        not expected_name
        or expected_name != target.get("name")
        or sum(t.get("name") == expected_name for t in doc.tracks("return")) != 1
    ):
        raise ValueError("Return name is stale or ambiguous")
    if target.find("Track") is not None:
        raise ValueError("Move nested tracks before deleting this return")
    ids = {e.attrib["id"] for e in target.iter() if "id" in e.attrib}
    channel = channel_of(target)
    for parent in doc.root.iter():
        for item in list(parent):
            if item is target or (
                item.get("track") in ids
                or item.tag == "Send"
                and item.get("destination") in ids
            ):
                parent.remove(item)
            elif item.tag == "Channel" and item.get("destination") in ids:
                item.attrib.pop("destination")
                if channel.get("destination"):
                    item.set("destination", channel.attrib["destination"])
            elif any(
                item.get(a) in ids for a in ("parameter", "reference", "expression")
            ):
                raise ValueError(
                    "Remove the return's referenced automation or expression before deleting it"
                )
    return {"deleted": expected_name}


@operation()
def get_track_routing(doc, track_index: int, track_kind: Kind = "track"):
    """Read channel output and available DAWproject mixer channels, identified by channel ID."""
    source = channel_of(doc.track(track_index, track_kind))
    return {
        "output": source.get("destination"),
        "channels": [
            {"id": channel_of(t).get("id"), "name": t.get("name")}
            for k in ("track", "return", "master")
            for t in doc.tracks(k)
        ],
    }


@operation(True)
def set_track_routing(
    doc, track_index: int, destination: str, track_kind: Kind = "track"
):
    """Route a channel output to a channel ID returned by get_track_routing."""
    source = channel_of(doc.track(track_index, track_kind))
    channels = {c.get("id"): c for c in doc.root.iter("Channel")}
    if destination not in channels:
        raise ValueError("Unknown destination channel")
    seen = {source.attrib["id"]}
    node = destination
    while node is not None:
        if node in seen:
            raise ValueError("Routing would form a cycle")
        seen.add(node)
        node = channels[node].get("destination")
    source.set("destination", destination)
    return {"output": destination}


@operation(True)
def set_track_send(
    doc,
    track_index: int,
    return_index: int,
    percent: float,
    expected_return_name: str | None = None,
):
    """Set a post-fader send as a percentage of linear unity gain."""
    if not 0 <= percent <= 100:
        raise ValueError("Expected 0 to 100 percent")
    dest = doc.track(return_index, "return")
    if expected_return_name is not None and dest.get("name") != expected_return_name:
        raise ValueError("Return name has changed")
    destination = channel_of(dest).attrib["id"]
    channel = channel_of(doc.track(track_index))
    sends = channel.find("Sends")
    if sends is None:
        sends = ET.Element("Sends")
        volume = channel.find("Volume")
        channel.insert(
            list(channel).index(volume) if volume is not None else len(channel), sends
        )
    send = next(
        (s for s in sends.findall("Send") if s.get("destination") == destination), None
    )
    if send is None:
        send = child(sends, "Send", id=uid(), type="post", destination=destination)
        child(send, "Volume", unit="linear", id=uid())
    if send.find("Volume") is None:
        child(send, "Volume", unit="linear", id=uid())
    send.find("Volume").set("value", str(percent / 100))
    return {"destination": destination, "percent": percent}


@operation(True)
def set_exchange_tempo(doc, bpm: float):
    """Set the file's global tempo."""
    doc.root.find("Transport/Tempo").set("value", str(beats(bpm, True)))
    return bpm
