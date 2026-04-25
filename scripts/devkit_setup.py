"""
BLE WiFi Configuration Client for Windows
Connects to Raspberry Pi BLE server and manages WiFi configuration
Uses notifications for individual network transfer with status updates
Updated to match server protocol: heartbeat characteristic, initiated status,
dynamic device name (openhome_<mac>), and updated API key state fields.
"""

import asyncio
import json
from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError
import sys
from datetime import datetime

# Service and Characteristic UUIDs (must match server)
GATT_SERVICE_UUID    = '12345678-1234-5678-1234-56789abcdef0'
WIFI_SCAN_CHAR_UUID  = '12345678-1234-5678-1234-56789abcdef1'
WIFI_CONNECT_CHAR_UUID = '12345678-1234-5678-1234-56789abcdef2'
WIFI_STATUS_CHAR_UUID  = '12345678-1234-5678-1234-56789abcdef3'
API_KEY_CHAR_UUID    = '12345678-1234-5678-1234-56789abcdef4'
HEARTBEAT_UUID       = '12345678-1234-5678-1234-56789abcdef5'

# Device name prefix — server advertises as "openhome_<last6mac>"
DEVICE_NAME_PREFIX = 'openhome'
SCAN_TIMEOUT       = 15.0
CONNECTION_TIMEOUT = 20.0


class BLEWiFiClient:
    """BLE Client for WiFi Configuration"""

    def __init__(self):
        self.client = None
        self.device_address = None
        self.wifi_networks = []
        self.status_updates = []
        self.connected = False

        # WiFi scan state
        self.scan_status = None
        self.scan_complete_event = None
        self.scan_total_networks = 0
        self.networks_received = 0

        # API key state
        self.api_key_state = None          # verifying | success | invalid | error
        self.api_key_complete_event = None

        # Heartbeat
        self._heartbeat_task = None

    # ------------------------------------------------------------------
    # Device discovery
    # ------------------------------------------------------------------

    async def scan_for_device(self, timeout=SCAN_TIMEOUT):
        """Scan for the Raspberry Pi BLE device (matches openhome* prefix)."""
        print(f"\nScanning for BLE devices (prefix='{DEVICE_NAME_PREFIX}')...")
        print(f"Timeout: {timeout} seconds")
        print("-" * 80)

        try:
            devices_found = {}

            def detection_callback(device, advertisement_data):
                if device.address not in devices_found:
                    devices_found[device.address] = (device, advertisement_data)
                    name = advertisement_data.local_name or device.name or "Unknown"
                    rssi = advertisement_data.rssi
                    print(f"Found: {name:<35} ({device.address}) RSSI: {rssi} dBm")
                    if DEVICE_NAME_PREFIX.lower() in name.lower():
                        print(f"  ★ MATCH FOUND! ★")

            scanner = BleakScanner(detection_callback=detection_callback)
            await scanner.start()
            await asyncio.sleep(timeout)
            await scanner.stop()

            print("-" * 80)
            print(f"Scan complete. Found {len(devices_found)} device(s)")

            target_device = None
            target_adv_data = None

            for address, (device, adv_data) in devices_found.items():
                name = adv_data.local_name or device.name or ""
                if DEVICE_NAME_PREFIX.lower() in name.lower():
                    target_device = device
                    target_adv_data = adv_data
                    break

            if target_device:
                self.device_address = target_device.address
                name = target_adv_data.local_name or target_device.name
                print(f"\n✓ Target device found!")
                print(f"  Name   : {name}")
                print(f"  Address: {self.device_address}")
                print(f"  RSSI   : {target_adv_data.rssi} dBm")
                if target_adv_data.service_uuids:
                    print(f"  Services: {target_adv_data.service_uuids}")
                return True
            else:
                print(f"\n✗ No '{DEVICE_NAME_PREFIX}*' device found")
                print("\nTroubleshooting:")
                print("  1. Verify Raspberry Pi BLE server is running")
                print("  2. Run on Pi: sudo hciconfig hci0 up")
                print("  3. Run on Pi: sudo systemctl restart bluetooth")
                if devices_found:
                    print("\nDevices found (debug):")
                    for addr, (dev, adv) in list(devices_found.items())[:5]:
                        print(f"  - {adv.local_name or dev.name or 'Unknown'} ({addr})")
                return False

        except Exception as e:
            print(f"✗ Scan error: {e}")
            return False

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    async def connect(self):
        """Connect to the BLE device and subscribe to heartbeat."""
        if not self.device_address:
            print("Error: No device address. Run scan_for_device() first.")
            return False

        try:
            print(f"\nConnecting to {self.device_address}...")
            self.client = BleakClient(self.device_address, timeout=CONNECTION_TIMEOUT)
            await self.client.connect()
            self.connected = True
            print("✓ Connected successfully!")
            print(f"MTU Size: {self.client.mtu_size} bytes")

            await self.discover_services()
            await self._subscribe_heartbeat()
            return True

        except BleakError as e:
            print(f"✗ Connection failed: {e}")
            return False
        except Exception as e:
            print(f"✗ Unexpected error: {e}")
            return False

    async def disconnect(self):
        """Disconnect cleanly, cancelling background tasks."""
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None

        if self.client and self.connected:
            try:
                await self.client.disconnect()
                self.connected = False
                print("\n✓ Disconnected from device")
            except Exception as e:
                print(f"Error during disconnect: {e}")

    # ------------------------------------------------------------------
    # Heartbeat (new in latest server)
    # ------------------------------------------------------------------

    async def _subscribe_heartbeat(self):
        """Subscribe to heartbeat notifications to keep the iOS/BLE link alive."""
        try:
            await self.client.start_notify(HEARTBEAT_UUID, self._heartbeat_handler)
            print("✓ Heartbeat notifications subscribed")
        except Exception as e:
            # Non-fatal — some platforms may not need this
            print(f"⚠ Could not subscribe to heartbeat: {e}")

    def _heartbeat_handler(self, sender, data):
        """Silently consume heartbeat notifications."""
        try:
            hb = json.loads(data.decode('utf-8'))
            # Uncomment for debugging:
            # print(f"  ♥ heartbeat ts={hb.get('ts')}")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Service discovery
    # ------------------------------------------------------------------

    async def discover_services(self):
        """Discover and display GATT services/characteristics."""
        print("\nDiscovering services...")
        print("-" * 80)

        CHAR_LABELS = {
            WIFI_SCAN_CHAR_UUID.lower():    "WiFi Scan",
            WIFI_CONNECT_CHAR_UUID.lower(): "WiFi Connect",
            WIFI_STATUS_CHAR_UUID.lower():  "WiFi Status",
            API_KEY_CHAR_UUID.lower():      "API Key",
            HEARTBEAT_UUID.lower():         "Heartbeat",
        }

        found_our_service = False
        for service in self.client.services:
            print(f"\nService: {service.uuid}  ({service.description})")
            if service.uuid.lower() == GATT_SERVICE_UUID.lower():
                found_our_service = True
                print("  ★ WiFi Config Service ★")
            for char in service.characteristics:
                label = CHAR_LABELS.get(char.uuid.lower(), "")
                arrow = f"  → {label}" if label else ""
                print(f"  Characteristic: {char.uuid}  [{', '.join(char.properties)}]{arrow}")

        print("-" * 80)
        if not found_our_service:
            print("⚠ Warning: WiFi service not found! Check server is running.")

    # ------------------------------------------------------------------
    # WiFi scan
    # ------------------------------------------------------------------

    def _wifi_scan_notification_handler(self, sender, data):
        """Handle WiFi scan notifications.

        Server sends these status values in order:
          initiated  → scan triggered (may arrive multiple times)
          scanning   → iwlist scan in progress
          network    → one entry per discovered network
          complete   → all networks delivered
          error      → scan failed
        """
        try:
            notification = json.loads(data.decode('utf-8'))
            status = notification.get('status')

            if status == 'initiated':
                # Server sends this burst at the start; reset state on first receipt.
                if self.scan_status != 'initiated':
                    print("\n  ⏳ Scan initiated on device...")
                    self.scan_status = 'initiated'
                    self.wifi_networks.clear()
                    self.networks_received = 0
                    self.scan_total_networks = 0

            elif status == 'scanning':
                message = notification.get('message', 'Scanning...')
                print(f"\n  🔍 {message}")
                self.scan_status = 'scanning'
                # Re-clear in case initiated was missed
                self.wifi_networks.clear()
                self.networks_received = 0
                self.scan_total_networks = 0

            elif status == 'network':
                index   = notification.get('index', 0)
                total   = notification.get('total', 0)
                network = notification.get('network', {})
                self.wifi_networks.append(network)
                self.networks_received = index
                self.scan_total_networks = total
                ssid     = network.get('ssid', 'N/A')
                signal   = network.get('signal', 0)
                progress = (index / total * 100) if total > 0 else 0
                print(f"  📶 {index}/{total} ({progress:.0f}%): {ssid} — {signal}%")

            elif status == 'complete':
                total = notification.get('total_networks', 0)
                print(f"\n  ✓ Scan complete — {total} network(s) found")
                print(f"  ✓ Client received {len(self.wifi_networks)} network(s)")
                self.scan_status = 'complete'
                if self.scan_complete_event:
                    self.scan_complete_event.set()

            elif status == 'error':
                message = notification.get('message', 'Unknown error')
                print(f"\n  ✗ Scan error: {message}")
                self.scan_status = 'error'
                if self.scan_complete_event:
                    self.scan_complete_event.set()

            else:
                print(f"  ⚠ Unknown scan status: {status}")

        except json.JSONDecodeError as e:
            print(f"  ✗ JSON parse error: {e} — raw: {data[:80]}")
        except Exception as e:
            print(f"  ✗ Scan notification error: {e}")
            import traceback; traceback.print_exc()

    async def request_wifi_scan(self, timeout=45):
        """Trigger a WiFi scan; collect results via notifications."""
        if not self.connected:
            print("Error: Not connected to device")
            return None

        try:
            print("\nRequesting WiFi scan from device...")
            print("=" * 80)

            self.wifi_networks.clear()
            self.scan_status = None
            self.networks_received = 0
            self.scan_total_networks = 0
            self.scan_complete_event = asyncio.Event()

            print("Enabling WiFi scan notifications...")
            await self.client.start_notify(WIFI_SCAN_CHAR_UUID, self._wifi_scan_notification_handler)
            print("✓ Notifications enabled")

            await asyncio.sleep(0.2)

            print("Triggering scan...")
            await self.client.write_gatt_char(WIFI_SCAN_CHAR_UUID, b'\x01')
            print(f"✓ Scan request sent — waiting up to {timeout}s...")
            print("-" * 80)

            try:
                await asyncio.wait_for(self.scan_complete_event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                print(f"\n⚠ Timeout — received {len(self.wifi_networks)} network(s) before timeout")

            print("=" * 80)
            return self.wifi_networks if self.wifi_networks else None

        except BleakError as e:
            print(f"✗ BLE error: {e}")
            return None
        except Exception as e:
            print(f"✗ Unexpected error: {e}")
            import traceback; traceback.print_exc()
            return None
        finally:
            try:
                await self.client.stop_notify(WIFI_SCAN_CHAR_UUID)
            except Exception:
                pass

    def display_networks(self):
        """Pretty-print discovered WiFi networks."""
        if not self.wifi_networks:
            print("\nNo WiFi networks available")
            return

        print("\n" + "=" * 100)
        print("Available WiFi Networks")
        print("=" * 100)
        print(f"{'#':<4} {'SSID':<32} {'Signal':<22} {'Security':<20} {'BSSID':<18}")
        print("-" * 100)

        for idx, net in enumerate(self.wifi_networks, 1):
            ssid     = (net.get('ssid') or 'N/A')[:31]
            signal   = net.get('signal', 0)
            security = (net.get('security') or 'Unknown')[:19]
            bssid    = net.get('bssid', 'N/A')
            bars     = '█' * (signal // 10) + '░' * (10 - signal // 10)
            print(f"{idx:<4} {ssid:<32} {signal:>3}% {bars}  {security:<20} {bssid:<18}")

        print("=" * 100)

    # ------------------------------------------------------------------
    # WiFi connection
    # ------------------------------------------------------------------

    async def connect_to_wifi(self, ssid, password=None):
        """Send WiFi credentials to the device and monitor status."""
        if not self.connected:
            print("Error: Not connected to device")
            return False

        try:
            print(f"\nSending connection request for: {ssid}")
            payload = {'ssid': ssid, 'password': password or ''}
            data = json.dumps(payload).encode('utf-8')
            await self.client.write_gatt_char(WIFI_CONNECT_CHAR_UUID, data)
            print(f"✓ Credentials sent ({len(data)} bytes)")
            await self.monitor_status(duration=35)
            return True

        except BleakError as e:
            print(f"✗ BLE error: {e}")
            return False
        except Exception as e:
            print(f"✗ Unexpected error: {e}")
            return False

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    async def read_status(self):
        """Read current WiFi connection status."""
        if not self.connected:
            return None
        try:
            data = await self.client.read_gatt_char(WIFI_STATUS_CHAR_UUID)
            return json.loads(data.decode('utf-8'))
        except Exception as e:
            print(f"Error reading status: {e}")
            return None

    async def monitor_status(self, duration=35):
        """Poll WiFi status until connected/error or timeout."""
        print(f"\nMonitoring status for up to {duration}s...")
        print("-" * 80)
        start = asyncio.get_event_loop().time()
        last_status = None

        while (asyncio.get_event_loop().time() - start) < duration:
            status = await self.read_status()
            if status and status != last_status:
                ts    = datetime.now().strftime("%H:%M:%S")
                state = status.get('state', 'unknown')
                msg   = status.get('message', '')
                print(f"[{ts}] {state.upper()}: {msg}")
                last_status = status
                if state in ('connected', 'error'):
                    break
            await asyncio.sleep(1)

        print("-" * 80)

    def _status_notification_handler(self, sender, data):
        try:
            status = json.loads(data.decode('utf-8'))
            ts    = datetime.now().strftime("%H:%M:%S")
            state = status.get('state', 'unknown')
            msg   = status.get('message', '')
            print(f"\n[{ts}] 📢 Status: {state.upper()} — {msg}")
        except Exception as e:
            print(f"Status notification error: {e}")

    async def enable_status_notifications(self):
        if not self.connected:
            return False
        try:
            await self.client.start_notify(WIFI_STATUS_CHAR_UUID, self._status_notification_handler)
            print("✓ Status notifications enabled")
            return True
        except Exception as e:
            print(f"✗ Failed: {e}")
            return False

    async def disable_status_notifications(self):
        if not self.connected:
            return False
        try:
            await self.client.stop_notify(WIFI_STATUS_CHAR_UUID)
            print("✓ Status notifications disabled")
            return True
        except Exception as e:
            print(f"✗ Failed: {e}")
            return False

    # ------------------------------------------------------------------
    # API Key  (updated to match server's new state field)
    # ------------------------------------------------------------------

    async def read_api_key_status(self):
        """Read API key status from device."""
        if not self.connected:
            return None
        try:
            data = await self.client.read_gatt_char(API_KEY_CHAR_UUID)
            return json.loads(data.decode('utf-8'))
        except Exception as e:
            print(f"Error reading API key status: {e}")
            return None

    def _api_key_notification_handler(self, sender, data):
        """Handle API key status notifications.

        Server state values:
          verifying  → key is being checked with backend
          success    → key valid & saved
          invalid    → key rejected by backend
          error      → local error (no key, bad JSON, file error)
        """
        try:
            status = json.loads(data.decode('utf-8'))
            ts         = datetime.now().strftime("%H:%M:%S")
            state      = status.get('state', '')
            configured = status.get('configured', False)
            message    = status.get('message', '')

            icon_map = {
                'verifying': '🔄',
                'success':   '✅',
                'invalid':   '❌',
                'error':     '⚠',
            }
            icon = icon_map.get(state, '📢')
            print(f"\n[{ts}] {icon} API Key [{state.upper() if state else 'UPDATE'}]: {message}")

            if state == 'verifying':
                self.api_key_state = 'verifying'
            elif state == 'success':
                self.api_key_state = 'success'
                prefix = status.get('key_prefix', '')
                if prefix:
                    print(f"  Key prefix: {prefix}...")
                if self.api_key_complete_event:
                    self.api_key_complete_event.set()
            elif state in ('invalid', 'error'):
                self.api_key_state = state
                if self.api_key_complete_event:
                    self.api_key_complete_event.set()

        except Exception as e:
            print(f"API key notification error: {e}")

    async def set_api_key(self, api_key, wait_for_result=True, timeout=15):
        """Send API key and optionally wait for server verification result."""
        if not self.connected:
            print("Error: Not connected to device")
            return False

        try:
            print(f"\nSending API key: {api_key[:8]}...")

            self.api_key_state = None
            self.api_key_complete_event = asyncio.Event()

            # Subscribe to notifications so we get the verifying/success/invalid flow
            try:
                await self.client.start_notify(API_KEY_CHAR_UUID, self._api_key_notification_handler)
                print("✓ API key notifications enabled")
            except Exception as e:
                print(f"⚠ Could not enable API key notifications: {e}")
                wait_for_result = False

            payload = json.dumps({'api_key': api_key}).encode('utf-8')
            await self.client.write_gatt_char(API_KEY_CHAR_UUID, payload)
            print(f"✓ API key sent ({len(payload)} bytes)")

            if wait_for_result:
                print(f"Waiting for verification result (timeout: {timeout}s)...")
                try:
                    await asyncio.wait_for(self.api_key_complete_event.wait(), timeout=timeout)
                except asyncio.TimeoutError:
                    print(f"⚠ Timeout waiting for verification result")

            # Final status read
            await asyncio.sleep(0.5)
            status = await self.read_api_key_status()
            if status:
                self._print_api_key_status(status)

            return self.api_key_state == 'success'

        except BleakError as e:
            print(f"✗ BLE error: {e}")
            return False
        except Exception as e:
            print(f"✗ Unexpected error: {e}")
            return False
        finally:
            try:
                await self.client.stop_notify(API_KEY_CHAR_UUID)
            except Exception:
                pass

    @staticmethod
    def _print_api_key_status(status):
        print(f"\nAPI Key Status:")
        print(f"  Configured : {status.get('configured', False)}")
        print(f"  State      : {status.get('state', 'N/A')}")
        print(f"  Message    : {status.get('message', 'N/A')}")
        if status.get('key_prefix'):
            print(f"  Key prefix : {status['key_prefix']}...")


# ------------------------------------------------------------------
# Interactive menu
# ------------------------------------------------------------------

async def interactive_menu(client):
    while True:
        print("\n" + "=" * 80)
        print("BLE WiFi Configuration Client — Menu")
        print("=" * 80)
        print(" 1.  Scan for openhome device")
        print(" 2.  Connect to device")
        print(" 3.  Request WiFi scan")
        print(" 4.  Display WiFi networks")
        print(" 5.  Connect to a WiFi network")
        print(" 6.  Read WiFi status")
        print(" 7.  Enable WiFi status notifications")
        print(" 8.  Disable WiFi status notifications")
        print(" 9.  Read API key status")
        print(" 10. Set API key (with live verification feedback)")
        print(" 11. Disconnect")
        print(" 0.  Exit")
        print("-" * 80)

        choice = input("Select option (0-11): ").strip()

        if choice == '1':
            await client.scan_for_device()

        elif choice == '2':
            await client.connect()

        elif choice == '3':
            networks = await client.request_wifi_scan()
            if networks:
                client.display_networks()

        elif choice == '4':
            client.display_networks()

        elif choice == '5':
            if not client.wifi_networks:
                print("\nPlease scan for networks first (option 3)")
                continue
            client.display_networks()
            try:
                idx = int(input("\nEnter network number: ").strip())
                if 1 <= idx <= len(client.wifi_networks):
                    net  = client.wifi_networks[idx - 1]
                    ssid = net['ssid']
                    pwd  = None
                    if net.get('security', 'Open') != 'Open':
                        pwd = input(f"Password for '{ssid}': ").strip()
                    await client.connect_to_wifi(ssid, pwd)
                else:
                    print("Invalid number")
            except ValueError:
                print("Invalid input")

        elif choice == '6':
            status = await client.read_status()
            if status:
                print(f"\n  State  : {status.get('state', 'unknown')}")
                print(f"  Message: {status.get('message', 'N/A')}")

        elif choice == '7':
            await client.enable_status_notifications()

        elif choice == '8':
            await client.disable_status_notifications()

        elif choice == '9':
            status = await client.read_api_key_status()
            if status:
                client._print_api_key_status(status)

        elif choice == '10':
            api_key = input("\nAPI Key: ").strip()
            if api_key:
                await client.set_api_key(api_key)
            else:
                print("No API key entered")

        elif choice == '11':
            await client.disconnect()

        elif choice == '0':
            if client.connected:
                await client.disconnect()
            print("\nGoodbye!")
            sys.exit(0)

        else:
            print("Invalid option")


# ------------------------------------------------------------------
# Quick automated test
# ------------------------------------------------------------------

async def quick_test(client):
    print("\n" + "=" * 80)
    print("Quick Test")
    print("=" * 80)

    if not await client.scan_for_device():
        return
    if not await client.connect():
        return

    networks = await client.request_wifi_scan()
    if networks:
        client.display_networks()

    status = await client.read_status()
    if status:
        print(f"\nWiFi Status: {status.get('state')} — {status.get('message')}")

    api_status = await client.read_api_key_status()
    if api_status:
        client._print_api_key_status(api_status)

    input("\nPress Enter to disconnect...")
    await client.disconnect()


# ------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------

async def main():
    print("\n" + "=" * 80)
    print("BLE WiFi Configuration Client for Windows 11")
    print("Raspberry Pi WiFi Manager — openhome protocol")
    print("=" * 80)

    client = BLEWiFiClient()

    if len(sys.argv) > 1 and sys.argv[1] == '--test':
        await quick_test(client)
    else:
        await interactive_menu(client)


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\nInterrupted by user")
        sys.exit(0)