---
paths:
  - "**/Cargo.toml"
---

### Stack parts: what is written already

Made from the sources on 2.1.2027 by `airuleset.py stack-parts`; don't edit it.

A part that two projects need is written once, in its stack, and each project pins a release of it by a git tag (take the newest, releases come often). So look here before you write one:

- **It is here:** take it. What it lacks or does wrong is a ticket in the stack, not a copy at home.
- **It is not here, and another project has it or will need it:** it is written in the stack, or moves there with its tests. Look at the stack's open tickets, it may be on its way, and agree on it with the stack's session. The move is done when each application has deleted its own copy.
- **No other project has it or needs it:** write it at home. You see only your own project, so ask airuleset when you are not sure; it sees them all and links you.

In a project of the house stack a design says which of the three it is for each part, in a line that replaces `Shared-benefit:`. It names a part or a stack, also when nothing is taken:

`Stack parts: taken: wstack-page, wstack-look; new in vstack: films and letters, wall-songs has them today; at home: the scenes of this wall, no other project has or needs them`

The question that puts a design before the owner says the same in plain Slovak, in a line `Spoločné časti:`. They want to see it without asking.

`Linux` or `Windows` beside a part: it, or a piece of it, runs only there. In brackets: who uses it, to read how.

**wstack** v0.41.0: around a page; the page needs Leptos 0.8
- `wstack-https`: A page over HTTPS under its public name … [dcontroller, devbridge, …]
- `wstack-install`: Installs an application on Windows, brings … [master-mixer, smixer, …]
- `wstack-keep`: Keeps an application's state in a file … [content-creator, dcontroller, …]
- `wstack-listen`: Listening to a sound of a program in a … [fohmixer, iemmixer, …]
- `wstack-log`: The log of a program: a file for each day … [fohmixer, master-mixer, …]
- `wstack-login`: Logging in to a page with a PIN: who may … [fohmixer, iemmixer, …]
- `wstack-look`: How a page of ours looks, and its faders … [content-creator, fohmixer, …]
- `wstack-mixer`: What a surface and a mixer say to each … [fohmixer, master-mixer, …]
- `wstack-page`: Serves the page that Trunk built and the … [fohmixer, iemmixer, …]
- `wstack-push`: Notifications to a phone or a browser whose … [content-creator, iemmixer]
- `wstack-state`: The door to an application's state: whole at … [fohmixer, master-mixer, …]
- `wstack-tray`: The icon beside the clock: how an … [dsync, fohmixer, …]
- `wstack-view` (Linux): A picture on the graphics card, live in a … [shading, streamer, …]

**astack** v0.27.0: sound, in the sound thread: also hosting plug-ins and showing their windows, our own in place of bought ones, and running a trained network. It knows nothing of pages
- `astack-align`: How much later one input hears the same … [smixer]
- `astack-beside`: Runs a device in a thread of its own beside …
- `astack-core`: The trait of a processor, ramps, peak meters … [iemmixer, master-mixer, …]
- `astack-delay`: A delay line that goes by media time [master-mixer, smixer]
- `astack-dynamics`: Three compressors, a gate and three limiters [master-mixer, smixer]
- `astack-eq`: An equaliser that sounds as REAPER's ReaEQ … [iemmixer, smixer]
- `astack-graph`: The graph of a mixer: strips with trim … [master-mixer]
- `astack-hearing`: Tells speech, singing and music apart while …
- `astack-host`: Loads audio plug-ins with their saved … [master-mixer, smixer]
- `astack-leveller`: Brings the passages of a programme to one …
- `astack-loudness`: How loud a sound is right now (ITU-R … [master-mixer, smixer, …]
- `astack-pan`: Pan laws: constant power, and REAPER's as … [iemmixer, master-mixer, …]
- `astack-probe` (program): Tests on a computer with the real plug-ins …
- `astack-rider`: Holds the loudness of a programme as an … [smixer]
- `astack-spectrum`: How strong a sound is by frequency, for a … [smixer]
- `astack-testplug` (Windows): A VST3 plug-in for the tests of astack-host … [master-mixer, smixer]
- `astack-window` (Windows): Shows the window of a plug-in to somebody … [master-mixer, smixer]

**vstack** v2.30.0: picture: switching, capture, encoding, display
- `burn-geom`: The test-burn geometry shared with the … [streamer, vswitcher]
- `av-capture` (Linux): The cambox V4L2 capture side: the capture … [streamer, vswitcher]
- `card-compute`: Compute work on the graphics card: opening … [streamer, vswitcher]
- `card-decode` (Linux): H.264 decoded on the graphics card into a … [streamer]
- `card-encode` (Linux): H.264 and H.265 written on the graphics card … [intercom, shading, …]
- `film-source`: Films in Resolume's DXV3 and photos as … [wall-bridge, wall-songs]
- `gpu-card`: Opens a graphics card through wgpu, and … [wall-bridge, wall-songs]
- `layers`: Puts several pictures on the graphics card … [wall-bridge]
- `lettering`: Letters for a program that draws them … [wall-bridge, wall-songs]
- `qpsk-marker`: The QPSK audio-marker protocol of the …
- `av-ndi` (Linux): The cambox NDI side: the NDI sender and … [streamer, vswitcher]
- `ndi-output`: The outputs of a program over NDI: their … [streamer, vswitcher]
- `preview-layout` (Linux): Layout 3 of vcapture's cameraman preview …
- `recording-file` (Linux): The file of a recording: Matroska with H.264 … [streamer, vswitcher]
- `card-share` (Linux): Pictures in graphics card memory for other … [intercom, shading, …]
- `spout-out` (Windows): Hands pictures to other programs on the same … [wall-bridge, wall-songs]
- `spout-in` (Windows): Takes the pictures that other programs on … [wall-bridge]
- `spout-names` (Windows): What Spout tells every program about its … [wall-bridge, wall-songs]
- `ndi-stream`: Pictures out over NDI from a program on … [wall-bridge, wall-songs]
- `ndi-in`: Pictures in over NDI, for a program on … [wall-bridge]
- `ndi-stand-in`: A library in the place of NDI, for the tests …
- `frame-tap` (Linux): The camera's newest frames for another … [autofocus]
- `web-source`: Web pages as sources: which tab of a browser … [streamer, vswitcher]
- `web-chromium` (Linux): Chromium without a window that draws and … [streamer, vswitcher]
- `vdisplay` (program): The vstack program display: one NDI source's …
- `camera-box-jxs` (Linux): the JPEG XS link (wire format, reassembly … [streamer, vswitcher]
- `grid-source`: One source of pictures on the genlock grid … [streamer, vswitcher]
- `rig-computer`: How busy and how hot the processor and the … [streamer, vswitcher]
- `rig-core` (Linux): The rig primitives camera-box and the JPEG … [streamer, vswitcher]
- `rig-memory`: Keeps the memory of a program in the memory … [streamer, vswitcher]
- `rig-service`: dcontroller's rig-service contract v2: the … [autofocus, master-mixer, …]
- `vcapture` (program, Linux): Simple USB video capture to NDI streaming …

**dstack** v1.11.1: Dante; a program embeds `dlink`. The PTP clock is `dsync`'s, asked for through `dstack`
- `dlink`: The Dante device an application embeds (OBS … [dasio, dcontroller, …]
- `dlisten` (program): Plays Dante audio on a local output (a PC's …
- `dsend` (program): Sends a PC's sound into Dante: a Windows …
- `dstack` (Windows): The one Dante stack for our applications … [dasio, dcontroller, …]
- `dstack-asio` (Windows): The ASIO host for our apps: a local ASIO … [dasio, master-mixer, …]
- `dstack-audio-io`: The callback contract (Process, Block … [dasio, dcontroller, …]
- `dstack-endpoint` (Windows): A PC's audio endpoint bridged to a dlink … [dasio, sgstack, …]
- `dstack-far`: The far sender's transport: a PC without a … [dcontroller]
- `dstack-resample`: Sample-rate conversion for our apps: equal … [dasio, dcontroller, …]
- `dtray` (program): The PC's tray icon for its dstack devices …

**nstack** v0.7.6: network video (NDI), from Rust on Linux with `av-ndi` of `vstack`. Private, airuleset gives the access
- `nstack`: a library file of its release, which a …

**Shared from another repository, not in a stack** (one more user of such a part is the reason to move it):
- dasio: `asio-driver`, `dasio`, `shm` [sgstack]
- fohmixer: `fohmixer-proto` [smixer]
- iemmixer: `iem-engine-proto` [smixer]
- ippper.rs: `ippper` [devbridge]
- restreamer: `rs-core`, `rs-inpoint`, `rs-rtmp-push`, `rtmp` [streamer]
