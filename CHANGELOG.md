# Changelog

## [0.24.1](https://github.com/tekulvw/mag-recomp/compare/v0.24.0...v0.24.1) (2027-01-02)


### Bug Fixes

* **build:** write the build receipt from long Windows folders with a space ([#639](https://github.com/tekulvw/mag-recomp/issues/639)) ([7af00f2](https://github.com/tekulvw/mag-recomp/commit/7af00f206af4b23b865dff239b60f200bcdeac1c))

## [0.24.0](https://github.com/tekulvw/mag-recomp/compare/v0.23.0...v0.24.0) (2026-12-28)


### Features

* **render:** make rendering resolution work on retail 2.12 ([#636](https://github.com/tekulvw/mag-recomp/issues/636)) ([f8cba51](https://github.com/tekulvw/mag-recomp/commit/f8cba517e526dfe85c3b7485c97f7b4666d6d693))


### Bug Fixes

* **sdk:** keep old depth buffers from overwriting textures on retail 2.12 ([#637](https://github.com/tekulvw/mag-recomp/issues/637)) ([c35abf8](https://github.com/tekulvw/mag-recomp/commit/c35abf8922b78117d352825aed6328106ac79416))

## [0.23.0](https://github.com/tekulvw/mag-recomp/compare/v0.22.1...v0.23.0) (2026-12-27)


### Features

* **controls:** aim mounted guns with a free marker on retail 2.12 ([#630](https://github.com/tekulvw/mag-recomp/issues/630)) ([ef5a1b4](https://github.com/tekulvw/mag-recomp/commit/ef5a1b49bfbba935486dddb2b3485ac08a20a260))
* **display:** show more of the scene in wide windows on retail 2.12 ([#631](https://github.com/tekulvw/mag-recomp/issues/631)) ([46abacf](https://github.com/tekulvw/mag-recomp/commit/46abacfb5ca4fde4654ab4021c65f1a26b1ad51f))
* **settings:** add a field of view setting for retail 2.12 ([#629](https://github.com/tekulvw/mag-recomp/issues/629)) ([eb9bc2a](https://github.com/tekulvw/mag-recomp/commit/eb9bc2a29226b8b8db2306a80455f83c6fd2bff8))
* **settings:** add an edge smoothing switch for retail 2.12 ([#625](https://github.com/tekulvw/mag-recomp/issues/625)) ([a4b3f9b](https://github.com/tekulvw/mag-recomp/commit/a4b3f9b27af3c8ec2a09f697d6530faba55ab976))
* **settings:** choose how the mouse aims mounted guns on retail 2.12 ([#632](https://github.com/tekulvw/mag-recomp/issues/632)) ([4681088](https://github.com/tekulvw/mag-recomp/commit/46810889f84e4161017b3a5ee314749fd477c58c))

## [0.22.1](https://github.com/tekulvw/mag-recomp/compare/v0.22.0...v0.22.1) (2026-12-27)


### Bug Fixes

* **controls:** let the mouse aim mounted guns on retail v1.0 ([#626](https://github.com/tekulvw/mag-recomp/issues/626)) ([d20e989](https://github.com/tekulvw/mag-recomp/commit/d20e9898efcafa4a88d9f7748be5c2ff005e5887))
* **controls:** start with a controls file from a newer version ([#633](https://github.com/tekulvw/mag-recomp/issues/633)) ([b646c04](https://github.com/tekulvw/mag-recomp/commit/b646c04302c84e76f6baeb82ee37869f5d064b24))
* **windows:** show start messages in front of other windows ([#620](https://github.com/tekulvw/mag-recomp/issues/620)) ([b029599](https://github.com/tekulvw/mag-recomp/commit/b029599213a53e01da06e2fc5f352815483e8ca9))

## [0.22.0](https://github.com/tekulvw/mag-recomp/compare/v0.21.0...v0.22.0) (2026-12-26)


### Features

* **player:** reuse one sign-in ticket within a session ([#606](https://github.com/tekulvw/mag-recomp/issues/606)) ([9bf8413](https://github.com/tekulvw/mag-recomp/commit/9bf84135ecead3459ff3dd8b5d7bc02d3009b24f))
* **settings:** keep a copy of the settings a save replaces ([#612](https://github.com/tekulvw/mag-recomp/issues/612)) ([1705f56](https://github.com/tekulvw/mag-recomp/commit/1705f5607e3f401eb78ac81c374e43d3d206274f))


### Bug Fixes

* **launcher:** let the game replace a damaged disk cache ([#608](https://github.com/tekulvw/mag-recomp/issues/608)) ([e0b5360](https://github.com/tekulvw/mag-recomp/commit/e0b5360470bb8c29eba5d62e5b06371c1d718721))
* **launcher:** say when the game server could not be reached ([#601](https://github.com/tekulvw/mag-recomp/issues/601)) ([78f9429](https://github.com/tekulvw/mag-recomp/commit/78f9429c02be0eca1cbbaf0d941ac9a84ba78d7c))
* **player:** delete the waiting sign-in ticket when MAG closes ([#605](https://github.com/tekulvw/mag-recomp/issues/605)) ([70ad6a8](https://github.com/tekulvw/mag-recomp/commit/70ad6a8bd07d36116f2b70eab40ea65b72f96764))
* **sdk:** fix letters missing from retail 1.0 text for a few pictures ([#609](https://github.com/tekulvw/mag-recomp/issues/609)) ([fb47cf3](https://github.com/tekulvw/mag-recomp/commit/fb47cf3c6bf90b4f9da39890364895a5e42436c6))
* **sdk:** keep retail 2.12 running while its window is covered on Linux ([#622](https://github.com/tekulvw/mag-recomp/issues/622)) ([105a8c3](https://github.com/tekulvw/mag-recomp/commit/105a8c37e1b510895ce62c45915b4a0457f15b91))
* **sdk:** stop retail 2.12 from freezing while a match loads ([#619](https://github.com/tekulvw/mag-recomp/issues/619)) ([771a878](https://github.com/tekulvw/mag-recomp/commit/771a8789ca5d2967467ce58ec99f31ee08f4e395))
* **settings:** close a leftover settings window on Linux when the game ends ([#596](https://github.com/tekulvw/mag-recomp/issues/596)) ([2fa5e33](https://github.com/tekulvw/mag-recomp/commit/2fa5e33faa3a2b527e42edbcdd193370bec9526e))


### Performance

* **cmake:** use the fast guest memory accessors for retail 2.12 on Linux ([#616](https://github.com/tekulvw/mag-recomp/issues/616)) ([06bc16d](https://github.com/tekulvw/mag-recomp/commit/06bc16de6da0069f2a91b01fa7c4ffcc6d0243c6))

## [0.21.0](https://github.com/tekulvw/mag-recomp/compare/v0.20.0...v0.21.0) (2026-12-25)


### Features

* **controls:** draw keys over the button pictures in menus and HUD movies ([#582](https://github.com/tekulvw/mag-recomp/issues/582)) ([9df84ae](https://github.com/tekulvw/mag-recomp/commit/9df84aeb11bc480450c2e967637362d47fa856c8))
* **controls:** show keys in 2.12's localized prompt texts ([#584](https://github.com/tekulvw/mag-recomp/issues/584)) ([a6536da](https://github.com/tekulvw/mag-recomp/commit/a6536daf916c1d8ff3777e152b661d817da7b392))
* **controls:** show keys on every textured button picture ([#583](https://github.com/tekulvw/mag-recomp/issues/583)) ([cd38800](https://github.com/tekulvw/mag-recomp/commit/cd38800a4350ce1c0fbe2c6059ce6432c783d045))


### Bug Fixes

* **controls:** let Escape open and close the 2.12 pause menu ([#590](https://github.com/tekulvw/mag-recomp/issues/590)) ([d029e19](https://github.com/tekulvw/mag-recomp/commit/d029e1951cfc09bbaee7e57b7ce45a5bbe7725a9))
* **controls:** let the arrow keys work the 2.12 tactical menu ([#593](https://github.com/tekulvw/mag-recomp/issues/593)) ([cb8f51e](https://github.com/tekulvw/mag-recomp/commit/cb8f51ec4c06f349aeca79d1ad1e1340406ef332))
* **edgegeom:** keep leaf positions consistent across passes during ring pressure ([#615](https://github.com/tekulvw/mag-recomp/issues/615)) ([e78e799](https://github.com/tekulvw/mag-recomp/commit/e78e799d08e8d5150301c7569251651b83db3199))
* **edgegeom:** wait for room in the vertex ring and wake at once ([#618](https://github.com/tekulvw/mag-recomp/issues/618)) ([0e8580f](https://github.com/tekulvw/mag-recomp/commit/0e8580ffa3626b4dc9e1a5e88ffd3c3d50e65a6c))
* **input:** pump the window for every displayed frame, also at 60 Hz ([#589](https://github.com/tekulvw/mag-recomp/issues/589)) ([733e260](https://github.com/tekulvw/mag-recomp/commit/733e26037451aa637251a436e600ee13a11dec69))
* **installer:** accept MAG closing while the updater checks on it ([#597](https://github.com/tekulvw/mag-recomp/issues/597)) ([5d513c1](https://github.com/tekulvw/mag-recomp/commit/5d513c14f971610e2f41f299097fd566aeb32821))
* **installer:** package MAG on Linux with Ubuntu 24.04's clang ([#586](https://github.com/tekulvw/mag-recomp/issues/586)) ([55efd00](https://github.com/tekulvw/mag-recomp/commit/55efd00f888f8f910448db74e0a77d8212b1c4ef))
* **installer:** say how to replace a MAG too old to update ([#592](https://github.com/tekulvw/mag-recomp/issues/592)) ([2b326d0](https://github.com/tekulvw/mag-recomp/commit/2b326d036cea1daa84643a05943624131f6ea246))
* **linux:** show launch errors in a window after a double-click ([#604](https://github.com/tekulvw/mag-recomp/issues/604)) ([c443650](https://github.com/tekulvw/mag-recomp/commit/c44365030319d4e8378dea032a365b32b6c2cc22))
* **player:** look the game server's name up at every launch ([#603](https://github.com/tekulvw/mag-recomp/issues/603)) ([346e92a](https://github.com/tekulvw/mag-recomp/commit/346e92a6d49e273f5cd556be58b4da2f450a1cb3))
* **sdk:** fix letters missing from retail 2.12 text for a few pictures ([#602](https://github.com/tekulvw/mag-recomp/issues/602)) ([46ecbd5](https://github.com/tekulvw/mag-recomp/commit/46ecbd57c34728b52258fac15c263d129c5900c8))
* **sdk:** keep the game window after minimising on Windows ([#617](https://github.com/tekulvw/mag-recomp/issues/617)) ([b6406b8](https://github.com/tekulvw/mag-recomp/commit/b6406b80543d4a2949d5747b4c5a6960e7f3623e))
* **settings:** keep the settings when Escape is pressed in the problem box on Windows ([#611](https://github.com/tekulvw/mag-recomp/issues/611)) ([aa9bc92](https://github.com/tekulvw/mag-recomp/commit/aa9bc92be69a72815aee3f08206832c8edcaa830))
* wait for the frame-end job of retail 2.12 before its record is reused ([#598](https://github.com/tekulvw/mag-recomp/issues/598)) ([654d268](https://github.com/tekulvw/mag-recomp/commit/654d2682b4585ed3adc79a2d6b78568ff77092f4))


### Performance

* **controls:** read the prompt pictures' labels only when something changed ([#600](https://github.com/tekulvw/mag-recomp/issues/600)) ([8cb1129](https://github.com/tekulvw/mag-recomp/commit/8cb112916566aca95305cffec66f085f33996913))

## [0.20.0](https://github.com/tekulvw/mag-recomp/compare/v0.19.0...v0.20.0) (2026-12-24)


### Features

* **installer:** warn when an add-on pack PKG holds damaged files ([#576](https://github.com/tekulvw/mag-recomp/issues/576)) ([9efaf20](https://github.com/tekulvw/mag-recomp/commit/9efaf20fa2c3a5d3c21d6c22a41664c0d805c62e))
* **v212:** parse Escalation rows in the pool census ([#574](https://github.com/tekulvw/mag-recomp/issues/574)) ([a6fa3a2](https://github.com/tekulvw/mag-recomp/commit/a6fa3a2deeac32498a675b3fc3a4211c5004124c))
* **v212:** parse Interdiction rows in the pool census ([#573](https://github.com/tekulvw/mag-recomp/issues/573)) ([2037129](https://github.com/tekulvw/mag-recomp/commit/20371294d471764ba2f92028ca912a8b020954c5))
* **v212:** report a level that loads without its ground ([#575](https://github.com/tekulvw/mag-recomp/issues/575)) ([e606770](https://github.com/tekulvw/mag-recomp/commit/e6067708a6c09ef58ebe920563b01093e81586f2))


### Bug Fixes

* **controls:** let the keyboard continue from the 2.12 round results ([#579](https://github.com/tekulvw/mag-recomp/issues/579)) ([446c69b](https://github.com/tekulvw/mag-recomp/commit/446c69b8b601d467199b38f38870c9ca5fd51bbc))
* **controls:** make aim assist follow the device in use, also on 2.12 ([#581](https://github.com/tekulvw/mag-recomp/issues/581)) ([5b88b9b](https://github.com/tekulvw/mag-recomp/commit/5b88b9b69bd91291cb1758eb5998e201f277c5ef))
* **controls:** show the bound smoke key in the 2.12 driver's seat ([#580](https://github.com/tekulvw/mag-recomp/issues/580)) ([3ae86a8](https://github.com/tekulvw/mag-recomp/commit/3ae86a8ca2e3e50e16ff76697b91d5c646655e79))
* **v212:** call a map's files damaged when their size is wrong ([#578](https://github.com/tekulvw/mag-recomp/issues/578)) ([1e3e8bf](https://github.com/tekulvw/mag-recomp/commit/1e3e8bfe2c10189d1100447a0ff02ac56c89fa03))
* **v212:** read objective triggers only from the objective's own array ([#571](https://github.com/tekulvw/mag-recomp/issues/571)) ([bf09d3b](https://github.com/tekulvw/mag-recomp/commit/bf09d3b14e2ab9504f7c235d2762dedbb5653bd0))
* **v212:** say why a level's ground is missing instead of blaming its files ([#577](https://github.com/tekulvw/mag-recomp/issues/577)) ([071d052](https://github.com/tekulvw/mag-recomp/commit/071d052a894c7c6a53b410496b1b82e313585492))

## [0.19.0](https://github.com/tekulvw/mag-recomp/compare/v0.18.1...v0.19.0) (2026-12-17)


### Features

* **installer:** a lab-only 2.12 render adapter engine option ([#509](https://github.com/tekulvw/mag-recomp/issues/509)) ([ab7fad1](https://github.com/tekulvw/mag-recomp/commit/ab7fad1025f5492e6950fa2ffaf04d7b13f80aaf))
* **render:** a lab-only option to build the observer adapter on retail 2.12 ([#495](https://github.com/tekulvw/mag-recomp/issues/495)) ([d07fb00](https://github.com/tekulvw/mag-recomp/commit/d07fb00198b16fedb412cd4e90413d4bc1ad2550))
* **render:** a lab-only stage-1 Main submission hook on retail 2.12 ([#512](https://github.com/tekulvw/mag-recomp/issues/512)) ([e435395](https://github.com/tekulvw/mag-recomp/commit/e43539536db1f2d6d2805e703c37dafb62fb50f4))
* **render:** a retail 2.12 stream terminal writer for owned flush runs ([#505](https://github.com/tekulvw/mag-recomp/issues/505)) ([97548ea](https://github.com/tekulvw/mag-recomp/commit/97548ea37936b90919009307cba536df324b6fae))
* **render:** add lab capture switches for the 2.12 Main setup banks, generation flag and lighting sources ([#541](https://github.com/tekulvw/mag-recomp/issues/541)) ([519f555](https://github.com/tekulvw/mag-recomp/commit/519f5558f7f8c38f39446c8ba61f311815dd8e33))
* **render:** apply the generation guard to Main's group-13 and group-15 producers ([#535](https://github.com/tekulvw/mag-recomp/issues/535)) ([088f1c2](https://github.com/tekulvw/mag-recomp/commit/088f1c2bd61bb82c701017985987bbb5511cd23d))
* **render:** bind material textures in the Main scene packet ([#500](https://github.com/tekulvw/mag-recomp/issues/500)) ([d87105f](https://github.com/tekulvw/mag-recomp/commit/d87105fe79fccdbac44c4f323190566de77c49c7))
* **render:** bind the retail 2.12 Main window's targets by surface key ([#526](https://github.com/tekulvw/mag-recomp/issues/526)) ([222befa](https://github.com/tekulvw/mag-recomp/commit/222befafe91226770a66a2a6e88c690d592f1b47))
* **render:** build the Main scene packet from an owned guest window ([#498](https://github.com/tekulvw/mag-recomp/issues/498)) ([4ab64ad](https://github.com/tekulvw/mag-recomp/commit/4ab64ad33eb8873c7d343e0a21b626843e8c21f9))
* **render:** commit a 2.12 Main packet with depth-colour steps through ABI5 ([#555](https://github.com/tekulvw/mag-recomp/issues/555)) ([44c1b79](https://github.com/tekulvw/mag-recomp/commit/44c1b797876b26c49c80ae79a9dc8c4be9d562b7))
* **render:** commit arm C on Vulkan into a hold taken at Main's arrival ([#549](https://github.com/tekulvw/mag-recomp/issues/549)) ([cb73536](https://github.com/tekulvw/mag-recomp/commit/cb7353600a5f95d10f6f1217f9a427ea46ae7ad0))
* **render:** commit the 2.12 Main packet on the ring watch's arrival ([#517](https://github.com/tekulvw/mag-recomp/issues/517)) ([dc24562](https://github.com/tekulvw/mag-recomp/commit/dc2456210eea53c94ef64592c49bf6d648c80c72))
* **render:** confirm Main's sort completion at the 2.12 flush submission ([#522](https://github.com/tekulvw/mag-recomp/issues/522)) ([3d974a9](https://github.com/tekulvw/mag-recomp/commit/3d974a9ed17003e3479353d7523e862c626088aa))
* **render:** copy the retail 2.12 Main window at the flush submission ([#514](https://github.com/tekulvw/mag-recomp/issues/514)) ([3e72231](https://github.com/tekulvw/mag-recomp/commit/3e72231898ecfe281c112fca97f639d3b7a116d6))
* **render:** derive depth planes as colour with an ABI5 packet step ([#540](https://github.com/tekulvw/mag-recomp/issues/540)) ([4e2b1e4](https://github.com/tekulvw/mag-recomp/commit/4e2b1e4c1ae0e339794506dfcf42858ef1257045))
* **render:** game-side owner for Main's native scene worker ([#502](https://github.com/tekulvw/mag-recomp/issues/502)) ([0a8d84a](https://github.com/tekulvw/mag-recomp/commit/0a8d84ad1129b571fd59d45c8bb3bcbe399de706))
* **render:** hand off a 2.12 stream terminal's position with the ring watch ([#510](https://github.com/tekulvw/mag-recomp/issues/510)) ([5230e58](https://github.com/tekulvw/mag-recomp/commit/5230e5844ed787bef1f2c5f6d2ea76f3c70fcde2))
* **render:** host terminal I/O table for Main's terminal transport ([#499](https://github.com/tekulvw/mag-recomp/issues/499)) ([e5b90b1](https://github.com/tekulvw/mag-recomp/commit/e5b90b1affc33ed07bc480bf89dce0bd5b19e1d3))
* **render:** import a 2.12 producer's depth plane by its surface key ([#556](https://github.com/tekulvw/mag-recomp/issues/556)) ([11b86c7](https://github.com/tekulvw/mag-recomp/commit/11b86c7ffed40eea050f2f2f27fd66a9d2e70957))
* **render:** name what a declined 2.12 Main window read ([#538](https://github.com/tekulvw/mag-recomp/issues/538)) ([3567216](https://github.com/tekulvw/mag-recomp/commit/356721612eab63ce72f3e4a09a4b4e64ee6c5b3a))
* **render:** native occlusion queries on Metal, Vulkan and D3D12 ([#519](https://github.com/tekulvw/mag-recomp/issues/519)) ([2a03912](https://github.com/tekulvw/mag-recomp/commit/2a0391275b0f191181b2a0ba5c172f5ca0c89611))
* **render:** omit items the 2.12 Main packet cannot draw under a lab switch ([#564](https://github.com/tekulvw/mag-recomp/issues/564)) ([cc400e0](https://github.com/tekulvw/mag-recomp/commit/cc400e07d38bebba2ab1c3682fbd2a11ac3b6a7d))
* **render:** opt-in occlusion query sets in the scene packet ABI ([#515](https://github.com/tekulvw/mag-recomp/issues/515)) ([ac69556](https://github.com/tekulvw/mag-recomp/commit/ac6955685f99e7e6c97ba753fee601e9755ad5f4))
* **render:** per-target identities for the cohort bridge and a seam trace ([#494](https://github.com/tekulvw/mag-recomp/issues/494)) ([2983bb7](https://github.com/tekulvw/mag-recomp/commit/2983bb7f5929d9c090ea9f3fc340c8f21eb999c0))
* **render:** per-target identities for the configuration and Shadow view bridge ([#489](https://github.com/tekulvw/mag-recomp/issues/489)) ([b2a23d5](https://github.com/tekulvw/mag-recomp/commit/b2a23d554412e2e64fd3cfce31ba16534712601d))
* **render:** per-target producer input layouts with the retail 2.12 table ([#523](https://github.com/tekulvw/mag-recomp/issues/523)) ([64f4856](https://github.com/tekulvw/mag-recomp/commit/64f48564c0f74646f8b5800bbc73301fac02d3ef))
* **render:** pin the render adapter's observer hook seams on retail 2.12 ([#488](https://github.com/tekulvw/mag-recomp/issues/488)) ([7308512](https://github.com/tekulvw/mag-recomp/commit/73085128f09498cb81c3dcabef198b73e613af59))
* **render:** plan and write DepthNormal's 2.12 occlusion reports ([#528](https://github.com/tekulvw/mag-recomp/issues/528)) ([db2a400](https://github.com/tekulvw/mag-recomp/commit/db2a400143fc8f6f66f2f6cea3756d7780f14cb7))
* **render:** plan the retail 2.12 Main window with the 2.12 producer layout ([#524](https://github.com/tekulvw/mag-recomp/issues/524)) ([31cdb8f](https://github.com/tekulvw/mag-recomp/commit/31cdb8f371711cf80374a3786ceb34cbbdc4ac19))
* **render:** qualify the 2.12 cohort seams from the seam trace ([#508](https://github.com/tekulvw/mag-recomp/issues/508)) ([0b386f1](https://github.com/tekulvw/mag-recomp/commit/0b386f12b1b065d0f615dd5d75e5ec8dc208df78))
* **render:** read the Main pass record through a per-target pass layout ([#530](https://github.com/tekulvw/mag-recomp/issues/530)) ([9bbe2ff](https://github.com/tekulvw/mag-recomp/commit/9bbe2ff4e5868ea94e771acea2b3b7443a28d4a5))
* **render:** read the retail 2.12 Main setup and check the inherited state at the boundary ([#527](https://github.com/tekulvw/mag-recomp/issues/527)) ([3a98e05](https://github.com/tekulvw/mag-recomp/commit/3a98e05fac9a5e36b978383112c5057021577ea8))
* **render:** read the retail 2.12 Main window's generation flag and colour target ([#534](https://github.com/tekulvw/mag-recomp/issues/534)) ([9cb5d0a](https://github.com/tekulvw/mag-recomp/commit/9cb5d0ada7714cd4195988b46227673025952a6f))
* **render:** read the retail 2.12 material texture sources ([#532](https://github.com/tekulvw/mag-recomp/issues/532)) ([93f878f](https://github.com/tekulvw/mag-recomp/commit/93f878ffa8d0ba12fd18a225c6216eee5dda9e5e))
* **render:** record each submission's root input in the seam trace ([#506](https://github.com/tekulvw/mag-recomp/issues/506)) ([0b85967](https://github.com/tekulvw/mag-recomp/commit/0b85967ffe4a95b23abc5cc3bcc90d50eb3371ea))
* **render:** record seam returns in the adapter's seam trace ([#501](https://github.com/tekulvw/mag-recomp/issues/501)) ([b7e42cd](https://github.com/tekulvw/mag-recomp/commit/b7e42cd9d2dad1548c64257e0925ac1beff84ac8))
* **render:** run group-3 wind with the game's values in the 2.12 Main packet ([#566](https://github.com/tekulvw/mag-recomp/issues/566)) ([3b57e3d](https://github.com/tekulvw/mag-recomp/commit/3b57e3dadef13eab960b2621f8b63df8a6fd5726))
* **render:** run the fog producer in the 2.12 Main window ([#561](https://github.com/tekulvw/mag-recomp/issues/561)) ([29bc259](https://github.com/tekulvw/mag-recomp/commit/29bc2590934af8e39d39e3b76e37c22b408b2455))
* **render:** run the group-15 producers in the 2.12 Main window ([#562](https://github.com/tekulvw/mag-recomp/issues/562)) ([49dc4ab](https://github.com/tekulvw/mag-recomp/commit/49dc4ab157d8ae69d1e6f24fe2e231adfee27904))
* **render:** run the lighting producer in the 2.12 Main window ([#557](https://github.com/tekulvw/mag-recomp/issues/557)) ([665cb48](https://github.com/tekulvw/mag-recomp/commit/665cb4876b6f4092c1173c9c6d8f72e05c88db36))
* **render:** select the native owner and reserved queue order for the 2.12 owned Main lab ([#537](https://github.com/tekulvw/mag-recomp/issues/537)) ([e3f9e2a](https://github.com/tekulvw/mag-recomp/commit/e3f9e2af8754dc2bc362900044afc2be7e8dc142))
* **render:** snapshot a colour image with an ABI5 packet step ([#560](https://github.com/tekulvw/mag-recomp/issues/560)) ([634081c](https://github.com/tekulvw/mag-recomp/commit/634081c0f4a57d4fe62f3bb8af601898aad5594a))
* **render:** upload guest asset textures for the Main packet (lab-only) ([#531](https://github.com/tekulvw/mag-recomp/issues/531)) ([50448ab](https://github.com/tekulvw/mag-recomp/commit/50448abc6a51d21b7b0ba2f001a2b8162e8fe2c6))
* **render:** upload the 2.12 Main window's asset textures (lab-only) ([#533](https://github.com/tekulvw/mag-recomp/issues/533)) ([ed6fc26](https://github.com/tekulvw/mag-recomp/commit/ed6fc2697d29684928e3e6c9485ab2353a0c04e6))
* **render:** write Main's closing state from the 2.12 stream terminal ([#529](https://github.com/tekulvw/mag-recomp/issues/529)) ([1f6b848](https://github.com/tekulvw/mag-recomp/commit/1f6b8487299974b2a1e417be08fb68b2e82fa51c))
* **v212:** add a lab-only entity pool census for rebuilding 2.12 server data ([#551](https://github.com/tekulvw/mag-recomp/issues/551)) ([4ff7d9a](https://github.com/tekulvw/mag-recomp/commit/4ff7d9ac443aa014547078555b5d2b482b28da83))
* **v212:** capture objective trigger order and world positions in the pool census ([159a66c](https://github.com/tekulvw/mag-recomp/commit/159a66c761d0ec2ede2fae0b500d999efa820dcc))
* **v212:** capture objective trigger order and world positions in the pool census ([#565](https://github.com/tekulvw/mag-recomp/issues/565)) ([159a66c](https://github.com/tekulvw/mag-recomp/commit/159a66c761d0ec2ede2fae0b500d999efa820dcc))
* **v212:** decode authored spawn flags, turret parents and per-offset timed census documents ([#569](https://github.com/tekulvw/mag-recomp/issues/569)) ([9ab32a3](https://github.com/tekulvw/mag-recomp/commit/9ab32a3aef5aa5a119135ea953249d31b5978cf1))
* **v212:** decode census fields from raw bodies that older observers left undecoded ([9ab32a3](https://github.com/tekulvw/mag-recomp/commit/9ab32a3aef5aa5a119135ea953249d31b5978cf1))
* **v212:** decode objective and spawn-point fields and add timed follow-ups to the pool census ([31aab76](https://github.com/tekulvw/mag-recomp/commit/31aab769e6e17b79ac2a04c8e505276ae6c3f7c8))
* **v212:** decode objective and spawn-point fields and add timed snapshots to the pool census ([#554](https://github.com/tekulvw/mag-recomp/issues/554)) ([31aab76](https://github.com/tekulvw/mag-recomp/commit/31aab769e6e17b79ac2a04c8e505276ae6c3f7c8))
* **v212:** derive turret parents from raw census bodies ([9ab32a3](https://github.com/tekulvw/mag-recomp/commit/9ab32a3aef5aa5a119135ea953249d31b5978cf1))
* **v212:** give pool census bindings structured rows and allocation-order evidence ([#552](https://github.com/tekulvw/mag-recomp/issues/552)) ([6d7268f](https://github.com/tekulvw/mag-recomp/commit/6d7268febc1dba3b16a3a1141bc80fdf72fd1fed))
* **v212:** link census turrets to their parent vehicle or emplacement ([9ab32a3](https://github.com/tekulvw/mag-recomp/commit/9ab32a3aef5aa5a119135ea953249d31b5978cf1))
* **v212:** read the server's flat trigger list and report the nearest supply placement ([159a66c](https://github.com/tekulvw/mag-recomp/commit/159a66c761d0ec2ede2fae0b500d999efa820dcc))
* **v212:** record material flush job I/O for lab capture and assess a native implementation ([#486](https://github.com/tekulvw/mag-recomp/issues/486)) ([17a338c](https://github.com/tekulvw/mag-recomp/commit/17a338c6a772d8c80622ba1083d8d90775baa0fd))
* **v212:** use the server joiner's field names for decoded census rows ([31aab76](https://github.com/tekulvw/mag-recomp/commit/31aab769e6e17b79ac2a04c8e505276ae6c3f7c8))


### Bug Fixes

* **controls:** press the 2.12 gear controls from Fire's and Aim's keys ([#570](https://github.com/tekulvw/mag-recomp/issues/570)) ([ffbf3c7](https://github.com/tekulvw/mag-recomp/commit/ffbf3c7d6a3912f84b4bce077cc19330104403be))
* **installer:** keep retail 1.0 and 2.12 apart on one computer ([#511](https://github.com/tekulvw/mag-recomp/issues/511)) ([244c205](https://github.com/tekulvw/mag-recomp/commit/244c205d9d6da2210315a126adb859ab57c555e7))
* **player:** grant 2.12 add-on packs only when they are installed ([#542](https://github.com/tekulvw/mag-recomp/issues/542)) ([ad76cea](https://github.com/tekulvw/mag-recomp/commit/ad76cea04b7a4ed84a32161e83303d3ed3355233))
* **render:** give the adapter's seam-table aliases inline linkage ([#544](https://github.com/tekulvw/mag-recomp/issues/544)) ([4dad859](https://github.com/tekulvw/mag-recomp/commit/4dad8593ed41a4d11e5707b4dbd0f22fc4bec8df))
* **render:** keep the 2.12 terminal's side effects to what their readers need ([#521](https://github.com/tekulvw/mag-recomp/issues/521)) ([e1718c2](https://github.com/tekulvw/mag-recomp/commit/e1718c2e814175da11ec8c6ac932298ec881b163))
* **render:** own an empty 2.12 Main without a native position, and only when armed ([#543](https://github.com/tekulvw/mag-recomp/issues/543)) ([a10482a](https://github.com/tekulvw/mag-recomp/commit/a10482a9e1f408138f262b86d638dc673bbaebc8))
* **render:** read the 2.12 cohort record as the submission's transfer list ([#553](https://github.com/tekulvw/mag-recomp/issues/553)) ([bfd6bf8](https://github.com/tekulvw/mag-recomp/commit/bfd6bf870b92b4645367b37e1791ddb90fe1a685))
* **render:** read the 2.12 item group from byte 0 bits 6-3 ([#563](https://github.com/tekulvw/mag-recomp/issues/563)) ([11df114](https://github.com/tekulvw/mag-recomp/commit/11df114ca767e4d51fdf7524afeef63e409fde7d))
* **render:** read the 2.12 marker block's shard total at +0x44 ([#559](https://github.com/tekulvw/mag-recomp/issues/559)) ([2288ba3](https://github.com/tekulvw/mag-recomp/commit/2288ba33b2a440386cbf5d0571926c612dfac404))
* **render:** wake an owned 2.12 Main's job queue, and print its state when armed ([#548](https://github.com/tekulvw/mag-recomp/issues/548)) ([b78e960](https://github.com/tekulvw/mag-recomp/commit/b78e9602ae3578aeb5c307b3749a59848e8025cf))
* **sdk:** pin the 2.12 runtime with an opt-in Vulkan queue-order deadline and arrival reservations ([#546](https://github.com/tekulvw/mag-recomp/issues/546)) ([9d4479e](https://github.com/tekulvw/mag-recomp/commit/9d4479e3013116cce694572926316cc2fffc1436))
* **sdk:** reopen the 2.12 audio output after device loss ([#539](https://github.com/tekulvw/mag-recomp/issues/539)) ([5dccd6e](https://github.com/tekulvw/mag-recomp/commit/5dccd6e8f8351cd3ad7d9c98ef1eec3252a4b7e0))
* **v212:** accept untagged census object IDs as replicated ([1ad4fe4](https://github.com/tekulvw/mag-recomp/commit/1ad4fe4428f43a09b366ce7093f6b812096724ef))
* **v212:** decode authored spawn flags, write one census document per timed offset ([9ab32a3](https://github.com/tekulvw/mag-recomp/commit/9ab32a3aef5aa5a119135ea953249d31b5978cf1))
* **v212:** drop census snapshots from a load pause, and accept replicated object IDs ([#567](https://github.com/tekulvw/mag-recomp/issues/567)) ([1ad4fe4](https://github.com/tekulvw/mag-recomp/commit/1ad4fe4428f43a09b366ce7093f6b812096724ef))
* **v212:** drop pool census snapshots taken during a pause in map loading ([1ad4fe4](https://github.com/tekulvw/mag-recomp/commit/1ad4fe4428f43a09b366ce7093f6b812096724ef))
* **v212:** parse long-form census labels and keep file names unique across runs ([1ad4fe4](https://github.com/tekulvw/mag-recomp/commit/1ad4fe4428f43a09b366ce7093f6b812096724ef))
* **v212:** read the subpen and panama map names in census labels ([9ab32a3](https://github.com/tekulvw/mag-recomp/commit/9ab32a3aef5aa5a119135ea953249d31b5978cf1))


### Performance

* **sdk:** pin the 2.12 runtime with a faster lwmutex, cheaper usleep clock, exact ldexp and opt-in quiet coherence lines ([#484](https://github.com/tekulvw/mag-recomp/issues/484)) ([d96c79a](https://github.com/tekulvw/mag-recomp/commit/d96c79ab7e9fa1a7892e2656c67d0d27d784b21f))
* **sdk:** pin the 2.12 runtime with an opt-in lean-calls SPU lift ([#507](https://github.com/tekulvw/mag-recomp/issues/507)) ([3078d03](https://github.com/tekulvw/mag-recomp/commit/3078d0376387b8fd0620ba01b6a987305acfc403))
* **sdk:** pin the 2.12 runtime with opt-in SPU byte-idiom and machine-status lifts ([#492](https://github.com/tekulvw/mag-recomp/issues/492)) ([7dcfe5a](https://github.com/tekulvw/mag-recomp/commit/7dcfe5aad0abb2fcae35de25536cba319d8ecd5c))
* **v212:** take the uncontended lwmutex fast path and a TSC usleep clock by default for retail 2.12 on Windows ([#491](https://github.com/tekulvw/mag-recomp/issues/491)) ([92d6d20](https://github.com/tekulvw/mag-recomp/commit/92d6d20430e08920924af1d44d55e4c744d0e181))


### Documentation

* point the render frontend notes at main now that its branch is merged ([#493](https://github.com/tekulvw/mag-recomp/issues/493)) ([d2244d1](https://github.com/tekulvw/mag-recomp/commit/d2244d1b47834c9acd49719ab6023c233e1d3427))
* **render:** bring the cutover design's obligations to the 2.12 stream contract ([#504](https://github.com/tekulvw/mag-recomp/issues/504)) ([e23a054](https://github.com/tekulvw/mag-recomp/commit/e23a0544d92447f64c6bd6172d70bcfb662c9b3d))
* **render:** establish the 2.12 material flush job interface from recordings ([#503](https://github.com/tekulvw/mag-recomp/issues/503)) ([dd90014](https://github.com/tekulvw/mag-recomp/commit/dd90014b6c8a1420eed51b3e39f4831adef20276))
* **render:** name the readers of the 2.12 flush runs' side effects ([#516](https://github.com/tekulvw/mag-recomp/issues/516)) ([10f9198](https://github.com/tekulvw/mag-recomp/commit/10f9198481935ccfc90e7da70a7eece0d9ab64fc))
* **render:** own the frame at the render submission on retail 2.12 ([#497](https://github.com/tekulvw/mag-recomp/issues/497)) ([0ed83b4](https://github.com/tekulvw/mag-recomp/commit/0ed83b4ac47993b1ca7fafb151230d7543b5a5f6))

## [0.18.1](https://github.com/tekulvw/mag-recomp/compare/v0.18.0...v0.18.1) (2026-12-14)


### Bug Fixes

* **installer:** accept RPCS3's folder for Prepare 2.12 and name DLC-replaced metadata ([#481](https://github.com/tekulvw/mag-recomp/issues/481)) ([971c04f](https://github.com/tekulvw/mag-recomp/commit/971c04fc3b4a79850e7c21a6403c00d7259b1ee9))
* **installer:** bundle the modules Prepare 2.12 loads into the frozen installer ([#475](https://github.com/tekulvw/mag-recomp/issues/475)) ([cf4ef0d](https://github.com/tekulvw/mag-recomp/commit/cf4ef0d061e0e4229bff23510a34a648975e5d07))
* **installer:** keep prepared 2.12 folders readable and explain Windows access errors ([#480](https://github.com/tekulvw/mag-recomp/issues/480)) ([a80b6ad](https://github.com/tekulvw/mag-recomp/commit/a80b6adc2c811851abc0755271a7f413c34c34bb))
* **installer:** retry a failed build past read-only Git files and busy folders on Windows ([#478](https://github.com/tekulvw/mag-recomp/issues/478)) ([b9cce4a](https://github.com/tekulvw/mag-recomp/commit/b9cce4a43a844d3f584c374b85ea98e0c12dd829))
* **installer:** skip trophy data and the 2.12 update PKG among additional PKGs ([#479](https://github.com/tekulvw/mag-recomp/issues/479)) ([b7d7e60](https://github.com/tekulvw/mag-recomp/commit/b7d7e60a0869fd0b992a9801bfdabcb8cd443384))


### Performance

* **sdk:** prepare the 2.12 SPU programs with the runtime-v212 SDK, pinned with --const-indirect ([#476](https://github.com/tekulvw/mag-recomp/issues/476)) ([d3d642b](https://github.com/tekulvw/mag-recomp/commit/d3d642bbbac3add3e63212db1c9fbdf824cebd73))
* **v212-spu:** lift 2.12 SPU jobs with constant-target indirect branches by default ([#483](https://github.com/tekulvw/mag-recomp/issues/483)) ([293fddc](https://github.com/tekulvw/mag-recomp/commit/293fddc67aad5f00aef0760a9cdf01884672abfe))
* **v212:** offer the const-indirect SPU lift option for an A/B ([#473](https://github.com/tekulvw/mag-recomp/issues/473)) ([99cd2b4](https://github.com/tekulvw/mag-recomp/commit/99cd2b4245e8b95b752b9b8f3f68e368bad8d8b3))
* **v212:** turn on the measured runtime speedups by default for retail 2.12 on macOS ([#477](https://github.com/tekulvw/mag-recomp/issues/477)) ([15ceffa](https://github.com/tekulvw/mag-recomp/commit/15ceffa58f873cc7f85691cd4adfa5d40ecfa613))
* **v212:** wake the RSX walker on SPU label writes by default for retail 2.12 on Windows ([#482](https://github.com/tekulvw/mag-recomp/issues/482)) ([1fa6ea5](https://github.com/tekulvw/mag-recomp/commit/1fa6ea5f626f40fcbb6cc86db264f2f47fda5ca7))

## [0.18.0](https://github.com/tekulvw/mag-recomp/compare/v0.17.1...v0.18.0) (2026-12-13)


### Features

* **native-edgegeom:** run the native Edge geometry job on retail 2.12 (opt-in) ([#459](https://github.com/tekulvw/mag-recomp/issues/459)) ([84d6280](https://github.com/tekulvw/mag-recomp/commit/84d62804f9936f778ec5cd962c780350a082f2e8))
* **reports:** audio underruns and late periods per minute ([#461](https://github.com/tekulvw/mag-recomp/issues/461)) ([635dbc5](https://github.com/tekulvw/mag-recomp/commit/635dbc5e188bce1d9b2776f316f7f7b843c7e56a))
* **reports:** send an occasional sample report from an ordinary session ([#455](https://github.com/tekulvw/mag-recomp/issues/455)) ([80a5db1](https://github.com/tekulvw/mag-recomp/commit/80a5db172cc3acd007a2881a78ef519a15d057d4))
* **reports:** thread CPU, RSX walker time and GPU waits per minute ([#454](https://github.com/tekulvw/mag-recomp/issues/454)) ([0364c3e](https://github.com/tekulvw/mag-recomp/commit/0364c3e22d69ca7e4a224887ee13e49b3d52c28c))
* **reports:** thread states for frames of 250 ms or more, and map load times ([#457](https://github.com/tekulvw/mag-recomp/issues/457)) ([e9f4b1a](https://github.com/tekulvw/mag-recomp/commit/e9f4b1af5953d33c4906cd2e5e01804f89cc5332))
* **v212-spu:** opt-in v1 SPU lifter options for the 2.12 preparation ([#465](https://github.com/tekulvw/mag-recomp/issues/465)) ([48883c9](https://github.com/tekulvw/mag-recomp/commit/48883c904b4a51f178b1689d294ba14f48f9e673))


### Bug Fixes

* **installer:** fetch pinned SDK sources with exact line endings on any git config ([#469](https://github.com/tekulvw/mag-recomp/issues/469)) ([b6b9e2c](https://github.com/tekulvw/mag-recomp/commit/b6b9e2c4e1a46858b9483d38d1c983836c5ca7ab))
* **native-edgegeom:** force-refuse also refuses invocations that draw nothing ([#463](https://github.com/tekulvw/mag-recomp/issues/463)) ([d2b68ea](https://github.com/tekulvw/mag-recomp/commit/d2b68ea6c58995b06e670b09ce7c6fca338ae9c2))
* **native-edgegeom:** pin the register-promoted 2.12 policy payload function ([#468](https://github.com/tekulvw/mag-recomp/issues/468)) ([53f9b76](https://github.com/tekulvw/mag-recomp/commit/53f9b766e296b5b37632ba9c7e5fc0fba74bd932))
* **v212:** accept the reviewed coherence sources of the 2.12 runtime pin ([#466](https://github.com/tekulvw/mag-recomp/issues/466)) ([1000142](https://github.com/tekulvw/mag-recomp/commit/100014229da21d7008bd57ef4d994427cafd2faf))


### Performance

* **controls:** cache keyboard key names for the on-screen prompts ([#458](https://github.com/tekulvw/mag-recomp/issues/458)) ([de05644](https://github.com/tekulvw/mag-recomp/commit/de05644547763f921a6f698012f594b0921d4551))
* **installer:** pre-warm shaders for retail 2.12 installs ([#453](https://github.com/tekulvw/mag-recomp/issues/453)) ([96da0b5](https://github.com/tekulvw/mag-recomp/commit/96da0b500c6dc0a3e0f171532c1466e2ae9ee7df))
* **native-edgegeom:** turn native Edge geometry on by default for retail 2.12 ([#462](https://github.com/tekulvw/mag-recomp/issues/462)) ([2c0ab7f](https://github.com/tekulvw/mag-recomp/commit/2c0ab7f30a90cfa83fa1f8f2234d794d38b40e81))
* **sdk:** pin the 2.12 runtime with faster native SPURS job bookkeeping switches ([#471](https://github.com/tekulvw/mag-recomp/issues/471)) ([7c9a15d](https://github.com/tekulvw/mag-recomp/commit/7c9a15df525629e1eab180cb1eea1f55fc4b3d82))
* **sdk:** pin the 2.12 runtime with hot-path fixes and opt-in semaphore, MLAA and audio switches ([#464](https://github.com/tekulvw/mag-recomp/issues/464)) ([ffda1e9](https://github.com/tekulvw/mag-recomp/commit/ffda1e924c197d0754d28bbd8ba235f835353969))
* **sdk:** pin the 2.12 runtime with SPU job latency switches, read snapshots and faster indirect calls ([#467](https://github.com/tekulvw/mag-recomp/issues/467)) ([236f6a7](https://github.com/tekulvw/mag-recomp/commit/236f6a7eecad6f883cb57560a96d33819a51350d))
* **v212-spu:** lift 2.12 SPU jobs with v1's lifter options by default ([#470](https://github.com/tekulvw/mag-recomp/issues/470)) ([4ce176c](https://github.com/tekulvw/mag-recomp/commit/4ce176c15fef361b67ce308f2bbb692f37f6d159))
* **v212-spu:** lift the audio job modules to their SPU ELF code extent ([#460](https://github.com/tekulvw/mag-recomp/issues/460)) ([f837b15](https://github.com/tekulvw/mag-recomp/commit/f837b15386837badce71a99b8d734316850cc108))
* **v212:** turn on the faster native SPURS job bookkeeping by default for retail 2.12 ([#472](https://github.com/tekulvw/mag-recomp/issues/472)) ([6d9467e](https://github.com/tekulvw/mag-recomp/commit/6d9467e1c6651f5664180a6d6bcb96bde54b6aa7))

## [0.17.1](https://github.com/tekulvw/mag-recomp/compare/v0.17.0...v0.17.1) (2026-12-10)


### Bug Fixes

* **player:** ask unlinked players to link before the official server and stop endless sign-in retries ([#450](https://github.com/tekulvw/mag-recomp/issues/450)) ([83d71c2](https://github.com/tekulvw/mag-recomp/commit/83d71c2d508f4246754acb67aaec811550d350f1))
* **player:** show the retail version in the game window title ([#452](https://github.com/tekulvw/mag-recomp/issues/452)) ([a66d6f3](https://github.com/tekulvw/mag-recomp/commit/a66d6f3ae9deaa17e6529306fb85c5c17add4a0c))

## [0.17.0](https://github.com/tekulvw/mag-recomp/compare/v0.16.0...v0.17.0) (2026-12-10)


### Features

* **controls:** build keyboard and mouse controls for macOS retail 2.12 ([#445](https://github.com/tekulvw/mag-recomp/issues/445)) ([dad49c4](https://github.com/tekulvw/mag-recomp/commit/dad49c41cf1202d18ceadae819af038b392c3128))
* **installer:** prepare retail 2.12 from a complete disc-edition installation ([#441](https://github.com/tekulvw/mag-recomp/issues/441)) ([0b03dce](https://github.com/tekulvw/mag-recomp/commit/0b03dcef13780623acec8e1764d2dd76a1693ad3))
* **installer:** ship retail 2.12 as the Windows release default ([#440](https://github.com/tekulvw/mag-recomp/issues/440)) ([02f39cf](https://github.com/tekulvw/mag-recomp/commit/02f39cf51cdef5c377afd7e55f8b9a0c8e08aa1a))
* **player:** connect retail 2.12 to its public world's MAPS port ([#443](https://github.com/tekulvw/mag-recomp/issues/443)) ([6b43a13](https://github.com/tekulvw/mag-recomp/commit/6b43a13332674f16f5b05a6060f4c6ee548c0f7a))
* **player:** give macOS retail 2.12 MAG Settings and ticket sign-in ([#442](https://github.com/tekulvw/mag-recomp/issues/442)) ([9742d8c](https://github.com/tekulvw/mag-recomp/commit/9742d8cda413b8914ee8970eecfe978b0b558b51))
* **player:** point retail 2.12 at its own server and carry over the v1.0 account link ([#439](https://github.com/tekulvw/mag-recomp/issues/439)) ([e411cfa](https://github.com/tekulvw/mag-recomp/commit/e411cfa84315cc6186206c78cf1ebf04315b51e1))
* **reports:** say which retail version each report came from ([#449](https://github.com/tekulvw/mag-recomp/issues/449)) ([1353380](https://github.com/tekulvw/mag-recomp/commit/13533803bbcc0280e1a1c9b8215d48c213a33a8f))
* **v212:** enable in-match voice chat for retail 2.12 on Windows ([#438](https://github.com/tekulvw/mag-recomp/issues/438)) ([03a0482](https://github.com/tekulvw/mag-recomp/commit/03a0482d363120d6f98d329de55d7d2249c294da))
* **v212:** integrate Windows retail 2.12 support ([#429](https://github.com/tekulvw/mag-recomp/issues/429)) ([7268133](https://github.com/tekulvw/mag-recomp/commit/72681332f6f4de1efb30a1ea1eef89c57bf7ac0f))
* **voice:** offer in-match voice chat for macOS retail 2.12 ([#447](https://github.com/tekulvw/mag-recomp/issues/447)) ([8a018b9](https://github.com/tekulvw/mag-recomp/commit/8a018b9c025793946a2fd427c4a49481317f3a44))


### Bug Fixes

* **installer:** keep release kits on retail v1.0 by default ([#434](https://github.com/tekulvw/mag-recomp/issues/434)) ([3ca8387](https://github.com/tekulvw/mag-recomp/commit/3ca8387c417d9109b119189f2fd9e8e292f9e57c))
* **installer:** keep retail 2.12 cache and settings apart from v1.0 ([#435](https://github.com/tekulvw/mag-recomp/issues/435)) ([2230248](https://github.com/tekulvw/mag-recomp/commit/22302485aeaadd498a5f461c9e692585211e6067))
* **launcher:** request release metadata as JSON when downloading updates ([#433](https://github.com/tekulvw/mag-recomp/issues/433)) ([6aa6dc1](https://github.com/tekulvw/mag-recomp/commit/6aa6dc190b0a4e47043626d1ba68413140848f4c))
* **launcher:** sweep stale update staging and avoid hashing archives at startup ([#437](https://github.com/tekulvw/mag-recomp/issues/437)) ([cb8caea](https://github.com/tekulvw/mag-recomp/commit/cb8caea6e4a6101d62376fd3c9d60c8ffb3df105))
* **player:** connect macOS retail 2.12 to its world's MAPS port ([#444](https://github.com/tekulvw/mag-recomp/issues/444)) ([404d621](https://github.com/tekulvw/mag-recomp/commit/404d6211c3fd3082713e23161fce4d915f39ec8b))
* **tools:** send the launcher user agent when fetching portal tickets ([#436](https://github.com/tekulvw/mag-recomp/issues/436)) ([d3498e7](https://github.com/tekulvw/mag-recomp/commit/d3498e7b649a30a4bb612416215d01e1786eadf7))


### Documentation

* update the README for the retail 2.12 Windows release ([#448](https://github.com/tekulvw/mag-recomp/issues/448)) ([33262fe](https://github.com/tekulvw/mag-recomp/commit/33262fe939d16bd903ce4f8b0678e842eaa442fb))
* **v212:** remove third-party game dump link from research sources ([#432](https://github.com/tekulvw/mag-recomp/issues/432)) ([6cd50fe](https://github.com/tekulvw/mag-recomp/commit/6cd50fed22662c9248cbf80af3e1eeddf5513572))

## [0.16.0](https://github.com/tekulvw/mag-recomp/compare/v0.15.1...v0.16.0) (2026-12-05)


### Features

* **installer:** let MAG hold a session lock and verify an updated install ([#363](https://github.com/tekulvw/mag-recomp/issues/363)) ([d9533d2](https://github.com/tekulvw/mag-recomp/commit/d9533d221b2bca4e9b8712e639bd0982d32893cb))
* **installer:** update an existing MAG folder in place ([#361](https://github.com/tekulvw/mag-recomp/issues/361)) ([36e8a73](https://github.com/tekulvw/mag-recomp/commit/36e8a732464cbc47ea2a0083d3261ab4762dbb9c))
* **launcher:** add skip, verified restore and update failure reports ([#426](https://github.com/tekulvw/mag-recomp/issues/426)) ([5f6836d](https://github.com/tekulvw/mag-recomp/commit/5f6836d68bc56ce445cd4a5a6f2375b2edd3f6c9))
* **launcher:** check GitHub for signed MAG releases ([#366](https://github.com/tekulvw/mag-recomp/issues/366)) ([4614f83](https://github.com/tekulvw/mag-recomp/commit/4614f839ec2249cddf03bc87a86e514b5e684a0c))
* **launcher:** download, verify and hand off installer updates ([9210bc9](https://github.com/tekulvw/mag-recomp/commit/9210bc98e6100517749e2c017af0eb6d6f02a1a1))
* **launcher:** offer verified MAG releases in MAG Settings ([#389](https://github.com/tekulvw/mag-recomp/issues/389)) ([ec4ccda](https://github.com/tekulvw/mag-recomp/commit/ec4ccda9e4e912fdcd2c38a3742d4323bc0faaaf))
* **release:** sign the installer set offline ([#388](https://github.com/tekulvw/mag-recomp/issues/388)) ([94ef41b](https://github.com/tekulvw/mag-recomp/commit/94ef41b0e7d183e9e08c102d18c528d152393d4b))
* **release:** verify minisign signatures against a key list ([#365](https://github.com/tekulvw/mag-recomp/issues/365)) ([062798e](https://github.com/tekulvw/mag-recomp/commit/062798eb0e2267c993b6409b451c999eabe213de))


### Bug Fixes

* **auth:** refresh installed settings after account linking ([#428](https://github.com/tekulvw/mag-recomp/issues/428)) ([a19f1ca](https://github.com/tekulvw/mag-recomp/commit/a19f1caad4a1015348c7b2a62e1b4b674c9f0cd8))
* **installer:** preserve recovery safety and update dismissals ([#424](https://github.com/tekulvw/mag-recomp/issues/424)) ([7716043](https://github.com/tekulvw/mag-recomp/commit/7716043411061ea5ce0e1eecac270a7e5e53d80a))
* **release:** accept minisign key ids printed without leading zeros ([#394](https://github.com/tekulvw/mag-recomp/issues/394)) ([2d8e398](https://github.com/tekulvw/mag-recomp/commit/2d8e398689dde9a8f5d659c18298965bbccb66f0))
* **voice:** end the talk indicators when push to talk closes and talkers stop ([#364](https://github.com/tekulvw/mag-recomp/issues/364)) ([be2eb76](https://github.com/tekulvw/mag-recomp/commit/be2eb7669e0a57a3c8426b6031d83062a656ffec))

## [0.15.1](https://github.com/tekulvw/mag-recomp/compare/v0.15.0...v0.15.1) (2026-11-28)


### Bug Fixes

* **installer:** let Windows MAG folders inherit the player's permissions ([#355](https://github.com/tekulvw/mag-recomp/issues/355)) ([5e95902](https://github.com/tekulvw/mag-recomp/commit/5e9590232f0ecc4e2496d14dcb61f306a9b4fd5a))
* **settings:** keep the settings window inside the screen and scroll its page ([#358](https://github.com/tekulvw/mag-recomp/issues/358)) ([764021e](https://github.com/tekulvw/mag-recomp/commit/764021e321b480cd46615abfd265fae5f86a2193))
* **voice:** keep push to talk and the talking signal from sticking on ([#360](https://github.com/tekulvw/mag-recomp/issues/360)) ([0cfb623](https://github.com/tekulvw/mag-recomp/commit/0cfb62375d0cafad129c3a448b4fdb7df843ea1f))
* **voice:** level the microphone so talkers are heard beside the game ([#359](https://github.com/tekulvw/mag-recomp/issues/359)) ([6f665d8](https://github.com/tekulvw/mag-recomp/commit/6f665d80f0d71bab188540d95b52491a93bb6230))


### Documentation

* **spec:** design launcher updates that find, verify and apply new releases ([#356](https://github.com/tekulvw/mag-recomp/issues/356)) ([14acac1](https://github.com/tekulvw/mag-recomp/commit/14acac1a1ad8aac4d6cebf8eda190c690f4b94e9))

## [0.15.0](https://github.com/tekulvw/mag-recomp/compare/v0.14.0...v0.15.0) (2026-11-27)


### Features

* **installer:** find RPCS3's files and guide players through preparing the game ([#350](https://github.com/tekulvw/mag-recomp/issues/350)) ([42a5d5c](https://github.com/tekulvw/mag-recomp/commit/42a5d5c8d22754fe52cfe1031008ee45c6a8d8a2))


### Bug Fixes

* **installer:** keep command-line output from failing on Windows code pages ([#353](https://github.com/tekulvw/mag-recomp/issues/353)) ([cc0fcf0](https://github.com/tekulvw/mag-recomp/commit/cc0fcf0910e75dbcd0da9717d48d3db50f539cc1))


### Performance

* **sdk:** pin runtime-2026.11.27-depthsnap so the options overlay stops reading its depth back to the CPU every frame ([#354](https://github.com/tekulvw/mag-recomp/issues/354)) ([a25b02a](https://github.com/tekulvw/mag-recomp/commit/a25b02a3522026fd66f82b193afd14275a7c5494))
* **sdk:** pin runtime-2026.11.27-rewritehash so the options overlay stops re-uploading the same 8 MB every frame ([#351](https://github.com/tekulvw/mag-recomp/issues/351)) ([d9a4e78](https://github.com/tekulvw/mag-recomp/commit/d9a4e78c9056a836ef0ac8109de11bc4e806b96d))

## [0.14.0](https://github.com/tekulvw/mag-recomp/compare/v0.13.0...v0.14.0) (2026-11-27)


### Features

* **installer:** let players build MAG with voice chat ([#348](https://github.com/tekulvw/mag-recomp/issues/348)) ([5088ea0](https://github.com/tekulvw/mag-recomp/commit/5088ea0ce78a6954a843e80fff7e2500731f6e63))
* **reports:** name the map and phase of each minute, hitch and FPS drop ([#344](https://github.com/tekulvw/mag-recomp/issues/344)) ([7be4fe7](https://github.com/tekulvw/mag-recomp/commit/7be4fe791ac0241b7357a7e926b3eca5042e54d7))
* **reports:** say what each upload was: new, changed, in place, size and GPU wait ([#346](https://github.com/tekulvw/mag-recomp/issues/346)) ([919f96a](https://github.com/tekulvw/mag-recomp/commit/919f96a571af6c800ba2b0991d598126b5c89541))
* **reports:** show how busy the computer was in each minute and FPS drop ([#342](https://github.com/tekulvw/mag-recomp/issues/342)) ([750b473](https://github.com/tekulvw/mag-recomp/commit/750b47358282ae50c90c7ecea3863c7caa8aa5da))
* **voice:** add the opt-in voice service with a lab pattern mode ([#315](https://github.com/tekulvw/mag-recomp/issues/315)) ([101a9e5](https://github.com/tekulvw/mag-recomp/commit/101a9e5171beacd032eeee63706a69e999970082))
* **voice:** capture the microphone behind push to talk and add the voice settings ([#320](https://github.com/tekulvw/mag-recomp/issues/320)) ([1687c8a](https://github.com/tekulvw/mag-recomp/commit/1687c8ac935d1b9925d40f88aa7eaac3df9711be))
* **voice:** code voice with Opus and play talkers through the game's PCM ports ([#316](https://github.com/tekulvw/mag-recomp/issues/316)) ([accdde4](https://github.com/tekulvw/mag-recomp/commit/accdde4fc1475ccd58675e9bdf05a7e466b601c1))


### Bug Fixes

* **controls:** let Melee's keys press the pause menu's Kill Self (R3) ([#339](https://github.com/tekulvw/mag-recomp/issues/339)) ([d0bedd3](https://github.com/tekulvw/mag-recomp/commit/d0bedd33b6343aad680fb3d95b4f47ebee33fdd4))
* **reports:** keep map loads out of FPS drops and judge only the game server's silences ([#341](https://github.com/tekulvw/mag-recomp/issues/341)) ([3a7c674](https://github.com/tekulvw/mag-recomp/commit/3a7c6749423d3b3707aabedd860f41a2ec84f860))
* **sdk:** pin runtime-2026.11.27-logquiet so engine logs cover the whole session ([#343](https://github.com/tekulvw/mag-recomp/issues/343)) ([228cf91](https://github.com/tekulvw/mag-recomp/commit/228cf9199266ac4fb06671bdefa9c157c55c2fdf))
* **voice:** play received talkers on the game's headset output ([#340](https://github.com/tekulvw/mag-recomp/issues/340)) ([f426337](https://github.com/tekulvw/mag-recomp/commit/f426337b9953c38d9baf626f928ffc0207685c10))


### Performance

* **installer:** translate the game's shaders into the cache at install time ([#336](https://github.com/tekulvw/mag-recomp/issues/336)) ([145d3cd](https://github.com/tekulvw/mag-recomp/commit/145d3cdc29eb6caa6ffff9717633e1bbf07e5b2e))
* **sdk:** pin runtime-2026.11.26-shaderwarm for the shader cache preload and warm-up API ([#338](https://github.com/tekulvw/mag-recomp/issues/338)) ([1b88bb2](https://github.com/tekulvw/mag-recomp/commit/1b88bb28e6cd45694a72fcf204090f2bd5d4088c))
* **sdk:** pin runtime-2026.11.27-texcache so the texture cache stops evicting textures it needs again ([#349](https://github.com/tekulvw/mag-recomp/issues/349)) ([074bf2d](https://github.com/tekulvw/mag-recomp/commit/074bf2da61d8990aa7df39d784a9c5454639f114))
* **sdk:** pin runtime-2026.11.27-texupload so texture uploads stop allocating driver memory ([#345](https://github.com/tekulvw/mag-recomp/issues/345)) ([14ad740](https://github.com/tekulvw/mag-recomp/commit/14ad7403162a23949ce7f301582b8e6679edbf42))

## [0.13.0](https://github.com/tekulvw/mag-recomp/compare/v0.12.0...v0.13.0) (2026-11-26)


### Features

* **reports:** report sustained frame-rate drops, not just long frames ([#329](https://github.com/tekulvw/mag-recomp/issues/329)) ([2d94891](https://github.com/tekulvw/mag-recomp/commit/2d948915775503614a2045f211b5cd65e9e0e5e3))
* **reports:** say what each slow frame built or uploaded ([#332](https://github.com/tekulvw/mag-recomp/issues/332)) ([2264f05](https://github.com/tekulvw/mag-recomp/commit/2264f05c217309f166f17290b6a244ec2f351337))
* **sdk:** pin runtime-2026.11.26-buildstats so slow frames say what they built ([#334](https://github.com/tekulvw/mag-recomp/issues/334)) ([9c3d566](https://github.com/tekulvw/mag-recomp/commit/9c3d566e25a23fafed68e9fcee653f9b980b1e43))


### Bug Fixes

* **reports:** build the network monitor on Windows again ([#330](https://github.com/tekulvw/mag-recomp/issues/330)) ([44da7f2](https://github.com/tekulvw/mag-recomp/commit/44da7f276bb03576c5e643cb6b4ac40b684b0683))


### Performance

* **engine:** keep translated shaders between sessions on Windows ([#333](https://github.com/tekulvw/mag-recomp/issues/333)) ([eaba957](https://github.com/tekulvw/mag-recomp/commit/eaba957379b06c469542580cfd86ff838ebee8a7))
* **engine:** keep Vulkan pipelines between sessions on Windows ([#335](https://github.com/tekulvw/mag-recomp/issues/335)) ([48ebd22](https://github.com/tekulvw/mag-recomp/commit/48ebd2289819a2e84b878d69cf9c0d8438452259))

## [0.12.0](https://github.com/tekulvw/mag-recomp/compare/v0.11.0...v0.12.0) (2026-11-26)


### Features

* **reports:** tell frame-rate dips from network gaps ([#324](https://github.com/tekulvw/mag-recomp/issues/324)) ([2f00988](https://github.com/tekulvw/mag-recomp/commit/2f00988655f02f70bfc0b1255efd8c9f4126be1d))
* **sdk:** pin runtime-2026.11.26-netobserver so sessions measure network health ([#328](https://github.com/tekulvw/mag-recomp/issues/328)) ([f01bd12](https://github.com/tekulvw/mag-recomp/commit/f01bd12e63c262127d252e5101f2fdc05bca62fe))


### Bug Fixes

* **controls:** spend unread presses on menus again, so spawn-map arrows no longer move the respawn bar ([#327](https://github.com/tekulvw/mag-recomp/issues/327)) ([2352422](https://github.com/tekulvw/mag-recomp/commit/23524221c2f42d15e0438bddc3eab6423ec17760))
* **sdk:** pin runtime-2026.11.26-udpicmp so a stray ICMP no longer drops a Windows player from the match ([#325](https://github.com/tekulvw/mag-recomp/issues/325)) ([9394018](https://github.com/tekulvw/mag-recomp/commit/93940180fd1c169e0aa8ac112ea74466c5ad0a52))

## [0.11.0](https://github.com/tekulvw/mag-recomp/compare/v0.10.3...v0.11.0) (2026-11-26)


### Features

* **engine:** report what each guest thread is doing when a match freezes ([#323](https://github.com/tekulvw/mag-recomp/issues/323)) ([382f09c](https://github.com/tekulvw/mag-recomp/commit/382f09c01c9492ad6a2191b16c0bc9be9432c16e))


### Bug Fixes

* **controls:** drive ground vehicles with W and S on keyboard ([#318](https://github.com/tekulvw/mag-recomp/issues/318)) ([93c2400](https://github.com/tekulvw/mag-recomp/commit/93c240036ae9d8370dcc7a3c4ae77f421f616dc6))
* **controls:** let a press made on the respawn screen wait for the bar to read it ([#321](https://github.com/tekulvw/mag-recomp/issues/321)) ([cc5d389](https://github.com/tekulvw/mag-recomp/commit/cc5d3899d53ff7f0a28669b8cf2ec8225ec5c387))
* **sdk:** pin runtime-2026.11.26-lineorder so a stalled SPU copy no longer freezes a match ([#322](https://github.com/tekulvw/mag-recomp/issues/322)) ([1adb681](https://github.com/tekulvw/mag-recomp/commit/1adb6817d435a2fbf0c219f7b452279b44e69564))


### Documentation

* specify in-match voice chat ([#314](https://github.com/tekulvw/mag-recomp/issues/314)) ([b7209af](https://github.com/tekulvw/mag-recomp/commit/b7209af0e6c47295eba37661b8c16a6236d801bc))

## [0.10.3](https://github.com/tekulvw/mag-recomp/compare/v0.10.2...v0.10.3) (2026-11-26)


### Bug Fixes

* **controls:** aim and fire bunker turrets and seats with keyboard and mouse ([#311](https://github.com/tekulvw/mag-recomp/issues/311)) ([99f26cf](https://github.com/tekulvw/mag-recomp/commit/99f26cf49bbcee818df1f62f316ce92316f47330))
* **controls:** spend presses nothing read, so old arrows no longer flip the respawn bar ([#313](https://github.com/tekulvw/mag-recomp/issues/313)) ([45d1209](https://github.com/tekulvw/mag-recomp/commit/45d12093f3342df67399706307fd90eaed0f8488))

## [0.10.2](https://github.com/tekulvw/mag-recomp/compare/v0.10.1...v0.10.2) (2026-11-26)


### Bug Fixes

* **controls:** let X bleed out while downed, as Cross does on the console ([#309](https://github.com/tekulvw/mag-recomp/issues/309)) ([d009b0a](https://github.com/tekulvw/mag-recomp/commit/d009b0a53919d38d923c4b0e28cf24b57f1b5828))

## [0.10.1](https://github.com/tekulvw/mag-recomp/compare/v0.10.0...v0.10.1) (2026-11-25)


### Bug Fixes

* **sdk:** pin runtime-2026.11.25-releasefetch so a loaded machine no longer freezes in a match ([#304](https://github.com/tekulvw/mag-recomp/issues/304)) ([0841d37](https://github.com/tekulvw/mag-recomp/commit/0841d37be720aa651c2d3f599991de913a74c3cc))

## [0.10.0](https://github.com/tekulvw/mag-recomp/compare/v0.9.0...v0.10.0) (2026-11-25)


### Features

* **sdk:** keep only the rewritten settings archive for the server override ([#298](https://github.com/tekulvw/mag-recomp/issues/298)) ([4d01cfa](https://github.com/tekulvw/mag-recomp/commit/4d01cfaa3dcd8e00473fae69b042aa6cbb5bc96b))


### Bug Fixes

* **controls:** give input back to the game window while the settings window stays open ([#301](https://github.com/tekulvw/mag-recomp/issues/301)) ([ce4a9a8](https://github.com/tekulvw/mag-recomp/commit/ce4a9a801ff2804fdda2371864baa6e15d31c624))
* **controls:** treat the respawn screens as menus so X and Cross select spawns ([#299](https://github.com/tekulvw/mag-recomp/issues/299)) ([1a8af82](https://github.com/tekulvw/mag-recomp/commit/1a8af82c6cc848a95af2348653b7463a202abaf9))
* **player:** only call an error screen a refused sign-in before the sign-in completed ([#297](https://github.com/tekulvw/mag-recomp/issues/297)) ([cf751a1](https://github.com/tekulvw/mag-recomp/commit/cf751a118094532d6ee6cb7dc046c4e1ef5aa092))
* **sdk:** pin runtime-2026.11.25-joinrelease so a long session can still load maps ([#302](https://github.com/tekulvw/mag-recomp/issues/302)) ([6f22f9d](https://github.com/tekulvw/mag-recomp/commit/6f22f9dfe8884a39a021609793d336a273099a18))

## [0.9.0](https://github.com/tekulvw/mag-recomp/compare/v0.8.0...v0.9.0) (2026-11-24)


### Features

* **installer:** let players choose the compile job count ([#291](https://github.com/tekulvw/mag-recomp/issues/291)) ([1640721](https://github.com/tekulvw/mag-recomp/commit/16407215a3c4a25f087dbc2492bd832fbb7e6f7d))


### Bug Fixes

* **controls:** never take over Confirm and Back, so a closed menu ignores them ([#289](https://github.com/tekulvw/mag-recomp/issues/289)) ([86b048e](https://github.com/tekulvw/mag-recomp/commit/86b048e7ee9112a4677eef76262705448a8f06f5))
* **installer:** cache generated sources when generation checks pinned lifter tags ([#292](https://github.com/tekulvw/mag-recomp/issues/292)) ([ac5684b](https://github.com/tekulvw/mag-recomp/commit/ac5684bd6a23ac2918081aabf3f57ea309825c49))
* **installer:** release the player build lock and take over one left by an exited installer ([#290](https://github.com/tekulvw/mag-recomp/issues/290)) ([0580308](https://github.com/tekulvw/mag-recomp/commit/05803089ba64422dd14a5c6b8a5ae810b9a8e87a))
* **installer:** ship the compile jobs module in the frozen installer ([#295](https://github.com/tekulvw/mag-recomp/issues/295)) ([3a8c09a](https://github.com/tekulvw/mag-recomp/commit/3a8c09a3e528ee2668694571705e2f80bcd33899))


### Documentation

* **controls:** record which menu button pictures the key caps cannot reach ([#296](https://github.com/tekulvw/mag-recomp/issues/296)) ([73ed381](https://github.com/tekulvw/mag-recomp/commit/73ed381415f2e90346b476b4578d7a1ca6c07998))

## [0.8.0](https://github.com/tekulvw/mag-recomp/compare/v0.7.0...v0.8.0) (2026-11-24)


### Features

* **controls:** name the respawn and scope zoom actions so their prompts show keys ([#270](https://github.com/tekulvw/mag-recomp/issues/270)) ([3f9b1ba](https://github.com/tekulvw/mag-recomp/commit/3f9b1ba9eedad0eb2600f254fce04f5cb57cb0d8))
* **controls:** read Windows controllers through SDL2 so PlayStation pads work ([#277](https://github.com/tekulvw/mag-recomp/issues/277)) ([0c975e2](https://github.com/tekulvw/mag-recomp/commit/0c975e2d10cb0fec1c332908d5582b1bf1ebd8ef))
* **controls:** show key caps for the menus' face-button icons on keyboard and mouse ([#271](https://github.com/tekulvw/mag-recomp/issues/271)) ([ae18ba5](https://github.com/tekulvw/mag-recomp/commit/ae18ba51cb1fe69d03c40e0f63aaf42910b9faaf))
* **controls:** trace Linux mouse look with the Windows summary ([#251](https://github.com/tekulvw/mag-recomp/issues/251)) ([05b29cb](https://github.com/tekulvw/mag-recomp/commit/05b29cb9a07db8d0af677537b7893fd069913b79))
* **controls:** zoom a scope with the mouse wheel ([#272](https://github.com/tekulvw/mag-recomp/issues/272)) ([236ae1d](https://github.com/tekulvw/mag-recomp/commit/236ae1de8e53d8f2d606ce98d1790151ca6570ac))
* **engine:** record frame pacing and audio timing in a session summary ([#249](https://github.com/tekulvw/mag-recomp/issues/249)) ([5e93eaa](https://github.com/tekulvw/mag-recomp/commit/5e93eaa5ee63e76be7e57049290a24d595eff8d2))
* **player:** add a Debug page to MAG Settings with the controls trace and the logs folder ([#261](https://github.com/tekulvw/mag-recomp/issues/261)) ([d2fd8a8](https://github.com/tekulvw/mag-recomp/commit/d2fd8a852ac04a93834674933f70e5dcf5dd1713))
* **player:** let players describe the problem when they press Send report ([#269](https://github.com/tekulvw/mag-recomp/issues/269)) ([ac2c28f](https://github.com/tekulvw/mag-recomp/commit/ac2c28ff94ddb158b62da74db0d413619cd59874))
* **player:** note a sign-in the game server refused ([#275](https://github.com/tekulvw/mag-recomp/issues/275)) ([1334c9e](https://github.com/tekulvw/mag-recomp/commit/1334c9ecf1eb5644030b64db5af027c39b776997))
* **player:** send performance and error reports from the supervisors ([#255](https://github.com/tekulvw/mag-recomp/issues/255)) ([4dbadca](https://github.com/tekulvw/mag-recomp/commit/4dbadcaa77e653bc86d83aae833fd5bd96432fbf))
* **player:** show the portal's friends and presence in the game ([#266](https://github.com/tekulvw/mag-recomp/issues/266)) ([5add065](https://github.com/tekulvw/mag-recomp/commit/5add065a9485b9ff3b9f0308bc91b7d37461e704))
* **render:** rendering resolution on the Vulkan renderer (Windows and Linux) ([#280](https://github.com/tekulvw/mag-recomp/issues/280)) ([5cd7d92](https://github.com/tekulvw/mag-recomp/commit/5cd7d926dc0ba89b5cc1ca704e6bca529e857650))


### Bug Fixes

* **controls:** give in-match menus that hold look the keyboard pad ([#284](https://github.com/tekulvw/mag-recomp/issues/284)) ([6c77a0e](https://github.com/tekulvw/mag-recomp/commit/6c77a0e36a3640ca341fe9c2e54bb991df6c0791))
* **controls:** keep Escape from closing the Linux game window before the first match ([#263](https://github.com/tekulvw/mag-recomp/issues/263)) ([a10e6ee](https://github.com/tekulvw/mag-recomp/commit/a10e6ee0d2153c9c3ce97c031d0044e856dc5c76))
* **controls:** keep keyboard and mouse working on Windows with a controller attached ([#286](https://github.com/tekulvw/mag-recomp/issues/286)) ([1adfe1e](https://github.com/tekulvw/mag-recomp/commit/1adfe1e4dc0b4b991f851e3b17f413811d5e69a5))
* **controls:** keep the Linux mouse lock on Wayland when the window is away from the origin ([#250](https://github.com/tekulvw/mag-recomp/issues/250)) ([8fcee62](https://github.com/tekulvw/mag-recomp/commit/8fcee62f2222f4e2ed97e0f1ba65bbb20a58a674))
* **controls:** never let Escape close the game window ([#262](https://github.com/tekulvw/mag-recomp/issues/262)) ([0a069f1](https://github.com/tekulvw/mag-recomp/commit/0a069f1e8985630bf216f0d4c9e27789fd3e51df))
* **controls:** stop inverting vertical mouse look on Windows and Linux ([#259](https://github.com/tekulvw/mag-recomp/issues/259)) ([f80082d](https://github.com/tekulvw/mag-recomp/commit/f80082d8866f0fe4d5acc04697b37122c7bf6704))
* **controls:** treat the pre-battle lobby and first deploy screen as menus ([#264](https://github.com/tekulvw/mag-recomp/issues/264)) ([2b2477a](https://github.com/tekulvw/mag-recomp/commit/2b2477a97ed575f85ecf80ac9031a65782cfea8c))
* **installer:** package the sign-in refusal header with the supervisors ([#279](https://github.com/tekulvw/mag-recomp/issues/279)) ([5b3b9e5](https://github.com/tekulvw/mag-recomp/commit/5b3b9e5e52028dc5f091b3cc313f81ae723f98ac))
* **player:** bring the Linux settings window forward with the keyboard when it opens ([#254](https://github.com/tekulvw/mag-recomp/issues/254)) ([fe9c59e](https://github.com/tekulvw/mag-recomp/commit/fe9c59e293f40df91947691642a536a73c6cde71))
* **player:** give every sign-in of a linked account a fresh ticket ([#265](https://github.com/tekulvw/mag-recomp/issues/265)) ([b6c8357](https://github.com/tekulvw/mag-recomp/commit/b6c8357a0c9f79e9f15cb01ad3a204021cda99df))
* **player:** keep the link-again note when the last ticket then expires ([#282](https://github.com/tekulvw/mag-recomp/issues/282)) ([f0a8b69](https://github.com/tekulvw/mag-recomp/commit/f0a8b692f0d7bc211803ada21b2c08f186c09e93))
* **player:** let the Linux game and settings window use the desktop's input method ([#253](https://github.com/tekulvw/mag-recomp/issues/253)) ([c5a28c5](https://github.com/tekulvw/mag-recomp/commit/c5a28c5583bc97d8eaa0628f835bf03de726b8c5))
* **player:** show the report id after Send report, send counts as numbers, expire old reports ([#260](https://github.com/tekulvw/mag-recomp/issues/260)) ([b0a7f41](https://github.com/tekulvw/mag-recomp/commit/b0a7f4179bbb30e99bca34aeae02d670f55364fe))
* **sdk:** pin runtime-2026.11.23-audiostats so reports carry audio timing ([#258](https://github.com/tekulvw/mag-recomp/issues/258)) ([8622f39](https://github.com/tekulvw/mag-recomp/commit/8622f39a91393d8d00fbfa7c3a6dec1148095675))
* **sdk:** pin runtime-2026.11.23-sdlpad for SDL2 controllers on Windows ([#276](https://github.com/tekulvw/mag-recomp/issues/276)) ([b8a686f](https://github.com/tekulvw/mag-recomp/commit/b8a686f2b54491afe6fb7fb3ded57a92dcfb77fe))


### Performance

* **installer:** reuse earlier builds' work through a per-user build cache ([#267](https://github.com/tekulvw/mag-recomp/issues/267)) ([21fd344](https://github.com/tekulvw/mag-recomp/commit/21fd344404251d990bb8722211f124d24bf3829f))


### Documentation

* describe performance and error reports ([#256](https://github.com/tekulvw/mag-recomp/issues/256)) ([5a0b9c2](https://github.com/tekulvw/mag-recomp/commit/5a0b9c265eb7d298e56863424e3b153673a3ccdf))

## [0.7.0](https://github.com/tekulvw/mag-recomp/compare/v0.6.0...v0.7.0) (2026-11-23)


### Features

* **controls:** make situational actions pressable on keyboard and mouse ([#236](https://github.com/tekulvw/mag-recomp/issues/236)) ([4a662b0](https://github.com/tekulvw/mag-recomp/commit/4a662b0a0a56cf73c8a7bc54d28239765aadc223))
* **controls:** show the bound keys in button prompts on keyboard and mouse ([#239](https://github.com/tekulvw/mag-recomp/issues/239)) ([cfcb1de](https://github.com/tekulvw/mag-recomp/commit/cfcb1de4eb16df127815029ba993ecf5af34dadf))
* **controls:** X confirms everywhere and Tab opens the command screen ([#244](https://github.com/tekulvw/mag-recomp/issues/244)) ([39d81c7](https://github.com/tekulvw/mag-recomp/commit/39d81c7cd51c6de180ef99d59cc28a18c095c037))
* **player:** Linux MAG Settings matches macOS and opens at every launch ([#240](https://github.com/tekulvw/mag-recomp/issues/240)) ([025e8d8](https://github.com/tekulvw/mag-recomp/commit/025e8d82feab27559198d76fb65e79c878d2aa22))
* **player:** request tickets per server and import service-account tokens ([#238](https://github.com/tekulvw/mag-recomp/issues/238)) ([ee1af67](https://github.com/tekulvw/mag-recomp/commit/ee1af67b9ff8ed05acc471af4bba957ebfd9d205))
* **player:** Windows MAG Settings matches macOS and opens at every launch ([#234](https://github.com/tekulvw/mag-recomp/issues/234)) ([52334f4](https://github.com/tekulvw/mag-recomp/commit/52334f4f0b349cfb4def11c25f163657e148fc5f))


### Bug Fixes

* **controls:** keep the keyboard's menu buttons in in-match menus ([#233](https://github.com/tekulvw/mag-recomp/issues/233)) ([1482ecc](https://github.com/tekulvw/mag-recomp/commit/1482ecc601bc5f70a549c48091a8836f83fc7065))
* **controls:** leave a control to the game when another thread withdraws the frame ([#243](https://github.com/tekulvw/mag-recomp/issues/243)) ([334762a](https://github.com/tekulvw/mag-recomp/commit/334762a47d7fd61efede3d366c0b75c87c95bf5c))
* **controls:** turn a standing soldier with the mouse and stop the Win32 lock flapping ([#237](https://github.com/tekulvw/mag-recomp/issues/237)) ([f80f763](https://github.com/tekulvw/mag-recomp/commit/f80f763ae9acd0e942b76d75959c40a29cf8c157))
* **player:** keep NP tickets on for the engine of a linked or ticket-file launch ([#246](https://github.com/tekulvw/mag-recomp/issues/246)) ([4d66a92](https://github.com/tekulvw/mag-recomp/commit/4d66a92913937355040e35c84d14a0a6c8d115a8))
* **render:** scale GPU depth views with the rendering resolution ([#245](https://github.com/tekulvw/mag-recomp/issues/245)) ([90f287d](https://github.com/tekulvw/mag-recomp/commit/90f287d7ec84d89ec084ffa9e58d1b7b4c75fa6e))
* **sdk:** pin runtime-2026.11.23-gameupdate so linked accounts get past the launcher's update check ([#248](https://github.com/tekulvw/mag-recomp/issues/248)) ([5e63f57](https://github.com/tekulvw/mag-recomp/commit/5e63f5757b1386998f5dbac858f31c8065e95935))
* **sdk:** pin runtime-2026.11.23-kbmerge so the keyboard works alongside a connected controller ([#232](https://github.com/tekulvw/mag-recomp/issues/232)) ([09a95c3](https://github.com/tekulvw/mag-recomp/commit/09a95c368f41d5ed1bec41fc113912b78a095352))


### Performance

* **controls:** stop re-reading the UI tree at every recognition ([#241](https://github.com/tekulvw/mag-recomp/issues/241)) ([ff0dea4](https://github.com/tekulvw/mag-recomp/commit/ff0dea432f9d66680f7bbe58ee665460f710bf1f))


### Documentation

* **controls:** record the Windows in-game checks and the on/off frame rate ([#231](https://github.com/tekulvw/mag-recomp/issues/231)) ([9240b5d](https://github.com/tekulvw/mag-recomp/commit/9240b5d8f949ec67b10f8fe40d733a692258a9be))

## [0.6.0](https://github.com/tekulvw/mag-recomp/compare/v0.5.6...v0.6.0) (2026-11-23)


### Features

* **installer:** build keyboard and mouse controls into player builds ([#228](https://github.com/tekulvw/mag-recomp/issues/228)) ([d702743](https://github.com/tekulvw/mag-recomp/commit/d7027439fb0fce6b6d798293f2baf1a457a08270))
* **player:** link the launcher to a magtest.online portal account ([#226](https://github.com/tekulvw/mag-recomp/issues/226)) ([4a3faad](https://github.com/tekulvw/mag-recomp/commit/4a3faad332a62108ed1f53a061e5c135df8cb637))
* **player:** settings window on Windows and Linux, opened with F10 ([#229](https://github.com/tekulvw/mag-recomp/issues/229)) ([69cb00a](https://github.com/tekulvw/mag-recomp/commit/69cb00aeadc1a28e289808a7f899b4a3b894e875))
* **sdk:** pin runtime-2026.11.22-npticket and add an opt-in portal ticket sign-in profile ([#224](https://github.com/tekulvw/mag-recomp/issues/224)) ([af53c3c](https://github.com/tekulvw/mag-recomp/commit/af53c3c05e444e2ee3abfadfe0f56a51a79060bb))


### Bug Fixes

* **installer:** make the MAG folder self-contained ([#227](https://github.com/tekulvw/mag-recomp/issues/227)) ([cc77ba9](https://github.com/tekulvw/mag-recomp/commit/cc77ba9d96fc3697193ff99e8e0c6a2bfa6b2efd))
* **sdk:** pin runtime-2026.11.22-kbshared so Windows uses the Linux keyboard layout ([#230](https://github.com/tekulvw/mag-recomp/issues/230)) ([bbc054f](https://github.com/tekulvw/mag-recomp/commit/bbc054f10d35d7af6278aa07bf58b56cefb27be8))

## [0.5.6](https://github.com/tekulvw/mag-recomp/compare/v0.5.5...v0.5.6) (2026-11-22)


### Documentation

* **installer:** name where RPCS3 installs libsre.sprx on each platform ([#222](https://github.com/tekulvw/mag-recomp/issues/222)) ([738c8e1](https://github.com/tekulvw/mag-recomp/commit/738c8e15a10ab9881ae8131e13e31770b9e906aa))

## [0.5.5](https://github.com/tekulvw/mag-recomp/compare/v0.5.4...v0.5.5) (2026-11-22)


### Documentation

* link the support Discord server ([#219](https://github.com/tekulvw/mag-recomp/issues/219)) ([f006b18](https://github.com/tekulvw/mag-recomp/commit/f006b1891f0e1ab48c82da5253cbf0e6e93bd907))

## [0.5.4](https://github.com/tekulvw/mag-recomp/compare/v0.5.3...v0.5.4) (2026-11-22)


### Bug Fixes

* **installer:** sign the whole macOS app bundle so downloads are not reported as damaged ([#218](https://github.com/tekulvw/mag-recomp/issues/218)) ([834d7dd](https://github.com/tekulvw/mag-recomp/commit/834d7dd13fde7c75bb41620039c2528e2c05033e))

## [0.5.3](https://github.com/tekulvw/mag-recomp/compare/v0.5.2...v0.5.3) (2026-11-20)


### Performance

* **sdk:** pin runtime-2026.11.20-wwsjm and run the native WWS job manager by default on Windows and Linux ([#216](https://github.com/tekulvw/mag-recomp/issues/216)) ([39aac78](https://github.com/tekulvw/mag-recomp/commit/39aac78eb47ea81598c610137adf4b4705e72acd))

## [0.5.2](https://github.com/tekulvw/mag-recomp/compare/v0.5.1...v0.5.2) (2026-11-19)


### Bug Fixes

* **firmware:** accept the system software 4.93 libsre module ([#211](https://github.com/tekulvw/mag-recomp/issues/211)) ([19e04cb](https://github.com/tekulvw/mag-recomp/commit/19e04cb2a2eb9e7128f97b098a9ae626b827e433))
* **runtime:** pin runtime-2026.11.16-guards ([#194](https://github.com/tekulvw/mag-recomp/issues/194)) ([b63d5e4](https://github.com/tekulvw/mag-recomp/commit/b63d5e4986e3151cf1daae10c82f7fc72f73bba7))
* **windows:** keep the 1 ms timer resolution when minimized, occluded or muted ([#190](https://github.com/tekulvw/mag-recomp/issues/190)) ([69a862d](https://github.com/tekulvw/mag-recomp/commit/69a862dd9b10c403ea5a8a6a41fffc20763c8602))


### Performance

* **installer:** link and enable native Edge geometry on macOS and Windows too ([#193](https://github.com/tekulvw/mag-recomp/issues/193)) ([3aa8b40](https://github.com/tekulvw/mag-recomp/commit/3aa8b402e6409efeea057566dd65b7eb0622dabd))
* **linux:** acquire and present on the present thread by default ([#196](https://github.com/tekulvw/mag-recomp/issues/196)) ([652e30c](https://github.com/tekulvw/mag-recomp/commit/652e30ca198832b044f3af53b14221943eeb6ae3))
* **linux:** hand the Vulkan backend only the vertex-constant rows a program reads ([#205](https://github.com/tekulvw/mag-recomp/issues/205)) ([06b7e50](https://github.com/tekulvw/mag-recomp/commit/06b7e509dd599f63b9179bf16e12d11c03d1985a))
* **macos:** record Metal draws on the encode thread by default ([#192](https://github.com/tekulvw/mag-recomp/issues/192)) ([914ab4b](https://github.com/tekulvw/mag-recomp/commit/914ab4b32b4c33c31922fb9945b01e1b5a4885cf))
* **macos:** turn on the fast PPU guest accessors on macOS too ([#198](https://github.com/tekulvw/mag-recomp/issues/198)) ([3f0f8fc](https://github.com/tekulvw/mag-recomp/commit/3f0f8fce22323a72074ee3cbcd62eb7480a19296))
* **runtime:** pin runtime-2026.11.15-spukick and wake the FIFO walker on SPU put writes ([#191](https://github.com/tekulvw/mag-recomp/issues/191)) ([73737f5](https://github.com/tekulvw/mag-recomp/commit/73737f5f1f1e2c437be9a3710072ae51d4be96c6))
* **runtime:** pin runtime-2026.11.17-rz and run SPU float ops natively on AVX-512 ([#199](https://github.com/tekulvw/mag-recomp/issues/199)) ([eb8c1af](https://github.com/tekulvw/mag-recomp/commit/eb8c1afd725448fda3b7f8ca9148d97f9b03a894))
* **sdk:** pin runtime-2026.11.17-mfcfast and run the compact SPU MFC paths on Windows and macOS ([#202](https://github.com/tekulvw/mag-recomp/issues/202)) ([6a79bb2](https://github.com/tekulvw/mag-recomp/commit/6a79bb283e5fd4296e13cab8f6a16e72d515a90f))
* **sdk:** pin runtime-2026.11.18-chaninline and run the lifted SPU channel latches and status reads inline on Windows and Linux ([#209](https://github.com/tekulvw/mag-recomp/issues/209)) ([1b6c48c](https://github.com/tekulvw/mag-recomp/commit/1b6c48cb024b637a1c0123eac3208c82a447f2c0))
* **sdk:** pin runtime-2026.11.18-dispatch and run the compact SPU MFC paths on Linux ([#208](https://github.com/tekulvw/mag-recomp/issues/208)) ([84df29a](https://github.com/tekulvw/mag-recomp/commit/84df29a78cf989c3cbf7bdd6a187516140b90e91))
* **sdk:** pin runtime-2026.11.18-fifolean ([#206](https://github.com/tekulvw/mag-recomp/issues/206)) ([15278f9](https://github.com/tekulvw/mag-recomp/commit/15278f9678e1a6f82410b12578f52b67e39da9a5))
* **sdk:** pin runtime-2026.11.18-walker and keep the previous draw's pipeline and the vector vertex fetch on Windows and Linux ([#203](https://github.com/tekulvw/mag-recomp/issues/203)) ([1888e09](https://github.com/tekulvw/mag-recomp/commit/1888e098bf61c75b630f677a4e4df9801021b36e))
* **sdk:** pin runtime-2026.11.18-walkerlean ([#204](https://github.com/tekulvw/mag-recomp/issues/204)) ([abebc4d](https://github.com/tekulvw/mag-recomp/commit/abebc4d97e94935fc399ce0e37afaee70640f233))
* **sdk:** pin runtime-2026.11.19-cmp32 and take the short SPU indirect-dispatch entry on Linux ([#213](https://github.com/tekulvw/mag-recomp/issues/213)) ([19b28ea](https://github.com/tekulvw/mag-recomp/commit/19b28ea7ff77eb39d050a2bf2344cbaf41352f40))
* **sdk:** pin runtime-2026.11.19-ibfast and take the short SPU indirect-dispatch entry on Windows ([#212](https://github.com/tekulvw/mag-recomp/issues/212)) ([eac143b](https://github.com/tekulvw/mag-recomp/commit/eac143b51f769629f8497246623bef7ee211cefc))
* **spu:** lift the WWS policy with the runtime lifter and --promote-regs ([#200](https://github.com/tekulvw/mag-recomp/issues/200)) ([c67f0f3](https://github.com/tekulvw/mag-recomp/commit/c67f0f3fda20099addebb47f6909733bc9f9ded7))
* **windows:** drop clang-cl thread-local access guards in C units ([#197](https://github.com/tekulvw/mag-recomp/issues/197)) ([af7f1ba](https://github.com/tekulvw/mag-recomp/commit/af7f1ba35617d919113b1db9da2e7b1b273ef4b8))
* **windows:** hand the Vulkan backend only the vertex-constant rows a program reads ([#207](https://github.com/tekulvw/mag-recomp/issues/207)) ([131bcb8](https://github.com/tekulvw/mag-recomp/commit/131bcb84c676759d3f3d69b4f6503486bda5aec4))
* **windows:** turn on the runtime's fast PPU guest accessors ([#195](https://github.com/tekulvw/mag-recomp/issues/195)) ([4e2fc31](https://github.com/tekulvw/mag-recomp/commit/4e2fc318e89282b806fd60167475b682e7e60d5d))


### Documentation

* correct the native Edge evidence and list runtime defaults the pin turns on ([#188](https://github.com/tekulvw/mag-recomp/issues/188)) ([9e39a63](https://github.com/tekulvw/mag-recomp/commit/9e39a63c635107df81c275ddee2b77086e54a622))

## [0.5.1](https://github.com/tekulvw/mag-recomp/compare/v0.5.0...v0.5.1) (2026-11-13)


### Bug Fixes

* **release:** require releasable titles for SDK updates ([#182](https://github.com/tekulvw/mag-recomp/issues/182)) ([4f908f9](https://github.com/tekulvw/mag-recomp/commit/4f908f98a666fa8fbbb10fd0c3a521286c74d40d))
* **render:** declare only sampled fragment texture units ([#183](https://github.com/tekulvw/mag-recomp/issues/183)) ([46cd235](https://github.com/tekulvw/mag-recomp/commit/46cd23574e89e30c6bd4132e9733774a5237c175))
* **sdk:** refresh reviewed runtime pin and coherence defaults ([59775de](https://github.com/tekulvw/mag-recomp/commit/59775deab94ac7f4c47cfb2bd899c2f1af28f54a))


### Performance

* **linux:** enable validated native geometry jobs by default ([#187](https://github.com/tekulvw/mag-recomp/issues/187)) ([fde31af](https://github.com/tekulvw/mag-recomp/commit/fde31aff45800dd18e0aaf0a344b3199c01329d2))
* **render:** index native scene and Vulkan resource lookups ([#186](https://github.com/tekulvw/mag-recomp/issues/186)) ([a05e05a](https://github.com/tekulvw/mag-recomp/commit/a05e05ac1e3497390b181ed7e64b21f2dedbb1a9))
* **render:** reuse retired Vulkan buffer allocations ([#184](https://github.com/tekulvw/mag-recomp/issues/184)) ([ba59663](https://github.com/tekulvw/mag-recomp/commit/ba596639c72cfdbef305ee898545802a965a5362))
* **windows:** cache getenv for the runtime and MAG sources ([#140](https://github.com/tekulvw/mag-recomp/issues/140)) ([f529e06](https://github.com/tekulvw/mag-recomp/commit/f529e062f968022ab9e91c1c2e06bc94ec421e2e))

## [0.5.0](https://github.com/tekulvw/mag-recomp/compare/v0.4.0...v0.5.0) (2026-11-10)


### Features

* **controls:** add the opt-in game controls adapter ([619d29a](https://github.com/tekulvw/mag-recomp/commit/619d29a4a4d685c31e51500e6b038f68f3ee3a36))
* **controls:** add the opt-in game controls adapter ([732276f](https://github.com/tekulvw/mag-recomp/commit/732276fcad963765561609370bde520b8444c6ed))
* **controls:** capture keyboard and mouse on Linux through SDL ([10b56fe](https://github.com/tekulvw/mag-recomp/commit/10b56feaeb59aadc1e116d4f218a4db5ecb17e75))
* **controls:** capture keyboard and mouse on Linux through SDL ([64d1dc8](https://github.com/tekulvw/mag-recomp/commit/64d1dc8daa6781a1324fb7cee0c22bf159469e3b))
* **controls:** capture keyboard and mouse on Windows through Raw Input ([7fbf410](https://github.com/tekulvw/mag-recomp/commit/7fbf41076aa1c7137916558f5abe6178f743e19a))
* **controls:** capture keyboard and mouse on Windows through Raw Input ([d9cd38c](https://github.com/tekulvw/mag-recomp/commit/d9cd38c3c663db13aefbc0f35ef8387dd3b8bf7f))
* **controls:** prepare the controls hook stage and build it from the installer recipe ([da9fa76](https://github.com/tekulvw/mag-recomp/commit/da9fa76aa9871be36b32454b5433dfde70a95e93))
* **controls:** prepare the controls hook stage and build it from the installer recipe ([1490dba](https://github.com/tekulvw/mag-recomp/commit/1490dba3f8590e6f31f84ee49d801e62edf159b4))
* **controls:** register the game controls catalog with the settings service ([68980fd](https://github.com/tekulvw/mag-recomp/commit/68980fd3174c0b438b38bc6ce5f8c50d0cc4784c))
* **controls:** register the game controls catalog with the settings service ([87394f7](https://github.com/tekulvw/mag-recomp/commit/87394f7dd93c6668dce34f6e96b329b729904dee))
* **controls:** trace mouse motion after each Linux mouse re-lock (opt-in) ([#161](https://github.com/tekulvw/mag-recomp/issues/161)) ([8604da9](https://github.com/tekulvw/mag-recomp/commit/8604da9451f65f15e091d6901e9dc7eda343e538))
* **extension:** opt-in payload override at the WWS policy payload call ([cc66a66](https://github.com/tekulvw/mag-recomp/commit/cc66a66012fbce3c8608322ebeb0cfd09d4236fc))
* **extension:** opt-in payload override at the WWS policy payload call ([786c8cd](https://github.com/tekulvw/mag-recomp/commit/786c8cd19ce4775dfbc4030df81bcb15485d1e2a))
* **spu:** opt-in native Edge geometry job through the payload override ([#174](https://github.com/tekulvw/mag-recomp/issues/174)) ([9344e2a](https://github.com/tekulvw/mag-recomp/commit/9344e2ad1bf68b2248558819853e190d3d21367d))


### Bug Fixes

* **controls:** confine the Linux mouse lock to the game window and log capture changes ([95b4fe6](https://github.com/tekulvw/mag-recomp/commit/95b4fe66fdb4f80a01f8429c7e62d01fd3d37058))
* **controls:** debounce the menu mouse-lock release ([#162](https://github.com/tekulvw/mag-recomp/issues/162)) ([ba1b093](https://github.com/tekulvw/mag-recomp/commit/ba1b093a30b04c45f008ec5be0881068fabc7ed4))
* **controls:** do not re-acquire a held mouse lock on every click ([#164](https://github.com/tekulvw/mag-recomp/issues/164)) ([b161974](https://github.com/tekulvw/mag-recomp/commit/b161974783079384ea6f109f3b3d791643f34ccf))
* **controls:** log Windows capture changes and ignore input from an unfocused window ([ed3fbf6](https://github.com/tekulvw/mag-recomp/commit/ed3fbf6dec29983874509b03c4b1c831d70157b6))
* **controls:** release the mouse lock while a menu holds look, and ignore the re-lock warp ([88a34b0](https://github.com/tekulvw/mag-recomp/commit/88a34b09d3ffd1267d4832e58bb46058d93f72d8))
* **installer:** splice the full-width CTR audio command builder by default ([#154](https://github.com/tekulvw/mag-recomp/issues/154)) ([8b7a6aa](https://github.com/tekulvw/mag-recomp/commit/8b7a6aa852dc6a76f8250b741392e906d3c910e1))
* **tools:** payload hook steps update Windows receipt keys in place ([#176](https://github.com/tekulvw/mag-recomp/issues/176)) ([284ebc1](https://github.com/tekulvw/mag-recomp/commit/284ebc16e96433a43c4df890d99a590e41627a0e))


### Performance

* **build:** an x86-64-v4 level, chosen automatically where the CPU has AVX-512 ([#168](https://github.com/tekulvw/mag-recomp/issues/168)) ([95a17ae](https://github.com/tekulvw/mag-recomp/commit/95a17aeefd76308eaa50aaab33bc66dbe884ece9))
* **build:** lift indirectly reached WWS job code (--static-indirect) ([#155](https://github.com/tekulvw/mag-recomp/issues/155)) ([2e6cdf8](https://github.com/tekulvw/mag-recomp/commit/2e6cdf841c34b4cd0d9b5eef2d10894a843f4e2a))
* **build:** register-promote the streamed job modules on every host ([#170](https://github.com/tekulvw/mag-recomp/issues/170)) ([83a3c15](https://github.com/tekulvw/mag-recomp/commit/83a3c156a22750dd847bf73c11df9a9a8aa4c5ab))
* **build:** use x86-64-v3 code generation when the build CPU supports it ([#144](https://github.com/tekulvw/mag-recomp/issues/144)) ([3c40d33](https://github.com/tekulvw/mag-recomp/commit/3c40d338838d826abd3063763d5475596e11b17c))
* **windows:** time the frame clock with the performance counter ([#141](https://github.com/tekulvw/mag-recomp/issues/141)) ([74dae46](https://github.com/tekulvw/mag-recomp/commit/74dae46f37a6f7f575a1ced96542f71503018af9))


### Documentation

* a controller is needed for matches on Windows ([#143](https://github.com/tekulvw/mag-recomp/issues/143)) ([7ec0e49](https://github.com/tekulvw/mag-recomp/commit/7ec0e4988d8137d01a2ad09fed4507d96432cafb))
* add development notes on workflow, the SDK fork, run verification and performance ([#146](https://github.com/tekulvw/mag-recomp/issues/146)) ([a1a091f](https://github.com/tekulvw/mag-recomp/commit/a1a091f2cc103c1d862a9678edda8abf5e394a1a))
* Linux and Windows host build facts, and current installer status ([#145](https://github.com/tekulvw/mag-recomp/issues/145)) ([3c2002b](https://github.com/tekulvw/mag-recomp/commit/3c2002bc6619984f3e5c39ea685105afa8f36ebe))
* list the ps3recomp switches mag-recomp sets and check the list ([#142](https://github.com/tekulvw/mag-recomp/issues/142)) ([5c11668](https://github.com/tekulvw/mag-recomp/commit/5c11668e376c34b20223454a8b12031c70ae56ee))
* record the macOS online match and the first-launch permission step ([#138](https://github.com/tekulvw/mag-recomp/issues/138)) ([f131e36](https://github.com/tekulvw/mag-recomp/commit/f131e367f29c98e9a5815a5eef10b96ffb47a40b))
* **render:** design notes and performance history for the Main path ([#147](https://github.com/tekulvw/mag-recomp/issues/147)) ([60726b5](https://github.com/tekulvw/mag-recomp/commit/60726b553d7b4e0814f9354b2279355d01d61930))
* **render:** Edge geometry job return value and finish contract ([#175](https://github.com/tekulvw/mag-recomp/issues/175)) ([e9f3fe9](https://github.com/tekulvw/mag-recomp/commit/e9f3fe9040a1778ec3061b972e7cfa711a8f1e04))
* **render:** frontend architecture, scope and acceptance ([#148](https://github.com/tekulvw/mag-recomp/issues/148)) ([de2d14d](https://github.com/tekulvw/mag-recomp/commit/de2d14d24c63c6410bb9a740b3ec8144274277bc))
* **render:** specify the Edge geometry child job ([#172](https://github.com/tekulvw/mag-recomp/issues/172)) ([c88968d](https://github.com/tekulvw/mag-recomp/commit/c88968deb424f0dfabfcc7c662b500ef852494de))

## [0.4.0](https://github.com/tekulvw/mag-recomp/compare/v0.3.0...v0.4.0) (2026-11-08)


### Features

* add keyboard mouse and controller binding settings ([#19](https://github.com/tekulvw/mag-recomp/issues/19)) ([1b13665](https://github.com/tekulvw/mag-recomp/commit/1b136651ade047961e8d5bc7358336c61cef2c87))
* add portable Rust input engine and macOS capture ([#16](https://github.com/tekulvw/mag-recomp/issues/16)) ([421c220](https://github.com/tekulvw/mag-recomp/commit/421c220739a78d38a8a3558ba8a9a0882e198fbe))
* **boot:** turn on movie playback for engines built with FFmpeg ([#104](https://github.com/tekulvw/mag-recomp/issues/104)) ([9616fb1](https://github.com/tekulvw/mag-recomp/commit/9616fb18cdb5d67f89858bac99a07a6c2d2f3955))
* **diagnostics:** opt-in watchdog for stalled job-completion waits ([#113](https://github.com/tekulvw/mag-recomp/issues/113)) ([2f44452](https://github.com/tekulvw/mag-recomp/commit/2f44452ff06d5afa1a3b0df024c023b26843a4cd))
* **installer:** ask Windows players for their name on first launch ([#132](https://github.com/tekulvw/mag-recomp/issues/132)) ([e639bd5](https://github.com/tekulvw/mag-recomp/commit/e639bd5217eb8ab2647e950fb3b419c252fd7031))
* **installer:** build the Windows player on the runtime's Vulkan backend ([#128](https://github.com/tekulvw/mag-recomp/issues/128)) ([075e0f9](https://github.com/tekulvw/mag-recomp/commit/075e0f9ee71a2095c8ccb3a7b394c89948e3b566))
* let several extensions register lifecycle callbacks ([0e4ddbc](https://github.com/tekulvw/mag-recomp/commit/0e4ddbc995a39978e87d2f67e131ba000f2da2b9))
* **player:** server and player name settings on Windows and Linux ([#125](https://github.com/tekulvw/mag-recomp/issues/125)) ([e38c6a5](https://github.com/tekulvw/mag-recomp/commit/e38c6a5fbbef26d6c80f87f4962f8617ed2bd4ea))
* **render:** adapt a captured Shadow run to the native cascade pass ([b3e22c2](https://github.com/tekulvw/mag-recomp/commit/b3e22c2792bd1ed4141b17ff8a7f3506d36b81c8))
* **render:** add the portable render adapter core crate ([#27](https://github.com/tekulvw/mag-recomp/issues/27)) ([95d6d8c](https://github.com/tekulvw/mag-recomp/commit/95d6d8ca03f49e6e8134a51db826a229139989e9))
* **render:** animated fragment built-in rows from decoded role values in the glue ([caadf21](https://github.com/tekulvw/mag-recomp/commit/caadf215efef194fdf079f5ff9da045c3558701c))
* **render:** apply clean-room spec errata and add group 0 and group 3 wind ([#44](https://github.com/tekulvw/mag-recomp/issues/44)) ([177aead](https://github.com/tekulvw/mag-recomp/commit/177aead792f5593439136a4831852448d910211c))
* **render:** clean-room group transitions and Main producer effects ([e9ec299](https://github.com/tekulvw/mag-recomp/commit/e9ec2998c3c03c396279874e4e3a4c5883fce561))
* **render:** clean-room group transitions and Main producer effects ([c985f0a](https://github.com/tekulvw/mag-recomp/commit/c985f0abce928351c4fb89692bc23cddc9b44986))
* **render:** clean-room Main lighting, group-twelve and fog producers ([d02129d](https://github.com/tekulvw/mag-recomp/commit/d02129d96b305e61a490d2d39f1f850d82f6cc72))
* **render:** clean-room Main lighting, group-twelve and fog producers ([d058dae](https://github.com/tekulvw/mag-recomp/commit/d058dae5684f6043d88fd25975f7b3d00d7945d9))
* **render:** clean-room Main scene planner core ([87129f2](https://github.com/tekulvw/mag-recomp/commit/87129f23e4e540271d5e1bd433d147f270b60dd3))
* **render:** clean-room Main scene planner core ([6bf07dd](https://github.com/tekulvw/mag-recomp/commit/6bf07dd1bc7523c7c502edfded2271d8f4db11dd))
* **render:** clean-room material values, program compilation, vertex inputs and raster state ([705b40a](https://github.com/tekulvw/mag-recomp/commit/705b40a6f927c4e0b48dda999230eda640d7bc6e))
* **render:** clean-room material values, program compilation, vertex inputs and raster state ([38deb26](https://github.com/tekulvw/mag-recomp/commit/38deb269bfe8c2ed8391429f01de846641a3f40c))
* **render:** clean-room packed normals, skinning and ripple deformation ([3084cec](https://github.com/tekulvw/mag-recomp/commit/3084cecdb2e2ed5663523425730b2c17baf4c016))
* **render:** clean-room packed normals, skinning and ripple deformation ([e1ddae0](https://github.com/tekulvw/mag-recomp/commit/e1ddae04b01e1903abf7c0ba817216098e221bc4))
* **render:** clean-room partition streams, material sources and fragment built-ins ([#50](https://github.com/tekulvw/mag-recomp/issues/50)) ([8b7729b](https://github.com/tekulvw/mag-recomp/commit/8b7729b78e386604e6bf3bf4267f645f9ab905f6))
* **render:** clean-room Shadow pass behaviour, settled parts only ([#58](https://github.com/tekulvw/mag-recomp/issues/58)) ([0356886](https://github.com/tekulvw/mag-recomp/commit/035688633736b37a24e3ea55a401ff1e4d893711))
* **render:** clean-room texture unit controls and material setup ([de80cb5](https://github.com/tekulvw/mag-recomp/commit/de80cb5c5873e60ee418848bbe04a7879e1bc7b4))
* **render:** clean-room texture unit controls and material setup ([453a2c0](https://github.com/tekulvw/mag-recomp/commit/453a2c054c792d4d07a06cf60d6240da8750320a))
* **render:** cohort and update-loop bridges for the render adapter ([#76](https://github.com/tekulvw/mag-recomp/issues/76)) ([015609d](https://github.com/tekulvw/mag-recomp/commit/015609da4a783b830aac21955c2710ee3432cefb))
* **render:** compute animated fragment built-in rows with the clean-room scale factors ([f2e9be2](https://github.com/tekulvw/mag-recomp/commit/f2e9be2da66110f06e841c86b5d0c5bd46101e79))
* **render:** deform group 3 and 4 Shadow casters as Main does ([0ebe053](https://github.com/tekulvw/mag-recomp/commit/0ebe053e1f046ccf997d2804c331048df60a05ad))
* **render:** describe the native Shadow cascade pass from the captured facts ([966cd06](https://github.com/tekulvw/mag-recomp/commit/966cd0642cdb6cdafd6b3435921df454adba8573))
* **render:** glue between the clean-room behaviour crate and the adapter core ([dd20fcf](https://github.com/tekulvw/mag-recomp/commit/dd20fcf1f53a7d6d6d8f6ca6cfcdd689a1914112))
* **render:** glue between the clean-room behaviour crate and the adapter core ([e5aa160](https://github.com/tekulvw/mag-recomp/commit/e5aa1603fe1809f01d36306ade30a410a0e13857))
* **render:** implement the Shadow pass facts settled by the job recording ([5f29743](https://github.com/tekulvw/mag-recomp/commit/5f297432ac05673f9b70b930d8cf03f2905a7eb9))
* **render:** migrate adapter cohort geometry and depth sources ([7329f62](https://github.com/tekulvw/mag-recomp/commit/7329f622bd231ed8d136301883083a1938db6dea))
* **render:** migrate adapter Main finish, group-twelve inputs and client scene ([14a2ad0](https://github.com/tekulvw/mag-recomp/commit/14a2ad0972f64ebd0f51d716b433fb99d6eacb8e))
* **render:** migrate adapter source capture, caches and stream codecs ([c029d45](https://github.com/tekulvw/mag-recomp/commit/c029d454a9c72f39bd9832e7b77b65b838af7d34))
* **render:** migrate the adapter cohort, source-copy and client scene entry points ([3766990](https://github.com/tekulvw/mag-recomp/commit/376699089bf1a763ecff70911afc24405de116bf))
* **render:** migrate the adapter depth source entry point ([88f3d42](https://github.com/tekulvw/mag-recomp/commit/88f3d423bb073229e5c1e20572d9ff0b58989d0c))
* **render:** migrate the adapter material capture, values, compilation and vertex inputs ([569c5ed](https://github.com/tekulvw/mag-recomp/commit/569c5ed44790f719855e259f6fa1311ee2807151))
* **render:** migrate the ring terminal writers and generalise the empty pass ([#64](https://github.com/tekulvw/mag-recomp/issues/64)) ([4092cf9](https://github.com/tekulvw/mag-recomp/commit/4092cf97dc6f0bbb31754e73311a146f6739175e))
* **render:** native depth bias (constant plus slope, no clamp) ([#54](https://github.com/tekulvw/mag-recomp/issues/54)) ([9e0aa82](https://github.com/tekulvw/mag-recomp/commit/9e0aa82a78be7d75ad90f84e199ad000111fd67e))
* **render:** native GPU timing on Vulkan ([#55](https://github.com/tekulvw/mag-recomp/issues/55)) ([3469bee](https://github.com/tekulvw/mag-recomp/commit/3469beeb2cdd724bca4387579377e0a4fb1d3504))
* **render:** opt-in deformation sources in the Depth source capture ([5c66ac2](https://github.com/tekulvw/mag-recomp/commit/5c66ac2d4aaa66339979d0443b5d36f8581e7e92))
* **render:** opt-in GPU group-zero deformation through the packet compute prefix ([053922d](https://github.com/tekulvw/mag-recomp/commit/053922d539811f7bbccd336ba1a8274a20310d97))
* **render:** opt-in render adapter build from the public crates ([b128f89](https://github.com/tekulvw/mag-recomp/commit/b128f891079adbc7877db66e25ee5ef6822b7118))
* **render:** opt-in reserved-order Main commit on Vulkan ([#23](https://github.com/tekulvw/mag-recomp/issues/23)) ([ba0531c](https://github.com/tekulvw/mag-recomp/commit/ba0531c0f619f7707799024381b7b27d320023b4))
* **render:** opt-in resident uploaded images on Vulkan ([#26](https://github.com/tekulvw/mag-recomp/issues/26)) ([de496cf](https://github.com/tekulvw/mag-recomp/commit/de496cf453d9ff7124bb54dc55ffd9fa1d7a9575))
* **render:** opt-in Vulkan host and native frontend on Windows ([#124](https://github.com/tekulvw/mag-recomp/issues/124)) ([270886a](https://github.com/tekulvw/mag-recomp/commit/270886a67373d0a77a1cc2ca16dbb62a71336f1d))
* **render:** owned-arena builder for the scene packet ABI ([#45](https://github.com/tekulvw/mag-recomp/issues/45)) ([b98b6c9](https://github.com/tekulvw/mag-recomp/commit/b98b6c9faaa838dc784c574f57000b428b917c65))
* **render:** position reservations that bind their imports at the boundary ([#106](https://github.com/tekulvw/mag-recomp/issues/106)) ([37bdc6f](https://github.com/tekulvw/mag-recomp/commit/37bdc6f4706d3784b91a3da678dc684915493e02))
* **render:** position-only reservations through the native worker ([6591890](https://github.com/tekulvw/mag-recomp/commit/659189096335745bdeae759d53af801a5d7cdca7))
* **render:** position-only scene reservations on Metal ([d5d6c53](https://github.com/tekulvw/mag-recomp/commit/d5d6c539fa93818a95541bd3d474c2326519a3b5))
* **render:** publish adapter RSX state, program and stream readers ([97ed40a](https://github.com/tekulvw/mag-recomp/commit/97ed40adacbcd823ba381e18e94f25de27c6e327))
* **render:** publish adapter RSX state, program and stream readers ([5ef6577](https://github.com/tekulvw/mag-recomp/commit/5ef65776d9a5255f8282db3b2fca42338f40a1f1))
* **render:** publish adapter Shadow, cohort and binding readers ([2cdf4f9](https://github.com/tekulvw/mag-recomp/commit/2cdf4f92d33bdb21134f8c0cc35949f57911a30e))
* **render:** publish adapter Shadow, cohort and binding readers ([e2c6f7a](https://github.com/tekulvw/mag-recomp/commit/e2c6f7ae8dd98bddc2ccdf3846c32dacc885d828))
* **render:** skin admitted group 7 Shadow casters as Main does ([24d001c](https://github.com/tekulvw/mag-recomp/commit/24d001cd4c6c3ab9bc9f4f88b8b28e684f1a53ca))
* **render:** stage portable Rust frontend integration ([#21](https://github.com/tekulvw/mag-recomp/issues/21)) ([9cf89d6](https://github.com/tekulvw/mag-recomp/commit/9cf89d6c6f00ea5d96c4d213ae24851d65fc1d9a))
* **render:** state-only replay of recorded RSX method writes ([04d68ed](https://github.com/tekulvw/mag-recomp/commit/04d68ed26d3a93f0d3b190ffd6d177388026372b))
* **render:** stored-depth bounds on D3D12 through the depth bounds test ([#111](https://github.com/tekulvw/mag-recomp/issues/111)) ([7243293](https://github.com/tekulvw/mag-recomp/commit/72432938bdc75bf5dec1eb1f9a5169583417ab85))
* **render:** stored-depth bounds on Vulkan through the depth bounds test ([#24](https://github.com/tekulvw/mag-recomp/issues/24)) ([ca2d015](https://github.com/tekulvw/mag-recomp/commit/ca2d015fc0f3a378cda68acfa0572fef31d2dd42))
* support shared native button bindings across menu contexts ([#20](https://github.com/tekulvw/mag-recomp/issues/20)) ([66e9204](https://github.com/tekulvw/mag-recomp/commit/66e92041392a2776ab23b5770b5979cfa39b0ecf))
* **tools:** discover indirect-branch targets in WWS job modules ([#57](https://github.com/tekulvw/mag-recomp/issues/57)) ([817efac](https://github.com/tekulvw/mag-recomp/commit/817efac85c310aa1e854e0ab5ddc7c4177725bdf))
* **tools:** pinned render adapter observer hooks for lifted PPU sources ([c52cb4f](https://github.com/tekulvw/mag-recomp/commit/c52cb4fc4af14abf6995b444f2934e6f36afd7c8))


### Bug Fixes

* **build:** compile SPU program sources from the checked directory ([#116](https://github.com/tekulvw/mag-recomp/issues/116)) ([28ce214](https://github.com/tekulvw/mag-recomp/commit/28ce21495b22191ed5c67093ab175a6872ec8735))
* **build:** keep the SPU decode cache off the thread stack on Linux ([#134](https://github.com/tekulvw/mag-recomp/issues/134)) ([af9e28c](https://github.com/tekulvw/mag-recomp/commit/af9e28c58731eac5057e6eef99b9eff899bf9470))
* **engine:** use a platform-neutral default window title ([#137](https://github.com/tekulvw/mag-recomp/issues/137)) ([0e0fbb4](https://github.com/tekulvw/mag-recomp/commit/0e0fbb49df9b95008e487aa3e5ae3cc2d3ba74d1))
* **installer:** keep a failed attempt's output and retry past bytecode caches ([#121](https://github.com/tekulvw/mag-recomp/issues/121)) ([7c31bb7](https://github.com/tekulvw/mag-recomp/commit/7c31bb7e9d66d399f3fec48da1a0955ce107d378))
* **installer:** keep Linux compiler driver names when resolving the recipe ([#129](https://github.com/tekulvw/mag-recomp/issues/129)) ([67ca600](https://github.com/tekulvw/mag-recomp/commit/67ca6003a96d087f699926b5ac887297fc962ad6))
* **installer:** keep players' saves in the installation ([#135](https://github.com/tekulvw/mag-recomp/issues/135)) ([6e5b8da](https://github.com/tekulvw/mag-recomp/commit/6e5b8dad3b0fba68c6f3284d5b44e07dcd79ed72))
* **installer:** keep the build interpreter's library path for PyInstaller ([#96](https://github.com/tekulvw/mag-recomp/issues/96)) ([80636ff](https://github.com/tekulvw/mag-recomp/commit/80636ffd9f748374cc68345760f16cf13249278b))
* **installer:** keep the reviewed dispatcher body identity ([b0ab3b4](https://github.com/tekulvw/mag-recomp/commit/b0ab3b42334500442ef458c661749c24db86c676))
* **installer:** pin and pack the dispatcher splice's fixed lifter ([#120](https://github.com/tekulvw/mag-recomp/issues/120)) ([953b5f1](https://github.com/tekulvw/mag-recomp/commit/953b5f167fc97e4d91af180f3562443ea252c7b0))
* **installer:** refuse a changed settings archive and never hang on it at launch ([#123](https://github.com/tekulvw/mag-recomp/issues/123)) ([0db9326](https://github.com/tekulvw/mag-recomp/commit/0db932603fcf54fd8ed8fedc086e0d31d6ca4bcc))
* **installer:** ship the movie playback defaults in packaged players ([#131](https://github.com/tekulvw/mag-recomp/issues/131)) ([ef03133](https://github.com/tekulvw/mag-recomp/commit/ef03133140f2970d1c1c75ffbc7ec60e14468d26))
* **installer:** splice the dispatcher with the tagged lifter fix ([#82](https://github.com/tekulvw/mag-recomp/issues/82)) ([2ab94ce](https://github.com/tekulvw/mag-recomp/commit/2ab94cea0f9302ce2878f6cdd515318b5d5f3176))
* **installer:** stage the pinned ELF parser for the dispatcher splice ([d5b7267](https://github.com/tekulvw/mag-recomp/commit/d5b7267a9d5c386a32dada559eca1a1b3c59789c))
* **installer:** survive GitHub release outages and explain download failures ([#126](https://github.com/tekulvw/mag-recomp/issues/126)) ([bc07a10](https://github.com/tekulvw/mag-recomp/commit/bc07a1005540ac144761a8e0b070d4635d163c2c))
* **installer:** trust the system CA bundle for downloads on macOS ([#122](https://github.com/tekulvw/mag-recomp/issues/122)) ([7324f39](https://github.com/tekulvw/mag-recomp/commit/7324f39ce3401d85e78c5f9ab80a76231dbfdc29))
* **player:** present each executed guest flip once ([#90](https://github.com/tekulvw/mag-recomp/issues/90)) ([59231c2](https://github.com/tekulvw/mag-recomp/commit/59231c248faf11749e55c50b50f76d1f3a1392d6))
* **player:** sign in to the server with the player's name ([#130](https://github.com/tekulvw/mag-recomp/issues/130)) ([7b740b3](https://github.com/tekulvw/mag-recomp/commit/7b740b359ab1739443a9c1b48bf1a841f61eb270))
* **render:** a positioned commit never waits on work behind its position, and a declined one completes its ticket ([#108](https://github.com/tekulvw/mag-recomp/issues/108)) ([f2a81cb](https://github.com/tekulvw/mag-recomp/commit/f2a81cbbb84059dbc565a0a1a8c229680e46d506))
* **render:** admit packets whose producer declares unresolved items ([#48](https://github.com/tekulvw/mag-recomp/issues/48)) ([a89afb2](https://github.com/tekulvw/mag-recomp/commit/a89afb29d4149f75486bfd28d2ddc9362003a315))
* **render:** attribute Vulkan scene refusals and check anisotropic samplers ([#51](https://github.com/tekulvw/mag-recomp/issues/51)) ([e3f9629](https://github.com/tekulvw/mag-recomp/commit/e3f96296dc0f807e77843bf6bbd8c811238e6eb9))
* **render:** build the native frontend on Windows with this build's compilers ([#102](https://github.com/tekulvw/mag-recomp/issues/102)) ([11f6b48](https://github.com/tekulvw/mag-recomp/commit/11f6b484ec91851e6b8be07e9d096dd9be56d086))
* **render:** check every technique-chunk region pair and cover the settled readings ([#53](https://github.com/tekulvw/mag-recomp/issues/53)) ([1a5a83e](https://github.com/tekulvw/mag-recomp/commit/1a5a83e310626c80e94eaec3e7a226c3b2ffe489))
* **render:** classify context DMA bindings in the RSX state preamble ([e21ed71](https://github.com/tekulvw/mag-recomp/commit/e21ed717bd630d85831b0862adb43d54dfec4bd7))
* **render:** classify the whole NV4097 method table in the state preamble ([72b7534](https://github.com/tekulvw/mag-recomp/commit/72b75341dbfcc619c04eaa903add08fc1fbc6a51))
* **render:** compile owned legacy HLSL on D3D12 with HLSL 2018 semantics ([#114](https://github.com/tekulvw/mag-recomp/issues/114)) ([ae122a2](https://github.com/tekulvw/mag-recomp/commit/ae122a2976b0cb226e42d697c8ddd57519f2ed63))
* **render:** compile the translator's HLSL on D3D12 despite -WX ([c42825d](https://github.com/tekulvw/mag-recomp/commit/c42825d68255e6ca0d70e02d67d4b46e568e471b))
* **render:** keep Rust thread stacks usable beside the runtime's static TLS ([#46](https://github.com/tekulvw/mag-recomp/issues/46)) ([9252afc](https://github.com/tekulvw/mag-recomp/commit/9252afc95dafda82c751f23258fe42fca6b472d8))
* **render:** keep the ring generation in bits 30-31 of the epoch word ([#81](https://github.com/tekulvw/mag-recomp/issues/81)) ([4e93b09](https://github.com/tekulvw/mag-recomp/commit/4e93b09c4c558cdf5f37a9a34420bf9724109bdf))
* **render:** link versioned shared glslang libraries on Linux ([#117](https://github.com/tekulvw/mag-recomp/issues/117)) ([c4250fd](https://github.com/tekulvw/mag-recomp/commit/c4250fde374b562ff2472f1993604cb4b68f3afe))
* **render:** never refuse Main admission because the host is slow to poll ([#22](https://github.com/tekulvw/mag-recomp/issues/22)) ([2c2950a](https://github.com/tekulvw/mag-recomp/commit/2c2950ae10f795f4fa4ae2248608049e78e5828a))
* **render:** positioned commits work across threads: no re-pin, release order, capacity backpressure, refusal logging and a cross-thread harness ([#110](https://github.com/tekulvw/mag-recomp/issues/110)) ([aa03c75](https://github.com/tekulvw/mag-recomp/commit/aa03c7531e0c79494bbd84b90f71440d2b784a9f))
* **render:** read a Shadow run's own family lists in the Depth source capture ([#85](https://github.com/tekulvw/mag-recomp/issues/85)) ([4502fe9](https://github.com/tekulvw/mag-recomp/commit/4502fe91c5e4b5fc8b0bb63302f7ed8e499931d3))
* **render:** read the enabled-group mask from the low half of the group-enable word ([#70](https://github.com/tekulvw/mag-recomp/issues/70)) ([f4dd443](https://github.com/tekulvw/mag-recomp/commit/f4dd443a0c1ccfac9cea3266337d8588295474cd))
* **render:** read the Main group-enable mask from the low half of its word ([0f27a13](https://github.com/tekulvw/mag-recomp/commit/0f27a13ee21a3e03b19dbcb90f5f7f03af031738))
* **render:** refuse D3D12 batch commands that name buffers outside the batch ([fe57d65](https://github.com/tekulvw/mag-recomp/commit/fe57d65f713fa8ea64486947fb5bc7203f07d6a1))
* **render:** releasing a position reservation waits for the caller lock ([#107](https://github.com/tekulvw/mag-recomp/issues/107)) ([cd988f5](https://github.com/tekulvw/mag-recomp/commit/cd988f5906077d5ce882ee45e7bd25ebbe0ac321))
* **render:** size D3D12 attachment view heaps for scene image indices ([#115](https://github.com/tekulvw/mag-recomp/issues/115)) ([985f5b9](https://github.com/tekulvw/mag-recomp/commit/985f5b9cdcd21eb4d3334a9bb25291fa231480d2))
* **runtime:** map the POSIX guest arena page and 4 GB aligned ([#119](https://github.com/tekulvw/mag-recomp/issues/119)) ([5346776](https://github.com/tekulvw/mag-recomp/commit/534677625ddc924084445501a75d5b704d8eeb11))
* **tools:** run the Metal native checker in the inherited environment ([#109](https://github.com/tekulvw/mag-recomp/issues/109)) ([e51c316](https://github.com/tekulvw/mag-recomp/commit/e51c316c1703880a070e79fc78aa28d4496f4988))
* **tools:** validate generated modules lifted on another host's path separator ([#112](https://github.com/tekulvw/mag-recomp/issues/112)) ([e69ebaa](https://github.com/tekulvw/mag-recomp/commit/e69ebaa68bbf92b83a0fd78cbf727692aa1bb09c))


### Performance

* **render:** fixed-size keys for the native sampler cache ([f461269](https://github.com/tekulvw/mag-recomp/commit/f461269fda5f34d40e13f18fc4309149ce31ca31))
* **render:** opt-in packet handover and worker-only validation for Main ([#84](https://github.com/tekulvw/mag-recomp/issues/84)) ([f8419df](https://github.com/tekulvw/mag-recomp/commit/f8419df497026ebf5604a94a749cc074c788fc09))
* **render:** reuse the native scene submission arrays ([abc16b2](https://github.com/tekulvw/mag-recomp/commit/abc16b24375365d1049e65496640266aa251b2ed))
* ship the accepted runtime defaults on every host ([#136](https://github.com/tekulvw/mag-recomp/issues/136)) ([1986be9](https://github.com/tekulvw/mag-recomp/commit/1986be976cf53b0ed6cf60b0030b002f78435ffa))


### Documentation

* a "For players" section in the README ([#127](https://github.com/tekulvw/mag-recomp/issues/127)) ([09d9a5c](https://github.com/tekulvw/mag-recomp/commit/09d9a5c64dda5458ccc59d2b6747e4ed22c1db4e))
* allow function hashes as identities in the clean-room method ([ba7549a](https://github.com/tekulvw/mag-recomp/commit/ba7549a4687a76192ea08856603cc7bdcf88e3dd))
* let default-off in-repo code use the extension points ([#79](https://github.com/tekulvw/mag-recomp/issues/79)) ([e85a394](https://github.com/tekulvw/mag-recomp/commit/e85a3940b047fb339a1a87aed2d68a3fb6a8a2e2))
* **render:** clean-room behaviour specification for the shadow pass ([#56](https://github.com/tekulvw/mag-recomp/issues/56)) ([e471f90](https://github.com/tekulvw/mag-recomp/commit/e471f9007a015b2443c1fd705d24fc3a8163c62c))
* **render:** clean-room behaviour specifications for deformation ([e3025f9](https://github.com/tekulvw/mag-recomp/commit/e3025f91b4bbf8c86ab78dc3703481ea048709d5))
* **render:** clean-room behaviour specifications for deformation ([6f23d17](https://github.com/tekulvw/mag-recomp/commit/6f23d17c55fc214ddcbcb9a80de103da86b892a5))
* **render:** clean-room behaviour specifications for Main planning and setup ([e082691](https://github.com/tekulvw/mag-recomp/commit/e082691522d7b0d13a432a97f215c6582ec78612))
* **render:** clean-room behaviour specifications for Main planning and setup ([3fb39c2](https://github.com/tekulvw/mag-recomp/commit/3fb39c28dfc4d3e044ec3d975ffdd4b335167104))
* **render:** clean-room behaviour specifications for Main producers ([981127e](https://github.com/tekulvw/mag-recomp/commit/981127e26164b3a7b798c5bdd6342d18db7e183b))
* **render:** clean-room behaviour specifications for Main producers ([d384dfb](https://github.com/tekulvw/mag-recomp/commit/d384dfbb893c32a1f4ea9a9a85ca537088ccc4d9))
* **render:** clean-room specifications for Main planner dependencies ([3989fb9](https://github.com/tekulvw/mag-recomp/commit/3989fb996a316af44d1e7b892d52f8a2d6e37cf7))
* **render:** clean-room specifications for Main planner dependencies ([c6d91d6](https://github.com/tekulvw/mag-recomp/commit/c6d91d67551ec44b1bc528856e4d6c59e03e06cc))
* **render:** close the synthetic Main frame's specification gaps ([#49](https://github.com/tekulvw/mag-recomp/issues/49)) ([3621060](https://github.com/tekulvw/mag-recomp/commit/3621060f352fe45f97a791775399012f034e63b9))
* **render:** integration design for the clean-room behaviour crate ([a748446](https://github.com/tekulvw/mag-recomp/commit/a748446367f362a73d7b9c792fe676489af8b062))
* **render:** integration design for the clean-room behaviour crate ([10915f7](https://github.com/tekulvw/mag-recomp/commit/10915f7b3294eafc92a09d42f08525b25923bd10))
* **render:** resolve implementer errata in clean-room specifications ([2aa89f7](https://github.com/tekulvw/mag-recomp/commit/2aa89f7026b65c7ae5af41a8d61f31343d24cb2d))
* **render:** resolve implementer errata in clean-room specifications ([64f299d](https://github.com/tekulvw/mag-recomp/commit/64f299d73b6cc5adb96b5adbfa8f81cad82d3323))
* **render:** settle the implementer's stream, built-in and chunk readings ([#52](https://github.com/tekulvw/mag-recomp/issues/52)) ([58f38d5](https://github.com/tekulvw/mag-recomp/commit/58f38d5651c03916463feae14d7411d1da0a1031))
* **render:** settle the shadow pass from its job-IO recording ([#59](https://github.com/tekulvw/mag-recomp/issues/59)) ([35cbbe6](https://github.com/tekulvw/mag-recomp/commit/35cbbe6a5ce9d42b83e2eac9169f3430e922459c))
* **render:** settle the shadow surface, raster state and unit-1 link ([#75](https://github.com/tekulvw/mag-recomp/issues/75)) ([bac3df4](https://github.com/tekulvw/mag-recomp/commit/bac3df432acdba52c2890096b89ba076c0c65e4f))
* **render:** shadow ring rule, shadow surface facts and the group-mask erratum ([#68](https://github.com/tekulvw/mag-recomp/issues/68)) ([41f9a6a](https://github.com/tekulvw/mag-recomp/commit/41f9a6a3799df97cb1729f7383160fd68fe4b7b0))

## [0.3.0](https://github.com/tekulvw/mag-recomp/compare/v0.2.0...v0.3.0) (2026-11-01)


### Features

* add independent internal rendering resolution ([#12](https://github.com/tekulvw/mag-recomp/issues/12)) ([8c3dae8](https://github.com/tekulvw/mag-recomp/commit/8c3dae8031ac8d7bb01a2a9c58d11d59f8aead16))
* add native macOS player settings and community server defaults ([#11](https://github.com/tekulvw/mag-recomp/issues/11)) ([3541831](https://github.com/tekulvw/mag-recomp/commit/354183110b4594675cfab96025a72ace13c4e612))


### Bug Fixes

* restore compiled SPU jobs and reproducible rendering defaults ([#15](https://github.com/tekulvw/mag-recomp/issues/15)) ([303fd1d](https://github.com/tekulvw/mag-recomp/commit/303fd1d1518aa4d9bfab43e33824d2424371e545))

## [0.2.0](https://github.com/tekulvw/mag-recomp/compare/v0.1.0...v0.2.0) (2026-10-28)


### Features

* add build extension points (workspace, pin overlay, CMake, receipts, lift hooks, runtime callbacks) ([c105a40](https://github.com/tekulvw/mag-recomp/commit/c105a40a09509575549ec982de131f4c6a33231c))
* **build:** include MAG_EXTENSIONS and resolve per-machine profiles against MAG_WORKSPACE ([4a4fd38](https://github.com/tekulvw/mag-recomp/commit/4a4fd381497a8e06201c707ce289b62499a40bd1))
* **installer:** validate early, recover failed builds and support Linux ([f988851](https://github.com/tekulvw/mag-recomp/commit/f9888516b23540217d49bda09bab92a73dcf92f4))
* **installer:** validate early, recover failed builds and support Linux ([47e7b24](https://github.com/tekulvw/mag-recomp/commit/47e7b2413f3345f8ebea109839673100d2d309fb))
* **lift:** apply extension hook modules after the built-in hooks ([628a144](https://github.com/tekulvw/mag-recomp/commit/628a144732516e8fab391bc6bcce6a4091791154))
* **provenance:** record extension inputs and the framework file in build receipts ([336b498](https://github.com/tekulvw/mag-recomp/commit/336b49821e8638dd05550148969096c35c6df708))
* **runtime:** add an extension callback registry for start, frame, trace and payload hooks ([876f2aa](https://github.com/tekulvw/mag-recomp/commit/876f2aa42931abcf1c71e140b3d34ae2f1506db4))
* **tools:** resolve working data against MAG_WORKSPACE and allow a workspace pin overlay ([7a6395a](https://github.com/tekulvw/mag-recomp/commit/7a6395afbe785f01cc9f22f296a74a4fcda56b19))


### Bug Fixes

* extension point follow-ups from review ([8a4b7b6](https://github.com/tekulvw/mag-recomp/commit/8a4b7b61f973c4fdaeaf45d1cc08ab45a9a52d1c))
* **installer:** compile Linux runtime and restore dispatcher build fix ([e9bdf51](https://github.com/tekulvw/mag-recomp/commit/e9bdf519833631011d5b3bcb43f84bade9df6ad1))
* **installer:** keep inherited overrides out of Windows builds and launches ([8ad13dc](https://github.com/tekulvw/mag-recomp/commit/8ad13dc0a6f742b8d0683682847be556537bea06))
* **installer:** keep inherited overrides out of Windows builds and launches ([06aae4d](https://github.com/tekulvw/mag-recomp/commit/06aae4dff800b221eca0dbd46df9bd17e6a690bf))
* **installer:** preserve case-distinct Linux tool archive files ([2550ed6](https://github.com/tekulvw/mag-recomp/commit/2550ed6857d993ece4887200a6e34daff375befd))
* **installer:** verify each installer's own kit so releases can be attached ([fd70290](https://github.com/tekulvw/mag-recomp/commit/fd702905dee31b28b9e753e6eb4b5120aab6570a))
* **installer:** verify each installer's own kit so releases can be attached ([03f2d8d](https://github.com/tekulvw/mag-recomp/commit/03f2d8da5a549fe3f0fb60613427355433eafbb8))
* keep extension callbacks inside errno protection and record only applied hooks ([1a45ac5](https://github.com/tekulvw/mag-recomp/commit/1a45ac5f5f27309e3e19f4da6dcb8fc41ddf9141))


### Documentation

* add recomp.fyi manifest ([030c198](https://github.com/tekulvw/mag-recomp/commit/030c1985350bddac8c241e72cd4952d19c0efe67))
* add recomp.fyi manifest ([cc6d223](https://github.com/tekulvw/mag-recomp/commit/cc6d223c9f687509a2c21c465648b7570cb13613))
* describe the six build extension points ([c8a3d3e](https://github.com/tekulvw/mag-recomp/commit/c8a3d3ee7eee831e5417e99947ac95f20cb593a0))
* list Windows and Linux as recomp.fyi targets ([115278f](https://github.com/tekulvw/mag-recomp/commit/115278fec2a2a68fd4b8631cad79e6ddfad3e512))

## 0.1.0 (2026-10-27)


### Features

* **installer:** build and attach macOS and Windows installers to releases ([34bc324](https://github.com/tekulvw/mag-recomp/commit/34bc324a5e99b8314b96a056adc9dd24bb4e3008))
* **installer:** one-button installers for macOS and Windows ([53b02b6](https://github.com/tekulvw/mag-recomp/commit/53b02b6b7fb951b9d4f1c910b4776f42f3d7d29f))


### Bug Fixes

* **deps:** pin ps3recomp by verified tags and accept only the pinned runtime ([941dbfa](https://github.com/tekulvw/mag-recomp/commit/941dbfaea1e478777096fc5dafcb8094fd9e8c6c))
* **installer:** refuse untracked files when preparing a kit from a checkout ([a7aa4da](https://github.com/tekulvw/mag-recomp/commit/a7aa4da58b35ad8e650702152ca1bf6b85567940))
* pin the published ps3recomp runtime and document the SPU programs lift ([63c3f6f](https://github.com/tekulvw/mag-recomp/commit/63c3f6f94a7962127a2ac891a13402406d7c3377))
* pin two graphics hook bodies to a fresh lift ([551dfea](https://github.com/tekulvw/mag-recomp/commit/551dfea6a2dbb24238d2ede9182d6120e89c5229))
* re-pin profiles changed by the lifter path change ([fef93dc](https://github.com/tekulvw/mag-recomp/commit/fef93dcfe013c12413f1e5ccf424cdb8516217e9))
* **windows:** build MAG's sources and the pinned runtime with clang-cl ([72882d2](https://github.com/tekulvw/mag-recomp/commit/72882d294dad4b5f489c5bc993672f5baf25cea9))


### Refactoring

* drop the experimental native renderer and its diagnostics ([ec784de](https://github.com/tekulvw/mag-recomp/commit/ec784def957c240b924d29217c95d1095ea710fe))
* rename builds/ to profiles/ ([73f6648](https://github.com/tekulvw/mag-recomp/commit/73f66486cb8d7811f9e408e552f9dd4ed1dff4f9))


### Documentation

* license the project under MIT ([6a59258](https://github.com/tekulvw/mag-recomp/commit/6a5925836176473cc9f12f28a4e3d84a0bed89f0))
* release assets are the installers built from the release's source ([c17c246](https://github.com/tekulvw/mag-recomp/commit/c17c246451d2e67293a5567bcb36ac1b87925c3d))
