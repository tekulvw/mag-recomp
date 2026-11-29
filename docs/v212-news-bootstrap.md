# Private 2.12 news bootstrap preparation

With Python 3.11+, `tools/v212_news_bootstrap.py` prepares an independent diagnostic archive fragment
and two receipts. It does not install files, run MAG, contact HTTP or select a server.
It is narrowly qualified for the recorded 2.12 connected archive and prior settings
receipt identified by the hashes in its `PROFILE`. Other inputs fail closed.

Supply a canonical `http://` URL with a literal RFC1918 or loopback IPv4 address,
implicit port 80 and a nonempty clean path prefix. The entire base URL must be
**exactly 34 ASCII bytes**, with no final slash, query, fragment, user information,
explicit port, percent escaping or path traversal. The URI is an argument; no real
deployment address is built into the tool. For example, this loopback base is 34 bytes:

```sh
python3 tools/v212_news_bootstrap.py \
  --hdd-root /path/to/qualified/private-hdd0 \
  --settings-receipt /path/to/qualified/prepared-settings-receipt.json \
  --news-url http://127.0.0.1/news-bootstrap-01 \
  --output local/news-bootstrap-preparation
```

The output must be fresh and either outside Git or explicitly ignored. It contains
only `hdd0/game/BCUS98110/USRDIR/tpps.psarc.sdat`, `prepared-settings-receipt.json`
and `news-bootstrap-receipt.json`. This is a prepared archive fragment, not a complete
HDD installation. Input files and the existing installation remain untouched.

The preparation verifies the old archive and connected settings receipt, then changes
only the live `NewsURL` string in both the compiled NewsProperties resource and the
loose news script. Both payloads retain their lengths. The compiled resource's class,
name token, bounded record, existing string-length metadata and slot are checked.
The QA URL, selector, index, interval and every other payload byte remain unchanged.
Updating both carriers avoids assuming which resource representation has priority.

The compiled member spans 15 PSARC blocks. `psarc.replace_same_size_blocks` appends
replacement blocks, changes only the target's offset and existing size-table entries,
rejects shared target block indices and verifies every decoded member. The existing
one-block `psarc.replace` keeps its original restrictions.

After both news edits, the tool reapplies the identical current settings payload using
the existing one-block replacement operation. The new flat settings receipt names the
news intermediate as its source, the final archive as output and the unchanged settings
member hash as both before and after. Its 743-unrelated-member claim is relative to that
intermediate. It carries forward the validated destination, account and ticket metadata.
The aggregate news receipt instead records two changed decoded members and 742 unchanged
ones relative to the original 744-entry archive, including its name-list entry.

The news receipt binds the approved original archive and prior settings receipt, both
news-member proofs, all three append steps, the intermediate/final hashes and the new
flat settings receipt. Small reversible TOC-edit records let validation reconstruct the
approved original archive from the final archive's retained prefix. It then checks
every final decoded member against that original and the two precise URL substitutions.
Changing receipt hashes alone cannot authorize changes to unrelated resources.

The pure `validate_prepared_news(hdd_root, settings_receipt_path, news_receipt_path)`
returns `target`, `archive_sha256`, `settings_receipt_sha256`, `news_receipt_sha256`,
`source_archive_sha256`, `prior_settings_receipt_sha256`, `settings_member_sha256`,
`news_url` and `http_route`. The latter is exactly `{method: GET, scheme: http,
host: <literal IPv4>, port: 80, path: <prefix>/index.xml}`. It calls the existing
`validate_archive_settings` unchanged. A launch harness must separately bind this
exact route to the server owner's readiness record; preparation authorizes no network
request or installation. Archive adoption and any live server work remain owner actions.
