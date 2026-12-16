#pragma once
// Lab-only retail 2.12 entity pool census (docs/v212-pool-census.md). Compiled only with
// -DMAG_V212_POOL_CENSUS=ON. Returns 0 when MAG_V212_POOL_CENSUS is unset or empty (nothing
// installed), 1 once the observer thread is running, and -1 for a refused explicit request.
int mag_v212_pool_census_init();
