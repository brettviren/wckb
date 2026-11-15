"""The web browser: the wckb-connector add-on, and connecting it to kb (kb browser).

kb carries the add-on's source (``kb/data/browser/firefox``) and packs it
into an ``.xpi`` file.  ``kb browser install``:

1. writes the route (``browser.toml``: see :mod:`kb.connector`);
2. writes the native host: a script that runs this kb's ``kb browser host``,
   and Firefox's manifest for it (``~/.mozilla/native-messaging-hosts/``,
   on macOS ``~/Library/Application Support/Mozilla/NativeMessagingHosts/``),
   which only the add-on may use;
3. puts the add-on in a Firefox profile (``extensions/ID.xpi``), where
   Firefox finds it when next started and asks whether to enable it.

Firefox (release and beta) installs only add-ons signed by Mozilla; an
unsigned one can be tried for a session in any Firefox (about:debugging,
Load Temporary Add-on), and installed for good in Developer Edition,
Nightly or ESR with ``xpinstall.signatures.required`` set to false.  A
signed ``.xpi`` (``web-ext sign``, once per version) is installed with
``kb browser install --xpi FILE``, or from Firefox itself.
"""

import configparser
import json
import os
import shlex
import shutil
import stat
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .connector import ADDON_ID, HOST_NAME
from .errors import KBError

#: Where the add-on's files are, in the package.
ADDON_DIR = Path(__file__).parent / "data" / "browser" / "firefox"
SIGNATURES = ("META-INF/mozilla.rsa", "META-INF/cose.sig")


def addon_manifest() -> dict:
    return json.loads((ADDON_DIR / "manifest.json").read_text())


def addon_version() -> str:
    return addon_manifest()["version"]


def addon_files() -> list[Path]:
    return sorted(p for p in ADDON_DIR.rglob("*") if p.is_file() and not p.name.startswith("."))


def pack(dest: Path | None = None) -> Path:
    """The add-on as an .xpi (a zip with manifest.json at its top) at DEST (a file, or a directory for
    wckb-connector-VERSION.xpi), by default in the user cache."""
    from .config import cache_home
    name = f"wckb-connector-{addon_version()}.xpi"
    if dest is None:
        dest = cache_home() / "browser" / name
    elif dest.is_dir() or str(dest).endswith(os.sep):
        dest = dest / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in addon_files():
            info = zipfile.ZipInfo(p.relative_to(ADDON_DIR).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, p.read_bytes())
    tmp.replace(dest)
    return dest


def xpi_info(path: Path) -> dict:
    """An .xpi's add-on ID, version and whether Mozilla signed it."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            m = json.loads(z.read("manifest.json"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise KBError(f"{path}: not an add-on (.xpi): {exc}") from None
    gecko = (m.get("browser_specific_settings") or m.get("applications") or {}).get("gecko", {})
    return {"id": gecko.get("id"), "version": m.get("version"), "signed": any(s in names for s in SIGNATURES)}


# -- where Firefox keeps things ------------------------------------------------------------------

def _mac() -> bool:
    return sys.platform == "darwin"


def _supported() -> None:
    if not (sys.platform.startswith("linux") or _mac() or "bsd" in sys.platform):
        raise KBError(f"kb browser supports Linux, the BSDs and macOS so far, not {sys.platform}")


def firefox_homes() -> list[Path]:
    """Directories that may hold Firefox's profiles.ini: the classic one, the XDG one, a snap's; macOS's."""
    home = Path.home()
    if _mac():
        return [home / "Library" / "Application Support" / "Firefox"]
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return [home / ".mozilla" / "firefox", xdg / "mozilla" / "firefox",
            home / "snap" / "firefox" / "common" / ".mozilla" / "firefox"]


def manifest_dirs() -> list[Path]:
    """Where Firefox looks for this user's native messaging hosts (those in use here; the classic one always)."""
    _supported()
    home = Path.home()
    if _mac():
        return [home / "Library" / "Application Support" / "Mozilla" / "NativeMessagingHosts"]
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    out = [home / ".mozilla" / "native-messaging-hosts"]
    if (xdg / "mozilla").is_dir():
        out.append(xdg / "mozilla" / "native-messaging-hosts")
    return out


def host_script() -> Path:
    from .config import data_home
    return data_home() / "browser" / "wckb-connector-host"


@dataclass
class Profile:
    name: str
    path: Path
    default: bool = False

    @property
    def addon(self) -> Path:
        return self.path / "extensions" / f"{ADDON_ID}.xpi"


def profiles() -> list[Profile]:
    """Firefox profiles of this user, from each profiles.ini found (the default first)."""
    out = []
    for base in firefox_homes():
        ini = base / "profiles.ini"
        if not ini.is_file():
            continue
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        cp.read(ini)
        installs = {cp[s].get("Default") for s in cp.sections() if s.startswith("Install")}
        for s in cp.sections():
            if not s.startswith("Profile") or "Path" not in cp[s]:
                continue
            sec = cp[s]
            path = Path(sec["Path"])
            if sec.get("IsRelative", "1") == "1":
                path = base / path
            out.append(Profile(sec.get("Name", path.name), path,
                               sec.get("Default") == "1" or sec["Path"] in installs))
    return sorted(out, key=lambda p: (not p.default, p.name))


def pick_profile(given: str | None) -> Profile:
    """The profile GIVEN (a name or a directory), else the only one, else the default one."""
    found = profiles()
    if given:
        p = Path(given).expanduser()
        if os.sep in given and p.is_dir():
            return Profile(p.name, p.resolve())
        hit = [x for x in found if x.name == given or x.path.name == given]
        if len(hit) == 1:
            return hit[0]
        raise KBError(f"no Firefox profile {given!r}" + (f"; have: {', '.join(x.name for x in found)}"
                                                         if found else ""))
    if not found:
        raise KBError("no Firefox profile found (looked for profiles.ini in "
                      + ", ".join(str(b) for b in firefox_homes()) + "); give --profile DIR")
    defaults = [x for x in found if x.default]
    if len(found) == 1 or len(defaults) == 1:
        return found[0] if len(found) == 1 else defaults[0]
    raise KBError("several Firefox profiles, and no one default: give --profile NAME (have: "
                  + ", ".join(x.name for x in found) + ")")


# -- installing ----------------------------------------------------------------------------------

def host_manifest() -> dict:
    return {"name": HOST_NAME, "description": "kb, for the wckb-connector add-on (kb browser install)",
            "path": str(host_script()), "type": "stdio", "allowed_extensions": [ADDON_ID]}


def write_host() -> list[Path]:
    """The native host's script (it runs this Python's kb) and Firefox's manifest for it."""
    script = host_script()
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/sh\n"
                      "# Firefox runs this for the wckb-connector add-on (native messaging).\n"
                      "# kb browser install wrote it; kb browser status checks it.\n"
                      f"exec {shlex.quote(sys.executable)} -m kb browser host \"$@\"\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    written = [script]
    for d in manifest_dirs():
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{HOST_NAME}.json"
        f.write_text(json.dumps(host_manifest(), indent=2) + "\n")
        written.append(f)
    return written


def install_addon(profile: Profile, xpi: Path) -> dict:
    """Put the add-on XPI in PROFILE, where Firefox takes it up when next started."""
    info = xpi_info(xpi)
    if info["id"] != ADDON_ID:
        raise KBError(f"{xpi} is the add-on {info['id']}, not {ADDON_ID}")
    profile.addon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(xpi, profile.addon)
    return info | {"path": str(profile.addon)}


def uninstall(profile: Profile | None, addon: bool = True) -> list[Path]:
    """Remove the native host (script and manifests) and, with ADDON, the add-on put in PROFILE."""
    gone = []
    for f in [host_script()] + [d / f"{HOST_NAME}.json" for d in manifest_dirs()] + (
            [profile.addon] if addon and profile else []):
        if f.exists():
            f.unlink()
            gone.append(f)
    return gone


def status(profile: str | None = None) -> dict:
    """What is installed where: the add-on's version here, the native host, the route, the profiles."""
    from .connector import read_settings, settings_path
    out = {"addon": {"version": addon_version(), "id": ADDON_ID, "files": str(ADDON_DIR)},
           "settings": str(settings_path()), "route": read_settings().get("route", "local")}
    script = host_script()
    py = None
    if script.exists():
        for line in script.read_text().splitlines():
            if line.startswith("exec "):
                py = shlex.split(line)[1]
    out["host"] = {"script": str(script), "exists": script.exists(), "python": py,
                   "python_exists": bool(py and Path(py).exists())}
    out["manifests"] = []
    for d in manifest_dirs():
        f = d / f"{HOST_NAME}.json"
        ok = None
        if f.exists():
            try:
                m = json.loads(f.read_text())
                ok = m.get("path") == str(script) and ADDON_ID in m.get("allowed_extensions", [])
            except ValueError:
                ok = False
        out["manifests"].append({"path": str(f), "exists": f.exists(), "ok": ok})
    out["profiles"] = []
    for p in profiles():
        if profile and profile not in (p.name, p.path.name, str(p.path)):
            continue
        row = {"name": p.name, "path": str(p.path), "default": p.default, "addon": p.addon.exists()}
        if p.addon.exists():
            try:
                row |= {"addon_" + k: v for k, v in xpi_info(p.addon).items() if k != "id"}
            except KBError:
                row["addon_version"] = "unreadable"
        out["profiles"].append(row)
    return out


def open_in_firefox(xpi: Path) -> str:
    """Hand XPI to Firefox, which asks whether to install it."""
    import subprocess
    exe = shutil.which("firefox") or ("/Applications/Firefox.app/Contents/MacOS/firefox" if _mac() else None)
    if not exe or not Path(exe).exists():
        raise KBError(f"no firefox command here: open {xpi} in Firefox yourself (File, Open File)")
    subprocess.Popen([exe, str(xpi)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return exe


def install(route: str | None = None, remote_kb: str | None = None, ssh_options=(), token: str | None = None,
            profile: str | None = None, xpi: Path | None = None, addon: bool = True) -> dict:
    """Connect Firefox to kb here: the route (kept unless given), the native host and its manifest, and
    with ADDON the add-on (XPI, else packed from kb's copy) in a Firefox profile."""
    from .connector import parse_route, read_settings, write_settings
    _supported()
    s = read_settings()
    if route is not None:
        s = {"route": str(parse_route(route))}           # a new route: what the old one needed goes
    for k, v in (("remote_kb", remote_kb), ("token", token), ("ssh_options", list(ssh_options))):
        if v:
            s[k] = v
    r = parse_route(s.get("route"))
    if r.kind == "tcp" and not s.get("token"):
        raise KBError("a tcp route needs the server's token: --token SPEC (e.g. file:PATH, a copy of the "
                      "server's browser-token)")
    out = {"settings": str(write_settings(s)), "route": str(r), "host": [str(p) for p in write_host()]}
    if addon:
        prof = pick_profile(profile)
        made = xpi is None
        xpi = pack() if made else Path(xpi).expanduser()
        out["addon"] = install_addon(prof, xpi) | {"profile": prof.name, "packed": made}
    return out
