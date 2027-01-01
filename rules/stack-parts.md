---
paths:
  - "**/Cargo.toml"
---

### Stack parts: what is written already

Made from the sources on 1.1.2027 by `airuleset.py stack-parts`; don't edit it.

A part that two projects need is written once, in its stack, and each project pins a release of it by a git tag (take the newest, releases come often). So look here before you write one:

- **It is here:** take it. What it lacks or does wrong is a ticket in the stack, not a copy at home.
- **It is not here, and another project has it or will need it:** it is written in the stack, or moves there with its tests. Look at the stack's open tickets, it may be on its way, and agree on it with the stack's session. The move is done when each application has deleted its own copy.
- **No other project has it or needs it:** write it at home. You see only your own project, so ask airuleset when you are not sure; it sees them all and links you.

In a project of the house stack a design says which of the three it is for each part, in a line that replaces `Shared-benefit:`. It names a part or a stack, also when nothing is taken:

`Stack parts: taken: wstack-page, wstack-look; new in vstack: films and letters, wall-songs has them today; at home: the scenes of this wall, no other project has or needs them`

The question that puts a design before the owner says the same in plain Slovak, in a line `Spoločné časti:`. They want to see it without asking.

`Linux` or `Windows` beside a part: it, or a piece of it, runs only there. In brackets: who uses it, to read how.

**wstack** v0.31.0: around a page; the page needs Leptos 0.8
- `wstack-https`: A page over HTTPS under its public name, with a certificate … [dcontroller, devbridge, …]
- `wstack-install`: Installs an application on Windows, brings it back when it … [smixer, wall-bridge, …]
- `wstack-listen`: Listening to a sound of a program in a browser: Opus … [fohmixer, iemmixer, …]
- `wstack-login`: Logging in to a page with a PIN: who may try, whose PIN it … [fohmixer, iemmixer, …]
- `wstack-look`: How a page of ours looks, and its faders, settings, keys … [content-creator, fohmixer, …]
- `wstack-page`: Serves the page that Trunk built and the program carries … [fohmixer, iemmixer, …]
- `wstack-state`: The door to an application's state: whole at first, then … [streamer, vswitcher, …]
- `wstack-tray`: The icon beside the clock: how an application is, and the … [dsync, fohmixer, …]
- `wstack-view` (Linux): A picture on the graphics card, live in a page: encoded … [shading, streamer, …]

**astack** v0.18.0: sound, in the sound thread: also hosting plug-ins and showing their windows, our own in place of bought ones, and running a trained network. It knows nothing of pages
- `astack-align`: How much later one input hears the same sound than another … [smixer]
- `astack-core`: The trait of a processor, ramps, peak meters and the guard … [iemmixer, master-mixer, …]
- `astack-delay`: A delay line that goes by media time [master-mixer, smixer]
- `astack-dynamics`: A compressor, a gate and two limiters [master-mixer, smixer]
- `astack-eq`: An equaliser that sounds as REAPER's ReaEQ, and its … [iemmixer, smixer]
- `astack-hearing`: Tells speech, singing and music apart while they are heard
- `astack-host`: Loads audio plug-ins with their saved settings, each chain … [master-mixer, smixer]
- `astack-leveller`: Brings the passages of a programme to one loudness, and …
- `astack-loudness`: How loud a sound is right now (ITU-R BS.1770, EBU Tech … [smixer, streamer]
- `astack-pan`: Pan laws: constant power, and REAPER's as measured [iemmixer, master-mixer, …]
- `astack-probe` (program): Tests on a computer with the real plug-ins whether …
- `astack-rider`: Holds the loudness of a programme as an engineer does who … [smixer]
- `astack-spectrum`: How strong a sound is by frequency, for a picture [smixer]
- `astack-testplug` (Windows): A VST3 plug-in for the tests of astack-host: a gain and a … [master-mixer, smixer]
- `astack-window` (Windows): Shows the window of a plug-in to somebody who sits … [master-mixer, smixer]

**vstack** v2.18.0: picture: switching, capture, encoding, display
- `burn-geom`: The test-burn geometry shared with the OBS/DistroAV C++ … [streamer, vswitcher]
- `av-capture` (Linux): The cambox V4L2 capture side: the capture device and its … [streamer, vswitcher]
- `card-compute`: Compute work on the graphics card: opening it, memory … [streamer, vswitcher]
- `card-encode` (Linux): H.264 and H.265 written on the graphics card from … [intercom, shading, …]
- `film-source`: Films in Resolume's DXV3 and photos as sources of pictures … [wall-bridge, wall-songs]
- `gpu-card`: Opens a graphics card through wgpu, and brings the pictures … [wall-bridge, wall-songs]
- `layers`: Puts several pictures on the graphics card together into … [wall-bridge]
- `lettering`: Letters for a program that draws them itself: fonts, their … [wall-bridge, wall-songs]
- `qpsk-marker`: The QPSK audio-marker protocol of the A/V-sync marker and …
- `av-ndi` (Linux): The cambox NDI side: the NDI sender and receiver over a … [streamer, vswitcher]
- `ndi-output`: The outputs of a program over NDI: their place in the … [streamer, vswitcher]
- `preview-layout` (Linux): Layout 3 of vcapture's cameraman preview: the camera with …
- `recording-file` (Linux): The file of a recording: Matroska with H.264 or H.265 and … [streamer, vswitcher]
- `card-share` (Linux): Pictures in graphics card memory for other programs on the … [intercom, shading, …]
- `spout-out` (Windows): Hands pictures to other programs on the same Windows … [wall-bridge, wall-songs]
- `spout-in` (Windows): Takes the pictures that other programs on the same Windows … [wall-bridge]
- `spout-names` (Windows): What Spout tells every program about its senders: the list … [wall-bridge, wall-songs]
- `ndi-stream`: Pictures out over NDI from a program on Windows or Linux … [wall-bridge, wall-songs]
- `ndi-stand-in`: A library in the place of NDI, for the tests of ndi-stream
- `frame-tap` (Linux): The camera's newest frames for another process on the same … [autofocus]
- `web-source`: Web pages as sources: which tab of a browser is loaded … [streamer, vswitcher]
- `web-chromium` (Linux): Chromium without a window that draws and plays the pages of … [streamer, vswitcher]
- `vdisplay` (program): The vstack program display: one NDI source's picture on a …
- `camera-box-jxs` (Linux): the JPEG XS link (wire format, reassembly, sender … [streamer, vswitcher]
- `grid-source`: One source of pictures on the genlock grid: a thread that … [streamer, vswitcher]
- `rig-computer`: How busy and how hot the processor and the graphics card of … [streamer, vswitcher]
- `rig-core` (Linux): The rig primitives camera-box and the JPEG XS link share … [streamer, vswitcher]
- `rig-memory`: Keeps the memory of a program in the memory of the … [streamer, vswitcher]
- `rig-service`: dcontroller's rig-service contract v2: the machine a … [autofocus, streamer, …]
- `vcapture` (program, Linux): Simple USB video capture to NDI streaming appliance

**dstack** v1.7.4: Dante; a program embeds `dlink`. The PTP clock is `dsync`'s, asked for through `dstack`
- `dlink`: The Dante device an application embeds (OBS, SongPlayer … [dasio, dcontroller, …]
- `dlisten` (program): Plays Dante audio on a local output (a PC's speakers, a …
- `dsend` (program): Sends a PC's sound into Dante: a Windows output's loopback …
- `dstack` (Windows): The one Dante stack for our applications: discovery, ARC … [dasio, dcontroller, …]
- `dstack-asio` (Windows): The ASIO host for our apps: a local ASIO driver opened as a … [dasio]
- `dstack-audio-io`: The callback contract (Process, Block, StreamStats) and the … [dasio, dcontroller, …]
- `dstack-endpoint` (Windows): A PC's audio endpoint bridged to a dlink device: dlink's … [dasio, smixer]
- `dstack-far`: The far sender's transport: a PC without a wired Dante leg … [dcontroller]
- `dstack-resample`: Sample-rate conversion for our apps: equal rates, a fixed … [dasio, dcontroller, …]
- `dtray` (program): The PC's tray icon for its dstack devices (dlink apps …

**nstack** v0.7.4: network video (NDI), from Rust on Linux with `av-ndi` of `vstack`. Private, airuleset gives the access
- `nstack`: a library file of its release, which a program opens at run …

**Shared from another repository, not in a stack** (one more user of such a part is the reason to move it):
- fohmixer: `fohmixer-proto` [smixer]
- iemmixer: `iem-engine-proto` [smixer]
- ippper.rs: `ippper` [devbridge]
- restreamer: `rs-core`, `rs-inpoint`, `rs-rtmp-push`, `rtmp` [streamer]
