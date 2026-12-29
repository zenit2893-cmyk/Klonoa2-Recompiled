#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>

namespace kl_sticks
{
    struct Stick
    {
        std::uint8_t x;
        std::uint8_t y;
    };

    // Both GLFW and libpad use positive Y for down. Keep the centre at
    // 0x80 while making both limits (0x00 and 0xff) reachable.
    inline std::uint8_t encode(float value)
    {
        return static_cast<std::uint8_t>(std::lround(128.0f + value * (value < 0 ? 128.0f : 127.0f)));
    }

    inline Stick convert(float x, float y)
    {
        constexpr float deadzone = 0.14f;
        if (!std::isfinite(x) || !std::isfinite(y))
            return {128, 128};
        x = std::clamp(x, -1.0f, 1.0f);
        y = std::clamp(y, -1.0f, 1.0f);
        const float radius = std::sqrt(x*x + y*y);
        if (radius <= deadzone)
            return {128, 128};
        // A radial deadzone preserves direction. Above unit radius leave
        // diagonal inputs unchanged for controllers with a square gate.
        const float scale = radius >= 1.0f ? 1.0f : (radius - deadzone) / ((1.0f - deadzone) * radius);
        return {encode(x * scale), encode(y * scale)};
    }
}
