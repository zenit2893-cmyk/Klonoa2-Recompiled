# Klonoa 2: Lunatea’s Veil · PC Recompilation

Play the European PS2 edition on Windows x64. The launcher builds the port locally from **your own PAL disc image (SCES_503.54)**. The game, BIOS and precompiled game executable are excluded.

[Download the Windows build](https://github.com/zenit2893-cmyk/Klonoa2-Recompiled/releases) · [Build guide](BUILD.md) · [Report a bug](https://github.com/zenit2893-cmyk/Klonoa2-Recompiled/issues)

![Klonoa in the forest at 4× internal resolution](media/forest.png)

## First launch

1. Download **Klonoa2-Recomp-Setup.exe** or extract **Klonoa2-Win64.zip** to a writable folder. Choose one package. The compiler is included.
2. Run **Klonoa2.exe**. Select English in setup, choose your European ISO and start the local build. Allow about 12 GB of free space. You need a Windows x64 PC with SSE4.1 and a Vulkan driver.
3. Choose **Play**. Keep the ISO and the launcher folder in place. Back up the **launcher-games** folder before updating.

## Screenshots

| Opening storm | Coral cavern |
|:---:|:---:|
| ![Waves and rain during the opening scene](media/sea.png) | ![Jumping through the coral cavern](media/coral.png) |

## Graphics and controls

Select 4:3 or 16:9 and set the output resolution up to 2160p. Internal resolution controls the detail of 3D geometry independently. Start at **1×** on integrated graphics. Try **2×** first if you have spare GPU capacity. **3×** resolves a 4×4 sample grid to 3×3, so its cost is close to **4×**.

![Graphics settings in the Windows launcher](media/settings.png)

- **L** switches between English, Russian, Ukrainian and Belarusian in the launcher.
- **F11** toggles fullscreen. Either analog stick controls movement. The left stick takes priority.
- **F9** opens developer tools. Save before switching stages.

## Preview status

The build targets 60 Hz. All 24 stage entry points loaded in testing. A full playthrough and every cutscene still need verification. Some MPEG sequences may show substitute frames. Higher render scales can cause stutter or audio dropouts. The Windows builds are unsigned.

For bug reports, include the stage, GPU, render scale, language and steps to reproduce. Please keep disc files, memory cards and personal paths out of reports.

This independent fan project is unaffiliated with the original publisher. Game names, artwork and trademarks belong to their respective owners. See [third-party credits and licenses](THIRD_PARTY.md).
