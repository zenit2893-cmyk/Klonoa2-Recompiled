"""Adapt physical stick input to Klonoa 2's single movement channel."""

from .models import LauncherError


# PAL CBasicPad::Update converts analog[1] (the left stick) to directions.
# The right axes still reach analog[0] unmodified. Keep the two axes of each
# stick together so simultaneously touching both cannot create a diagonal.
_MOVEMENT = """
            constexpr uint16_t klDirections = kPadBtnUp | kPadBtnDown | kPadBtnLeft | kPadBtnRight;
            if (port == 0 && slot == 0 && (state.buttons & klDirections) == klDirections)
            {
                if (state.lx == kPadAnalogCenter && state.ly == kPadAnalogCenter)
                {
                    state.lx = state.rx;
                    state.ly = state.ry;
                }

                // Digital-only menus also need directions. Use the same eight
                // sectors as the PAL stick, keeping both original axis values.
                const int dx = int(state.lx) - kPadAnalogCenter;
                const int dy = int(state.ly) - kPadAnalogCenter;
                const int ax = dx < 0 ? -dx : dx + (dx > 0);
                const int ay = dy < 0 ? -dy : dy + (dy > 0);
                // In analog mode preserve CAnalogPad::Makeup's lscalar
                // threshold, so DTOA cannot turn a small tilt into full travel.
                const int threshold = portState.analogMode ? 80 : 65;
                if (ax * ax + ay * ay >= threshold * threshold)
                {
                    // tan(22.5 degrees) separates cardinal and diagonal input.
                    if (ax * 10000 > ay * 4142)
                        state.buttons &= ~(dx < 0 ? kPadBtnLeft : kPadBtnRight);
                    if (ay * 10000 > ax * 4142)
                        state.buttons &= ~(dy < 0 ? kPadBtnUp : kPadBtnDown);
                }
            }
"""


def apply(text):
    marker = "            fillPadStatus(outData, state, portState);"
    if text.count(marker) != 1 or _MOVEMENT in text:
        raise LauncherError("Не удалось определить точку обработки стиков PAL.")
    return text.replace(marker, _MOVEMENT + marker)
