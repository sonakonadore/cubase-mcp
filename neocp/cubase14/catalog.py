"""Use Cubase's own scanner cache for VST3 class IDs and DAWproject devices."""

import os
import platform
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal
import xml.etree.ElementTree as ET
from .archive import channel_of, child, ensure, operation, uid


def plugins():
    pref = Path.home() / "Library/Preferences/Cubase 14"
    native = (
        "Cubase Pro VST3 Cache (arm64)"
        if platform.machine() == "arm64"
        else "Cubase Pro VST3 Cache"
    )
    cache = Path(
        os.environ.get("CUBASE_MCP_VST_CACHE", pref / native / "vst3plugins.xml")
    )
    result = {}
    for plug in ET.parse(cache).getroot().findall("plugin"):
        for entry in plug.findall("class"):
            if entry.findtext("category") != "Audio Module Class":
                continue
            cid = entry.findtext("cid").upper()
            result[cid] = {
                "uri": cid,
                "name": entry.findtext("name"),
                "vendor": entry.findtext("vendor") or "",
                "role": "instrument"
                if "Instrument" in (entry.findtext("subCategories") or "")
                else "audioFX",
                "bundle": plug.findtext("path"),
            }
    return result


def _mediabay():
    default = Path.home() / "Library/Preferences/Cubase 14/mediabay3.db"
    path = Path(os.environ.get("CUBASE_MCP_MEDIABAY", default)).expanduser().resolve()
    if not path.exists():
        return None
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)


def get_browser_tree(category_type: str = "all") -> dict:
    """List VST3 vendors and the local MediaBay categories available to browse."""
    vendors = {}
    for entry in plugins().values():
        vendor = entry["vendor"]
        vendors[vendor] = vendors.get(vendor, 0) + 1
    categories = {}
    db = _mediabay()
    if db is not None:
        with closing(db):
            rows = db.execute(
                "SELECT MediaType, count(*) FROM media WHERE FileName <> '' AND MediaType <> 'Folder' GROUP BY MediaType"
            )
            categories = {f"MediaBay/{kind}": count for kind, count in rows if kind}
    if category_type in ("plugins", "instruments", "audio_effects"):
        role = {"instruments": "instrument", "audio_effects": "audioFX"}.get(
            category_type
        )
        return {
            "vendors": sorted(
                {
                    p["vendor"]
                    for p in plugins().values()
                    if role is None or p["role"] == role
                }
            )
        }
    if category_type not in ("all", "MediaBay"):
        categories = {
            path: count
            for path, count in categories.items()
            if path.split("/", 1)[-1].casefold() == category_type.casefold()
        }
        return {"media_categories": categories}
    return {"vendors": vendors, "media_categories": categories}


def get_browser_items_at_path(
    path: str = "", search: str = "", offset: int = 0, limit: int = 100
) -> list:
    """Browse a VST3 vendor or an exact MediaBay/category from get_browser_tree. Results are paginated."""
    if offset < 0 or not 1 <= limit <= 500:
        raise ValueError("Use a nonnegative offset and a limit between 1 and 500")
    if path.startswith("MediaBay/"):
        db = _mediabay()
        if db is None:
            raise ValueError("The Cubase 14 MediaBay database is unavailable")
        with closing(db):
            rows = db.execute(
                """SELECT FileName, url, FileType FROM media
                              WHERE MediaType = ? AND FileName <> '' AND instr(lower(FileName), lower(?)) > 0
                              ORDER BY FileName COLLATE NOCASE, id LIMIT ? OFFSET ?""",
                (path.split("/", 1)[1], search, limit, offset),
            )
            return [
                {"name": name, "uri": uri, "file_type": kind}
                for name, uri, kind in rows
            ]
    matches = [
        p
        for p in plugins().values()
        if (not path or p["vendor"] == path)
        and search.casefold() in p["name"].casefold()
    ]
    return sorted(matches, key=lambda p: (p["name"].casefold(), p["uri"]))[
        offset : offset + limit
    ]


def list_serum_plugins() -> list:
    """List VST3 Serum processors recognized by Cubase."""
    return get_browser_items_at_path(search="Serum")


def list_omnisphere_plugins() -> list:
    """List VST3 Omnisphere processors recognized by Cubase."""
    return get_browser_items_at_path(search="Omnisphere")


def insert(doc, track_index, uri, preset=None):
    catalog = plugins()
    dev = catalog.get(uri.upper())
    if dev is None:
        raise ValueError("Use a VST3 class ID returned by the Cubase browser")
    track = doc.track(track_index)
    if (
        dev["role"] == "instrument"
        and "notes" not in track.get("contentType", "").split()
    ):
        raise ValueError("Instruments require a note track")
    channel = channel_of(track)
    chain = channel.find("Devices")
    if chain is None:
        chain = ET.Element("Devices")
        channel.insert(0, chain)
    existing = next((d for d in chain if d.get("deviceRole") == "instrument"), None)
    if dev["role"] == "instrument" and existing is not None:
        if not preset or existing.get("deviceID", "").upper() != dev["uri"]:
            raise ValueError("The track already has an instrument")
        node = existing
    else:
        node = child(
            chain,
            "Vst3Plugin",
            deviceID=dev["uri"],
            deviceName=dev["name"],
            deviceRole=dev["role"],
            name=dev["name"],
            id=uid(),
            loaded="true",
        )
        if dev["role"] == "instrument":
            chain.remove(node)
            chain.insert(0, node)
    if preset:
        source = Path(preset).expanduser().resolve(strict=True)
        if source.suffix.lower() == ".aupreset":
            from .synth.serum_presets import (
                VST3_CLASS_IDS,
                _read_au_preset,
                vst3_preset,
            )
            from .synth.serum_state import decode_state

            variant = next(
                (v for v, cid in VST3_CLASS_IDS.items() if cid.decode() == dev["uri"]),
                None,
            )
            if variant is None:
                raise ValueError(
                    "Audio Unit preset conversion is available for Serum 2 and Serum 2 FX"
                )
            processor = _read_au_preset(source, variant)["Processor State"]
            decode_state(processor).require_processor(variant)
            member = f"plugins/{uid()}.vstpreset"
            doc.assets[member] = vst3_preset(variant, processor)
        else:
            with source.open("rb") as stream:
                header = stream.read(40)
            if (
                header[:8] != b"VST3\x01\0\0\0"
                or header[8:40].decode("ascii").upper() != dev["uri"]
            ):
                raise ValueError(
                    "VST3 preset class does not match the selected processor"
                )
            member = doc.attach(source, "plugins")
        state = ensure(node, "State")
        state.set("path", member)
        state.set("external", "false")
    return {"device": dict(node.attrib), "index": list(chain).index(node)}


@operation(True)
def load_instrument_or_effect(
    doc, track_index: int, uri: str, preset_path: str | None = None
):
    """Place a scanned VST3 in the exchange file with optional .vstpreset state."""
    return insert(doc, track_index, uri, preset_path)


@operation(True)
def load_drum_kit(doc, track_index: int, rack_uri: str, kit_path: str):
    """Insert a Cubase-compatible drum instrument and its matching VST3 kit preset."""
    return insert(doc, track_index, rack_uri, kit_path)


@operation(True)
def load_serum_plugin(
    doc,
    track_index: int,
    variant: Literal["instrument", "fx"] = "instrument",
    plugin_format: Literal["auto", "vst3"] = "auto",
):
    """Insert the Cubase VST3 instance of Serum 2 or Serum 2 FX."""
    from .synth.serum_presets import VST3_CLASS_IDS

    return insert(doc, track_index, VST3_CLASS_IDS[variant].decode())


@operation(True)
def load_serum_live_preset(
    doc,
    track_index: int,
    variant: Literal["instrument", "fx"],
    path: str | None = None,
    name: str | None = None,
    plugin_format: Literal["vst3", "au"] = "vst3",
):
    """Load a Serum VST3 or AU preset as VST3 state. Give an absolute path or the name from export_serum_live_preset."""
    from .synth.serum_presets import (
        VST3_CLASS_IDS,
        LIVE_PRESET_EXTENSIONS,
        live_preset_directory,
        preset_filename,
    )

    if (path is None) == (name is None):
        raise ValueError("Supply one exported name or a preset path")
    if name is not None:
        path = str(
            live_preset_directory()
            / preset_filename(name, LIVE_PRESET_EXTENSIONS[plugin_format])
        )
    return insert(doc, track_index, VST3_CLASS_IDS[variant].decode(), path)


@operation(True)
def load_omnisphere_plugin(
    doc,
    track_index: int,
    preset_path: str | None = None,
    plugin_format: Literal["auto", "vst3"] = "auto",
    preset_name: str | None = None,
):
    """Insert Omnisphere as VST3 with an optional preset path or exported patch name."""
    from .synth.omnisphere import LIVE_PRESET_FOLDER, VST3_CLASS_ID, preset_filename

    if preset_name is not None:
        if preset_path is not None:
            raise ValueError("Supply one preset name or path")
        root = Path(
            os.environ.get(
                "CUBASE_MCP_VST_PRESETS",
                Path.home() / "Library/Audio/Presets/CubaseMCP",
            )
        )
        preset_path = str(root / LIVE_PRESET_FOLDER / preset_filename(preset_name))
    return insert(doc, track_index, VST3_CLASS_ID.decode(), preset_path)
