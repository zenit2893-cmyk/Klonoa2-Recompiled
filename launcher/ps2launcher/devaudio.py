"""Build a private audio-stream overlay for the Klonoa 2 PAL host."""

from pathlib import Path

from .models import LauncherError

_PATH = "src/lib/ps2_audio_stream.cpp"
_HEADER = "src/lib/ps2_audio_stream.h"
_HOST = "src/lib/ps2_runtime.cpp"
_SPU = "ps2xIOP/src/emulator/core/iop_spu2"

# The PAL IOP checks its host-clock mixer even when no guest cycles are due.
# A single VIF list can run hundreds of 65,536-cycle VU programs before EE
# accounting resumes. Feed audio between programs on the same thread.
_PUMP = """    const auto serviceVuAudio = [this]() noexcept {
        static thread_local unsigned starts = 0;
        if ((++starts & 3u) != 0u)
            return;
        using Clock = std::chrono::steady_clock;
        static thread_local auto next = Clock::time_point{};
        const auto now = Clock::now();
        if (now >= next && m_iopSubsystem)
        {
            next = now + std::chrono::milliseconds(8);
            m_iopSubsystem->runEeCycles(0);
        }
    };
"""

_GAPS = r"""        if (m_impl->started) {
            using Clock = std::chrono::steady_clock;
            static auto previous = Clock::now();
            const auto now = Clock::now();
            const double gap = std::chrono::duration<double, std::milli>(now - previous).count();
            previous = now;
            if (gap > 80.0)
                std::fprintf(stderr,"[audio] submit_gap_ms=%.1f queued_ms=%.1f\n",
                             gap, double(m_impl->ring.available()) / 48.0);
        }
"""

# A single burst can follow a scene upload. The producer runs on the IOP thread,
# so wait for a usable reserve *before* starting playback, even after an underrun.
_LIMITS = """    constexpr size_t kRingFrames = kSpu2SampleRate * 400u / 1000u;
    constexpr size_t kPrebufferFrames = kSpu2SampleRate * 120u / 1000u;
    constexpr size_t kTargetLatencyFrames = kPrebufferFrames;
    constexpr size_t kMaxLatencyFrames = kSpu2SampleRate * 260u / 1000u;

    // Audio-device callbacks cannot wait for the game's stderr lock.
    const bool logAudio = std::getenv("PS2X_PERF_LOG") != nullptr;
    std::atomic<int> hostPeak{0};
    std::atomic<uint64_t> hostFrames{0};

"""

_CONSUMER = """    // Callback-only state. Multiple rings can share a host audio thread.
    double m_rateError = 0.0;
    double m_step = 1.0;
    double m_gain = 0.0;
    int16_t m_lastFrame[2]{};
    int16_t m_spliceFrame[2]{};
    size_t m_spliceLeft = 0;
"""

_RATE = """    // Keep the fractional cursor continuous across unity. Suppress small
    // queue oscillations caused by the 512-frame IOP submission granularity.
    double ratio = 1.0;
    if (m_targetLatency)
    {
        if (restarting)
        {
            m_rateError = 0.0;
            m_step = 1.0;
            m_gain = 0.0;
            m_spliceLeft = 0;
        }
        const double deviation = double(queued) / double(m_targetLatency) - 1.0;
        m_rateError += (deviation - m_rateError) * std::min(1.0, double(frames) / 4800.0);
        const double excess = m_rateError - std::clamp(m_rateError, -0.01, 0.01);
        ratio += std::clamp(excess * 0.18, -0.05, 0.05);
    }

    // Slew the playback rate over the callback instead of stepping at ~100 Hz.
    const double change = frames ? (ratio - m_step) / double(frames) : 0.0;
    // At unity with no pending fades, the source is already device-ready PCM.
    // A wrapped pull needs at most two contiguous copies.
    if (frames && frames <= queued && m_phase == 0.0 && ratio == 1.0 && m_step == 1.0 &&
        (!m_targetLatency || (m_gain == 1.0 && !m_spliceLeft && queued - frames >= 96)))
    {
        const size_t first = std::min(frames, m_capacity - read);
        std::memcpy(out, &m_samples[read * 2], first * 2 * sizeof(int16_t));
        if (first < frames)
            std::memcpy(out + first * 2, m_samples.data(), (frames - first) * 2 * sizeof(int16_t));
        m_lastFrame[0] = out[frames * 2 - 2];
        m_lastFrame[1] = out[frames * 2 - 1];
        const size_t end = read + frames;
        m_readIndex.store(end < m_capacity ? end : end - m_capacity, std::memory_order_release);
        return frames;
    }
    size_t produced = 0u;
    double phase = m_phase;
"""

_SPLICE = """        if (m_targetLatency && !restarting)
        {
            m_spliceFrame[0] = m_lastFrame[0];
            m_spliceFrame[1] = m_lastFrame[1];
            m_spliceLeft = 96;
            m_phase = 0.0;
        }
"""

_SAMPLES = """        // base < queued < capacity, so one subtraction suffices. Do not
        // divide by a dynamic ring size for every stereo interpolation tap.
        const size_t pos = read + base;
        const size_t index0 = pos < m_capacity ? pos : pos - m_capacity;
        const size_t index1 = index0 + 1 == m_capacity ? 0 : index0 + 1;
        const size_t before = index0 == 0 ? m_capacity - 1 : index0 - 1;
        const size_t after = index1 + 1 == m_capacity ? 0 : index1 + 1;
        // Fade only at a discontinuity or when fewer than two milliseconds
        // remain. Count real underruns and discarded data exactly as before.
        if (m_targetLatency)
        {
            const double remaining = std::max(0.0, double(queued) - phase - 1.0);
            m_gain = std::min({1.0, m_gain + 1.0 / 96.0, remaining / 96.0});
        }
        for (size_t channel = 0; channel < 2u; ++channel)
        {
            const double s0 = m_samples[index0 * 2u + channel];
            const double s1 = frac ? m_samples[index1 * 2u + channel] : s0;
            double value = s0 + (s1 - s0) * frac;
            if (m_targetLatency)
            {
                // Four-point interpolation keeps treble at non-integral rates.
                // Never read before the consumer cursor or past the write fence.
                if (frac && base && base + 2 < queued)
                {
                    const double a = m_samples[before * 2 + channel];
                    const double b = m_samples[after * 2 + channel];
                    const double d0 = 0.5 * (s1 - a) - (s1 - s0);
                    const double d1 = 0.5 * (b - s0) - (s1 - s0);
                    value += frac * (1.0 - frac) * ((1.0 - frac) * d0 - frac * d1);
                }
                value *= m_gain;
                if (m_spliceLeft)
                    value += (m_spliceFrame[channel] - value) * (double(m_spliceLeft) / 96.0);
            }
            const auto sample = std::lrint(std::clamp(value, -32768.0, 32767.0));
            out[produced * 2 + channel] = m_lastFrame[channel] = static_cast<int16_t>(sample);
        }
        if (m_spliceLeft)
            --m_spliceLeft;
        ++produced;
        m_step += change;
        phase += m_step;
    }
    m_step = ratio;
"""

_METER = """        auto *samples = static_cast<int16_t *>(buffer);
        const size_t played = ring->pop(samples, frames);
        if (logAudio)
        {
            int peak = 0;
            for (size_t i = 0; i < played * 2u; ++i)
                peak = std::max(peak, std::abs(int(samples[i])));
            int previous = hostPeak.load(std::memory_order_relaxed);
            while (previous < peak &&
                   !hostPeak.compare_exchange_weak(previous, peak, std::memory_order_relaxed)) {}
            hostFrames.fetch_add(played, std::memory_order_relaxed);
        }
"""

_REPORT = r"""            std::fprintf(stderr,
                         "[host-audio] peak=%d frames=%llu queued_ms=%.1f\n",
                         hostPeak.exchange(0, std::memory_order_relaxed),
                         static_cast<unsigned long long>(
                             hostFrames.exchange(0, std::memory_order_relaxed)),
                         double(m_impl->ring.available()) / 48.0);
"""


def _edit(text: str, start: str, replacement: str, stop: str = "") -> str:
    if text.count(start) != 1:
        raise LauncherError(f"Неизвестная версия звукового модуля PAL, нет метки {start!r}")
    pos = text.index(start)
    end = pos + len(start)
    if stop:
        end = text.find(stop, end)
        if end < 0:
            raise LauncherError(f"Не найдена граница блока звукового модуля PAL {stop!r}")
    return text[:pos] + replacement + text[end:]


def _mixer(runtime: Path, dest: Path, overlays) -> dict[str, Path]:
    """Track keyed voices in each SPU2 core while retaining hardware mix order."""
    from .developer import atomic

    def read(name):
        return overlays.get(name, runtime.parent / name).read_text(encoding="utf-8-sig")

    h, cpp = _SPU + ".h", _SPU + ".cpp"
    # Key-off enters Release, which still produces samples. Clear the bit
    # only on ADPCM end without repeat or after the release envelope hits zero.
    voices = "            std::array<Voice, kVoicesPerCore> voices{};"
    header = _edit(read(h), voices, voices + "\n            uint32_t activeVoices = 0u;")
    text = _edit(read(cpp), "#include <algorithm>", "#include <algorithm>\n#include <bit>")
    attack = "            voice.phase = Phase::Attack;"
    text = _edit(text, attack, attack + "\n            core.activeVoices |= 1u << i;")
    text = _edit(
        text,
        "                for (uint32_t i = 0; i < kVoicesPerCore; ++i)",
        """                uint32_t pending = core.activeVoices;
                while (pending)
                {
                    const uint32_t i = std::countr_zero(pending);
                    pending &= pending - 1u;
                    Voice &voice = core.voices[i];
""",
        "                    voice.pitchCounter +=",
    )
    text = _edit(
        text,
        "                    if (voice.phase == Phase::Off)\n                        continue;",
        """                    if (voice.phase == Phase::Off)
                    {
                        core.activeVoices &= ~(1u << i);
                        continue;
                    }""",
    )
    # Handle release completion in the cold branch so the mix loop does not
    # need to inspect every envelope's phase a second time.
    tick = "tickEnvelope(Voice &voice)"
    signature = "tickEnvelope(Voice &voice, uint32_t &active, uint32_t index)"
    header = _edit(header, tick, signature)
    text = _edit(text, tick, signature)
    # The IOP library builds at -O1. Avoid one call per active voice per
    # sample, particularly on dense passages where the mask saves little.
    text = _edit(
        text,
        "    void IopSpu2::tickEnvelope(",
        """#if defined(__clang__) || defined(__GNUC__)
    [[gnu::always_inline]] inline
#endif
    void IopSpu2::tickEnvelope(""",
    )
    text = _edit(text, "tickEnvelope(voice);", "tickEnvelope(voice, core.activeVoices, i);")
    text = _edit(
        text,
        "            if (voice.envelope == 0)\n                voice.phase = Phase::Off;",
        """            if (voice.envelope == 0)
            {
                voice.phase = Phase::Off;
                active &= ~(1u << index);
            }""",
    )
    atomic(dest / h, header.encode())
    atomic(dest / cpp, text.encode())
    return {h: dest / h, cpp: dest / cpp}


def prepare(runtime: Path, dest: Path, overlays: dict[str, Path] | None = None) -> dict[str, Path]:
    """Return a runtime-relative path map. Never overwrite the source checkout."""
    from .developer import atomic

    source = runtime / _PATH
    target = dest / _PATH
    if target.resolve() == source.resolve():
        raise LauncherError("Для звукового модуля Dev нужна отдельная папка.")
    text = source.read_text(encoding="utf-8-sig")
    header = (runtime / _HEADER).read_text(encoding="utf-8-sig")
    cursor = "    double m_phase = 0.0;"
    header = _edit(header, cursor, _CONSUMER + cursor)
    text = _edit(text, "#include <cmath>", "#include <cmath>\n#include <chrono>")
    text = _edit(text, "        static int peak = 0;", _GAPS + "        static int peak = 0;")
    text = _edit(text, "    // 250 ms of headroom", _LIMITS, "    // raylib audio callbacks")
    text = _edit(
        text,
        "    m_starving = false;",
        "    const bool restarting = m_starving;\n    m_starving = false;",
    )
    text = _edit(text, "    // Playback rate:", _RATE, "    while (produced < frames)")
    trim = "        queued = m_maxLatency;"
    text = _edit(text, trim, _SPLICE + trim)
    text = _edit(
        text,
        "        const size_t index0 = ",
        _SAMPLES,
        "    size_t consumed = ",
    )
    text = _edit(
        text,
        "m_phase = (ratio == 1.0) ? 0.0 : phase - static_cast<double>(consumed);",
        "m_phase = phase - std::floor(phase);",
    )
    text = _edit(text, "        ring->pop(", _METER, "    }\n#endif")
    text = _edit(text, "            count=0;", _REPORT + "            count=0;")
    # Account for producer overflow too. The stock counter only reported
    # consumer-side trimming and counted rejected frames as successful output.
    text = _edit(
        text,
        "    return count;",
        """    if (count < frames)
        m_latencyDroppedFrames.fetch_add(frames - count, std::memory_order_relaxed);
    return count;""",
    )
    text = _edit(
        text,
        "        g_pushedFrames.fetch_add(frames, std::memory_order_relaxed);\n"
        "        m_impl->ring.push(samples, frames);",
        """        const auto accepted = m_impl->ring.push(samples, frames);
        g_pushedFrames.fetch_add(accepted, std::memory_order_relaxed);""",
    )
    host_source = (overlays or {}).get(_HOST, runtime / _HOST)
    host_target = dest / "audio" / _HOST
    host = host_source.read_text(encoding="utf-8-sig")
    for call in ("Mscal", "Mscnt"):
        start = f"    m_memory.setVu1{call}Callback([this]"
        before = _PUMP if call == "Mscal" else ""
        host = _edit(host, start, before + start.replace("[this]", "[this, serviceVuAudio]"))
        marker = "m_vu1.execute(" if call == "Mscal" else "m_vu1.resume("
        host = _edit(
            host, marker, "serviceVuAudio();\n                                     " + marker
        )
    atomic(target, text.encode("utf-8"))
    atomic(dest / _HEADER, header.encode("utf-8"))
    atomic(host_target, host.encode("utf-8"))
    return {
        _PATH: target,
        _HOST: host_target,
        _HEADER: dest / _HEADER,
        **_mixer(runtime, dest, overlays or {}),
    }
