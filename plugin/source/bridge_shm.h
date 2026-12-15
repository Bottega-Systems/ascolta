// Shared-memory publisher for the Ascolta bridge.
//
// The layout and ordering rules here are the C++ half of the contract documented in
// ascolta/core/bridge_shm.py, and tools/test_bridge.py is what pins it down. If you
// change one side you have changed the protocol: bump VERSION and change both.
//
// Everything on the audio path is allocation-free and wait-free. The DAW calls
// publish() from its real-time thread, and the worst thing that may happen there is a
// dropped block -- never a lock, never a syscall, never a wait on Ascolta.

#pragma once

// windows.h defines min and max as macros, which breaks any use of std::min/std::max
// in a translation unit that includes it -- including, confusingly, ones several
// headers away. NOMINMAX must be set before the include, not after.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif

#include <windows.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>

namespace ascolta {

constexpr uint32_t kMagic = 0x31424641u;  // 'AFB1' little-endian
constexpr uint32_t kVersion = 1u;
constexpr uint32_t kHeaderBytes = 48u;
constexpr uint32_t kMaxSlots = 8u;
constexpr uint32_t kFlagActive = 1u << 0;

// Two seconds of stereo at 48 kHz. Big enough that Ascolta can be busy for a long
// time without us overrunning it, small enough to be irrelevant to memory use.
constexpr uint32_t kCapacityFrames = 96000u;

// A slot whose heartbeat is older than this belongs to a producer that is gone, and
// may be taken over. Must match STALE_SECONDS on the Python side.
constexpr int64_t kStaleMilliseconds = 2000;

#pragma pack(push, 1)
struct Header {
    uint32_t magic;
    uint32_t version;
    uint32_t headerBytes;
    uint32_t capacityFrames;
    uint32_t channels;
    uint32_t sampleRate;
    uint64_t framesWritten;
    uint64_t heartbeatMs;
    uint32_t flags;
    uint32_t reserved;
};
#pragma pack(pop)

static_assert(sizeof(Header) == kHeaderBytes, "header must match the Python struct");
static_assert(offsetof(Header, framesWritten) == 24, "counter offset");
static_assert(offsetof(Header, heartbeatMs) == 32, "heartbeat offset");

inline int64_t nowMilliseconds() {
    using namespace std::chrono;
    // Unix epoch milliseconds, because that is what time.time() gives Python.
    return duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
}

class Publisher {
public:
    Publisher() = default;
    ~Publisher() { close(); }

    Publisher(const Publisher&) = delete;
    Publisher& operator=(const Publisher&) = delete;

    // Claims the first slot that is free, or whose previous owner has gone stale.
    // A DAW can unload a plugin without running anything we wrote, so a slot that
    // still exists is not necessarily a slot still in use -- the heartbeat decides.
    bool open(uint32_t channels, uint32_t sampleRate) {
        close();
        if (channels == 0 || channels > 8) return false;

        const size_t bytes = kHeaderBytes +
            static_cast<size_t>(kCapacityFrames) * channels * sizeof(float);

        for (uint32_t slot = 0; slot < kMaxSlots; ++slot) {
            char name[64];
            std::snprintf(name, sizeof(name), "AscoltaBridge%u", slot);

            HANDLE mapping = CreateFileMappingA(
                INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE,
                static_cast<DWORD>(bytes >> 32), static_cast<DWORD>(bytes & 0xFFFFFFFF),
                name);
            if (mapping == nullptr) continue;

            const bool existed = (GetLastError() == ERROR_ALREADY_EXISTS);
            void* view = MapViewOfFile(mapping, FILE_MAP_ALL_ACCESS, 0, 0, bytes);
            if (view == nullptr) {
                CloseHandle(mapping);
                continue;
            }

            if (existed && !isStale(view)) {
                // Someone else is publishing here right now.
                UnmapViewOfFile(view);
                CloseHandle(mapping);
                continue;
            }

            mapping_ = mapping;
            view_ = view;
            slot_ = slot;
            channels_ = channels;
            written_ = 0;

            auto* header = static_cast<Header*>(view_);
            std::memset(header, 0, bytes);
            header->capacityFrames = kCapacityFrames;
            header->channels = channels;
            header->sampleRate = sampleRate;
            header->headerBytes = kHeaderBytes;
            header->flags = kFlagActive;
            header->heartbeatMs = static_cast<uint64_t>(nowMilliseconds());
            header->version = kVersion;
            // Magic last: until it is set, a reader that arrives mid-initialisation
            // sees an invalid block and declines it rather than reading rubbish.
            std::atomic_thread_fence(std::memory_order_release);
            header->magic = kMagic;

            audio_ = reinterpret_cast<float*>(static_cast<char*>(view_) + kHeaderBytes);
            return true;
        }
        return false;
    }

    void close() {
        if (view_ != nullptr) {
            static_cast<Header*>(view_)->flags = 0;
            UnmapViewOfFile(view_);
            view_ = nullptr;
        }
        if (mapping_ != nullptr) {
            CloseHandle(mapping_);
            mapping_ = nullptr;
        }
        audio_ = nullptr;
    }

    bool isOpen() const { return audio_ != nullptr; }
    uint32_t slot() const { return slot_; }

    // Called from the host's audio thread. Wait-free and allocation-free.
    void publish(const float* const* input, int32_t frames, uint32_t channels) {
        if (audio_ == nullptr || frames <= 0 || channels != channels_) return;

        const uint32_t capacity = kCapacityFrames;
        uint32_t position = static_cast<uint32_t>(written_ % capacity);

        for (int32_t frame = 0; frame < frames; ++frame) {
            float* destination = audio_ + static_cast<size_t>(position) * channels_;
            for (uint32_t channel = 0; channel < channels_; ++channel) {
                destination[channel] = input[channel][frame];
            }
            if (++position == capacity) position = 0;
        }

        written_ += static_cast<uint64_t>(frames);

        auto* header = static_cast<Header*>(view_);
        // Release: the samples above must be visible to the reader before the counter
        // that advertises them is. Without this the reader can be handed a promise of
        // audio the CPU has not committed yet.
        std::atomic_store_explicit(
            reinterpret_cast<std::atomic<uint64_t>*>(&header->framesWritten),
            written_, std::memory_order_release);
        std::atomic_store_explicit(
            reinterpret_cast<std::atomic<uint64_t>*>(&header->heartbeatMs),
            static_cast<uint64_t>(nowMilliseconds()), std::memory_order_relaxed);
    }

    // For the idle case: keeps the slot alive while the transport is stopped, so the
    // device does not vanish from Ascolta every time you hit pause.
    void beat() {
        if (view_ == nullptr) return;
        std::atomic_store_explicit(
            reinterpret_cast<std::atomic<uint64_t>*>(
                &static_cast<Header*>(view_)->heartbeatMs),
            static_cast<uint64_t>(nowMilliseconds()), std::memory_order_relaxed);
    }

private:
    static bool isStale(void* view) {
        const auto* header = static_cast<const Header*>(view);
        if (header->magic != kMagic) return true;
        const int64_t beat = static_cast<int64_t>(header->heartbeatMs);
        if (beat <= 0) return true;
        return (nowMilliseconds() - beat) > kStaleMilliseconds;
    }

    HANDLE mapping_ = nullptr;
    void* view_ = nullptr;
    float* audio_ = nullptr;
    uint32_t slot_ = 0;
    uint32_t channels_ = 0;
    uint64_t written_ = 0;
};

}  // namespace ascolta
