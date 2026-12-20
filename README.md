# HMD Dialer

**Version 0.0.1** · Linux · Python · [MIT license](LICENSE)

Released the initial Bluetooth dialer with local contacts and recent calls. This historical build uses PipeWire Telephony for Bluetooth calls.

## Setup

On Arch Linux, install the packages listed in the header of [main.py](main.py). Run the app as a regular desktop user.

Pair your phone in Linux Bluetooth settings, then enter the Bluetooth address locally when prompted in Bash.

```bash
read -r -p 'Paired phone address: ' HMD_PHONE
HMD_PHONE="$HMD_PHONE" python3 main.py
unset HMD_PHONE
```

## Local data

Versions share `~/.local/share/hmd-dialer/`. Back up your data before running older versions, which can prune call history. Keep personal data and Bluetooth addresses out of source control. This snapshot has been sanitized for publication.
