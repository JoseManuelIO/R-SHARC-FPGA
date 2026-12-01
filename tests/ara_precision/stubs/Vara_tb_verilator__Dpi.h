#pragma once
#include <cstdint>
using svBitVecVal = std::uint32_t;
using svScope = void*;
inline svScope svGetScopeFromName(const char*) { static int scope; return &scope; }
inline svScope svSetScope(svScope scope) { return scope; }
int simutil_get_mem(int, svBitVecVal*);
int simutil_set_mem(int, const svBitVecVal*);
