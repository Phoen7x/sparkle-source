"""Generate an AltStore source from a published GitHub Release, without executing IPA code."""
import hashlib
import json
import os
import plistlib
import re
import struct
import subprocess
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

REPO = os.environ["GITHUB_REPOSITORY"]
TAG = os.environ["RELEASE_TAG"]
NAME = os.environ["ASSET_NAME"]
NOTES = os.environ.get("NOTES", "").strip()
BUNDLE = "com.burbn.instagram"
ROOT = Path.cwd()

def check(condition, message):
    if not condition:
        raise RuntimeError(message)

def gh_api(endpoint):
    return json.loads(subprocess.check_output(["gh", "api", endpoint]))

def read_permissions(app_path, main_info):
    privacy, entitlements = {}, set()
    for bundle in [app_path, *app_path.rglob("*.appex"), *app_path.rglob("*.app")]:
        plist_path = bundle / "Info.plist"
        if not plist_path.is_file():
            continue
        info = plistlib.loads(plist_path.read_bytes())
        privacy.update({k: v for k, v in info.items()
                        if "UsageDescription" in k and isinstance(v, str)})
        result = subprocess.run(
            ["codesign", "-d", "--entitlements", ":-", str(bundle)],
            capture_output=True, check=False)
        check(result.returncode == 0, f"Cannot inspect entitlements: {bundle.name}: {result.stderr.decode(errors='replace')}")
        if result.stdout.strip():
            ent = plistlib.loads(result.stdout)
            check(isinstance(ent, dict), "Unexpected entitlement format")
            entitlements.update(ent)
    return {"entitlements": sorted(entitlements - {"application-identifier", "com.apple.developer.team-identifier"}),
            "privacy": dict(sorted(privacy.items()))}

def extract_icon(app_path, info):
    primary_names = []
    for key in ("CFBundleIcons", "CFBundleIcons~ipad"):
        primary_names.extend(info.get(key, {}).get("CFBundlePrimaryIcon", {}).get("CFBundleIconFiles", []))
    primary_names.extend(info.get("CFBundleIconFiles", []))
    if info.get("CFBundleIconFile"):
        primary_names.append(info["CFBundleIconFile"])
    prefixes = [Path(n).stem.lower() for n in primary_names]
    candidates = []
    for path in app_path.glob("*.png"):
        name = path.stem.lower()
        if not (any(name.startswith(p) for p in prefixes) or name.startswith(("appicon", "icon"))):
            continue
        with path.open("rb") as f:
            header = f.read(64)
        idx = header.find(b"IHDR")
        if header.startswith(b"\x89PNG\r\n\x1a\n") and idx >= 0 and len(header) >= idx + 12:
            w, h = struct.unpack(">II", header[idx+4:idx+12])
            if w and h:
                candidates.append((w*h, path))
    for _, path in sorted(candidates, reverse=True):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "icon.png"
            result = subprocess.run(["sips", "-s", "format", "png", str(path), "--out", str(out)], capture_output=True)
            if result.returncode == 0 and out.is_file():
                (ROOT / "icon.png").write_bytes(out.read_bytes())
                return True
    return False

def main():
    check(re.fullmatch(r"[A-Za-z0-9._-]+\.ipa", NAME, flags=re.I), "Use a simple IPA asset filename")
    release = gh_api(f"repos/{REPO}/releases/tags/{urllib.parse.quote(TAG, safe='')}")
    check(not release["draft"] and release.get("published_at"), "Release must be published")
    assets = [a for a in release["assets"] if a["name"] == NAME and a["state"] == "uploaded"]
    check(len(assets) == 1, "Expected exactly one uploaded IPA asset")
    asset = assets[0]
    url = asset["browser_download_url"]
    expected_url = f"https://github.com/{REPO}/releases/download/{urllib.parse.quote(TAG, safe='')}/{urllib.parse.quote(NAME, safe='')}"
    check(url == expected_url, "Unexpected public asset URL")
    with tempfile.TemporaryDirectory() as tmp:
        ipa = Path(tmp) / "app.ipa"
        digest = hashlib.sha256()
        size = 0
        req = urllib.request.Request(url, headers={"User-Agent": "Sparkle-source-verifier", "Accept-Encoding": "identity"})
        # Deliberately no Authorization header: subscribers must be able to download publicly.
        with urllib.request.urlopen(req, timeout=180) as response, ipa.open("wb") as out:
            check(response.status == 200, "Public asset did not return HTTP 200")
            length = response.headers.get("Content-Length")
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            if length is not None:
                check(int(length) == size, "Content-Length mismatch")
        check(size == asset["size"] and size > 0, "GitHub asset size mismatch")
        sha = digest.hexdigest()
        if asset.get("digest"):
            check(asset["digest"].lower() == "sha256:" + sha, "GitHub SHA-256 mismatch")
        with zipfile.ZipFile(ipa) as z:
            for member in z.infolist():
                p = PurePosixPath(member.filename)
                check(not p.is_absolute() and ".." not in p.parts and "\\" not in member.filename, "Unsafe archive path")
                # Reject links to prevent writes outside the temporary extraction directory.
                check((member.external_attr >> 16) & 0o170000 != 0o120000, "Unexpected archive symlink")
            check(z.testzip() is None, "IPA ZIP integrity check failed")
            matches = [n for n in z.namelist() if re.fullmatch(r"Payload/[^/]+\.app/Info\.plist", n)]
            check(len(matches) == 1, "Expected one primary application Info.plist")
            info = plistlib.loads(z.read(matches[0]))
            check(info.get("CFBundleIdentifier") == BUNDLE, "IPA bundle identifier mismatch")
            version = info["CFBundleShortVersionString"]
            build = info["CFBundleVersion"]
            check(isinstance(version, str) and isinstance(build, str) and version and build, "Missing version or build")
        check(TAG == "v" + version or TAG.startswith("v" + version + "-"), "Tag must match actual app version (optional suffix for distinct builds)")
        unpacked = Path(tmp) / "unpacked"
        subprocess.run(["ditto", "-x", "-k", str(ipa), str(unpacked)], check=True)
        app_path = unpacked / PurePosixPath(matches[0]).parent
        permissions = read_permissions(app_path, info)
        has_icon = extract_icon(app_path, info)
        entry = {"version": version, "buildVersion": build,
                 "date": release["published_at"][:10],
                 "localizedDescription": NOTES or release.get("body") or f"Instagram {version} (Sparkle)",
                 "downloadURL": url, "size": size, "sha256": sha}
        if info.get("MinimumOSVersion"):
            entry["minOSVersion"] = info["MinimumOSVersion"]
        source_path = ROOT / "source.json"
        source = json.loads(source_path.read_text())
        apps = source["apps"]
        app = next((a for a in apps if a["bundleIdentifier"] == BUNDLE), None)
        if app is None:
            app = {"name": "Instagram (Sparkle)", "bundleIdentifier": BUNDLE,
                   "developerName": "efibalogh", "subtitle": "Instagram with Sparkle",
                   "localizedDescription": "Instagram with the Sparkle tweak. Unofficial distribution.",
                   "category": "social", "versions": []}
            apps.insert(0, app)
        if has_icon or (ROOT / "icon.png").is_file():
            app["iconURL"] = f"https://raw.githubusercontent.com/{REPO}/main/icon.png"
        # Retain permissions for previously listed builds as well.
        old = app.get("appPermissions", {})
        app["appPermissions"] = {
            "entitlements": sorted(set(old.get("entitlements", [])) | set(permissions["entitlements"])),
            "privacy": {**old.get("privacy", {}), **permissions["privacy"]}}
        app["versions"] = [entry] + [v for v in app["versions"]
            if (v["version"], v.get("buildVersion")) != (version, build)]
        # AltStore Classic and older signer compatibility fields.
        app.update(version=version, versionDate=entry["date"],
                   versionDescription=entry["localizedDescription"], downloadURL=url, size=size)
        encoded = json.dumps(source, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        json.loads(encoded)
        source_path.write_text(encoded, encoding="utf-8")
        print(json.dumps(entry, indent=2))

if __name__ == "__main__":
    main()
