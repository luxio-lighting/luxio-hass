<div align="center">
  <img src="docs/images/luxio-logo.png" alt="Luxio logo" width="80" />
  <h1>Luxio for Home Assistant</h1>
</div>

A custom integration for [Luxio](https://luxio.lighting) LED controllers. Connects directly over your local network using the same protobuf WebSocket API as the Luxio Homey app. No account or cloud connection is required.

Requires Home Assistant **2026.2 or newer** and a Luxio controller connected to the same reachable network.

The integration includes the Luxio logo for Home Assistant's integration screens (Home Assistant 2026.3 or newer).

## Installation

### Home Assistant Marketplace

Luxio is available in the Home Assistant Marketplace, included with Home Assistant **2026.11 or newer**.

**[Add to Home Assistant »](https://my.home-assistant.io/redirect/hacs_repository/?owner=luxio-lighting&repository=luxio-hass&category=integration)**

1. Follow the link above, or open **Settings → Marketplace** and search for **Luxio**.
2. Open Luxio and select **Install**, then confirm the version in the dialog.
3. Restart Home Assistant if prompted, then [add your controller](#add-your-controller).

Future updates appear under **Settings → Updates**. Restart Home Assistant after updating Luxio.

### HACS on older Home Assistant versions

On Home Assistant **2026.2–2026.10**, install [HACS](https://www.hacs.dev/docs/use/) first. The **Add to Home Assistant** link above opens Luxio in HACS on these versions.

1. Open **HACS** and search for **Luxio**.
2. Open Luxio and select **Download**.
3. Restart Home Assistant, then [add your controller](#add-your-controller).

Luxio is listed in the catalog, so you do not need to add a custom repository. For future updates, update Luxio through HACS and restart Home Assistant.

### Manual installation

1. Copy `custom_components/luxio` into your Home Assistant configuration directory, so it contains `custom_components/luxio/manifest.json`.
2. Restart Home Assistant.
3. Add your controller as described below.

### Add your controller

Open **Settings → Devices & services** and configure the discovered Luxio controller. Alternatively, choose **Add integration → Luxio**, then enter its IP address or hostname and port (normally `80`).

Each controller becomes one light entity. Discovery uses `_luxio._tcp.local.` and updates the address of existing devices when DHCP changes it. Manual setup works across routed networks when mDNS discovery is unavailable. Use the integration's **Reconfigure** option to change a manually configured address.

Discovery requires the `build` mDNS TXT field, matching the Homey app. Older Luxio devices without this field are ignored.

## Controls

- On/off and brightness, with independent power and brightness state.
- RGB for RGB strips; RGBW for WS2814/SK6812; RGBWW and color temperature for WS2805.
- All 58 bundled Luxio color, gradient, and animation presets in the light's **Effect** selector.
- Saved colors, gradients, and animations from the controller, including paginated libraries.
- Immediate state updates when another Luxio app changes the controller, automatic reconnection, and unavailable status while disconnected.

The WS2805 temperature range is a nominal **2700–6500 K**, mixed across its warm and cool channels; actual color temperature depends on the attached strip. RGBW strips expose their white channel directly. Home Assistant's RGBWW order is red, green, blue, **cool white, warm white**.

Selecting a color, gradient, or animation turns the strip on. Brightness and ordinary power changes preserve the active effect. Select the `None` effect to return to the controller's last solid color. Transitions are not supported.

Library items appear as `Saved animation: Rainbow [item-id]`, for example. Library lists refresh on connection and through the `luxio.refresh_library` action. The controller does not push library-list changes.

## Automation actions

Use normal `light.turn_on` / `light.turn_off` actions for light controls and named effects:

```yaml
action: light.turn_on
target:
  entity_id: light.luxio
data:
  brightness_pct: 50
  effect: "Color: Ruby"
```

Set a live gradient with two to eight six-digit RGB hex colors:

```yaml
action: luxio.set_gradient
target:
  entity_id: light.luxio
data:
  colors: ["#ff0000", "#00ff00", "#0000ff"]
```

Apply a bundled preset by its stable ID. Available IDs and kinds are in [presets.json](custom_components/luxio/presets.json):

```yaml
action: luxio.set_preset
target:
  entity_id: light.luxio
data:
  kind: color
  preset_id: ruby
```

Run a saved library item by its ID, shown in brackets in the effect list:

```yaml
action: luxio.set_saved_item
target:
  entity_id: light.luxio
data:
  kind: animation
  item_id: "your-saved-animation-id"
```

Both actions accept `color`, `gradient`, or `animation` as `kind`. Presets and live gradients do not create library files on the controller.

```yaml
action: luxio.refresh_library
target:
  entity_id: light.luxio
```

Replace `light.luxio` with your light's entity ID. Actions also accept multiple Luxio light targets.

## Development

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Tests use Home Assistant and a real loopback WebSocket server that speaks the Luxio protobuf protocol. They cover discovery, reconfiguration, control mapping, library pagination, malformed replies, request cancellation/timeouts, reconnection, and integration loading/unloading. They do not control physical lights.

Verified with Home Assistant 2026.2.3 on Python 3.13 / protobuf 6 and 2026.10.4 on Python 3.14 / protobuf 7. CI tests both combinations. The integration accepts compatible protobuf 6 and 7 runtimes to avoid downgrading Home Assistant's installed library.

The protocol schema is copied from `luxio-firmware/shared/protocol/luxio.proto`; presets are copied from `luxio-homey/drivers/luxio/presets.ts`. With those repositories next to this one, regenerate the bundled assets using:

```sh
.venv/bin/python tools/sync_assets.py
```

Use `--check` to verify they are in sync without modifying files. The generated Python protobuf module is included, so installing this integration does not require a compiler or the sibling repositories.

The integration follows Home Assistant's [config flow](https://developers.home-assistant.io/docs/config_entries_config_flow_handler/), [light entity](https://developers.home-assistant.io/docs/core/entity/light/), and [push update](https://developers.home-assistant.io/docs/integration_fetching_data/) APIs.

## License

[MIT](LICENSE).
