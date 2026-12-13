#!/usr/bin/env python3
"""Install or uninstall this user-local Dolphin service menu."""
import argparse
import os
from pathlib import Path
import tempfile
import sys

APP = "dolphin-unzip"
SCRIPT = "unzip_zip.py"
MENU = """[Desktop Entry]
Type=Service
ServiceTypes=KonqPopupMenu/Plugin
MimeType=application/zip;application/x-zip;application/x-zip-compressed;
Actions=unzipZip;
X-KDE-Protocol=file
X-KDE-RequiredNumberOfUrls=1
X-KDE-Priority=TopLevel

[Desktop Action unzipZip]
Name=Unzip
Icon=archive-extract
"""


def quote_exec(path):
    value = str(path)
    if any(ord(c) < 32 for c in value):
        raise ValueError("Install paths cannot contain control characters.")
    value = value.replace("%", "%%").replace("\\", "\\\\")
    for ch in ('"', "`", "$"):
        value = value.replace(ch, "\\" + ch)
    return '"' + value.replace("\\", "\\\\") + '"'


def write_file(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".action-install-")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            os.fchmod(file.fileno(), mode)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall"))
    args = parser.parse_args()
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not base.is_absolute():
        parser.error("XDG_DATA_HOME must be an absolute path.")
    app = base / APP
    script = app / SCRIPT
    menu = base / "kio/servicemenus" / (APP + ".desktop")
    if args.action == "install":
        command = f"Exec={quote_exec(sys.executable)} {quote_exec(script)} %f\n"
        write_file(script, Path(__file__).with_name(SCRIPT).read_bytes(), 0o644)
        write_file(menu, (MENU + command).encode("utf-8"), 0o755)
        print("Installed. Reopen Dolphin to see the action.")
    else:
        menu.unlink(missing_ok=True)
        script.unlink(missing_ok=True)
        try:
            app.rmdir()
        except OSError:
            pass
        print("Uninstalled. Output files were not changed.")


if __name__ == "__main__":
    main()
