# Changelog

All notable changes to this project will be documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

### Added

- Manual presets P1-P4 on current lights (FACEBD and FFF0/SPP), stored in Home
  Assistant, with the same scenes and actions as first-generation lights.
  Going back to an older version loses these current-light presets.
- Experimental preview of the light's own Auto or Professional schedule, with the
  actions `fluvalble.preview_native_schedule` and `fluvalble.stop_preview`.
- Experimental actions that replace the light's whole Auto, Professional or
  timed-effect schedule: `fluvalble.set_native_auto_schedule`,
  `fluvalble.set_native_pro_schedule` and `fluvalble.set_native_effect_schedule`.
- The dashboard card can add and delete Professional timepoints, switch the night
  shutoff on or off, edit timed effects, load FluvalConnect's preset schedules,
  keep named schedules in Home Assistant and start or stop the preview. These
  parts are experimental.
- First-generation lights show their advertised firmware version in device
  information.

### Changed

- The dashboard card, now called **Fluval light**, looks like the light screen of the
  FluvalConnect app and also has manual control: a dial for the whole mix or one channel,
  on/off, presets P1-P4 and weather effects. Its tabs Man, Auto and Pro are the light's modes,
  so pressing one changes the mode. Every change is saved from its own dialog instead
  of with **Save changes**. Cards already on a dashboard keep working.
- Tapping a Fluval light entity opens that same screen instead of the standard light
  popup; **Standard view** in it opens the standard popup.

### Fixed

- Timed weather effects are read with the right weekday; they were shown one day
  late.
- Sync the clock and UTC offset on each local MQTT connection, and again on a
  live connection after a summer/winter time change.
- Manual presets and the last Manual bank are no longer overwritten when their file
  could not be read at start; the light itself still loads.
- Read local MQTT schedules that arrive in several messages.
- Editing a first-generation Auto schedule whose night shutoff is switched off
  no longer drops the stored shutoff settings.
- Read timed effects from FFF0/SPP lights at every length the light sends.
- First-generation lights: a schedule save the light took no notice of is sent again,
  up to five sends in all, and a mode selection once more. A Fresh & Plant (307) light dropped
  about one Auto save in eight and four Professional saves in ten.
- Wait up to 2 s (was 0.75 s) for a light's answer to a read. On a slow Bluetooth link
  a Fresh & Plant (307) light answered after 0.4 to 1.4 s, so most reads were lost.
- Recognise AquaSky 3.0 (532) lights whose advertisement is shifted. Experimental:
  no such advertisement from a real light is on record.
- First-generation lights keep your colour mix through an Off during an effect,
  instead of coming back at 100 % neutral. This also works when Home Assistant
  restarts in between, or when the effect was started from Automatic. An effect is
  not started while the light does not report that mix.

## [0.0.19] - 2026-12-23

### Added

- Per-fixture BLE connection modes: disconnect when idle (unchanged default),
  disconnect after use, or keep connected.

### Changed

- New Tank + Light brand icon, wordmark lockups and README banner, rendered
  from one master by `scripts/render_brand.py`. Marketplace and HACS listings
  pick up the new icon from the next release.

### Fixed

- Serialize BLE disconnect and reconnect. On classic fixtures, skip the
  initial readback for plain power-on only when a nonzero Manual bank or
  scheduled mode is already confirmed.
- Discard an outstanding classic background snapshot if Power On superseded
  it, without blocking subsequent fixture state updates.
- Accept matching FACEBD/SPP readback without a fixed delay, and give
  user commands priority over periodic MQTT reads.

## [0.0.18] — 2026-11-24

### Added

- Experimental native local MQTT control for AquaSky 3.0 product 532, based on
  FluvalConnect and official Fluval532 v10 firmware. Existing entries can switch
  between Bluetooth and local Wi-Fi without replacing their entities or Manual
  settings. Wi-Fi provisioning is an explicit setup action in Home Assistant;
  no cloud account is used.
  Physical product-532 validation is required before treating this as supported.
- When MQTT is configured, the device picker includes a local Wi-Fi setup route
  even without Bluetooth discoveries, and AquaSky 3.0 options include a
  connection picker. Bluetooth-only installs retain the original setup flow.

## [0.0.17] — 2026-11-24

### Fixed

- Write only changed Auto schedule fields on FACEBD and FFF0/SPP, and keep
  Professional timepoint colours attached when editing a time reorders them.
- Assemble complete schedule readback from multiple maps within one explicit
  read, without accepting fragments from an earlier read.
- Bound and reset the classic BLE receive buffer, and redact free-form BLE
  errors from downloadable diagnostics.
- Keep Reachable accurate when Home Assistant suppresses duplicate Bluetooth
  callbacks. Last seen uses the observed advertisement time, not the polling time (#151).

- Allow five seconds for each initial state read and retry once before releasing
  an unready connection; normal command-verification timeouts are unchanged.
- Preserve existing channel entities and their customizations when the channel
  layout is only provisional. Registry cleanup requires a known catalogue model.
- Recognize unidentified four-channel FACEBD reports when channel levels arrive
  separately from mode and power, without shrinking an established five-channel bank.
- Reject incomplete schedule-edit requests before reading the fixture.
- Use Home Assistant's WebSocket admin guard so administrators can save
  schedules without an error and non-admin saves are still rejected (#153).
- Confirm each effect command against only its own newer readback, so a
  preceding mode response cannot incorrectly reject a successful power write.
- Resolve channel width after switching to Manual, and derive relative
  brightness and partial adjustments from fresh Manual channels.
- Reject empty or unsupported channel requests without changing mode or power.
- Confirm and retain the final fade bank even when rounding reaches its target
  before the last transition step.
- Handle schedule saves during entry unload or replacement without an exception.
- Validate Professional timepoint edits together and save one complete native
  bank, allowing valid edits regardless of their draft order.
- Add the daylight-saving control when FACEBD transport is identified after
  entity setup, and remove its subscription on unload.
- Match product 281's emitter labels to the active FluvalConnect screen route.
- Wait for initial fixture state before deriving channel operations; collect
  partial readback until the required fields arrive, and release failed sessions.
- Scale brightness and evaluate unchanged channel requests after connecting,
  preserving the freshly reported colour mix and the switch-to-Manual behaviour.
- Preserve successful mode/power commands and newer readback when a later effect
  command fails; report contradictory Manual-mode readback rather than continuing.
- Use Home Assistant's configured timezone for fixture clocks and schedule display.
- Keep channel layouts stable across partial notifications, save the resolved
  physical width, and reconcile deferred/obsolete channel entities.
- Require fresh selected-schedule readback for editor conflict checking and save
  confirmation, rather than accepting unrelated mode/power updates.
- Refresh current mode before refusing Restore, including an already-connected
  session whose cached Auto/Pro mode has changed outside Home Assistant.

- Re-check the saved Manual bank against the fixture as currently identified,
  so a 4-channel bank on an unidentified FACEBD fixture becomes restorable once
  readback resolves the channel count, instead of being dropped at startup.
- Do not save an all-off write as the last Manual bank.
- Restore last Manual settings now refuses unless the fixture is already in
  Manual mode, and never sends a mode change.
- Fade only the requested channels during a transition and take the ramp start
  from live readback, so a stale cached value can no longer overwrite an
  untouched channel or be saved as the last Manual bank (#124, #138).

### Changed

- Saving the confirmed Manual bank is debounced to one disk write after 5
  seconds, and deleting the integration entry cancels any pending save.

## [0.0.17-4] — 2026-11-15

### Added

- Save the last fully confirmed HA Manual channel bank separately from fixture
  readback and retain it across integration reloads and Home Assistant restarts.
- Add an explicit Restore last Manual settings button. Restoration uses native
  full-bank commands and requires fresh matching readback. External reports,
  failed writes and intermediate transition steps cannot replace the saved bank.

## [0.0.17-3] — 2026-11-15

### Changed

- Remove the schedule-card collapse option. Day and Night now both start
  collapsed and retain their open/closed state through redraws and tab changes,
  including redraws before the browser delivers a toggle event.

## [0.0.17-2] — 2026-11-15

### Added

- Visual schedule-card option to start both Day and Night collapsed, preserving
  the existing Day-open default. Section expansion survives card redraws.

### Documentation

- Clarify that channel sliders expose the Manual values reported by the fixture,
  separately from Auto/Pro schedule levels; no live output is inferred.

## [0.0.17-1] — 2026-11-15

Prerelease for schedule-card feedback.

### Fixed

- Normalize SPP Auto times and Professional points to the editor's shared
  data format for display, save validation and readback confirmation. Preserve
  original device readback and channel ordering across all product profiles.

- Register the schedule card after Home Assistant's frontend shell is defined,
  avoiding an early registration against the registry replaced during startup.
  This prevents a listed card from becoming unresolved in the card picker.

- Use recognizable device names and areas in the schedule-card selector,
  falling back to the product model rather than a Bluetooth address.
- Load cached schedules when opening the card, handle fixture selection after
  creation, and bound loading requests. Bluetooth refresh is explicit via Reload.
- Avoid a diagnostics exception when a daylight-saving value is absent.

## [0.0.16] — 2026-11-05

### Fixed

- Honour the full requested channel transition duration, including fades
  shorter than the step interval.
- Preserve fresh channel reports and successful intermediate power, mode, and
  channel writes when a later operation fails.
- Preserve untouched emitters from reconnect readback during partial channel
  adjustments, and preserve FACEBD daylight-saving readback across successful
  and failed writes.
- Match FluvalConnect's legacy ASCII advertisement remaps for reused product
  IDs 0181/0182 while retaining current binary product identities.
- Wait for classic schedule memory to settle before editor save readback.

### Added

- Automatically registered schedule-colour card for explicit editing of Auto
  day/night and existing Professional timepoint channel levels and times.
  Automatic exposes sunrise/sunset start and end times and existing night
  shutoff timing. Saves reread the fixture, reject stale edits, validate timing
  and verify returned times and levels. Point counts and weather stay unchanged.
- Thanks to [David (tinker-zim)](https://community.home-assistant.io/t/fluval-aquasky-ble-rgb-light/259598/204)
  for documenting hardware-verified classic schedule write and settling behavior.

## [0.0.15] — 2026-10-08

### Fixed

- Register integration-wide actions and schedule readback during Home
  Assistant's global setup instead of tying them to one config entry's load.
- Describe the public channel action with neutral physical-channel fields so
  Plant and Marine emitters are not mislabeled as AquaSky RGBW channels.
- Redact adapter and Bluetooth-proxy names and addresses from every copy in
  downloadable diagnostics.
- Strengthen runtime typing across BLE writes, decoded fixture state, colour
  conversion, discovery metadata, and entity presentation.
- Preserve cached RSSI timestamps on reconnect instead of reporting the cached
  reading as a fresh advertisement.
- Use config-entry-scoped device registry lookup while retaining the existing
  minimum Home Assistant version.
- Restore RSSI and Last seen entities disabled by the integration without
  changing entities disabled by the user.

### Changed

- Ship Home Assistant brand images to the brands specification: 256/512 px
  icons, trimmed icon-and-wordmark logos, and dark-theme logo variants,
  generated by `scripts/render_brand.py` and checked by tests.
- Leave hardware schedule programming to Fluval Connect. Home Assistant keeps
  light controls, physical channel sliders, native effects, mode selection,
  manual presets, and fixture schedule readback.
- Restrict the active connection window to 30–600 seconds so an idle connection
  can release for Fluval Connect. Existing unlimited settings migrate to the
  default of 120 seconds.

### Removed

- Bundled schedule cards, schedule-editing and preview actions, local draft
  storage, and startup draft uploads. Fixture schedules are not erased.
- Persistent-connection handling, its alternate diagnostic presentation, and
  the redundant Connection mode sensor.

### Updating existing installations

- Remove old custom cards and manually added
  `/fluvalble/fluvalble-schedule-card.js` dashboard resources.
- Remove retired actions from scripts and automations:
  `fluvalble.save_schedule`, `fluvalble.set_native_auto_schedule`,
  `fluvalble.set_native_pro_schedule`, `fluvalble.set_native_effect_schedule`,
  `fluvalble.preview_schedule`, `fluvalble.preview_native_schedule`,
  and `fluvalble.stop_preview`.
- Local drafts are not uploaded or converted automatically. Use the schedule
  saved on the fixture or recreate an unsaved draft in Fluval Connect.
  Fixture memory and the integration entry are not erased.

See [hardware schedules](docs/hardware-schedules.md) for the current workflow.

## [0.0.14] — 2026-09-08

### Added

- Completed current-generation Reef controller handling for Fluval Reef 4.0
  (product 546) and Reef Nano 4.0 (product 547). The integration now recognizes
  their Reef advertisement names and treats the shared FFF0/SPP transport as a
  current Plant-and-Reef protocol throughout commands, readback, schedules,
  diagnostics, and tests.
- Added an optional per-fixture three-second return to the Auto or Professional
  mode used before exact channel-slider adjustment. Reaching zero still powers
  off immediately, and any intervening channel, power, or mode action cancels
  the return. The option defaults to off so a stored hardware schedule cannot
  unexpectedly relight the fixture.
- Exposed classic fixtures' four onboard manual presets as device-linked Home
  Assistant scenes. Each scene recalls the exact P1-P4 channel values read from
  the fixture; the existing explicit save action continues to handle overwrites.
- Restored enabled, device-page controls for every physical light channel while
  retaining the standard Home Assistant light entity. The sliders use the
  FluvalConnect APK's product-specific four- or five-channel names and exact
  0–100% values; direct channel changes update the light's best-fit display
  state without writing the approximate RGB conversion back to the fixture.

### Fixed

- Corrected the APK-backed native schedule path across all controller
  families: four-channel current fixtures now receive four-channel Auto data,
  overnight sunrise and sunset ramps wrap across midnight, Professional points
  are ordered and require unique in-day times, and malformed schedule readback
  is rejected instead of being published as fixture state.
- Stopped treating an accepted BLE write as confirmed state. Commands are no
  longer duplicated after a successful GATT write, observable FACEBD and SPP
  writes use exact typed readback verification, and commands without readable
  state remain explicitly unverified.
- Quiesce config-entry-owned migration work before preview and BLE-client
  teardown so unload/reload cannot race an in-flight fixture command.
- Removed two invented state transitions that are absent from FluvalConnect:
  explicit power-off no longer restores a preview colour first, and leaving an
  effect no longer substitutes a full-brightness neutral emitter when no prior
  static channel state is known.
- Reject malformed or out-of-range current-controller scalar state instead of
  coercing it into a valid power, mode, effect, or channel reading.
- Complete an APK-backed capability audit across all current and legacy light
  families. Plant channel 4 is now labelled Pure White, and effect restoration
  uses each product's explicit neutral-emitter metadata instead of translated
  channel names. Diagnostics report the resolved spectrum and product
  capabilities for future hardware validation without changing entity IDs.
- Complete Roma & Shaker 2.0 current-controller handling using the APK's
  four-channel RGBW payload width and eleven-effect catalogue for direct
  effects, Auto and Professional schedules, timed effects, and readback.
- Restore a neutral static output after leaving a Reef native effect by using
  its APK-defined channel 5 Cold White bank. The former generic fallback used
  channel 4, which is Purple on Reef fixtures.
- Reassemble fragmented FFF0/SPP `D2` status reports before decoding them, so
  Plant PRO, Plant 4.0, and other current controllers can return complete
  channel, effect, Auto, Professional, and timed-effect schedule state.
- Match FluvalConnect's shared 200 ms command queue and 5 ms chunk interval for
  current-generation BLE controllers instead of imposing a slower 750 ms gap.
- Keep the Connected since diagnostic enabled for persistent connections while
  disabling only the stale RSSI sensor. Restored channel controls explicitly
  default to enabled.
- Route near-neutral colour-picker white to AquaSky's dedicated Pure White
  emitter, accounting for Home Assistant frontend RGB quantization.
- Turn the fixture off when every exact physical-channel slider reaches zero.

---

## [0.0.13] — 2026-09-05 — Hotfix

### Fixed

- Added a Connection mode diagnostic that reports `Persistent` or the exact
  idle timeout. Signal strength and Last seen remain registered but are
  disabled while persistent mode makes advertisement-derived values misleading;
  selecting a finite timeout restores integration-disabled entities without
  overriding user-disabled entities or replacing their history.
- Match the FluvalConnect APK's Bluetooth scan boundary by requiring a
  catalogued light product ID for automatic discovery. Device names and shared
  service UUIDs no longer allow pumps, feeders, gateways, or unrelated BLE
  devices to be offered as Fluval lights; manual setup remains available.
- Keep the single five-channel Plant 3.0 light entity renderable on Home
  Assistant 2026.9 by using the required typed empty feature flag when the
  integration exposes an empty effect list.
- Restore config-entry schema version 2 and migrate version 1 entries so
  installations that previously ran a version 2 build are not rejected as a
  downgrade by Home Assistant.

### Changed
- Classified invalid action input and targeting as translated Home Assistant
  validation errors while keeping Bluetooth and fixture failures as translated
  operational errors.
- Separated concise, user-facing GitHub release notes from the detailed
  changelog. Release tags now require a reviewed, versioned notes file instead
  of publishing an entire changelog section automatically.
- Added a Home Assistant device picker to every Fluval action while retaining
  the historical config-entry and MAC selectors for existing automations and
  bundled cards. Target-free calls now fail when more than one light exists
  instead of controlling whichever fixture was loaded first.
- Replaced controller-protocol codes in action names and descriptions with
  fixture-focused language and detected-model capability wording.

### Fixed
- Serialized complete per-fixture command transactions so concurrent entity or
  action calls cannot interleave the ordered packets for effects, channels,
  schedules, previews, presets, clock synchronization, or state refresh.
- Stopped software and fixture-native schedule previews before normal light or
  Mode controls, preventing a preview from issuing channel or mode packets over
  a newer user command.

---

## [0.0.12] — 2026-09-04

### Fixed
- Moved entity update subscriptions into Home Assistant's add/remove lifecycle
  and made failed light, mode, daylight-saving, identify, and clock actions
  raise one translated command error instead of silently returning or only
  writing a log message.
- Made APK product identity authoritative for channel count, channel labels,
  spectrum profile, and native-effect catalogue. Fixtures without a decoded
  product ID no longer acquire capabilities from editable Bluetooth names;
  explicit fixture profiles and decoded live controller data remain supported
  fallbacks.
- Replaced hand-authored Plant and Marine colour guesses and generic AquaSky
  RGBW conversion with product-specific CIE colour transforms derived from the
  exact spectral power curves bundled in FluvalConnect. Product 328 now uses
  the APK-selected `532_old_new.txt` profile, and chromatic RGB requests keep
  the dedicated AquaSky white emitter off.
- Limited the locally commanded colour cache to the controller's immediate
  stale-status grace period so a later app, schedule, or fixture change can no
  longer leave Home Assistant displaying the previous colour.
- Kept AquaSky behind one standard Home Assistant RGB picker: achromatic white
  now drives the APK-defined Pure White channel, while chromatic colour-wheel
  and favourite-colour commands drive only physical RGB instead of letting
  generic RGBW conversion wash them out with white.
- Restored the last commanded color as Home Assistant's display value instead
  of letting an immediate stale classic status notification move the picker
  away from the color already rendered by the fixture.
- Removed a duplicate XOR checksum from short classic BLE writes. The classic
  command builders already produce complete APK frames, so power, mode, clock,
  read, identify, and effect commands are once again encoded exactly once
  before being written to `00001001`.
- Restored the APK's 15-byte classic framing, per-chunk random-key encoder,
  parse-driven notification reassembly, 200 ms clock/read pacing, and
  power-before-colour command order.
- Made the connection-options schema serializable by current Home Assistant
  releases while retaining `0` for persistent BLE and `30`–`600` seconds for
  finite idle disconnects.
- Simplified Bluetooth diagnostics to one friendly-name-only Source entity,
  restored the existing Signal strength name, and retired the redundant
  advertisement-source entity. Signal strength now follows the scanner that
  established the active GATT route instead of being overwritten by a weaker
  advertisement from another scanner; it is disabled by default for new
  installations because persistent GATT sessions do not provide live RSSI.
- Hardened Home Assistant setup and Bluetooth discovery against malformed
  advertisements, and removed the empty address suffix from the fallback name
  shown when discovery details are unavailable.
- Clarified that the existing RSSI sensor measures the latest advertisement,
  preserved its entity identity and history, and attached the advertisement's
  scanner source instead of implying it represents the active GATT route.
- Removed the duplicate schedule-mode select from every light model. The APK
  exposes Manual, Automatic, and Professional through one fixture mode control;
  native schedule editors configure that same mode instead of creating another
  device dropdown. Existing stale schedule-mode entities are removed during
  config-entry setup.

### Added
- Added an active Bluetooth Source diagnostic. The GATT route is snapshotted
  only after a connection succeeds, using Home Assistant's confirmed connected
  scanner when available. Downloadable diagnostics retain both the active route
  and the latest advertisement details.
- Added classic fixture-resident P1-P4 recall and save actions using the APK's
  `6804` channel write and `6806` zero-based save-slot command.
- Added product-aware wavelength previews backed by FluvalConnect's six current
  and legacy AquaSky, Plant, and Reef spectrum datasets. Five-channel previews
  now use the APK's real fifth curve instead of a synthetic approximation.
- Added APK-backed product-ID detection for Fluval advertisements. Classic
  fixtures now reconstruct the split ASCII product ID correctly (rather than
  mistaking the following firmware bytes for it), use the exact APK model name,
  and select the APK channel count when the lamp profile is Auto. Product
  identity is persisted for existing entries and now selects the APK's 0-, 4-,
  or 11-effect catalogue. Strict product-aware discovery covers the APK's
  classic ASCII prefixes and current binary FFF0 advertisements without
  accepting generic mesh devices.
- Added locally reported fixture firmware versions to standard Home Assistant
  device information for AquaSky 3.0/FACEBD and Plant Pro/MESH controllers.
- Added a FACEBD-only Daylight saving time configuration switch backed by
  FluvalConnect CBOR key 99. The entity follows fixture readback and never
  guesses or silently changes the controller's DST preference.
- Added APK-native preview controls for fixture-stored Auto and Professional
  schedules across classic (`680B`/`680C`), AquaSky 3.0/FACEBD (CBOR key 119),
  and Plant Pro/MESH (D1 CBOR key 51) controllers.
- Added a fixture-native Auto schedule editor to the dashboard card, including
  sunrise, sunset, optional sleep, ramp durations, and fixture-specific day and
  night channel levels. Loading Auto data remains an explicit action and does
  not overwrite the separate Professional editor.
- Added an optional timed-effects dashboard card that edits, validates, uploads,
  clears, and explicitly loads fixture-native effect windows while preserving a
  complete Home Assistant copy when classic readback is partial.
- Added APK-native timed weather-effect schedules for supported classic and
  AquaSky 3.0/FACEBD controllers, extending the existing Plant Pro action.
- Added the 11 APK-native weather effects to positively identified AquaSky
  3.0/FACEBD controllers through Home Assistant's standard light effect control.
- Added standard Home Assistant config-entry and device diagnostics downloads
  with recursive redaction and non-disruptive runtime snapshots.
- Added transport-neutral fixture-native Auto and Professional schedule support
  for classic, AquaSky 3.0/FACEBD, and Plant Pro/4.0 controllers using the
  FluvalConnect protocol layouts.
- Added explicit fixture schedule refresh/readback to the dashboard card. Native
  Professional curves are imported only when **Load from fixture** is selected,
  and the card identifies local, uploaded, and fixture-confirmed data.
- Added an optional persistent BLE connection mode (`0`-second active window)
  with immediate serialized recovery after unexpected disconnects.
- Added Plant Pro / Plant 4.0 core BLE support using its native unencrypted SPP
  transport for discovery, power, mode, five-channel colour, and live state.
- Added Plant Pro RTC synchronization using the FluvalConnect mesh clock
  command so fixture-owned schedules follow Home Assistant's local time.
- Added four Plant Pro native effects through Home Assistant's standard light
  effect control, based on commands recovered from the FluvalConnect APK.
- Added Plant Pro fixture-owned Auto and Pro schedules, plus seven timed
  native-effect windows, with validated Home Assistant actions and diagnostics
  readback.

### Changed
- Replaced the custom config-entry options listener with Home Assistant's
  `OptionsFlowWithReload`, so an options save performs one framework-managed
  reload without duplicate listener-driven reloads. Home Assistant versions
  before 2025.8 retain the compatible listener path.
- Corrected classic and Plant Pro clock synchronization to encode weekdays as
  Monday `1` through Sunday `7`, matching FluvalConnect's `TimeUtil.getWeeks`.
- Corrected classic `6804` channel writes to encode each scaled 16-bit level
  high-byte first, matching FluvalConnect's actual hexadecimal word output.
- Aligned classic state readback with FluvalConnect's exact `6805` response
  framing, mode-specific lengths, XOR validation, power flag, channel layout,
  and manual weather-effect state.
- Preserved all four fixture-resident classic manual preset arrays from the
  APK-defined `6805` manual-state payload instead of discarding that state.
- Aligned BLE session initialization with FluvalConnect's fixture-clock, state-read,
  and FACEBD timezone sequence so native schedules do not briefly start from a
  stale controller clock after reconnecting.
- Aligned one-channel FACEBD and Plant Pro/SPP manual adjustments with the
  FluvalConnect APK's single-zone commands. Multi-channel and classic writes
  retain their existing all-zone packets.
- Corrected the APK four-effect catalogue to Crescent moon, Partly cloudy,
  Lightning, and Sun and lightning with wire IDs 4, 3, 1, and 2. The classic
  11-effect catalogue remains unchanged.
- Corrected five-channel FACEBD Auto schedules to retain the APK-provided fifth
  day and night level. Four-channel AquaSky schedule packets remain unchanged.
- Corrected five-channel FACEBD manual control and readback to include the APK's
  key 114 fifth channel. Four-channel AquaSky packets remain unchanged.
- Corrected APK-identified Marine and Reef fixtures to use Home Assistant's RGB
  light mode with a dedicated Pink/Cyan/Blue/Purple/Cold White translation,
  rather than treating their first four channels as AquaSky RGBW. A matching
  Marine/Reef manual lamp-profile override is also available.
- Normalized saved and fixture-native schedule payloads to positional
  `channel_1` through `channel_5` fields, with product-specific labels supplied
  from the APK-backed fixture profile. Existing RGB-style and Plant-specific
  field names remain accepted as compatibility aliases.
- Reduced classic encrypted BLE command pacing from 750 ms to the
  FluvalConnect APK's 200 ms affair-queue interval. FACEBD and Plant Pro/SPP
  retain their existing timing.
- Corrected fixture-native Professional schedule validation to match the
  FluvalConnect APK: 4–10 points for classic/OLD controllers and 4–12 for
  AquaSky 3.0/FACEBD and Plant Pro/MESH controllers.
- Replaced the active-session Connection binary sensor with Reachable, based on
  recent advertisements, successful connections, and successful commands. RSSI
  is now a measurement sensor with its advertisement timestamp exposed.
- Retired the duplicate LED switch now that the native light entity provides
  power control, and removed stale switch registry entries during config-entry
  setup.
- Replaced the recorder-backed diagnostics sensor and command-sending diagnostic
  buttons with Home Assistant's standard downloadable report. Collecting a
  report does not scan, connect, disconnect, refresh state, or send BLE commands.
- Removed stale registry entries for the retired Diagnostics, Refresh diagnostics,
  and Test LED channels entities during config-entry setup.
- Replaced the Home Assistant minute-by-minute schedule executor with fixture-native
  scheduling. Existing Auto curves are migrated once when they fit the detected
  controller's APK-defined point limits; other saved curves remain available in
  Manual mode for editing.
- BLE reconnects now replace stale clients, use one bounded connector retry
  cycle, and cannot race an in-flight command or integration unload.

### Fixed
- Restored device command-error reporting so failed light, preview, and schedule
  actions raise the underlying BLE error instead of silently succeeding or
  raising an unrelated `AttributeError`.
- Restored safe cleanup for legacy duplicate device rows and MAC addresses that
  older releases incorrectly displayed as serial numbers.
- Aligned effect-off state and active-effect colour attributes with Home
  Assistant's current light-entity contract.
- Stopped both software and fixture-native schedule previews during config-entry
  unload, leaving no entry-owned preview task running after reload.
- Made APK-decoded product capabilities authoritative over manual fallback
  profiles and removed transport-only effect catalogue guesses.

### Documentation
- Added a one-click HACS repository button and Plant Pro native schedule usage.

### Credits
- Plant Pro schedule protocol research and hardware validation by
  [@cryystyy](https://github.com/cryystyy/fluval-plant-pro-4-homeassistant).

---

## [0.0.11] — 2026-08-31

### Added
- APK-native weather effects for positively identified classic Fluval BLE
  controllers, exposed through Home Assistant's standard light effect control (#35).

### Changed
- Tightened Fluval BLE icon and logo to a flat bar-and-wave mark (#36).

---

## [0.0.10] — 2026-08-30

### Added
- Native Home Assistant RGBW control for AquaSky fixtures and RGB spectrum
  translation for Plant/Marine fixtures (#32).

### Changed
- Replaced the individual channel number entities with the standard light
  entity's colour and brightness controls. Existing channel entities are
  removed from the entity registry during config-entry setup (#32).

---

## [0.0.9] — 2026-08-30

### Fixed
- Require Fluval manufacturer data for classic discovery (#27).
- Restore lowercase BLE characteristic UUIDs for ESPHome 2026.x / esp-idf 5.x
  Bluetooth proxies and keep mixed-case MAC identifiers stable (#29).
- Treat manufacturer ID 12592 as Fluval vendor evidence for discovery, not
  FACEBD protocol evidence, so classic AquaSky 2.0 stays four-channel before
  GATT (#31).

---

## [0.0.8] — 2026-08-30

### Added
- **Sync clock** button and automatic RTC sync on BLE connect (fixes #8, #25).
- AquaSky 3.0/FACEBD discovery, diagnostics, and write support (#22).
- Lovelace schedule, spectrum bar, and wavelength preview cards (#15).
- HA-managed schedule storage, auto mode, and physical preview services.
- ESP32 boards running ESPHome Bluetooth Proxy as a supported connection path.
- A Test LED Channels button that verifies power and each physical channel,
  records the results in Diagnostics, and restores the previous light state.
- Lamp profile option (`auto` / `plant` / `aquasky` / `aquasky3`) with tighter
  model detection and packet-based channel-count hints (#24, fixes #17).

### Changed
- Renamed channel 5 to Violet.
- Skip unchanged channel writes and throttle physical preview writes.
- Resolve every BLE connection through Home Assistant so it can automatically
  select the best available local adapter or ESPHome proxy.
- Keep schedule execution in Home Assistant's background scheduler so it does
  not depend on an open dashboard.

### Fixed
- FACEBD commands now use the hardware-verified command characteristic and
  confirm the requested state through the response characteristic.
- Retry and report unverified AquaSky writes instead of treating an accepted
  BLE write as proof that the fixture changed.
- Schedule preview stop/restore, live slider dragging, physical playback, and
  unavailable control behavior during BLE reconnects.
- Options Configure flow returning HTTP 500 (#18, fixes #16).
- Rediscovery of already-configured lamps caused by mixed-case unique IDs (#26).
- Old BLE AquaSky writes now prefer write-without-response and scale channels
  correctly (#20, related to #6).

### Security
- Harden schedule inputs and pin GitHub Actions to SHAs (#23).

### Notes
- AquaSky 3.0 control and state verification were validated on physical
  hardware through an ESPHome Bluetooth proxy.
- For issues with other Fluval lights, please open a GitHub issue with the
  model, Home Assistant version, diagnostics output, and relevant logs.

---

## [0.0.6] — 2026-06-08

### Added
- **`docs/bug-triage.md`** — internal triage document for the two
  currently-open bugs (#6 Aquasky 2.0 no response, #8 schedule drift
  after power cut), with what we know, what we need from reporters,
  and the workarounds to use in the meantime.
- **`CONTRIBUTING.md`** — contributor guidance (dev branch workflow,
  test expectations, local linting, release process).
- **`AGENTS.md`** — guidance for AI coding agents working in this repo
  (test commands, branch rules, what _not_ to change).
- **`.pre-commit-config.yaml`** — `ruff format` + `ruff check` run on
  every commit.
- **`mypy` in CI** — soft, non-gating static type-checking job.
  Reports existing type errors in the job log so progress is visible
  as the integration gains type hints.
- **`pytest-cov` in CI** — coverage report uploaded to Codecov when
  the `CODECOV_TOKEN` secret is configured. The job degrades
  gracefully without it.
- **`pyproject.toml` config** — `[tool.mypy]` and `[tool.coverage.*]`
  sections, with a 33% coverage floor.

---

## [0.0.5] — 2026-06-06

### Added
- **Light entity** — a master dimmer (`light.fluval_xxxx_light`) that turns the fixture
  on/off and sets overall brightness, scaling all channels together while preserving
  their relative ratios. Works with HA light cards, voice assistants, and light
  automations. The per-channel number sliders remain for fine control.

### Fixed
- **BLE client stays reusable after idle** — previously the client called
  `_safe_disconnect()` when the active window expired, leaving the device unavailable
  on some HA Bluetooth proxy setups until the config entry was reloaded. The client
  now stays alive; a subsequent command wakes and reconnects it automatically.
- **Ping restart guard** — `ping()` now returns immediately if the client has been
  stopped, preventing an accidental restart after the integration is unloaded.
- **Entity sync after channel change** — `updates_component` handlers (which push
  state to HA) now fire on every channel change, not only when switching modes.
  Previously, sliders in manual mode wouldn't update each other or the new light entity.

### Changed
- **Protocol constants** — command bytes (`CMD_HEADER`, `CMD_MODE`, `CMD_SWITCH`,
  `CMD_BRIGHTNESS`, `CMD_STATUS`) are now named constants in `core/__init__.py`
  instead of inline magic numbers, making the BLE command set self-documenting.

---

## [0.0.4] — 2026-03-05

### Fixed
- **Entity availability on disconnect** — switch, channel sliders and mode selector now
  correctly become _unavailable_ when the Fluval light goes offline (previously they
  stayed shown as available with stale values, misleading users into thinking commands
  were being sent).

### Added
- **Options flow** — after setup, open _Settings → Devices & Services → Fluval Aquarium
  LED → Configure_ to tune the keep-alive interval (5–60 s, default 10 s) and the
  active-connection window (30–600 s, default 120 s) without removing and re-adding
  the integration.
- **Entity icons** — switch shows `mdi:led-strip-variant`, channel sliders show
  `mdi:brightness-6`, and the mode selector shows `mdi:tune`.
- **Brightness sliders** — channel number entities now render as sliders in the HA UI
  instead of plain text input boxes (`NumberMode.SLIDER`).
- **Better device titles** — when a light is found via Bluetooth auto-discovery the
  entry title now uses the BLE advertised name (e.g. "Fluval Plant 3.0") instead of
  the raw MAC address.
- **Model detection** — device card in HA shows "Aquasky 2.0" or "Aquarium LED 3.0"
  based on the channel count detected from the first state packet.
- **`loggers` in manifest.json** — users can now enable debug-level logging for the
  integration via HA's _Logger_ UI (`Settings → System → Logs → Set custom logger`
  and choose `custom_components.fluvalble`).
- **`PARALLEL_UPDATES = 0`** — declared on all entity platforms (correct for
  push-based `local_push` integrations).
- **`domains` in hacs.json** — HACS now correctly associates the integration with
  its domain.
- **CI/CD** — GitHub Actions workflows for automated linting, testing, and release
  asset publishing.

---

## [0.0.3] — 2025-12-01

### Added
- Bluetooth auto-discovery — Home Assistant prompts to add the light when it is seen
  via BLE advertisement (no manual MAC entry required).
- Entity translation strings — proper names and state labels for all entities.
- Keep-alive reconnect loop — connection is automatically re-established after drops.
- BLE packet reassembly — correctly handles split Fluval notifications.

### Fixed
- Short-packet crash on malformed BLE notifications.
- `channel_5` entity incorrectly shown for 4-channel Aquasky 2.0 lamps.

---

## [0.0.2] — 2025-10-15

### Added
- Manual Bluetooth MAC address entry in the config flow.
- Discovered-device picker — lists nearby Fluval lights filtered by service UUID.
- Mode select entity (manual / automatic / professional).
- Binary sensor for BLE connection status (diagnostic category).

### Fixed
- Smart mode switching — channel brightness commands now automatically switch the
  lamp to manual mode first so changes take effect immediately.

---

## [0.0.1] — 2025-09-01

### Added
- Initial release.
- BLE client using `bleak` and `bleak-retry-connector`.
- Switch entity for LED on/off.
- Number entities for up to 5 brightness channels.
- AES-style packet encryption matching the Fluval/Planted Tank BLE protocol.
