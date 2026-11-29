"""Cubase 14 entry point combining NeoCP live controls and local production tools."""

import functools
import inspect
import json
import logging
import sqlite3
import zipfile
from xml.etree.ElementTree import ParseError

try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp.exceptions import ToolError
from .. import server as neo
from . import archive, catalog, clips, compat, devices, feedback, live, sound, tracks

INSTRUCTIONS = """Cubase 14 on macOS. Live tools operate on the active Cubase project.
File tools require select_exchange_project and return the edited .dawproject path. Import that
file using File > Import > DAWproject to see edits in Cubase. Cubase imports arrangement events.
Use duplicate_to_arrangement to place scene clips on its timeline. For live project state use
get_session_info. For the exchange-file snapshot use get_session_snapshot. Cubase 14 loads
new VST3 devices and preset states through the exchange-file tools. get_object_parameters and
set_object_parameter address existing live devices through DirectAccess. For Serum sound design
start with get_serum_design_workflow. Live mixer and exchange-file indices can differ. Use track names
for live calls. Audio clip preview plays on the macOS output, MIDI previews go through NeoCP Notes.
Read get_cubase_capabilities for Cubase 14 limits before using newer upstream tools. Local feedback collection defaults to off."""
mcp = neo._Server("Cubase 14 MCP", instructions=INSTRUCTIONS)
catalogue = {}


def register(fn, mode, name=None, changes=False, upstream=False):
    name = name or fn.__name__

    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            result = fn(*args, **kwargs)
        except (
            ValueError,
            OSError,
            sqlite3.Error,
            zipfile.BadZipFile,
            ParseError,
            neo.CubaseError,
        ) as exc:
            raise ToolError(str(exc)) from exc
        if upstream and isinstance(result, str):
            try:
                decoded = json.loads(result)
            except ValueError:
                decoded = result
            if isinstance(decoded, dict) and decoded.get("error"):
                raise ToolError(str(decoded["error"]))
        if changes:
            try:
                feedback.record("action", {"tool": name, "target": mode})
            except (OSError, feedback.sqlite3.Error):
                logging.getLogger(__name__).exception(
                    "Unable to record local feedback for %s", name
                )
        return result

    mcp.tool(name=name, structured_output=False)(run)
    catalogue[name] = mode


for name, func in inspect.getmembers(neo, inspect.isfunction):
    if (
        func.__module__ == neo.__name__
        and hasattr(func, "__wrapped__")
        and name not in ("get_track_info", "set_tempo")
    ):
        register(
            func,
            "NeoCP",
            changes=name.startswith(
                (
                    "set_",
                    "create_",
                    "write_",
                    "record_notes",
                    "clear_",
                    "load_",
                    "remove_",
                    "fix_",
                    "auto_mix",
                    "execute_command",
                )
            ),
            upstream=True,
        )

for module in (archive, catalog, clips, tracks, live, sound, feedback):
    for name, func in inspect.getmembers(module, inspect.isfunction):
        if func.__module__ != module.__name__ or name.startswith("_"):
            continue
        if module is tracks and name in ("get_track_routing", "set_track_routing"):
            continue
        if hasattr(func, "__signature__"):
            register(
                func, "exchange file", changes=getattr(func, "edits_project", False)
            )
        elif module is catalog and name.startswith(("get_browser_", "list_")):
            register(func, "Cubase library")
        elif module is sound:
            register(
                func,
                "local processor",
                changes=name.startswith(("edit_", "save_", "export_", "import_")),
            )
        elif module is feedback and name in (
            "set_dataset_consent",
            "submit_intent",
            "rate_last_action",
            "prefer_candidate",
            "reject_last_action",
            "record_audition",
        ):
            register(func, "local feedback")
        elif module is live and name in (
            "start_playback",
            "stop_playback",
            "set_arrangement_time",
            "switch_to_arrangement_view",
            "stop_clip",
        ):
            register(func, "live transport or preview", changes=name != "stop_clip")
        elif func is archive.select_exchange_project:
            register(func, "exchange file")

for func in (compat.get_track_routing, compat.set_track_routing):
    register(
        func,
        "live bus or exchange-file routing",
        changes=func is compat.set_track_routing,
    )
for func in (
    compat.get_track_info,
    compat.set_tempo,
    devices.get_device_parameters,
    devices.set_device_parameter,
    devices.get_live_track_routing,
    devices.set_live_track_routing,
):
    register(func, "live MIDI Remote", changes=func.__name__.startswith("set_"))
register(
    neo.connection_status, "live MIDI Remote", "get_remote_script_info", upstream=True
)


@mcp.tool()
def get_cubase_capabilities() -> dict:
    """Map the local Ableton tool inventory to Cubase implementations and their targets."""
    from pathlib import Path

    inventory = json.loads(Path(__file__).with_name("ableton-tools.json").read_text())
    return {
        "reference_tools": {
            name: catalogue.get(name, "unavailable") for name in inventory
        },
        "host": "Cubase 14",
        "instructions": INSTRUCTIONS,
        "reference_count": len(inventory),
        "registered_count": len(catalogue) + 1,
        "host_limits": [
            "Scenes are editable in DAWproject. Place a copy on the arrangement for Cubase import. "
            "Clip previews can loop and quantize together on the local file clock, independently of the Cubase transport.",
            "Hardware bus names can be read live. Bus changes depend on Cubase accepting the exact "
            "display name. A rejected or unchanged route is returned as an error.",
            "The exchange editor supports beat timelines and constant-tempo second timelines. "
            "Seconds-to-beats edits with tempo automation and reference-only MIDI clips require resolution.",
            "Cubase hosts VST3. Serum Audio Unit presets can be exported and converted to VST3 state.",
            "NeoCP plugin-manager operations marked Cubase 15+ require a newer host. "
            "On Cubase 14 use the exchange-file plugin insertion tools.",
        ],
    }


def main():
    try:
        mcp.run()
    finally:
        live._stop_previews()


if __name__ == "__main__":
    main()
