# Retail 2.12 record clear experiment

Only the end-of-picture call from 001A0CBC returning to 001A0D78 qualifies.
Leave the TOC stub intact. At 00AFA928 accept a zero value, 0x1D0000 bytes
and a 128-byte aligned ordinary guest allocation. Learn the single pool address
on the first eligible call. Refuse changes, probes, protected or missing pages,
GCM PUT overlap and any prior coherence mark. Fall back before writing anything.

After the joins the pool is assumed idle and mapped throughout. Fill once,
order the stores before a fresh check of all 14,848 lines, and notify under
the runtime lock for each new mark, as for MFC PUT. Never redo a store.
Publish with a release fence. Leave the destination result intact. This can
break an outstanding reservation. It cannot undo a competing commit or
make a concurrent reader safe. Investigate any late mark before adoption.

From the project root set BASE to the existing validated mage_g lift (after
controls and any render stages), BUILD to its configured engine build directory.
Use a fresh ignored directory for the experimental copy.

```sh
python3 -m tools.v212_bulk_clear "$BASE" generated/clear-lab
cmake -S . -B "$BUILD" -DRECOMP_DIR="$PWD/generated/clear-lab"
nice -n 15 cmake --build "$BUILD" --parallel 2
```

No new lift or runtime change. The preparation checks engine, lifter, output
hashes and unique seams and adds the helper as a hashed C++ unit. Repeat
preparation into a new directory after source changes. Restore RECOMP_DIR to
BASE for an uninstrumented build. Only MAG_BULK_CLEAR=1 enables the experiment.

An aligned call with the right size and value at a different pool address
counts as a match and a fallback. The learned address stays fixed.
The same address can acquire a write watch, lose write permission or have
pages decommitted between pictures. The runtime's watch flag is process-wide.
Its clean-since query needs a watched epoch and the DMA commit cache cannot
prove current permissions. Recheck every region with VirtualQuery each time,
along with the live probe and GCM gates. The pool must remain stable during
the call itself.

Each picture reports matches, marks, late marks and fallbacks. `ns` includes
the stub, drain and original work. `checks_ns` covers eligibility, both scans
and notifications. It includes `map_ns`, the region walk (Linux reads
`/proc/self/maps`). `fill_ns` covers only the bulk fill and ordering fence,
zero on fallback. Redirect stderr to a local file during runs.
Expect one match with zero marks and zero fallbacks. With the switch off the
prepared build tests a cached flag at each fill entry, twice around the selected
call and once at the reporting point. It never enters the helper.

Run `python3 -m unittest tests.test_v212_bulk_clear`. Compare repeated warmed
runs with identical FAST_ACCESSORS settings. Stop below 0.5 ms saved on main
per picture, on interference with the pool, or on any output mismatch.
