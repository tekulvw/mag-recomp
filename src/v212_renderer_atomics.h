#pragma once
#include <cstdint>
bool mag_v212_renderer_atomics_requested();
int mag_v212_renderer_atomics_init();
void mag_v212_renderer_atomics_dump(uint64_t qpc_us,uint32_t job,uint16_t token,uint32_t handle,uint32_t shared,bool gate_admitted,uint32_t selected_array,uint32_t selector_word);
