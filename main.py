"""
bt-dualboot-sync: Synchronize Bluetooth pairing keys between Windows and Linux
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    from regipy.registry import RegistryHive
except ImportError:
    print("Error: regipy is required. Install with: pip install regipy")
    sys.exit(1)


def log(message: str, dry_run: bool = False) -> None:
    prefix = "[DRY RUN] " if dry_run else ""
    print(f"{prefix}{message}")


def normalize_mac(mac: str) -> str:
    mac = mac.upper().replace("-", ":")
    if ":" not in mac and len(mac) == 12:
        mac = ":".join(mac[i: i + 2] for i in range(0, 12, 2))
    return mac


def mac_to_registry_format(mac: str) -> str:
    return mac.lower().replace(":", "")


def bytes_to_hex_key(data: bytes) -> str:
    return data.hex().upper()


def get_adapters() -> list[tuple[str, Path]]:
    bt_path = Path("/var/lib/bluetooth")
    if not bt_path.exists():
        return []

    adapters = []
    mac_pattern = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
    for item in bt_path.iterdir():
        if item.is_dir() and mac_pattern.match(item.name):
            adapters.append((item.name, item))
    return adapters


def get_devices(adapter_path: Path) -> list[tuple[str, str, Path]]:
    devices = []
    mac_pattern = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")

    for item in adapter_path.iterdir():
        if item.is_dir() and mac_pattern.match(item.name):
            info_file = item / "info"
            if info_file.exists():
                content = info_file.read_text()
                name = get_key_value(content, "General", "Name") or item.name
                devices.append((item.name, name, item))
    return devices

def select_from_list(items: list, prompt: str, display_func=None) -> int:
    if not items:
        return -1

    print(f"\n{prompt}")
    for i, item in enumerate(items):
        display = display_func(item) if display_func else str(item)
        print(f"  {i + 1}) {display}")

    while True:
        try:
            choice = input("\nEnter number: ").strip()
            idx = int(choice) - 1
            if 0 <= idx < len(items):
                return idx
            print(f"Please enter a number between 1 and {len(items)}")
        except ValueError:
            print("Please enter a valid number")

def get_windows_registry_path(win_path: str) -> Path:
    return Path(win_path) / "Windows" / "System32" / "config" / "SYSTEM"

def get_windows_bt_data(win_path: str, adapter_mac: str) -> dict:
    reg_path = get_windows_registry_path(win_path)
    hive = RegistryHive(str(reg_path))

    adapter_mac_reg = mac_to_registry_format(adapter_mac)
    bt_keys_path = (
        f"\\ControlSet001\\Services\\BTHPORT\\Parameters\\Keys\\{adapter_mac_reg}"
    )

    devices = {}
    mac_pattern = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")

    # Registry type constants
    REG_BINARY = 3
    REG_DWORD = 4
    REG_QWORD = 11

    try:
        bt_keys = hive.get_key(bt_keys_path)
    except Exception as e:
        print(f"Error: Could not find Bluetooth keys at {bt_keys_path}")
        print(f"Exception: {e}")
        return devices

    def get_type_id(value_type) -> int:
        if isinstance(value_type, int):
            return value_type
        if isinstance(value_type, str):
            if "BINARY" in value_type:
                return REG_BINARY
            if "QWORD" in value_type:
                return REG_QWORD
            if "DWORD" in value_type:
                return REG_DWORD
        return -1

    def extract_binary_value(raw_value) -> str:
        if isinstance(raw_value, bytes):
            return raw_value.hex().upper()
        return str(raw_value).upper().replace(" ", "")

    # REG_BINARY values at this level are classic Bluetooth (LinkKey)
    for value in bt_keys.iter_values():
        type_id = get_type_id(value.value_type)

        if type_id == REG_BINARY:
            device_mac = normalize_mac(value.name)
            if mac_pattern.match(device_mac):
                if device_mac not in devices:
                    devices[device_mac] = {}
                devices[device_mac]["LinkKey"] = extract_binary_value(value.value)

    # Subkeys are BLE devices with IRK/LTK
    for subkey in bt_keys.iter_subkeys():
        device_mac = normalize_mac(subkey.name)
        if not mac_pattern.match(device_mac):
            continue

        if device_mac not in devices:
            devices[device_mac] = {}

        for value in subkey.iter_values():
            type_id = get_type_id(value.value_type)

            if type_id == REG_BINARY:
                devices[device_mac][value.name] = extract_binary_value(value.value)
            elif type_id in (REG_DWORD, REG_QWORD):
                devices[device_mac][value.name] = value.value

    return devices

def find_matching_device(
    linux_mac: str, windows_devices: dict
) -> tuple[str, dict] | None:
    # Exact match first
    if linux_mac in windows_devices:
        return (linux_mac, windows_devices[linux_mac])

    # Fuzzy match: same prefix, different last byte (rolling MAC)
    linux_prefix = linux_mac[:-2]
    for win_mac, data in windows_devices.items():
        if win_mac[:-2] == linux_prefix:
            return (win_mac, data)

    return None


def read_info_file(path: Path) -> str:
    return path.read_text()


def get_key_value(content: str, section: str, key: str) -> str | None:
    """Extract a key value from a section in INI-style content."""
    # Find the section first
    section_pattern = rf"\[{re.escape(section)}\]"
    section_match = re.search(section_pattern, content)
    if not section_match:
        return None

    # Find content between this section and the next section (or end of file)
    section_start = section_match.end()
    next_section = re.search(r"\[", content[section_start:])
    if next_section:
        section_content = content[section_start : section_start + next_section.start()]
    else:
        section_content = content[section_start:]

    # Find the key in this section
    key_pattern = rf"^{re.escape(key)}=(.+)$"
    key_match = re.search(key_pattern, section_content, re.MULTILINE)
    if key_match:
        return key_match.group(1).strip()
    return None

def set_key_value(content: str, section: str, key: str, new_value: str) -> str:
    """Replace a key value in a section, preserving all other content exactly."""
    lines = content.splitlines()
    in_section = False
    result = []

    for line in lines:
        if line.startswith('['):
            in_section = (line == f'[{section}]')

        if in_section and line.startswith(f'{key}='):
            result.append(f'{key}={new_value}')
        else:
            result.append(line)

    return '\n'.join(result)

def has_section(content: str, section: str) -> bool:
    return f"[{section}]" in content

def sync_device(
    adapter_path: Path,
    linux_device_mac: str,
    linux_device_path: Path,
    windows_device_mac: str,
    windows_data: dict,
    dry_run: bool,
) -> bool:
    info_path = linux_device_path / "info"

    # Handle MAC mismatch
    if linux_device_mac != windows_device_mac:
        log("MAC address mismatch detected:", dry_run)
        log(f"  Linux:   {linux_device_mac}", dry_run)
        log(f"  Windows: {windows_device_mac}", dry_run)

        new_path = adapter_path / windows_device_mac
        log(f"Renaming folder: {linux_device_path.name} -> {new_path.name}", dry_run)

        if not dry_run:
            if new_path.exists():
                log(f"Warning: {new_path} exists, removing it", dry_run)
                shutil.rmtree(new_path)
            linux_device_path.rename(new_path)
            linux_device_path = new_path
            info_path = new_path / "info"

    content = read_info_file(info_path)

    # Classic Bluetooth (LinkKey)
    if "LinkKey" in windows_data:
        if has_section(content, "LinkKey"):
            new_key = windows_data["LinkKey"]
            old_key = get_key_value(content, "LinkKey", "Key") or "(none)"
            if old_key == new_key:
                log("[LinkKey] already matches, skipping", dry_run)
            else:
                log("Updating [LinkKey]:", dry_run)
                log(f"  Old: {old_key}", dry_run)
                log(f"  New: {new_key}", dry_run)
                content = set_key_value(content, "LinkKey", "Key", new_key)
        else:
            log("Warning: Windows has LinkKey but Linux config has no [LinkKey] section", dry_run)

    # BLE: IdentityResolvingKey (IRK)
    if "IRK" in windows_data:
        if has_section(content, "IdentityResolvingKey"):
            new_irk = windows_data["IRK"]
            old_irk = get_key_value(content, "IdentityResolvingKey", "Key") or "(none)"
            if old_irk == new_irk:
                log("[IdentityResolvingKey] already matches, skipping", dry_run)
            else:
                log("Updating [IdentityResolvingKey]:", dry_run)
                log(f"  Old: {old_irk}", dry_run)
                log(f"  New: {new_irk}", dry_run)
                content = set_key_value(content, "IdentityResolvingKey", "Key", new_irk)
        else:
            log("Warning: Windows has IRK but Linux config has no [IdentityResolvingKey] section", dry_run)

    # BLE: LongTermKey sections - update ALL of them
    if "LTK" in windows_data:
        new_ltk = windows_data["LTK"]
        ltk_sections = ["LongTermKey", "SlaveLongTermKey", "PeripheralLongTermKey"]

        found_any = False
        for section in ltk_sections:
            if has_section(content, section):
                found_any = True
                old_ltk = get_key_value(content, section, "Key") or "(none)"
                if old_ltk == new_ltk:
                    log(f"[{section}] already matches, skipping", dry_run)
                else:
                    log(f"Updating [{section}]:", dry_run)
                    log(f"  Old: {old_ltk}", dry_run)
                    log(f"  New: {new_ltk}", dry_run)
                    content = set_key_value(content, section, "Key", new_ltk)

        if not found_any and has_section(content, "IdentityResolvingKey"):
            log("Warning: No LongTermKey sections found in Linux config but IRK exists", dry_run)

    # Summary of what we found
    if not any(k in windows_data for k in ["LinkKey", "IRK", "LTK"]):
        log("Error: No usable keys found in Windows data", dry_run)
        log(f"Windows data contains: {list(windows_data.keys())}", dry_run)
        return False

    log(f"Writing updated config to {info_path}", dry_run)
    if not dry_run:
        info_path.write_text(content)

    return True

def main():
    parser = argparse.ArgumentParser(
        description="Synchronize Bluetooth pairing keys between Windows and Linux",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s --windows-path /mnt/windows
  %(prog)s -a 5C:80:B6:8E:78:ED -d "MX Master 3S" -w /mnt/windows
  %(prog)s --dry-run --windows-path /mnt/windows
        """,
    )

    parser.add_argument("--adapter", "-a", help="Bluetooth adapter MAC address")
    parser.add_argument("--device", "-d", help="Bluetooth device name or MAC address")
    parser.add_argument(
        "--windows-path",
        "-w",
        help="Path to mounted Windows partition (e.g., /mnt/windows)",
    )
    parser.add_argument(
        "--dry-run",
        "-n",
        action="store_true",
        help="Show what would be changed without making modifications",
    )

    args = parser.parse_args()
    dry_run = args.dry_run

    if dry_run:
        log("=== DRY RUN MODE - No changes will be made ===", dry_run)

    if os.geteuid() != 0:
        print("Error: This script must be run as root (sudo)")
        sys.exit(1)

    # Select adapter
    adapters = get_adapters()
    if not adapters:
        print("Error: No Bluetooth adapters found in /var/lib/bluetooth")
        sys.exit(1)

    adapter_mac = args.adapter
    adapter_path = None

    if adapter_mac:
        adapter_mac = normalize_mac(adapter_mac)
        for mac, path in adapters:
            if mac == adapter_mac:
                adapter_path = path
                break
        if not adapter_path:
            print(f"Error: Adapter {adapter_mac} not found")
            sys.exit(1)
    elif len(adapters) == 1:
        adapter_mac, adapter_path = adapters[0]
        log(f"Auto-selected only adapter: {adapter_mac}", dry_run)
    else:
        idx = select_from_list(adapters, "Select Bluetooth adapter:", lambda x: x[0])
        adapter_mac, adapter_path = adapters[idx]

    log(f"Using adapter: {adapter_mac}", dry_run)

    # Get Windows path
    win_path = args.windows_path
    if not win_path:
        win_path = input("\nEnter path to mounted Windows partition: ").strip()

    if not Path(win_path).exists():
        print(f"Error: Path {win_path} does not exist")
        sys.exit(1)

    reg_path = get_windows_registry_path(win_path)
    if not reg_path.exists():
        print(f"Error: Windows registry not found at {reg_path}")
        print("Make sure the path points to the root of the Windows partition")
        sys.exit(1)

    log(f"Using Windows path: {win_path}", dry_run)

    # Read Windows BT data
    log("Reading Windows Bluetooth registry...", dry_run)
    windows_devices = get_windows_bt_data(win_path, adapter_mac)

    if not windows_devices:
        print("Error: No Bluetooth devices found in Windows registry")
        sys.exit(1)

    log(f"Found {len(windows_devices)} device(s) in Windows registry", dry_run)

    # Select device
    devices = get_devices(adapter_path)
    if not devices:
        print(f"Error: No Bluetooth devices found under adapter {adapter_mac}")
        sys.exit(1)

    device_mac = None
    device_name = None
    device_path = None

    if args.device:
        search = args.device.upper()
        for mac, name, path in devices:
            if mac == normalize_mac(search) or search in name.upper():
                device_mac, device_name, device_path = mac, name, path
                break
        if not device_path:
            print(f"Error: Device '{args.device}' not found")
            sys.exit(1)
    else:
        idx = select_from_list(
            devices, "Select Bluetooth device:", lambda x: f"{x[1]} ({x[0]})"
        )
        device_mac, device_name, device_path = devices[idx]

    log(f"Using device: {device_name} ({device_mac})", dry_run)

    # Find matching Windows device
    match = find_matching_device(device_mac, windows_devices)
    if not match:
        print(f"Error: No matching device found in Windows registry for {device_mac}")
        print("Available Windows devices:")
        for mac in windows_devices:
            print(f"  - {mac}")
        sys.exit(1)

    windows_mac, windows_data = match
    log(f"Matched Windows device: {windows_mac}", dry_run)

    # Sync
    log("", dry_run)
    log("=== Starting key synchronization ===", dry_run)
    success = sync_device(
        adapter_path,
        device_mac,
        device_path,
        windows_mac,
        windows_data,
        dry_run,
    )

    if success:
        log("", dry_run)
        log("=== Synchronization complete ===", dry_run)
        if not dry_run:
            log("Restarting Bluetooth service...", dry_run)
            subprocess.run(["systemctl", "restart", "bluetooth"], check=True)
            log("Done! Your device should now work on both operating systems.", dry_run)
        else:
            log("Run without --dry-run to apply changes", dry_run)
    else:
        print("Synchronization failed!")
        sys.exit(1)


if __name__ == "__main__":
    main()
