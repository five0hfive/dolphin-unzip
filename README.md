# Unzip for Dolphin

Adds **Unzip** to the right-click menu for one local ZIP. It extracts beside the archive into a folder with the same base name. If that name is already in use, it tries names such as `Example (2)` instead. It never replaces existing files or deletes the archive. Archives with unsafe paths, conflicting filenames, symlinks, special files, or encrypted entries are rejected. Work stays local.

## Requirements

- Dolphin with KDE Frameworks 5.85 or newer (including KDE Frameworks 6).
- Python 3.8 or newer on Linux. A ZIP utility is not required.
- Optional: `notify-send` and an active desktop notification service for success/error messages.

## Install

1. Download and extract the release ZIP, or clone this repository.
2. Open a terminal in the folder containing `setup.py`. Run `python3 setup.py install`.
3. Close and reopen Dolphin. Right-click a local `.zip` and choose **Unzip**. Look under **Actions** if your Dolphin groups service menus there.

The installer does not install dependencies, need administrator access, or modify system settings.

## Uninstall

Run `python3 setup.py uninstall` from the extracted folder. Existing extracted folders are kept.
