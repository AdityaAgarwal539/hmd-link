# HMD Dialer Plus

**Version 0.0.4** · Linux · Python · [MIT license](LICENSE)

Added multipart SMS reconstruction using PDU headers. This historical build uses PipeWire Telephony for Bluetooth calls.

## Setup

On Arch Linux, install the packages listed in the header of [main.py](main.py). Run the app as a regular desktop user.

Pair your phone in Linux Bluetooth settings, then enter the Bluetooth address locally when prompted in Bash.

```bash
read -r -p 'Paired phone address: ' HMD_PHONE
HMD_PHONE="$HMD_PHONE" python3 main.py
unset HMD_PHONE
```

For USB features, choose **PC Connecting** on the HMD Touch 4G. Keep the cable connected until settings restoration finishes.

## Local data

Versions share `~/.local/share/hmd-dialer/`. Back up your data before running older versions, which can prune call history. Keep personal data and Bluetooth addresses out of source control. This snapshot has been sanitized for publication.

See the [changelog](CHANGELOG.md) for changes through this version.
