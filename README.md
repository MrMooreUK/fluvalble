<p align="center">
  <img src="images/logo.png" alt="Fluval BLE: aquarium LED lighting for Home Assistant" width="760"/>
</p>

<p align="center">
  <a href="https://github.com/MrMooreUK/fluvalble/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/MrMooreUK/fluvalble/ci.yml?branch=main&style=for-the-badge&label=CI"></a>
  <a href="https://github.com/MrMooreUK/fluvalble/releases"><img alt="Release" src="https://img.shields.io/github/v/release/MrMooreUK/fluvalble?style=for-the-badge&label=release"></a>
  <a href="https://github.com/MrMooreUK/fluvalble/blob/main/LICENSE"><img alt="License" src="https://img.shields.io/badge/license-Apache%202.0-blue?style=for-the-badge"></a>
</p>

<p align="center">
  <strong>Premium local control for Fluval aquarium LED lights in Home Assistant.</strong><br/>
  Everyday control over local Bluetooth. Edit saved schedule times and colours.
</p>

---

## Why Fluval BLE?

Fluval BLE turns compatible Fluval aquarium lights into first-class Home Assistant devices. Control power, colour, brightness, lighting modes, and connection health directly from your dashboard while keeping every command local over Bluetooth Low Energy.

---

## Features

| Feature | Description |
|--------|-------------|
| **Local-first control** | Talk directly to the LED fixture over BLE; no internet, cloud account, or app login required. |
| **Native light control** | Use Home Assistant's standard light card for power, brightness, colour, and supported controller-native effects. Product-specific FluvalConnect data translates the colour picker to the fixture's physical channels. |
| **Exact channel controls** | Adjust every physical emitter with the same 0–100% channel layout and product-specific labels used by FluvalConnect. These sliders remain the authoritative control for exact spectrum tuning. |
| **Native effects** | Use the light card to select the weather and lighting effects supported by the detected fixture. Turning off an active classic weather effect clears its manual channels before powering off, so the effect is not retained for the next On; that On brings back the mix used before the effect. |
| **Native fixture schedules** | Read back, edit and (experimental) replace the Auto, Professional and timed-effect schedules saved on the fixture. The fixture runs them independently of Home Assistant. |
| **Scheduled on/off indication** | Classic lights show expected Auto/Pro on/off state from the fixture's read-back schedule and synchronized clock, marked as assumed state. No lighting commands are sent to update the display. |
| **Daylight-saving control** | FACEBD fixtures expose their onboard daylight-saving setting as a configuration switch, including when the transport is identified after setup. |
| **Mode** | Select **Manual**, **Automatic**, or **Professional** from a dropdown. Setting a colour automatically switches the fixture to Manual mode. |
| **Reachability** | Shows whether the fixture was seen recently over BLE instead of treating an expected idle GATT disconnect as a failure. |
| **Auto-discovery** | Home Assistant detects nearby Fluval lights and prompts you to add them—no manual searching required. |
| **Bluetooth routing** | Works with local Bluetooth adapters and ESP32 boards running ESPHome Bluetooth Proxy. Home Assistant automatically selects the best connectable route on each connection. |

Entities are created per device around one native colour light, with exact physical-channel sliders, mode, and connection status alongside it. Everything updates from the device when it sends state, so the UI stays in sync.

On current FACEBD and SPP controllers, the channel sliders show the fixture's
Manual bank, not live Auto/Pro schedule output. In scheduled modes these values
are marked `stored_manual`; the light does not display them as live brightness
or colour. Its power switch and mode come from the individual fixture, not the
FluvalConnect group's selected mode. Returning to Manual restores the normal
brightness and colour display without rewriting the saved channels.

While a fixture's identity is unresolved, a provisional channel layout does not
delete existing channel entities or their customizations. A channel outside that
layout is unavailable until it is reported again. Obsolete channel records are
only cleaned up when a recognized product establishes the physical layout.

---

## Supported devices

The integration recognizes the light catalogue defined by the current FluvalConnect APK, including:

- **Aquasky 2.0 and 3.0** (4-channel RGBW)
- **Plant 3.0, Plant 4.0, Plant Nano 4.0, and Plant PRO** (5 channels)
- **Marine/Reef 3.0, Reef 4.0, and Reef Nano 4.0** (5 channels)
- **Siena 2.0 and Roma & Shaker 2.0**
- First-generation **Wing Nano, Roma, Vicenza, Venezia, A-Sky Aqua, and Plant Aqua** fixtures

Information advertised by the light selects its FluvalConnect model, channel
layout, and available effects. An unidentified light uses a generic layout
until its fixture profile can be confirmed. See the
[technical reference](docs/technical-reference.md) for product and protocol
details.

---

## Requirements

- **Home Assistant 2024.1.0** or later with a working **Bluetooth** stack. This can be a local adapter or an ESP32 board running ESPHome Bluetooth Proxy.
- The Fluval light must be in range and powered on so it advertises over BLE.
- Your HA host (or the machine running the Bluetooth proxy) must be able to see the light in BLE scans.

No adapter selection is required in this integration. It asks Home Assistant for
the best currently connectable route, allowing HA to use or switch between a
local adapter and ESPHome Bluetooth proxies as signal and availability change.

---

## Installation

### Option A: Home Assistant Marketplace (recommended)

[![Open Fluval Aquarium LED in your Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=MrMooreUK&repository=fluvalble&category=integration)

On Home Assistant 2026.11 or newer, open **Settings → Marketplace**.

1. Search for **Fluval Aquarium LED** and select the listing from **MrMooreUK/fluvalble**.
2. Install it, then restart Home Assistant if prompted.

The integration is in the default catalog, so there is no custom repository to add.
On older Home Assistant versions, find the same listing in [HACS](https://hacs.xyz/) instead.

### Option B: Manual

1. Download or clone this repo.
2. Copy the `custom_components/fluvalble` folder into your Home Assistant `custom_components` directory so you have:
   ```text
   config/
   └── custom_components/
       └── fluvalble/
           ├── __init__.py
           ├── manifest.json
           ├── config_flow.py
           ├── ...
   ```
3. Restart Home Assistant.

---

## Configuration

### Automatic (recommended)

When Home Assistant detects a Fluval light advertising over BLE, it will show a notification in **Settings → Devices & services** prompting you to set it up. Click **Configure**, confirm the device name, and the integration is ready.

### Manual

1. Go to **Settings** → **Devices & services** → **Add integration**.
2. Search for **Fluval Aquarium LED** (or **Fluval BLE**).
3. **Select your light** from the dropdown. The list contains advertisements whose product ID is present in FluvalConnect's light catalogue. Ensure the light is **on** and in range before adding.
   - If your light appears: choose it and submit. The integration creates one device with a primary light entity, exact channel sliders, mode select, identify and clock-sync buttons, connection status, and diagnostic sensors.
   - If it's not in the list: choose **"My device isn't in the list — enter MAC address manually"**, then enter the MAC (e.g. `AA:BB:CC:DD:EE:FF`). You can find the MAC in your phone's Bluetooth settings or the Fluval app.
4. After setup, the light and supporting entities appear when Home Assistant receives the fixture's next advertisement. If they do not, see [Troubleshooting](#troubleshooting) below.

No cloud account or app login is needed; the integration talks directly to the light over BLE.
When the product is identified, the device page uses FluvalConnect's model name
and channel layout. A manual lamp profile remains available for unidentified
fixtures. The firmware version also appears in standard device information when
the fixture reports it.

Redacted diagnostics can be downloaded from the integration or device page in
Home Assistant. The report retains protocol, profile, connection, command, and
schedule evidence while removing Bluetooth addresses, names, manufacturer and
service payloads, paths, and registry identifiers. Creating the report does not
disconnect, scan for, reconnect to, or send commands to the light.

### Native local Wi-Fi (experimental)

For first-time setup, use **Configure → Fixture connection → Set up Local Wi-Fi
over Bluetooth** on the existing Bluetooth entry. Home Assistant can use an
active ESPHome proxy; a standalone provisioning script is not required.
A ":" or a non-ASCII character in the network name or password is refused here,
although FluvalConnect lets you type it.

AquaSky 3.0 product **532** can also use its own Wi-Fi through your local MQTT
broker, without a BLE bridge or vendor-cloud relay. This branch implements the
protocol recovered from FluvalConnect and official product-532 v10 firmware;
physical provisioning, reboot recovery and WAN-blocked operation still require
validation on that fixture. This is not Wi-Fi support for legacy Plant 3.0.

For an existing AquaSky 3, open **Configure → Fixture connection**, select
**Local Wi-Fi**, and enter its **Wi-Fi** MAC address. Configure Home Assistant's
MQTT integration and deliberately provision the fixture to that same broker
first. Selecting the option alone does not reconfigure the fixture. The existing
device, entity IDs, Manual storage and schedules remain attached to the same
entry. Switch back to **Bluetooth** in the same place. Broker details stay saved
in the fixture until explicitly changed; switching HA back does not restore the
vendor cloud connection.

For a new device, select **AquaSky 3 — native local Wi-Fi** during setup. Both
addresses are required: Bluetooth for stable identity and Wi-Fi for its native
MQTT topic. Do not add an existing BLE fixture a second time.

The light, exact channel sliders, modes and hardware schedule editor use the
existing APK-backed commands. MQTT status is refreshed every 30 seconds; broker
availability alone is never treated as proof that the fixture is online. This
transport has no Bluetooth signal-strength or proxy-source reading. Existing
Bluetooth diagnostic rows are integration-disabled while using MQTT and restored
when switching back, without deleting user customizations.

See [native Wi-Fi setup and protocol evidence](docs/native-local-mqtt.md) for
explicit provisioning, security considerations and the hardware test checklist.

### Scheduled on/off indication

In **Automatic** or **Professional** mode, classic Bluetooth lights (including
Plant 3.0) return their schedule rather than live LED output. The light entity
therefore follows that schedule for its expected on/off indication, updating
locally every 30 seconds. Home Assistant marks it as **assumed state**, with
`state_source: fixture_schedule`; it is not physical confirmation of illumination.
The fixture still runs its own schedule independently of Home Assistant.
Plain on/off commands preserve classic Auto/Pro mode; explicit colour or
brightness adjustments remain manual controls.

Manual colour and brightness are not displayed as though they were current
scheduled output. The existing colour/channel controls remain available for
manual adjustments. A successful explicit off command takes precedence over
the expected schedule until power is turned on or a mode is selected again.
Normal idle Bluetooth disconnections retain the read-back schedule and last
clock synchronization. Missing readback or clock initialization,
or an active timed-weather window cannot provide this static output estimate.
Enabling a weather schedule does not disable reporting outside its time window
and selected weekdays. Selecting a mode refreshes its schedule and weather
settings together, including automatic returns from manual adjustments.
Successful mode selection releases an earlier Off override.
Power loss or changes made outside Home Assistant can also make an
estimate inaccurate until the integration reconnects and reads the fixture again.
Newer transport families retain their existing device-reported behaviour.

### Integration options

Open the integration's **Configure** dialog to adjust its BLE connection behavior.
Choose a **Bluetooth connection mode**:

- **Disconnect when idle** (default): keep the link warm for 30–600 seconds,
  default 120, after the last command.
- **Disconnect after use**: release Bluetooth after the last queued Home Assistant
  operation and its readback finish. Home Assistant connects on demand.
- **Keep connected**: keep the link open and reconnect if it drops. Fluval Connect
  may be unable to connect while Home Assistant holds the link.

The **Keep-alive interval** accepts `5`–`60` seconds, default `10`. It controls
how often Home Assistant reads from a fixture while the active connection window
is open. Lower values can improve link responsiveness at the cost of more BLE
traffic; it does not extend the active connection window.

Configure shows the detected model or product ID. The channel layout is selected
automatically. **Background state refresh** is separate from keep-alive: it reads
the fixture's reported mode every 60 seconds by default, even after an idle
disconnect. Set it to `0` to disable, or `30`–`3600` seconds. Each fixture has its
own staggered timer; failures back off. Busy fixtures, running fades and previews are
skipped. When a control arrives, an in-progress warm read has up to 0.75 seconds
to finish and hand over its connection; a cold connection attempt is cancelled.
An interrupted or failed read is safely disconnected before control continues.
Successful polls preserve **Keep connected** and hand links to queued controls;
otherwise polling-only connections are released according to the selected
connection policy. No extra read is added to normal controls.
Normal connection initialization, including clock synchronization, still applies.
Reported mode time and refresh status are included in downloadable diagnostics.

For manual Bluetooth setup, Home Assistant must first hear a
recognized Fluval advertisement from the address you enter.

The optional **Restore previous mode after channels reach zero** setting keeps
exact channel-slider adjustments in Manual mode while any channel remains above
zero. When every channel reaches zero, the fixture turns off immediately; after
three seconds without another channel, power, or mode command, it returns to the
Auto or Professional mode that was active before the adjustment. The setting is
off by default because restoring a hardware-scheduled mode can turn the fixture
back on according to its stored schedule.

Allow the idle timeout to elapse without Home Assistant commands before
connecting with Fluval Connect. Some fixtures accept only one Bluetooth
controller at a time.

---

## Native fixture schedules

### Edit saved schedule times and colours

Add the **Fluval schedule colours** card from the dashboard card picker. The
integration registers it automatically; no resource URL or YAML is needed.
Registration waits for Home Assistant's frontend shell so the card remains
available when Home Assistant installs its scoped custom-element registry.
Choose the fixture once in the card's visual configuration.
Day and Night both start collapsed. Expand whichever section you want to edit;
the card remembers your open/closed choices during redraws and tab changes.
A new card instance or selecting a different fixture starts both closed again.
Opening or closing a section does not communicate with the light.

Select the fixture's saved
Automatic or Professional mode using the device's mode control, then open the
matching card tab and click **Reload** if the schedule is not already loaded.

The device's channel sliders represent its reported Manual channel values,
not measured live output from an Auto/Pro programme. These remain separate
from the schedule's Day/Night levels and Professional points, as in the app.
Editing a channel slider switches the fixture to Manual mode; simply viewing
or expanding the schedule card does not.

After a successful HA Manual-channel change, the integration saves the complete
bank only when fresh fixture readback confirms it. **Restore last Manual
settings** explicitly reapplies that bank using the native Manual commands.
Restore checks the fixture's current mode before applying the bank. It only
works in Manual mode and never changes the mode or stops an Auto/Pro programme.
Switch the fixture to Manual first if needed. It may turn
the light on or off to match the saved levels. The button is unavailable until
a confirmed bank has been saved.

Saved settings survive reloads and restarts, separately from the current
slider values. Physical-button changes, Auto/Pro reports, failed writes and
intermediate fade steps do not overwrite them. There is no automatic restore
on a button press or reconnect, and no schedule is rewritten. Deleting the
integration entry removes its saved bank.

For fixtures identified after connecting, channel controls appear once their
physical layout is known; obsolete extra channel controls are cleaned up.
Clock synchronization and scheduled-state reporting use Home Assistant's
configured timezone, including when the container uses a different timezone.

The fixture selector uses the Home Assistant device name and area, with the
product model as a fallback instead of a Bluetooth address. Rename devices in
Home Assistant to distinguish similar fixtures.
Opening the card uses cached schedule data only; it does not scan or connect
over Bluetooth. **Reload** explicitly requests a fresh read from the selected
fixture and reports an error if the read cannot complete.
The Automatic/Professional tabs select what to view, not the light's operating
mode. On classic fixtures, select the matching mode with the device's mode
control and press Reload to read its schedule; the card never switches modes
just to populate a tab.

Automatic groups channel levels into Day and Night sections, with sunrise and
sunset start/end times and a switch for the night shutoff.
Professional shows the saved timepoints as selectable buttons, with a time
input for the selected point and buttons to add or delete one. Lights with timed
effects have a third tab for their times, effect, weekdays and on/off switch.
Times follow the fixture's local clock.
Changes stay in the card
until **Save changes** is pressed; moving between timepoints or tabs keeps
unsaved edits. Reloading asks before discarding edits. Saving
writes explicitly and checks fresh readback of the whole schedule.
Sunrise/sunset windows must not overlap and can last at most four hours.
Two Professional timepoints cannot share a time. If the fixture schedule changed
after loading, reload it before saving.

**Load a schedule** fills the tab with one of FluvalConnect's three presets for
the light's family, or with a schedule you kept with **Save as…**. Those are
stored in Home Assistant, not on the light, and are offered for every light of
the same product. The light changes only when you press **Save changes**.
**Preview on light** runs through the schedule stored on the light, not through
unsaved edits. The light must be in the mode of the tab you are on; see
[Preview](#preview-experimental).

Saving requires a Home Assistant administrator. Drafts are never written
automatically. Adding or deleting timepoints, switching the night shutoff on or
off, presets and timed effects follow the app's code and have not been tried on
a real light.

### Write whole schedules (experimental)

Three actions also replace a schedule stored on the light, as the FluvalConnect app
does:

| Action | Replaces | Mode to select first |
|---|---|---|
| `fluvalble.set_native_auto_schedule` | Sunrise, sunset, night shutoff, day and night levels | Automatic |
| `fluvalble.set_native_pro_schedule` | All Professional timepoints: 4 to 12, or 4 to 10 on first-generation lights | Professional |
| `fluvalble.set_native_effect_schedule` | All timed effects: up to seven, or one, depending on the light and its firmware | Automatic or Professional |

```yaml
action: fluvalble.set_native_effect_schedule
data:
  device_id: YOUR_DEVICE_ID
  windows:
    - start: "20:00"
      end: "20:30"
      effect: Sun and lightning
      weekdays: [monday, wednesday]
```

Write times in quotes. The actions never change the light's mode; in the wrong
mode they stop with a message. Each write is read back from the light, and the
action fails if the light does not confirm it. When a user runs them, that user
must be an administrator; automations may run them too. An empty list of timed
effects removes them all; a light that stores only one keeps it, switched off.
This follows the app's code and has not been tried on a real light.

### Preview (experimental)

The action **Preview the light's schedule** (`fluvalble.preview_native_schedule`)
shows the stored Auto or Professional day on the light in about 43 seconds. The
light must be in Automatic or Professional mode, and stays in that mode.
**Stop preview** (`fluvalble.stop_preview`) or any other command ends it.
First-generation lights get their levels from Home Assistant, so the Bluetooth
link stays open until the preview ends. This follows the FluvalConnect app's
code and has not been tried on a real light.

Select Auto or Professional to run the corresponding saved hardware schedule.

See [hardware schedules](docs/hardware-schedules.md) for the programming workflow.

Under **Developer tools → Actions**, the integration provides exact channel
control, manual preset recall/save, schedule writing and schedule preview.

The `fluvalble.set_channels` action uses neutral `channel_1` through
`channel_5` field names because the physical emitter assigned to each position
depends on the product family. The device's Number entities show the exact APK
label and are the clearest way to make individual adjustments.

Lights expose four manual presets as **Manual preset P1** through **P4** scene
entities. First-generation lights keep them in the lamp; newer lights keep them
in Home Assistant, per light. Save one with the **Save manual preset** action
while in Manual mode; activating the scene recalls it while the light is on. A
slot that has never been saved stays unavailable.

Supported fixtures also expose their onboard daylight-saving setting. See the
[technical reference](docs/technical-reference.md) for controller limits,
readback behavior, and protocol details.

---

## Entities

After setup you'll see one device with entities like:

| Entity | Display name | Purpose |
|--------|-------------|---------|
| **Light** | Light | Power, brightness, colour, and supported native effects. |
| **Numbers** | Product-specific channel names | Exact 0–100% control of each physical emitter: Red / Green / Blue / White for AquaSky, or the five APK-defined Plant or Marine channels. |
| **Select** | Mode | Manual / Automatic / Professional. |
| **Scenes** | Manual preset P1–P4 | Recalls one saved manual preset (kept in the lamp on first-generation lights, in Home Assistant on newer ones). |
| **Button** | Identify | Runs the fixture's native FluvalConnect Find command so the physical light identifies itself. |
| **Binary sensor** | Reachable | Home Assistant still hears the fixture on a connectable Bluetooth route, or an active GATT session exists. |
| **Sensors** | Signal strength / Source / Last seen | Bluetooth diagnostics. Last seen is the latest advertisement timestamp observed by Home Assistant; Source shows the active route's friendly name. |
| **Button** | Sync Clock | Synchronizes the fixture's real-time clock with Home Assistant. The clock is also synced on each connection, and again on a live connection after a summer/winter time change. |
| **Switch** | Daylight saving time | Onboard setting available on supported AquaSky 3.0 fixtures. |

The channel sliders are the exact fixture state and match FluvalConnect's
manual controls. The standard light entity is a convenience layer: its colour
picker converts RGB requests through the detected product's APK spectrum data,
and its brightness control scales the current channel proportions. Moving a
channel slider immediately updates the light entity's best-fit displayed colour
and brightness, but that approximation is never written back to the fixture.

Entity IDs follow the pattern `<platform>.fluval_<mac_without_colons>_<name>`, for example `light.fluval_aabbccddeeff_light`. You can find the exact IDs in **Settings → Devices & services → Fluval Aquarium LED → entities**.
If a light, mode, daylight-saving, Identify, or Sync clock command cannot reach
the fixture, Home Assistant reports the BLE failure directly in the action UI
and automation trace rather than showing an apparent success.

---

## Example automations

**Turn the tank light on at sunrise and off at sunset**

```yaml
- id: fluval_morning
  alias: "Tank light on at sunrise"
  trigger:
    - platform: sun
      event: sunrise
  action:
    - service: light.turn_on
      target:
        entity_id: light.fluval_aabbccddeeff_light

- id: fluval_evening
  alias: "Tank light off at sunset"
  trigger:
    - platform: sun
      event: sunset
  action:
    - service: light.turn_off
      target:
        entity_id: light.fluval_aabbccddeeff_light
```

**Set a dim blue colour when you're away**

```yaml
- id: fluval_away_dim
  alias: "Dim tank light when away"
  trigger:
    - platform: state
      entity_id:
        - person.you
      to: "not_home"
  action:
    - service: light.turn_on
      target:
        entity_id: light.fluval_aabbccddeeff_light
      data:
        brightness_pct: 35
        rgb_color: [0, 80, 255]
```

**Notify if the light becomes unreachable**

```yaml
- id: fluval_disconnect
  alias: "Tank light unreachable"
  trigger:
    - platform: state
      entity_id: binary_sensor.fluval_aabbccddeeff_reachable
      to: "off"
  action:
    - service: notify.mobile
      data:
        message: "Fluval tank light has not been seen recently."
```

Replace `aabbccddeeff` with your device's MAC (without colons), and `person.you` / `notify.mobile` with your actual entity IDs and services.

---

## Troubleshooting

| Issue | What to try |
|-------|---------------------|
| **Integration not found** | Restart HA after installation. Ensure the `fluvalble` folder is directly under `custom_components`. |
| **No light or entities yet** | Ensure the fixture is powered and advertising, then wait for its next Bluetooth advertisement or reload the Fluval integration. The entry intentionally remains loaded while it waits; deleting and re-adding it is normally unnecessary. |
| **Cannot connect / no entities** | Confirm the light is on and in BLE range. Check that HA has Bluetooth enabled and that the adapter can see other BLE devices. Verify the MAC address (no typos, correct format AA:BB:CC:DD:EE:FF). |
| **My light isn't in the dropdown** | Ensure the light is on and advertising. Use "My device isn't in the list" and enter the MAC manually (from phone Bluetooth settings or the Fluval app). |
| **Lamp connected but doesn't respond to actions** | Try the Fluval app first to confirm the light works. If the app works but HA doesn't, open an issue with your model and HA logs. |
| **ESPHome proxy is online but commands are unreliable** | Check Source for the adapter or proxy that owns the active connection, then check that proxy's Wi-Fi signal and scan settings. The integration asks HA for the best connectable route on reconnect; no adapter needs to be disabled manually. |
| **Light entity doesn't turn the fixture on/off** | Confirm the detected model and Source, then reload the Fluval integration and retry. If the app currently owns the fixture's one Bluetooth connection, disconnect it and allow the active connection window to expire. |
| **Entities show "unavailable"** | The light may be out of range or off. Move the light or HA adapter closer; check Reachable, Last seen, and RSSI. An idle GATT disconnect is expected when a finite active connection window is configured. |
| **Colour or mode doesn't update** | Confirm that the detected model or selected lamp profile is correct, then retry in Manual mode. |
| **Colour control doesn't change the light** | Confirm the fixture works in the Fluval app, select Manual mode, and retry. If it still fails, download diagnostics from the Fluval integration or device page and include the report with your model when opening an issue. |

If you have a different Fluval BLE model and the light or other controls don't behave as expected, open an issue with your model name and (if possible) a note on what works in the official app.

---

## How it works

The integration uses Home Assistant's Bluetooth support to connect through a
local adapter or ESPHome Bluetooth proxy. Its controller protocols are based on
FluvalConnect and community reverse-engineering work, including the
[Fluval Plant 3.0 BLE protocol](https://www.plantedtank.net/threads/reverse-engineering-the-fluval-plant-3.0-ble-protocol.1325539/).
No data is sent to Fluval or any third party.

Detailed product, protocol, schedule, and connection behavior is documented in
the [technical reference](docs/technical-reference.md). Colour conversion is
documented separately in
[APK colour-control evidence](docs/apk-colour-evidence.md).

**BLE connection lifecycle:**

- Home Assistant selects the best connectable local adapter or ESPHome proxy on each connection.
- Connections release after the configured idle window.
- Reachable follows Home Assistant's Bluetooth presence tracking and stays on through idle GATT disconnects while the fixture still advertises.
- Signal strength and Last seen retain their entity IDs and history; Source shows the active route's friendly name.

---

## Credits & license

- Original integration structure and BLE work by [@mrzottel](https://github.com/mrzottel).
- Project maintenance and Home Assistant integration development by [@MrMooreUK](https://github.com/MrMooreUK).
- AquaSky 3 schedule-card work and ESPHome Bluetooth Proxy improvements by [@atomicalsoftwares](https://github.com/atomicalsoftwares).
- APK-backed product profiles, native controls, effects, schedules, and diagnostics contributed by [@Wheemer](https://github.com/Wheemer).
- Current-light presets, hardware schedule editing, preview, and named schedules
  adapted from [@SiavZ's Fluval BLE work](https://github.com/SiavZ/fluvalble)
  under Apache-2.0. This version keeps the editor as an optional dashboard card;
  it does not replace Home Assistant's standard light popup.
- Plant PRO Bluetooth protocol research and hardware validation by [@cryystyy](https://github.com/cryystyy/fluval-plant-pro-4-homeassistant), used under the MIT License.
- Community protocol research shared in the [Fluval Plant 3.0 BLE protocol discussion](https://www.plantedtank.net/threads/reverse-engineering-the-fluval-plant-3.0-ble-protocol.1325539/) and by the project's [contributors](https://github.com/MrMooreUK/fluvalble/graphs/contributors).
- Licensed under the **Apache License 2.0**. See [LICENSE](LICENSE) in this repo.

---

**Enjoy your smarter aquarium lighting.**

*This README is the integration's main documentation and is kept up to date with each release in this repo.*
