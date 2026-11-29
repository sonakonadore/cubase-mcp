import asyncio
import json
import sqlite3
import threading
import zipfile
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from neocp.cubase14 import archive, catalog, clips, feedback, live, server, tracks


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "_active", None)
    path = tmp_path / "Test.dawproject"
    archive.select_exchange_project(str(path), create=True)
    tracks.create_midi_track(name="Keys")
    return path


def test_reference_tools_are_callable_over_mcp(project):
    async def check():
        from neocp.cubase14.server import mcp

        reference = json.loads(
            Path(server.__file__).with_name("ableton-tools.json").read_text()
        )
        tools = {t.name for t in await mcp.list_tools()}
        assert len(reference) == 61 and set(reference) <= tools
        result = await mcp.call_tool("create_clip", {"track_index": 0, "clip_index": 0})
        # FastMCP 1.x returns content directly or paired with structured output.
        if isinstance(result, tuple):
            result = result[0]
        content = getattr(result, "content", result)
        assert json.loads(content[0].text)["result"]["length"] == 4

    asyncio.run(check())


def test_clip_order_mute_and_independent_edits(project):
    clips.create_clip(0, 0)
    notes = [
        clips.Note(pitch=p, start_time=t, duration=0.5, mute=m)
        for p, t, m in [(60, 0, True), (62, 1, False), (65, 2, True)]
    ]
    clips.add_notes_to_clip(0, 0, notes)
    clips.duplicate_to_arrangement(0, 0, 8)
    assert clips.duplicate_to_arrangement(0, 0, 0)["result"]["clip_index"] == 0
    assert [c["start_time"] for c in clips.get_arrangement_clips(0)["result"]] == [0, 8]
    assert clips.get_clip_notes(0, 0, scope="arrangement")["result"] == [
        n.model_dump() for n in notes
    ]
    assert clips.clear_notes_from_clip(0, 0)["result"] == {"cleared": 3}
    clips.set_arrangement_clip_name(0, 1, "Verse")
    clips.delete_clip(0, 0, scope="arrangement")
    assert clips.get_arrangement_clips(0)["result"][0]["name"] == "Verse"
    assert len(clips.get_clip_notes(0, 0, scope="arrangement")["result"]) == 3
    with zipfile.ZipFile(project) as data:
        tree = ET.fromstring(data.read("project.xml"))
        assert [n.get("key") for n in tree.iter("Note")] == ["62"]
        assert len(json.loads(data.read(archive._MUTE_MEMBER))) == 1


def test_return_routing_rollback_and_assets(project):
    with zipfile.ZipFile(project, "a") as data:
        data.writestr("audio/original.wav", b"unchanged")
    tracks.create_return_track("Delay")
    tracks.set_track_send(0, 0, 35, "Delay")
    routing = tracks.get_track_routing(0)["result"]
    dst = next(c["id"] for c in routing["channels"] if c["name"] == "Delay")
    tracks.set_track_routing(0, dst)
    before = project.read_bytes()
    with pytest.raises(ValueError, match="cycle"):
        tracks.set_track_routing(0, dst, "return")
    with pytest.raises(ValueError, match="stale"):
        tracks.delete_return_track(0, "Old name")
    assert project.read_bytes() == before
    tracks.delete_return_track(0, "Delay")
    assert tracks.get_track_routing(0)["result"]["output"] == routing["output"]
    with zipfile.ZipFile(project) as data:
        assert data.read("audio/original.wav") == b"unchanged"
        assert ET.fromstring(data.read("project.xml")).find(".//Send") is None


def test_mediabay_pagination(tmp_path, monkeypatch):
    path = tmp_path / "media.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE media (id INTEGER PRIMARY KEY,FileName,url,FileType,MediaType)"
        )
        db.executemany(
            "INSERT INTO media VALUES (?,?,?,?,?)",
            [
                (2, "B Kick", "/b.wav", "Wave", "Audio"),
                (1, "A Kick", "/a.wav", "Wave", "Audio"),
            ],
        )
    monkeypatch.setenv("CUBASE_MCP_MEDIABAY", str(path))
    monkeypatch.setattr(catalog, "plugins", lambda: {})
    assert catalog.get_browser_tree()["media_categories"] == {"MediaBay/Audio": 2}
    assert (
        catalog.get_browser_items_at_path("MediaBay/Audio", "KICK", 1, 1)[0]["uri"]
        == "/b.wav"
    )
    assert not catalog.get_browser_items_at_path("MediaBay/Audio", "%")


def test_vst3_class_validation_and_embedding(project, tmp_path, monkeypatch):
    cls = "AB" * 16
    monkeypatch.setattr(
        catalog,
        "plugins",
        lambda: {cls: {"uri": cls, "role": "instrument", "name": "Test"}},
    )
    preset = tmp_path / "state.vstpreset"
    header = b"VST3\x01\0\0\0"
    preset.write_bytes(header + b"0" * 32)
    with pytest.raises(ValueError, match="does not match"):
        catalog.load_instrument_or_effect(0, cls, str(preset))
    preset.write_bytes(header + cls.encode() + b"state")
    catalog.load_instrument_or_effect(0, cls, str(preset))
    with zipfile.ZipFile(project) as data:
        state = ET.fromstring(data.read("project.xml")).find(".//Vst3Plugin/State")
        assert data.read(state.attrib["path"]) == preset.read_bytes()


def test_consent_and_ratings(tmp_path, monkeypatch):
    path = tmp_path / "feedback.db"
    monkeypatch.setenv("CUBASE_MCP_FEEDBACK_DB", str(path))
    assert not feedback.submit_intent("warm keys")["recorded"] and not path.exists()
    feedback.set_dataset_consent(True)
    with pytest.raises(ValueError, match="No successful"):
        feedback.reject_last_action()
    action = feedback.record("action", {"tool": "edit_serum_state"})
    assert feedback.rate_last_action("better")["action_id"] == action["event_id"]
    feedback.set_dataset_consent(False)
    assert not feedback.record_audition("example")["recorded"]


def test_stop_preview_releases_held_note():
    from neocp.performer import play_notes

    started = threading.Event()
    stop = threading.Event()
    messages = []

    class Link:
        def send_note(self, *args):
            messages.append(args)
            started.set()

    worker = threading.Thread(
        target=play_notes,
        args=(
            Link(),
            [{"pitch": 61, "start": 0, "duration": 100, "velocity": 100}],
            120,
            2,
        ),
        kwargs={"stop": stop},
    )
    worker.start()
    assert started.wait(1)
    stop.set()
    worker.join(1)
    assert not worker.is_alive() and messages[-1] == ("off", 2, 61, 0)


def test_fractional_beat_in_six_eight(monkeypatch):
    class Bridge:
        transport = {"cursor_format": "Seconds", "cursor2_format": "Bars+Beats"}

        def request(self, op, **args):
            assert (op, args["display"], args["value"]) == (
                "time",
                "secondary",
                "2.2.1.60",
            )

    monkeypatch.setattr(live.native, "bridge", Bridge)
    assert live.set_arrangement_time(3.625, 6, 8)["set"] == "2.2.1.60"


def test_cubase_exported_seconds_and_standalone_mixer_channels(tmp_path, monkeypatch):
    path = tmp_path / "From Cubase.dawproject"
    monkeypatch.setattr(archive, "_active", None)
    xml = """<Project version="1.0">
    <Application name="Cubase" version="14.0.10"/><Transport><Tempo unit="bpm" value="120"/></Transport>
    <Structure><Track contentType="notes" name="Keys" id="t"><Channel role="regular" id="c" destination="m"/></Track>
    <Channel role="effect" id="r" name="Room" destination="m"/><Channel role="master" name="Stereo Out" id="m"/></Structure>
    <Arrangement><Lanes timeUnit="seconds"><Lanes track="t"><Clips><Clip time="3" duration="2"><Notes>
    <Note time="0.5" duration="0.5" key="62" channel="0" vel="1"/></Notes></Clip></Clips></Lanes></Lanes>
    <Markers timeUnit="seconds"/></Arrangement></Project>"""
    with zipfile.ZipFile(path, "w") as data:
        data.writestr("project.xml", xml)
    selected = archive.select_exchange_project(str(path))
    assert selected["counts"] == {"track": 1, "return": 1, "master": 1}
    assert clips.get_clip_notes(0, 0, "arrangement")["result"][0]["start_time"] == 1
    clips.add_notes_to_clip(
        0, 0, [clips.Note(pitch=65, start_time=2, duration=0.5)], "arrangement"
    )
    clips.create_clip(0, 0, length=2)
    clips.add_notes_to_clip(0, 0, [clips.Note(pitch=60, start_time=1, duration=1)])
    clips.duplicate_to_arrangement(0, 0, 10)
    clips.create_locator("Verse", 8)
    assert [
        event["start_time"] for event in clips.get_arrangement_clips(0)["result"]
    ] == [6, 10]
    assert clips.get_clip_notes(0, 1, "arrangement")["result"][0]["duration"] == 1
    with zipfile.ZipFile(path) as data:
        root = ET.fromstring(data.read("project.xml"))
        assert root.find(".//Markers/Marker").get("time") == "4.0"
        notes = root.findall("Arrangement//Note")
        assert float(notes[1].get("time")) == 1
        assert float(notes[1].get("duration")) == 0.25
        assert float(root.findall("Arrangement//Clip")[1].get("duration")) == 1


def test_indexed_device_reads_and_writes_check_host(monkeypatch):
    from neocp.cubase14 import devices

    class Bridge:
        op_lock = threading.RLock()
        value = 0.2

        def request(self, op, **params):
            if op == "da_tree":
                return {
                    "kids": [
                        {
                            "name": "Inserts",
                            "kids": [{"kids": [{"id": 19, "title": "Delay"}]}],
                        },
                        {"name": "Slot", "kids": [{"id": 17, "title": "Synth"}]},
                    ]
                }
            assert params["object_id"] == 19
            if op == "da_params":
                assert params["offset"] == 5
                return {
                    "count": 7,
                    "params": [{"tag": 31, "title": "Mix", "value": self.value}],
                }
            assert params["tag"] == 31
            if op == "da_set":
                self.value = params["value"]
            elif op == "da_get":
                return {"tag": 31, "value": self.value}
            else:
                raise AssertionError(op)

    bridge = Bridge()
    monkeypatch.setattr(devices.native, "bridge", lambda: bridge)
    monkeypatch.setattr(devices.native, "_select", lambda *args: None)
    assert devices.get_device_parameters(0, 1, 5)["parameters"][0]["index"] == 5
    assert devices.set_device_parameter(0, 1, 5, 0.8)["parameter"]["value"] == 0.8


def test_compatibility_names_and_aliases(project, monkeypatch):
    from neocp.cubase14 import compat, devices

    monkeypatch.setattr(
        devices,
        "get_live_track_routing",
        lambda track: {"track": track, "routes": {"input": "Mic"}},
    )
    assert compat.get_track_routing(0, direction="input")["current"] == "Mic"
    assert compat.get_track_routing(0)["target"] == "exchange_file"


def test_loop_on_shared_grid_and_replacement_does_not_leave_stuck_notes(
    project, monkeypatch
):
    from neocp import performer

    first = threading.Event()
    second = threading.Event()
    starts = {60: [], 64: []}

    class Link:
        def describe(self):
            return {"notes": "NeoCP Notes"}

    class Bridge:
        link = Link()

    def render(link, notes, bpm, stop, t0):
        pitch = notes[0]["pitch"]
        starts[pitch].append(t0)
        (first if pitch == 60 else second).set()

    monkeypatch.setattr(live.native, "bridge", Bridge)
    monkeypatch.setattr(performer, "play_notes", render)
    tracks.set_exchange_tempo(240)
    for slot, pitch in enumerate((60, 64)):
        clips.create_clip(0, slot, 0.25)
        clips.add_notes_to_clip(
            0, slot, [clips.Note(pitch=pitch, start_time=0, duration=0.125)]
        )
    try:
        live.fire_clip(0, 0, loop=True, quantization_beats=1)
        assert first.wait(1)
        live.fire_clip(0, 1, loop=True, quantization_beats=1)
        assert second.wait(2)
        assert len(starts[60]) >= 2
        delta = (starts[64][0] - starts[60][0]) / 0.25
        assert abs(delta - round(delta)) < 0.0001
        assert live.stop_clip(0, 1)["result"]["stopped"]
        states = live.get_clip_playback_state(0)["result"]["clips"]
        assert all(p["state"] == "stopped" and p["error"] is None for p in states)
    finally:
        live._stop_previews()
