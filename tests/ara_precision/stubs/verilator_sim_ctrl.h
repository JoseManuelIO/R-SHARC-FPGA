#pragma once
#include <cstdint>
using CData = std::uint8_t;
using QData = std::uint64_t;
struct SimCtrlExtension {
    virtual ~SimCtrlExtension() = default;
    virtual void OnClock(unsigned long) {}
};
struct VerilatorSimCtrl { void RequestStop(bool) {} };
