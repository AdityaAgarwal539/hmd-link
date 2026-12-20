# HMD Companion

A Linux desktop app for the **HMD Touch 4G**. Make calls from your laptop over Bluetooth, browse previously read SMS over USB, and check the phone’s LTE signal without switching away from your desktop.

**Version 0.0.8** · Experimental · Python, GTK 4 and Libadwaita · [MIT license](LICENSE)

## Try the demo

On Arch Linux, install the desktop dependencies and run the following commands from the repository root.

```bash
sudo pacman -S --needed python python-gobject gtk4 libadwaita
python3 main.py --demo
```

The demo uses a temporary database and fictional contacts and messages. Choose **Simulate call** to try the call controls without pairing a phone. Use **Quit** to exit. Closing the main window keeps the app running.

## Features

| Connection | What you can do |
| --- | --- |
| Bluetooth | Dial, answer and end calls, open a compact call window, select audio devices and view call history. |
| USB | Browse read SMS by conversation, search messages, review possible verification codes and export messages to JSON. |
| USB diagnostics | Check LTE signal, network registration and IMS status. Test incoming SMS indications without requesting message bodies. |
| Local | Manage contacts and photos, view recent activity and back up the contacts and calls database. |

The inbox can reassemble multipart SMS when the modem supplies the segment headers. It flags uncertain records and offers manual decoding options. The OTP view finds possible codes in messages you’ve loaded. It cannot confirm whether a code is still valid.

## Use your phone

These instructions target Arch Linux. Start with the demo dependencies above and add the packages for the features you want.

### Bluetooth calling

Use an existing BlueZ and PipeWire setup with WirePlumber and the PipeWire Telephony D-Bus service. If you already use a different audio server, review package conflicts before changing it.

```bash
sudo pacman -S --needed bluez bluez-utils pipewire pipewire-pulse wireplumber libpulse pavucontrol
python3 main.py
```

1. Pair the phone in your desktop’s Bluetooth settings.
2. Open **Settings → Find paired devices**. Choose the phone, then click **Use selected** and **Connect**.
3. Choose a speaker and microphone. Open **Keypad** to place a call.

The app remembers your selection locally. For optional contact import, tray support, X11 window pinning and desktop file browsing, install the following packages.

```bash
sudo pacman -S --needed bluez-obex python-vobject python-pyqt6 wmctrl xdg-utils noto-fonts
```

Contact import requires the phone’s Bluetooth Phone Book Access Profile (PBAP). The tray needs a desktop status notifier host. Window pinning depends on the compositor.

### USB messages and network tools

```bash
sudo pacman -S --needed python-pyusb libusb sudo ksshaskpass
```

1. Connect one HMD Touch 4G with a USB data cable and select **PC Connecting** on the phone. You can leave the laptop’s wired internet connection disabled.
2. In **Messages**, choose **Load from USB**, or open **Network** and choose **Refresh via USB**.
3. Approve the USB operation if prompted. Keep the cable connected until the operation finishes and the phone settings are restored.

**Run the desktop app as your normal user.** USB actions launch a separate privileged worker from the same script. Review the source before granting access and keep the project in a directory only you can modify.

## Compatibility and limitations

- Development used one HMD Touch 4G. Other phones and firmware versions are unverified. The USB worker expects device ID `1782:000c` and a specific interface layout. Selecting a Bluetooth phone does not change the USB target.
- SMS loading is manual and limited to previously read messages. The 90-second notification test is experimental. The app does not send or delete SMS.
- The Airtel India number enquiry displays its reply on the handset. Interactive USSD on the desktop is unavailable.
- If an unanswered call remains on **Dialing**, confirm that it ended on the handset before using **Reconnect Bluetooth**. This briefly disconnects the selected phone’s Bluetooth services.

## Privacy

The app stores local data under `~/.local/share/hmd-dialer/`, shared with earlier versions and across selected phones. Database backups, exported messages and recordings are unencrypted. Clipboard managers may retain copied codes.

Obtain everyone’s consent before recording a call. Recording requires identifiable audio streams and can capture nearby sound from the microphone.

## Development

Run the simulated checks from the repository root. No handset is required.

```bash
python3 -m unittest discover -s tests -v
```

## License

Released under the [MIT License](LICENSE). This independent project is not affiliated with HMD, Jio or Airtel.
