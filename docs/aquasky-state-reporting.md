# AquaSky identification and state reporting

Derived from FluvalConnect 1.0.15 for interoperability.

## Identification

The app uses different scan layouts for Wi-Fi AquaSky and current Bluetooth
controllers. Its Wi-Fi layout reads firmware at raw scan offset 17 and the
product ID at offsets 18/19. The other binary layout checks the manufacturer
marker at 17/18 and reads the product at 27/28.

Home Assistant represents manufacturer data as a little-endian two-byte
company identifier plus the remaining payload. The Wi-Fi layout therefore
spans the second company byte and the first payload byte. The decoder accepts
that layout only for product 532 with an advertised FACEBD service. It does
not search arbitrary payload positions or identify a light by name or service
alone. Discovery, manual setup and later advertisement updates share this
decoder. Existing identified products retain their original decoding paths.

The advertisement tests reconstruct this layout; issue #165 does not include
the reporter's full advertisement bytes. They verify the translation, not a
capture from those particular fixtures.

## Modes and channels

For FACEBD, key 103 reports the individual fixture's mode, key 104 reports its
power switch, and integer keys 110 onward supply the Manual channel bank.
Key 114 is context-dependent: an integer can be the fifth Manual channel;
an array is an Auto schedule window. The app presents Manual controls
separately from Auto and Professional schedule editing. The SPP equivalent
also separates its Manual bank from its schedule fields.

The integration retains those channel values in the sliders. During Auto or
Professional mode, their `channel_values_source` is `stored_manual`. They no
longer populate the light entity's brightness or colour as though they were
live scheduled output. Returning to Manual restores normal presentation;
no mode, channel or schedule writes are added by this change.

The current-controller light state identifies its source as
`fixture_power_switch`. This is the reported switch, not measured optical
output. The classic schedule-based assumed-state path is unchanged.

## Group state is not individual readback

The app's Wi-Fi group selection and each member's mode readback are different
sources. Reading a Professional schedule proves that schedule is stored, not
that it is running. A schedule response must not change a reported Manual
mode or replace Manual channels with schedule levels. The integration keeps
the individual reported mode instead of inferring it from the group's UI.

Issue #165 provides no complete raw mode response with which to establish why
the rear fixture reports Manual while the app shows Professional for the
group. This patch does not claim to resolve that firmware/group discrepancy
or to provide live scheduled-output telemetry. It fixes identification's
missing Wi-Fi layout and the misleading channel presentation without
guessing either value. Those presentation changes add no Bluetooth traffic;
the separate optional refresh described below performs periodic state reads.

## Idle mode refresh

The optional background refresh checks the individual fixture's reported mode
after idle disconnects. It uses the existing native state read and normal
connection initialization, not the app's group mode or schedule interpolation.
It makes no mode, power, channel or schedule writes; normal clock synchronization
can occur when opening a session. The keep-alive interval remains independent.

Polls skip active commands and entire fades, including pauses between fade
steps. They also skip running previews and pending preview stops.
The query boundary is refreshed if an older split frame completes during
a read, so that frame cannot satisfy a fresh mode query.
A foreground command lets an already-running warm read drain for up to
0.75 seconds, reusing its connection on success instead of disconnecting and
reconnecting. This handoff grace does not shorten an uncontended background
read's normal budget. A cold connection attempt, or a warm read that exceeds
the grace, is cancelled. Interrupted reads are disconnected before handing
the transaction back, so their late replies cannot race a command.

Disconnect cleanup retains the transaction lock through repeated cancellations,
and the poll remains owned until cleanup finishes. No extra state read is added
to the foreground command path. Backend disconnect cleanup can still take time;
priority does not imply zero physical Bluetooth contention. Successful startup
state readback is reused. A successful poll keeps a newly connected persistent
session and hands connections directly to queued controls; otherwise idle
polling-only and after-use sessions are released according to connection policy.

The default refresh interval is 60 seconds, configurable to 30–3600 seconds or
0 to disable. Initial polls are staggered per address. Failed attempts back off
to at most 15 minutes (or the configured interval if longer). Failures keep the
last reported mode and timestamp, and do not erase foreground command errors.
The poller is entry-owned and is cancelled and awaited during unload.
