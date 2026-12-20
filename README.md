# HMD Companion

**Version 0.0.6** · Linux · Python · [MIT license](LICENSE)

Introduced HMD Companion with a dashboard, conversations, masked verification codes, local backups and demo mode. This historical build uses PipeWire Telephony for Bluetooth calls.

## Setup

On Arch Linux, install the packages listed in the header of [main.py](main.py). Run the app as a regular desktop user.

Pair your phone in Linux Bluetooth settings, then launch the app and select your phone under **Settings → Use selected**.

```bash
python3 main.py
```

Run `python3 main.py --demo` to try sample data without a phone.

For USB features, choose **PC Connecting** on the HMD Touch 4G. Keep the cable connected until settings restoration finishes.

## Local data

Versions share `~/.local/share/hmd-dialer/`. Back up your data before running older versions, which can prune call history. Keep personal data and Bluetooth addresses out of source control. This snapshot has been sanitized for publication.
