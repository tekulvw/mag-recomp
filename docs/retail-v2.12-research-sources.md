# MAG 2.12 research sources and file identities

These references document package provenance, version history and observed file
identities for research and personal use. The installer accepts local game inputs;
this page is not a download-provider configuration. URLs and checksums identify
material and do not establish permission to redistribute it. No game files, keys
or licenses are included here.

Checked **December 2, 2026**. The [machine-readable reference](retail-v2.12-research-sources.json)
records the hash scope for each artifact. Availability can change independently of
its recorded identity.

## Sony-hosted packages

Sony's [digital-release announcement](https://blog.playstation.com/2010/12/20/mag-full-game-trial-on-december-21/) states that the downloadable edition
includes patches through v2.10. Inspection of the US package's `PARAM.SFO` agrees:
`TITLE_ID=NPUA70126`, `APP_VER=02.10`. Its separate generic `VERSION=01.00` field does
not make this a retail v1.0 disc image.

| Artifact | Title ID | Bytes | Research source |
| --- | --- | ---: | --- |
| Sony US digital base 2.10 | `NPUA70126` | 5,004,977,504 | [Sony package](http://ares.dl.playstation.net/cdn/UP9000/NPUA70126_00/ffMzBBXDedxaPJJXeHVGyqzoAzeEuJMYHACcAZrhSEBHJTjJiWYwbIMmIMZEmHexcULizPuvVaMMoQZbCNhINAECmlcBMeWxacuvH.pkg) |
| Sony US disc executable update 2.12 | `BCUS98110` | 36,198,816 | [Sony package](http://b0.ww.np.dl.playstation.net/tppkg/np/BCUS98110/BCUS98110_T14/3f7843c709299fdc/UP9000-BCUS98110_00-MAGPATCH00000001-A0212-V0100-PE.pkg) |
| Interdiction US package | `BCUS98110` | 451,016,768 | [Sony package](http://zeus.dl.playstation.net/cdn/UP9000/BCUS98110_00/7DAiuXnkXt2OlE48c46YXcxxnnXufDoob1uOQttQfT0PQHj2et2UyyryweY416SRiOaKrd6y9rRi1vm1VIy8tQhxIuKooTvTY9l9k.pkg) |
| Escalation US package | `BCUS98110` | 462,729,424 | [Sony package](http://zeus.dl.playstation.net/cdn/UP9000/BCUS98110_00/nMyE4LMMe1U0Hoy92G4Aeg9KQIY3UyRVq0UvNOs8iG51o86hl0h8gBbMpgTIArkwjIKVwh1cdG1bdE97MtxorxH8SSYhbUYA8Plml.pkg) |

The following are **complete-file SHA-256 identities**, not prefix or extracted-file
hashes. The digital base hash was computed by streaming the complete current Sony
response without retaining the package. The other three were recomputed from the
complete preserved local packages; the current Sony headers independently matched
their content IDs and declared sizes.

| Artifact | SHA-256 |
| --- | --- |
| Sony US digital base 2.10 | `d83bd9db5ac708b4c179d6dfb55d53caca31ac7975450c165bf2b93476f55522` |
| Sony US disc executable update 2.12 | `428e422ef55955f8d6de4c9489250788d038c6e56bd9c5f9929358ce734670c3` |
| Interdiction US package | `8db19ad2cd3e4879d332f818e063ff5bcef966561ca67e1d198bd08c68251e9d` |
| Escalation US package | `f8d3abdef305a79dbe91ea2a70fb483d12de32326b160949879d04f98f3f0fbb` |

The mission-pack content IDs are `UP9000-BCUS98110_00-MAGPOWERPACK0001` and
`UP9000-BCUS98110_00-MAGPOWERPACK0002`. The disc executable update is
`UP9000-BCUS98110_00-MAGPATCH00000001`; it is separate from the four asset archives
below. These package identities document inputs; they are not a claim that every
listed edition or combination is supported by the installer.

## Third-party preserved installation

The Internet Archive [MAG Recovered PKGs for Archiving collection](https://archive.org/details/MAG-Recovered-PKGs-For-Archiving)
contains JumpSuit's preserved digital-edition installation labelled 2.12:

- [NPUA70126_JumpSuit_Dump_MAG_2.12.zip](https://archive.org/download/MAG-Recovered-PKGs-For-Archiving/MAG%20Archives/MAG%20JumpSuit%202.12%20Dump/NPUA70126_JumpSuit_Dump_MAG_2.12.zip), **4,770,031,379 bytes**.
- [Archive metadata API](https://archive.org/metadata/MAG-Recovered-PKGs-For-Archiving).
- **Archive-reported full-ZIP SHA-1:** `7bc6e47a8093c0191661807a2024342e08523ca7`.

The complete ZIP was not downloaded or independently hashed. Its SHA-1 above is
reported by the archive, not a locally verified SHA-256. The remote ZIP directory
was inspected, and the complete bytes of its final two patch members were fetched
through bounded byte ranges. Their SHA-256 and ZIP CRC32 values matched the
preserved local files. The exact member paths are recorded in the JSON reference.
This does not validate every ZIP member or qualify the digital dump as a supported
installer input.

This is a **third-party preservation reference**, distinct from Sony-hosted
packages. The item's metadata carries a CC0 label; the uploader's authority to
apply that label to the proprietary game content has not been verified.

## Patch archive identities

The disc preparation profile requires this ordered chain. All SHA-256 values below
were recomputed from complete preserved local files and agree with the
[installer's local-input catalog](../installer/profiles/retail-v2.12-updates.json).

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `patch_r000000_445230.psarc` | 1,397,283,797 | `9039e71359bb253cc64ebcb0350e7ab511b62c3fcb48164d08328cf3be65f61e` |
| `patch_r445230_465304.psarc` | 163,343,555 | `e257098c92b144c20fa8cb216ba48dbfd6d4ba749bb4ce6d28ed2312cbb8a7bc` |
| `patch_r465304_467225.psarc` | 684,130 | `2ab2276a7c0376d908f1233b5a867dabcfc6a2b18621970fc1b9a659582216eb` |
| `patch_r467225_489979.psarc` | 40,166,221 | `b5aa3361c57ba1c021b4caf705ba549b223a9503d77b282c7562c85237964b4d` |

The final two members independently verified inside the JumpSuit ZIP are:

- `USRDIR/patches/patch_r465304_467225.psarc`, ZIP CRC32 `f4cd4e15`.
- `USRDIR/patches/patch_r467225_489979.psarc`, ZIP CRC32 `18aa6232`.

The digital 2.10 package also contains archives with the **first two filenames**,
but their bytes differ from the disc variants: their sizes are 1,356,861,654 and
161,377,260 bytes. They must not be substituted for the disc-profile inputs merely
because their filenames match. The final two archives advance content level
`465304` through `467225` to `489979`.

This investigation has not recovered a verified original Sony delivery URL for
the final two asset archives. That is a bounded research result, not proof that
every official copy or endpoint has disappeared. See the
[local preparation guide](retail-v2.12-preparation.md) for the supported disc
layout; this reference does not add a digital-edition or arbitrary ZIP importer.

## Additional digital-update endpoint research

A separate [US digital 2.12 executable-update package](http://b0.ww.np.dl.playstation.net/tppkg/np/NPUA70126/NPUA70126_T1/440ba5a4e5601131/UP9000-NPUA70126_00-DOWNLOADMAG00001-A0212-V0100-PE.pkg) was
recovered during endpoint research. It is **not an accepted installer input**.
The complete current response was 39,499,616 bytes and had:

- SHA-256: `215aaebeb31d111ff8eeaec660126f590aad6ac362a5739fafed32e5724d4387`.
- SHA-1: `eb8cab4ede1d3389e63217b0804c1b98e6aa60e7`.

That SHA-1 differs from the earlier recovered manifest's
`ca4c3a5cdc6bc26a13fb5a4abf11d6279172462d`. The earlier manifest was retrieved with
unverified TLS after certificate validation failed. The discrepancy remains
unresolved; neither value is silently promoted into a trusted installer profile.
This executable-update endpoint does not establish an official delivery URL for
the missing asset archives.

## Checking local files

Hash the complete local file and compare the result with the matching artifact's
recorded size and hash scope. On macOS/Linux:

```sh
shasum -a 256 "/path/to/local-file.pkg"
```

On Windows PowerShell:

```powershell
Get-FileHash -Algorithm SHA256 "C:\path\to\local-file.pkg"
```

Use SHA-1 only when comparing the archive-reported ZIP SHA-1 above. A local match
identifies the recorded bytes; it does not establish package entitlement,
redistribution permission or compatibility with every build target.
