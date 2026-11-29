"""Device chains and channel routing exposed by Cubase 14 MIDI Remote DirectAccess."""

import math
import time
from typing import Literal

from .. import server as native
from .archive import at


def _chain(bridge, track):
    native._select(bridge, track)
    tree = bridge.request("da_tree", root="selected", depth=3, max_nodes=250)
    instruments = []
    inserts = []
    for child in tree.get("kids", []):
        if child.get("name") == "Slot":
            instruments.extend(child.get("kids", []))
        if child.get("name") == "Inserts":
            for slot in child.get("kids", []):
                inserts.extend(slot.get("kids", []))
    return instruments + inserts


def get_device_parameters(
    track_index: int | str, device_index: int, offset: int = 0, limit: int = 64
) -> dict:
    """Read a live device by track and chain index. The instrument precedes occupied insert slots.
    Page through parameter indices using offset and count. Values are normalized; display and units come from Cubase."""
    if offset < 0 or not 1 <= limit <= 128:
        raise ValueError("Use a nonnegative offset and a limit between 1 and 128")
    b = native.bridge()
    with b.op_lock:
        device = at(_chain(b, track_index), device_index, "device")
        page = b.request(
            "da_params",
            root="selected",
            object_id=device["id"],
            offset=offset,
            limit=limit,
            full=True,
        )
        return {
            "device": device["title"],
            "count": page["count"],
            "parameters": [
                {**param, "index": index, "min": 0.0, "max": 1.0}
                for index, param in enumerate(page["params"], start=offset)
            ],
        }


def set_device_parameter(
    track_index: int | str,
    device_index: int,
    parameter_index: int,
    value: float | None = None,
    display: str | None = None,
) -> dict:
    """Set a live device parameter by index. Give either its normalized value or a Cubase display string."""
    if parameter_index < 0 or (value is None) == (display is None):
        raise ValueError(
            "Choose one normalized value or display string, and a nonnegative parameter index"
        )
    if value is not None and (not math.isfinite(value) or not 0 <= value <= 1):
        raise ValueError("Normalized value must be between 0 and 1")
    b = native.bridge()
    with b.op_lock:
        device = at(_chain(b, track_index), device_index, "device")
        params = b.request(
            "da_params",
            root="selected",
            object_id=device["id"],
            offset=parameter_index,
            limit=1,
        )
        param = at(params["params"], 0, f"parameter {parameter_index}")
        b.request(
            "da_set",
            root="selected",
            object_id=device["id"],
            tag=param["tag"],
            value=value,
            display=display,
        )
        actual = b.request(
            "da_get", root="selected", object_id=device["id"], tag=param["tag"]
        )
        return {
            "device": device["title"],
            "index": parameter_index,
            "parameter": actual,
        }


def _routes(b, track):
    actual = native._select(b, track)
    root = b.request("da_tree", root="selected", depth=0, max_nodes=1)
    params = b.request("da_params", root="selected", object_id=root["id"], limit=128)[
        "params"
    ]
    routes = {
        p["title"].lower(): p for p in params if p.get("title") in ("Input", "Output")
    }
    return actual, root["id"], routes


def get_live_track_routing(track: int | str) -> dict:
    """Read the active Cubase track's actual input and output bus display names."""
    b = native.bridge()
    with b.op_lock:
        actual, _, routes = _routes(b, track)
    return {
        "track": actual,
        "routes": {direction: p.get("display") for direction, p in routes.items()},
    }


def set_live_track_routing(
    track: int | str, direction: Literal["input", "output"], destination: str
) -> dict:
    """Request a bus by its exact Cubase display name. Success requires matching host readback."""
    if not destination.strip():
        raise ValueError("Provide a Cubase bus name")
    b = native.bridge()
    with b.op_lock:
        actual, obj, routes = _routes(b, track)
        if direction not in routes:
            raise ValueError(f"This track has no {direction} route selector")
        current = routes[direction]
        if current.get("display") != destination:
            b.request(
                "da_set",
                root="selected",
                object_id=obj,
                tag=current["tag"],
                display=destination,
            )
            for _ in range(5):
                current = b.request(
                    "da_get", root="selected", object_id=obj, tag=current["tag"]
                )
                if current.get("display") == destination:
                    break
                time.sleep(0.05)
        if current.get("display") != destination:
            raise ValueError(
                f"Cubase reports {current.get('display')!r} for {direction}, requested {destination!r}"
            )
        return {
            "track": actual,
            "direction": direction,
            "destination": current["display"],
        }
