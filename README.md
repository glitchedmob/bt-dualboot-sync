# bt-dualboot-sync

Synchronize Bluetooth pairing keys between Windows and Linux dual-boot systems.

## Overview

When you pair a Bluetooth device on one OS and then boot into another, you typically need to re-pair the device. This tool syncs the pairing keys from your Windows partition to Linux, allowing devices to work seamlessly across both operating systems.

## Dependencies

- Python 3.14+
- `regipy` - Python library for parsing Windows registry files

Install dependencies:
```bash
uv sync
```

Or with pip:
```bash
pip install regipy
```

## Setup

Before running the sync tool:

1. **Pair the device in Linux first** - Connect and pair your Bluetooth device in Linux
2. **Pair the device in Windows** - Reboot to Windows and pair the same device there
3. **Mount your Windows partition in Linux** - The partition must be accessible to read the registry

### BitLocker encrypted drives

If your Windows partition is BitLocker encrypted, you'll need to unlock it first. Most modern Linux file managers (like Nautilus, Dolphin, or Thunar) support mounting BitLocker drives directly - just click on the drive and enter your BitLocker recovery key when prompted.

## Usage

The script must be run with root permissions to modify Bluetooth configuration files.

### With uv:
```bash
# Basic usage (interactive mode)
sudo $(which uv) run python main.py --windows-path /mnt/windows

# Specify adapter and device
sudo $(which uv) run python main.py -a 5C:80:B6:8E:78:ED -d "MX Master 3S" -w /mnt/windows

# Dry run to preview changes
sudo $(which uv) run python main.py --dry-run --windows-path /mnt/windows
```

### Without uv (after installing dependencies with pip):
```bash
# Basic usage (interactive mode)
sudo python main.py --windows-path /mnt/windows

# Specify adapter and device
sudo python main.py -a 5C:80:B6:8E:78:ED -d "MX Master 3S" -w /mnt/windows

# Dry run to preview changes
sudo python main.py --dry-run --windows-path /mnt/windows
```

## How it works

1. Reads Bluetooth pairing keys from the Windows registry (`SYSTEM` hive)
2. Matches devices between Windows and Linux configurations
3. Updates Linux Bluetooth info files with Windows keys
4. Restarts the Bluetooth service

The tool handles both classic Bluetooth (LinkKey) and BLE devices (IRK/LTK).

## Inspiration

This project was inspired by [this guide](https://github.com/spxak1/weywot/blob/main/guides/bt_dualboot.md) on Bluetooth dual-boot configuration.

## Requirements

- Your Windows partition must be mounted and accessible
- The Windows registry file should be at: `<windows-path>/Windows/System32/config/SYSTEM`
- Root access is required to modify `/var/lib/bluetooth` files
