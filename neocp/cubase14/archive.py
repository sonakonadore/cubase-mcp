"""Edit the selected DAWproject archive and retain its media and unknown XML elements."""

import copy
import fcntl
import functools
import json
import math
import os
import shutil
import tempfile
import threading
import uuid
import zipfile
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path

_MUTE_MEMBER = "cubase-mcp/muted-notes.json"
_active = None
_guard = threading.RLock()


def channel_of(item):
    return item if item.tag == "Channel" else item.find("Channel")


def uid():
    return "id" + uuid.uuid4().hex


def child(parent, tag, **attrs):
    return ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})


def ensure(parent, tag):
    elem = parent.find(tag)
    return child(parent, tag) if elem is None else elem


def at(elements, index, name):
    if not 0 <= index < len(elements):
        raise ValueError(f"No {name} at zero-based index {index}")
    return elements[index]


def beats(value, positive=False):
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError("Expected a finite beat value in range")
    return value


def fresh():
    root = ET.Element("Project", version="1.0")
    child(root, "Application", name="Cubase 14 MCP", version="1")
    transport = child(root, "Transport")
    child(transport, "Tempo", unit="bpm", value="120", id=uid())
    child(transport, "TimeSignature", numerator=4, denominator=4, id=uid())
    structure = child(root, "Structure")
    child(
        structure,
        "Channel",
        name="Stereo Out",
        audioChannels=2,
        role="master",
        id=uid(),
    )
    child(child(root, "Arrangement", id=uid()), "Lanes", timeUnit="beats", id=uid())
    child(root, "Scenes")
    return root


def xml_bytes(element):
    return ET.tostring(element, encoding="utf-8", xml_declaration=True)


class Archive:
    def __init__(self, path, source):
        self.path = path
        self.source = source
        self.root = ET.fromstring(source.read("project.xml")) if source else fresh()
        if self.root.tag != "Project":
            raise ValueError("Missing DAWproject root")
        self.assets = {}
        self.muted = {}
        if source and _MUTE_MEMBER in source.namelist():
            self.muted = json.loads(source.read(_MUTE_MEMBER))

    def save(self):
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent, suffix=".tmp", delete=False
        ) as tmp:
            temp = Path(tmp.name)
        try:
            with zipfile.ZipFile(
                temp, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
            ) as dest:
                if self.source:
                    for item in self.source.infolist():
                        if item.filename not in {"project.xml", _MUTE_MEMBER}:
                            with (
                                self.source.open(item) as src,
                                dest.open(
                                    copy.copy(item), "w", force_zip64=True
                                ) as out,
                            ):
                                shutil.copyfileobj(src, out)
                else:
                    dest.writestr("metadata.xml", xml_bytes(ET.Element("MetaData")))
                dest.writestr("project.xml", xml_bytes(self.root))
                ids = {node.get("id") for node in self.root.iter("Notes")}
                muted = {
                    key: items
                    for key, items in self.muted.items()
                    if key in ids and items
                }
                if muted:
                    dest.writestr(_MUTE_MEMBER, json.dumps(muted, allow_nan=False))
                for member, local in self.assets.items():
                    if isinstance(local, bytes):
                        dest.writestr(member, local)
                    else:
                        dest.write(local, member)
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)

    def tracks(self, kind="track"):
        wanted = {
            "track": {"regular", "submix"},
            "return": {"effect"},
            "master": {"master"},
        }[kind]
        structure = self.root.find("Structure")
        if structure is None:
            return []
        parents = {child: parent for parent in structure.iter() for child in parent}
        result = []
        for item in structure.iter():
            if item.tag != "Track" and not (
                item.tag == "Channel" and parents[item].tag != "Track"
            ):
                continue
            channel = channel_of(item)
            if channel is not None and channel.get("role", "regular") in wanted:
                result.append(item)
        return result

    def track(self, index, kind="track"):
        return at(self.tracks(kind), index, kind)

    def unit(self, element):
        parents = {child: parent for parent in self.root.iter() for child in parent}
        while element is not None:
            if "timeUnit" in element.attrib:
                return element.attrib["timeUnit"]
            parent = parents.get(element)
            if (
                parent is not None
                and parent.tag == "Clip"
                and "contentTimeUnit" in parent.attrib
            ):
                return parent.attrib["contentTimeUnit"]
            element = parent
        return "beats"

    def units_per_beat(self, element):
        unit = self.unit(element)
        if unit == "beats":
            return 1.0
        if (
            unit != "seconds"
            or self.root.find("Arrangement/TempoAutomation/RealPoint") is not None
        ):
            raise ValueError("Seconds-to-beats editing requires a constant tempo")
        tempo = self.root.find("Transport/Tempo")
        if tempo is None or float(tempo.get("value", 0)) <= 0:
            raise ValueError(
                "The project needs a positive tempo to convert seconds to beats"
            )
        return 60 / float(tempo.attrib["value"])

    def clips(self, track):
        lanes = self.root.find("Arrangement/Lanes")
        if lanes is None:
            raise ValueError("Missing arrangement lanes")
        for lane in lanes.iter("Lanes"):
            if lane.get("track") == track.get("id"):
                return ensure(lane, "Clips")
        return child(child(lanes, "Lanes", track=track.attrib["id"]), "Clips")

    def slot(self, track, index, create=False):
        if not 0 <= index < 1024:
            raise ValueError("Clip slot must be between 0 and 1023")
        scenes = ensure(self.root, "Scenes")
        rows = scenes.findall("Scene")
        if create:
            while len(rows) <= index:
                row = child(scenes, "Scene", name=f"Scene {len(rows) + 1}", id=uid())
                child(row, "Lanes", timeUnit="beats")
                rows.append(row)
        scene = at(rows, index, "scene")
        lanes = scene.find("Lanes")
        if lanes is None:
            raise ValueError("This scene does not contain track lanes")
        for slot in lanes.findall("ClipSlot"):
            if slot.get("track") == track.get("id"):
                return slot
        if create:
            return child(lanes, "ClipSlot", track=track.attrib["id"])
        raise ValueError("Empty clip slot")

    def clip(self, track_index, clip_index):
        clip = self.slot(self.track(track_index), clip_index).find("Clip")
        if clip is None:
            raise ValueError("Empty clip slot")
        return clip

    def events(self, track_index):
        items = self.clips(self.track(track_index)).findall("Clip")
        return sorted(items, key=lambda item: float(item.attrib["time"]))

    def target_clip(self, track_index, clip_index, scope):
        if scope == "arrangement":
            return at(self.events(track_index), clip_index, "arrangement event")
        return self.clip(track_index, clip_index)

    def attach(self, source, folder):
        path = Path(source).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError("Expected a file")
        ref = f"{folder}/{uuid.uuid4().hex}{path.suffix.lower()}"
        self.assets[ref] = path
        return ref


@contextmanager
def disk_lock(path):
    with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def select_exchange_project(path: str, create: bool = False) -> dict:
    """Select an exported .dawproject for editing, or create a new archive. File edits require reimport in Cubase."""
    global _active
    target = Path(path).expanduser().resolve()
    if target.suffix.lower() != ".dawproject":
        raise ValueError("Select a .dawproject file")
    with _guard, disk_lock(target):
        if create:
            if target.exists():
                raise FileExistsError(target)
            Archive(target, None).save()
        with zipfile.ZipFile(target) as source:
            doc = Archive(target, source)
            counts = {k: len(doc.tracks(k)) for k in ("track", "return", "master")}
        _active = target
    return {"target": "exchange_file", "path": str(target), "counts": counts}


def operation(write=False):
    def decorate(func):
        import inspect

        @functools.wraps(func)
        def run(*args, **kwargs):
            with _guard:
                if _active is None:
                    raise ValueError(
                        "Call select_exchange_project with an explicit .dawproject path first"
                    )
                with disk_lock(_active), zipfile.ZipFile(_active) as source:
                    archive = Archive(_active, source)
                    result = func(archive, *args, **kwargs)
                    if write:
                        archive.save()
                return {
                    "target": "exchange_file",
                    "path": str(_active),
                    "result": result,
                }

        signature = inspect.signature(func)
        run.__signature__ = signature.replace(
            parameters=list(signature.parameters.values())[1:]
        )
        run.edits_project = write
        return run

    return decorate
