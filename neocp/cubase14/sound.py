"""Processor tools shared with the MIT Ableton MCP. State and output paths are Cubase-specific."""

from xml.etree.ElementTree import ParseError
from typing import Annotated, Any, Literal
from pydantic import Field
from .synth import omnisphere
from .synth.serum_controls import (
    FX_MODULES,
    MISSING,
    RACKS,
    Mode,
    SerumEdits,
    StatePath,
    describe,
    edit_state,
    list_assets,
    native_default,
    value_at,
)
from .synth.serum_design import SERUM_CONTROL_HINTS, SERUM_DESIGN_WORKFLOW
from .synth.serum_presets import (
    PresetDetails,
    export_live_preset,
    export_preset,
    import_preset,
    list_factory_presets,
)
from .synth.serum_render import Audition, render_audio
from .synth.serum_state import SUPPORTED_BUILD, SerumError, Variant, initial_state


def list_omnisphere_patches(
    query: Annotated[str, Field(max_length=200)] = "",
    source: Literal["all", "factory", "user"] = "all",
    limit: Annotated[int, Field(ge=1, le=200)] = 30,
) -> dict[str, Any]:
    """Search installed Omnisphere part patches by name, library or category.

    Pass a returned patch id to export_omnisphere_live_preset. This searches
    the libraries on the computer running the MCP server.
    """
    try:
        return omnisphere.list_patches(
            omnisphere.patch_directory(), query, source, limit
        )
    except (omnisphere.OmnisphereError, OSError) as exc:
        raise ValueError(str(exc)) from exc


def export_omnisphere_live_preset(
    patch_id: Annotated[str, Field(min_length=1, max_length=512)],
    name: Annotated[str, Field(min_length=1, max_length=96)],
) -> dict[str, str]:
    """Export a verified Omnisphere Part 1 patch as a VST3 preset in the Cubase MCP preset directory.

    Use a patch id from list_omnisphere_patches and a new preset name. Requires
    Omnisphere VST3 and the macOS host probe. Call load_omnisphere_plugin with
    the returned preset path.
    """
    try:
        return omnisphere.export_live_preset(patch_id, name)
    except (omnisphere.OmnisphereError, OSError, ParseError) as exc:
        raise ValueError(str(exc)) from exc


def get_serum_design_workflow() -> dict[str, str]:
    """Get the authoring workflow for a user's natural-language Serum 2 or Serum 2 FX request.

    Use this for creation or revision before calling the state-edit, audio
    comparison, and preset-save tools. The MCP client interprets the brief.
    """
    return {"workflow": SERUM_DESIGN_WORKFLOW, "control_hints": SERUM_CONTROL_HINTS}


def list_serum_assets(
    mode: Mode,
    search: str = "",
    offset: Annotated[int, Field(ge=0, strict=True)] = 0,
    limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 50,
) -> dict[str, Any]:
    """Find installed Serum assets by oscillator mode. Use a returned relative path in edit_serum_state."""
    try:
        return list_assets(mode, search, offset, limit)
    except (SerumError, OSError) as exc:
        raise ValueError(str(exc)) from exc


def get_serum_control_state(
    variant: Variant,
    state_id: str | None = None,
    path: StatePath | None = None,
) -> dict[str, Any]:
    """Inspect Serum 2 control sections in an isolated processor.

    Omit state_id for a fresh instance. Omit path for section names and FX choices.
    Use a path such as ["Oscillator0", "plainParams"] to read an individual section.
    """
    try:
        state = initial_state(variant, state_id)
        if path is None:
            return {
                "variant": variant,
                "build": SUPPORTED_BUILD,
                "sections": sorted(state.data),
                "effect_modules": list(FX_MODULES),
                "effect_buses": list(RACKS),
            }
        value = value_at(state.data, path)
        source = "processor"
        if value is MISSING:
            value = native_default(state.data, path)
            source = "native_default"
        if value is MISSING:
            raise SerumError(f"Serum state path is absent: {path}")
        if path == ["ClipPlayer0", "activeClips"] and state_id is not None:
            source = "preset"
        return {
            "variant": variant,
            "state_id": state_id,
            "path": path,
            "value": describe(value, path[-1]),
            "source": source,
        }
    except (SerumError, OSError) as exc:
        raise ValueError(str(exc)) from exc


def edit_serum_state(
    variant: Variant, edits: SerumEdits, base_state_id: str | None = None
) -> dict[str, Any]:
    """Change Serum 2 settings in an isolated VST3 instance and verify processor readback.

    Start from Init or pass the state_id from a previous edit. Values take a path
    and native value. For example ["Env0","plainParams","kParamAttack"] takes
    an envelope attack value. Oscillator assets select an installed wavetable or
    sample by category-relative path. Embedded assets store a local PCM16 WAV
    inside the patch. Effect chains replace one bus in the given order.
    Inspect with get_serum_control_state before issuing unfamiliar edits.
    """
    try:
        return edit_state(variant, edits, base_state_id)
    except (SerumError, OSError) as exc:
        raise ValueError(str(exc)) from exc


def save_serum_preset(
    variant: Variant, state_id: str, details: PresetDetails
) -> dict[str, Any]:
    """Save a verified state as a new native .SerumPreset. Returns its absolute path.

    Load the file in the matching Serum editor in your DAW. A name conflict
    leaves the existing file intact. Use a different name for a revision.
    """
    try:
        return export_preset(variant, state_id, details)
    except (SerumError, OSError) as exc:
        raise ValueError(str(exc)) from exc


def list_serum_factory_presets(
    variant: Variant | None = None,
    search: str = "",
    offset: Annotated[int, Field(ge=0, strict=True)] = 0,
    limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 50,
) -> dict[str, Any]:
    """Find installed Factory presets by name or category such as Pad.

    Pass an entry's absolute path and variant to import_serum_preset.
    """
    try:
        return list_factory_presets(variant, search, offset, limit)
    except (SerumError, OSError) as exc:
        raise ValueError(str(exc)) from exc


def import_serum_preset(variant: Variant, path: str) -> dict[str, Any]:
    """Open a supported native Serum preset as an editable processor state.

    Pass the absolute .SerumPreset path. Use the returned state_id in edit_serum_state.
    The installed Serum 2 processor migrates supported older Factory formats.
    normalized_sections lists where the processor changed or omitted native file data.
    preserved_preset_clips lists active clip indices carried into the editable state.
    """
    try:
        return import_preset(variant, path)
    except (SerumError, OSError) as exc:
        raise ValueError(str(exc)) from exc


def export_serum_live_preset(
    variant: Variant,
    state_id: str,
    name: Annotated[str, Field(min_length=1, max_length=96)],
    plugin_format: Literal["vst3", "au"] = "vst3",
) -> dict[str, Any]:
    """Export a verified Serum VST3 or macOS Audio Unit preset. Cubase uses VST3.

    Use the returned path with load_serum_live_preset.
    Use save_serum_preset to create the cross-host native .SerumPreset file.
    """
    try:
        return export_live_preset(variant, state_id, name, plugin_format)
    except (SerumError, OSError) as exc:
        raise ValueError(str(exc)) from exc


def render_serum_audio(
    variant: Variant,
    state_id: str | None = None,
    audition: Audition | None = None,
    reference_state_id: str | None = None,
) -> dict[str, Any]:
    """Render a Serum patch in isolation and return a WAV and measured sound traits.

    Omit state_id to audition Init. Instrument notes specify MIDI pitch, start
    and length in seconds, optional velocity 0–1 and MIDI channel 0–15. For FX,
    provide audition.audio_path for a local PCM WAV or omit it for a test signal.
    Pass a reference_state_id to compare two patches using the same input.
    """
    try:
        return render_audio(
            variant, state_id, audition or Audition(), reference_state_id
        )
    except (SerumError, OSError) as exc:
        raise ValueError(str(exc)) from exc
