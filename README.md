# Phoen7x's Sparkle Repo

An unofficial AltStore-format source for Instagram with [Sparkle](https://github.com/efibalogh/sparkle-ig). Not affiliated with Meta or Instagram.

## Subscribe

`https://raw.githubusercontent.com/Phoen7x/sparkle-source/main/source.json`

The catalogue is intentionally empty until a complete published IPA has passed validation.

## Publish a version

Only upload an IPA if you are authorized to redistribute it.

1. Rename the complete IPA to `SparkleIG.ipa`.
2. Create a GitHub Release tagged `v<actual Instagram version>` (for example `v457.0.0`), attach the IPA, and publish it. Use a unique suffix for a distinct build of the same version.
3. In Actions, select **Update AltStore source**, then **Run workflow** on main.
4. Enter the exact release tag and asset filename and optional notes.
5. Check the workflow logs. The workflow downloads the public asset without authentication, validates its size, ZIP integrity, bundle ID, actual version and SHA-256, extracts the permissions and icon where available, and updates the catalogue. It retains prior versions and replaces duplicate version/build entries.

Do not commit IPA files to the Git tree. The workflow never executes the downloaded application.
