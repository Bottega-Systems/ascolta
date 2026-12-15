# Ascolta Bridge (VST3)

A plugin that does nothing to your audio. Drop it on any channel in your DAW and that
channel appears in Ascolta's source list as **DAW bridge 1 [plugin]**, so you can
analyse one track — pre or post effects, wherever you place it — instead of the whole
mixer output.

It passes audio through untouched and copies it into shared memory. All the analysis
stays in the Ascolta application, on the other side of the process boundary, which
is why this is a few hundred lines of C++ instead of a port of the entire DSP engine.

## Building

You need **Visual Studio 2022** (Build Tools are enough) and **CMake ≥ 3.20**.

The Steinberg VST3 SDK is not vendored — fetch it next to the repository, **at the
pinned tag**:

```bash
git clone --depth 1 --branch v3.8.1_build_84 https://github.com/steinbergmedia/vst3sdk.git external/vst3sdk
cd external/vst3sdk && git submodule update --init --depth 1 base cmake pluginterfaces public.sdk
```

**Why the tag is pinned, and why it must stay at 3.8 or later:** from VST 3.8
(October 2025) the SDK is **MIT**. Before that it was GPL-3.0-or-proprietary, and an
unpinned clone is one bad checkout away from building against a licence this project
cannot ship under. **A distributed `AscoltaBridge.vst3` must carry Steinberg's MIT
notice** — the SDK's own `LICENSE.txt` — alongside it. See `THIRD_PARTY_NOTICES.md`.

`vstgui4` is deliberately skipped: the plugin has no editor, so pulling the UI
framework would cost a large download and a lot of build time for nothing.

Then, from the repository root:

```bash
cmake -S plugin -B plugin/build -G "Visual Studio 17 2022" -A x64
cmake --build plugin/build --config Release
```

The build runs Steinberg's own validator as its last step, so a successful build is
also a passing conformance run (47 tests).

Output: `plugin/build/VST3/Release/AscoltaBridge.vst3`

> With CMake 4.x you may need `-DCMAKE_POLICY_VERSION_MINIMUM=3.5` on the configure
> line — some SDK submodules still declare a pre-3.5 minimum, which CMake 4 rejects.

## Installing

Copy the whole `AscoltaBridge.vst3` folder to:

```
C:\Program Files\Common Files\VST3\
```

Then rescan plugins in your DAW. In FL Studio: **Options → Manage plugins → Find more
plugins**.

## Using it

1. Put the plugin on a mixer channel.
2. Start Ascolta. The channel shows up at the top of the source list.
3. Pick it, and every readout works exactly as it does on a live input.

Up to eight instances can publish at once, one per slot. Each claims the first free
slot when it activates, so the numbering follows the order your DAW loads them rather
than the channel order.

## Notes

**It is not signed.** Windows SmartScreen and some antivirus products treat an
unsigned DLL from the internet with suspicion. If you build it yourself this never
comes up; distributing it to anyone else does need a code-signing certificate.

**The DAW decides the sample rate.** The bridge reports whatever the host is running
at, and Ascolta follows it.

**Removing the plugin ends the stream.** A DAW can unload a plugin without running any
destructor we get to see, so liveness is tracked by a heartbeat: the source disappears
about two seconds after the plugin stops publishing, and an open stream reports it.

The shared-memory protocol is documented in `ascolta/core/bridge_shm.py`, and
`tools/test_bridge.py` is the contract both sides have to satisfy. Change one side and
you have changed the protocol — bump the version in both.
