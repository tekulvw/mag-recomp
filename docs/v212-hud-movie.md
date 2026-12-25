# Retail 2.12 movie drawing measurement

Count accepted engine updates. In each armed interval draw normally except on
multiples of N, starting with picture N. Omit every invocation of the movie
draw in such a picture. Count a picture once when its first movie is requested.
Leave the update, renderer start, nonmovie elements, list closure and buffer
rotation alone. No list is saved or reused. Expect flicker, possibly including
the sight. Check the scope, hit marker, damage, map, markers and indicators.

Use an existing validated 2.12 mage_g lift after controls and render stages
as BASE and its configured engine build as BUILD. Prepare a fresh ignored
copy. It includes the hashed helper and requires no new lift or SDK change.

```sh
python3 -m tools.v212_hud_movie "$BASE" generated/hud-lab
cmake -S . -B "$BUILD" -DRECOMP_DIR="$PWD/generated/hud-lab"
nice -n 15 cmake --build "$BUILD" --parallel 2
export MAG_HUD_MOVIE_SKIP=2 MAG_HUD_MOVIE_ARM="$PWD/runs/hud.arm"
```

Start with the file absent. Create it during a warmed match, remove it before
menus. Skipping requires both a positive interval and an existing regular file
at `MAG_HUD_MOVIE_ARM`. Without either, all movies draw. Each time the file
appears the cadence restarts. N=1 suppresses every armed picture with movies.
Preparation checks one movie definition and one accepted update seam. The
movie caller dispatches indirectly. Reprepare after source edits.
Restore RECOMP_DIR to BASE for an uninstrumented build.

The report gives the accepted update number, its skip bit and cumulative
drawn and skipped counts for armed pictures with movies. File checks occur
once per accepted update while the switch is enabled. With it disabled the
prepared build only tests a cached flag there and at each movie entry.

Run `python3 -m unittest tests.test_v212_hud_movie`. Compare repeated warmed
runs, separating drawn and skipped pictures. Stop below 1 ms saved on main
per picture averaged over both, or if slow pictures fail to improve.
