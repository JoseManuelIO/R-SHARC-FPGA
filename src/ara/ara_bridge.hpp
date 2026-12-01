#pragma once

#include "Vara_tb_verilator__Dpi.h"
#include "cartpole_channel.hpp"
#include "cva6_profile.h"
#include "verilator_sim_ctrl.h"

#include <array>
#include <bit>
#include <cerrno>
#include <chrono>
#include <cinttypes>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <string>

#include <fcntl.h>
#include <poll.h>
#include <unistd.h>

namespace ara_cartpole {
inline constexpr char ram_scope[] = "TOP.ara_tb_verilator.dut.i_ara_soc.i_dram";
inline constexpr std::uint64_t ram_base = 0x80000000;
inline constexpr std::uint64_t ram_size = 16 * 1024 * 1024;
inline constexpr std::uint64_t preload_size = 2 * 1024 * 1024;

inline std::uint64_t setting(const char* key) {
  const char* value = std::getenv(key);
  if (!value || *value < '0' || *value > '9') {
    throw std::runtime_error(std::string("Missing or invalid setting: ") + key);
  }
  char* end = nullptr;
  errno = 0;
  const auto result = std::strtoull(value, &end, 0);
  if (errno || *end) throw std::runtime_error(std::string("Invalid setting: ") + key);
  return result;
}

class SRAM {
 public:
  explicit SRAM(std::uint64_t address, std::size_t size = sizeof(CartpoleMailbox)) {
    if (address < ram_base || address % alignof(CartpoleMailbox) != 0 ||
        size > ram_size || address - ram_base > ram_size - size) {
      throw std::runtime_error("MPC data outside SRAM or misaligned");
    }
    index_ = static_cast<int>((address - ram_base) / 8);
  }

  svScope select() {
    if (!scope_) scope_ = svGetScopeFromName(ram_scope);
    if (!scope_) throw std::runtime_error("MPC SRAM DPI scope unavailable");
    return svSetScope(scope_);
  }

  std::uint64_t read(std::size_t offset) const {
    svBitVecVal data[16]{};
    if (!simutil_get_mem(index_ + static_cast<int>(offset / 8), data)) {
      throw std::runtime_error("MPC SRAM DPI read failed");
    }
    return std::uint64_t(data[0]) | (std::uint64_t(data[1]) << 32);
  }

  void write(std::size_t offset, std::uint64_t value) const {
    svBitVecVal data[16]{static_cast<svBitVecVal>(value),
                         static_cast<svBitVecVal>(value >> 32)};
    if (!simutil_set_mem(index_ + static_cast<int>(offset / 8), data)) {
      throw std::runtime_error("MPC SRAM DPI write failed");
    }
  }

 private:
  int index_;
  svScope scope_ = nullptr;
};

class PipeChannel final : public SimCtrlExtension {
 public:
  PipeChannel(VerilatorSimCtrl& sim, const CData& reset_n, const QData& exit_signal)
      : sim_(sim), reset_n_(reset_n), exit_signal_(exit_signal), ram_(setting("MPC_MAILBOX_ADDRESS")),
        request_fd_(pipe_fd("MPC_REQUEST_FD", O_RDONLY)),
        response_fd_(pipe_fd("MPC_RESPONSE_FD", O_WRONLY)), steps_(setting("MPC_STEPS")) {
    if (!steps_ || steps_ > 64) throw std::runtime_error("Invalid MPC_STEPS");
    const auto timeout_ms = setting("MPC_IO_TIMEOUT_MS");
    if (!timeout_ms || timeout_ms > 3600000) throw std::runtime_error("Invalid MPC_IO_TIMEOUT_MS");
    timeout_ = std::chrono::milliseconds(timeout_ms);
    if (std::getenv("MPC_REGION_SCHEMA")) {
      schema_ = setting("MPC_REGION_SCHEMA");
      if (schema_ != 4 && schema_ != 5) throw std::runtime_error("MPC expected schema 4 or 5");
      if (schema_ == 5) {
        precision_mode_ = setting("MPC_PRECISION_MODE");
        if (precision_mode_ != 1 && precision_mode_ != 2)
          throw std::runtime_error("MPC invalid precision mode");
      }
      collect_profile_ = true;
    }
    std::fprintf(stderr, "RSHARC_MPC_CHANNEL_V1 controller=cartpole backend=ara-dpi\n");
  }

  void OnClock(unsigned long) override {
    if (!reset_n_) {
      reset_seen_ = true;
      return;
    }
    if (!reset_seen_ || failed_) return;
    // The RTL consumes the EOC pulse on this edge and may clear it during eval().
    if (exit_signal_ & 1) eoc_ = exit_signal_;
    if (complete()) return;
    try {
      const auto old_scope = ram_.select();
      try {
        exchange();
      } catch (...) {
        svSetScope(old_scope);
        throw;
      }
      svSetScope(old_scope);
    } catch (const std::exception& error) {
      failed_ = true;
      std::fprintf(stderr, "MPC_CHANNEL_ERROR: %s\n", error.what());
      sim_.RequestStop(false);
    }
  }

  bool failed() const { return failed_; }
  bool complete() const { return responses_ == steps_; }
  std::uint64_t eoc() const { return eoc_; }

 private:
  static int pipe_fd(const char* key, int access) {
    const auto value = setting(key);
    if (value <= 2 || value > std::numeric_limits<int>::max()) {
      throw std::runtime_error(std::string("Invalid pipe descriptor: ") + key);
    }
    const int fd = static_cast<int>(value);
    const int flags = fcntl(fd, F_GETFL);
    if (flags < 0 || (flags & O_ACCMODE) != access || fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) {
      throw std::runtime_error(std::string("Invalid pipe descriptor: ") + key);
    }
    return fd;
  }

  template <std::size_t N>
  void transfer(int fd, std::uint64_t (&words)[N], bool reading) const {
    auto* data = reinterpret_cast<unsigned char*>(words);
    std::size_t remaining = sizeof(words);
    const auto deadline = std::chrono::steady_clock::now() + timeout_;
    const char* name = reading ? "request" : "response";
    while (remaining) {
      const auto left = deadline - std::chrono::steady_clock::now();
      if (left <= std::chrono::steady_clock::duration::zero()) {
        throw std::runtime_error(std::string("MPC ") + name + " timeout");
      }
      pollfd ready{fd, static_cast<short>(reading ? POLLIN : POLLOUT), 0};
      const int status = poll(&ready, 1, static_cast<int>(std::chrono::ceil<std::chrono::milliseconds>(left).count()));
      if (status < 0 && errno == EINTR) continue;
      if (status == 0) throw std::runtime_error(std::string("MPC ") + name + " timeout");
      if (status < 0) throw std::runtime_error(std::string("MPC ") + name + " poll failed");

      const auto size = reading ? ::read(fd, data, remaining) : ::write(fd, data, remaining);
      if (size < 0 && (errno == EINTR || errno == EAGAIN)) continue;
      if (size == 0 && reading) throw std::runtime_error("MPC request EOF");
      if (size < 0 && !reading && errno == EPIPE) throw std::runtime_error("MPC response pipe closed");
      if (size <= 0) throw std::runtime_error(std::string("MPC ") + name + " I/O error");
      data += size;
      remaining -= size;
    }
  }

  void log_precision(const CartpoleStepOutput& reply) const {
    constexpr auto descriptor = offsetof(CartpoleMailbox, reserved);
    static_assert(sizeof(cva6_ara_profile_packet) == 952);
    if (ram_.read(descriptor) != CVA6_REGION_MAGIC ||
        ram_.read(descriptor + 16) != sizeof(cva6_ara_profile_packet))
      throw std::runtime_error("Invalid precision descriptor");
    const SRAM packet_ram(ram_.read(descriptor + 8), sizeof(cva6_ara_profile_packet));
    std::array<std::uint64_t, sizeof(cva6_ara_profile_packet) / 8> words{};
    for (std::size_t i = 0; i < words.size(); ++i) words[i] = packet_ram.read(i * 8);
    const auto p = std::bit_cast<cva6_ara_profile_packet>(words);
    const bool minimal = precision_mode_ == 1;
    if (p.schema != 5 || p.mode != precision_mode_ || p.k != reply.k ||
        p.global.available != 1 || p.global.cycles == 0 || p.global.cycles != reply.cycles ||
        p.global.instret != reply.instret || p.region_count != (minimal ? 0 : 10))
      throw std::runtime_error("Precision packet does not match reply");
    if (minimal && p.global.instret != 0)
      throw std::runtime_error("Minimal profile must not report instructions");
    for (unsigned i = 0; i < 6; ++i) {
      if (p.event_ids[i] != (minimal ? 0 : cva6_profile_event_ids[i]) ||
          (minimal && p.global.events[i] != 0))
        throw std::runtime_error("Invalid precision HPM availability");
    }
    for (unsigned i = 0; i < 10; ++i) {
      const auto& r = p.regions[i];
      if (minimal) {
        if (r.available || r.cycles || r.instret || p.calls[i])
          throw std::runtime_error("Unexpected internal minimal counters");
      } else if (r.available != 1 || r.cycles > p.global.cycles ||
                 r.instret > p.global.instret ||
                 (p.calls[i] ? !r.cycles || !r.instret : r.cycles || r.instret)) {
        throw std::runtime_error("Invalid detailed region");
      }
    }
    const char* names[] = {"lsq", "h12", "dot_scalar", "axpy_scalar", "model_jac",
                          "dot_rvv", "axpy_rvv", "colblock", "colblock_accum", "colblock_update"};
    std::fprintf(stderr, "RSHARC_ARA_PROFILE_V1 {\"schema\":5,\"mode\":\"%s\",\"k\":%" PRIu64
                 ",\"cycles\":%" PRIu64 ",\"instret\":", minimal ? "min" : "detail", p.k, p.global.cycles);
    if (minimal) std::fputs("null,\"events\":{}", stderr);
    else {
      std::fprintf(stderr, "%" PRIu64 ",\"events\":{", p.global.instret);
      for (unsigned i = 0; i < 6; ++i)
        std::fprintf(stderr, "%s\"%" PRIu64 "\":%" PRIu64, i ? "," : "", p.event_ids[i], p.global.events[i]);
      std::fputc('}', stderr);
    }
    std::fputs(",\"regions\":{", stderr);
    for (unsigned i = 0; i < p.region_count; ++i)
      std::fprintf(stderr, "%s\"%s\":{\"calls\":%" PRIu64 ",\"cycles\":%" PRIu64
                   ",\"instret\":%" PRIu64 "}", i ? "," : "", names[i],
                   p.calls[i], p.regions[i].cycles, p.regions[i].instret);
    std::fputs("}}\n", stderr);
    std::fflush(stderr);
  }

  void log_profile(const CartpoleStepOutput& reply) const {
    if (schema_ == 5) { log_precision(reply); return; }
    constexpr auto descriptor = offsetof(CartpoleMailbox, reserved);
    static_assert(sizeof(cva6_rvv_region_packet) == 776);
    if (ram_.read(descriptor) != CVA6_REGION_MAGIC ||
        ram_.read(descriptor + 16) != sizeof(cva6_rvv_region_packet)) {
      throw std::runtime_error("Missing or invalid MPC RVV profile descriptor");
    }
    const SRAM packet_ram(ram_.read(descriptor + 8), sizeof(cva6_rvv_region_packet));
    std::array<std::uint64_t, sizeof(cva6_rvv_region_packet) / 8> words{};
    for (std::size_t i = 0; i < words.size(); ++i) words[i] = packet_ram.read(i * 8);
    const auto packet = std::bit_cast<cva6_rvv_region_packet>(words);
    const auto& base = packet.base;
    const auto& global = base.global;
    if (base.schema != 4 || base.k != reply.k || global.available != 1 ||
        global.cycles != reply.cycles || global.instret != reply.instret) {
      throw std::runtime_error("MPC RVV profile does not match reply");
    }
    for (std::size_t i = 0; i < std::size(base.event_ids); ++i) {
      if (base.event_ids[i] != cva6_profile_event_ids[i])
        throw std::runtime_error("MPC RVV profile HPM selectors mismatch");
    }
    const auto valid_region = [&global](const cva6_profile_sample& sample, std::uint64_t calls) {
      return sample.available == 1 && sample.cycles <= global.cycles &&
          sample.instret <= global.instret &&
          (calls ? sample.cycles > 0 && sample.instret > 0 : sample.cycles == 0 && sample.instret == 0);
    };
    for (std::size_t i = 0; i < std::size(base.regions); ++i) {
      if (!valid_region(base.regions[i], base.calls[i]))
        throw std::runtime_error("Invalid MPC base region counters");
    }
    for (std::size_t i = 0; i < std::size(packet.regions); ++i) {
      if (!valid_region(packet.regions[i], packet.calls[i]))
        throw std::runtime_error("Invalid MPC vector region counters");
    }
    const char* base_names[] = {"lsq", "h12", "dot_scalar", "axpy_scalar", "model_jac"};
    const char* rvv_names[] = {"dot_rvv", "axpy_rvv", "colblock"};
    static_assert(std::size(base_names) == CP_BASE_REGION_COUNT);
    static_assert(std::size(rvv_names) == CP_RVV_REGION_COUNT);
    std::fprintf(stderr, "RSHARC_ARA_PROFILE_V1 {\"schema\":4,\"k\":%" PRIu64
        ",\"cycles\":%" PRIu64 ",\"instret\":%" PRIu64 ",\"events\":{",
        base.k, global.cycles, global.instret);
    for (std::size_t i = 0; i < std::size(base.event_ids); ++i) {
      std::fprintf(stderr, "%s\"%" PRIu64 "\":%" PRIu64,
          i ? "," : "", base.event_ids[i], global.events[i]);
    }
    std::fputs("},\"regions\":{", stderr);
    const auto log_region = [](const char* name, const cva6_profile_sample& sample,
                               std::uint64_t calls, bool comma) {
      std::fprintf(stderr, "%s\"%s\":{\"calls\":%" PRIu64 ",\"cycles\":%" PRIu64
          ",\"instret\":%" PRIu64 "}", comma ? "," : "", name, calls, sample.cycles, sample.instret);
    };
    for (std::size_t i = 0; i < std::size(base_names); ++i)
      log_region(base_names[i], base.regions[i], base.calls[i], i != 0);
    for (std::size_t i = 0; i < std::size(rvv_names); ++i)
      log_region(rvv_names[i], packet.regions[i], packet.calls[i], true);
    std::fputs("}}\n", stderr);
    std::fflush(stderr);
  }

  void exchange() {
    const auto state = ram_.read(offsetof(CartpoleMailbox, state));
    if (state == 1) {
      if (requests_ != responses_) throw std::runtime_error("Overlapping MPC request");
      std::uint64_t input[sizeof(CartpoleStepInput) / 8];
      transfer(request_fd_, input, true);
      if (input[0] != requests_) throw std::runtime_error("MPC request sequence");
      for (std::size_t i = 0; i < std::size(input); ++i) {
        ram_.write(offsetof(CartpoleMailbox, input) + i * 8, input[i]);
      }
      ++requests_;
      ram_.write(offsetof(CartpoleMailbox, state), 2);
    } else if (state == 3) {
      if (requests_ != responses_ + 1) throw std::runtime_error("Unexpected MPC response");
      std::uint64_t output[sizeof(CartpoleStepOutput) / 8];
      for (std::size_t i = 0; i < std::size(output); ++i) {
        output[i] = ram_.read(offsetof(CartpoleMailbox, output) + i * 8);
      }
      if (output[0] != responses_) throw std::runtime_error("MPC response sequence");
      if (collect_profile_) log_profile(std::bit_cast<CartpoleStepOutput>(output));
      transfer(response_fd_, output, false);
      ++responses_;
      ram_.write(offsetof(CartpoleMailbox, state), 0);
    } else if (state != 0 && state != 2) {
      throw std::runtime_error("Invalid MPC mailbox state");
    }
  }

  VerilatorSimCtrl& sim_;
  const CData& reset_n_;
  const QData& exit_signal_;
  SRAM ram_;
  int request_fd_;
  int response_fd_;
  std::uint64_t steps_;
  std::chrono::milliseconds timeout_{};
  std::uint64_t requests_ = 0;
  std::uint64_t responses_ = 0;
  std::uint64_t eoc_ = 0;
  bool reset_seen_ = false;
  bool failed_ = false;
  std::uint64_t schema_ = 4, precision_mode_ = 0;
  bool collect_profile_ = false;
};
}  // namespace ara_cartpole
