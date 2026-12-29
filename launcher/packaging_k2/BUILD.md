# Build and publish

Use a Windows x64 checkout with a short local path. Keep the public source tree separate from the installed game directory. The fully packaged player build is offline. For maintainers, external build inputs are listed below.

1. Install Python 3.12 x64 with Tk. Create a virtual environment and install `launcher/requirements-release.txt`.
2. From the clean portable archive of this version, copy the **Tools**, **build**, **PS2Recomp** and **PAL/raylib** directories to the corresponding paths in this source checkout. Copy **PAL/native/klgpu.dll** to **launcher/devperf/klgpu/out/eco.dll**. These are build inputs, not Git files. The portable tools are LLVM-MinGW 20261215 UCRT x64, CMake 4.5.2 and Ninja. No game data is needed to package the launcher.
3. For the graphics dependency and notices, clone [parallel-gs](https://github.com/Arntzen-Software/parallel-gs) under `Tools/parallel-gs`, check out `e687f142dfdbe5ce43539528a45496023f74fa2d` and run `git submodule update --init --recursive` there. To rebuild the GPU DLL run `python launcher/devperf/klgpu/build.py --target eco` from the root with the venv active.
4. To rebuild the analyzer and recompiler use [PS2Recomp](https://github.com/ran-j/PS2Recomp) commit `d21b8ac6cdb50e76e9f5417619cc07d5b4b4dac9`. With LLVM-MinGW, CMake and Ninja on PATH, configure `cmake -S PS2Recomp -B build -G Ninja -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ -DPS2X_BUILD_RUNTIME=OFF -DPS2X_BUILD_STUDIO=OFF -DPS2X_BUILD_TEST=OFF` and build `cmake --build build`. Dependencies may be fetched at this step. Raylib sources use tag 5.5.
5. In **launcher**, with the environment active, run these commands against fresh output paths.

```powershell
python -m pytest -q tests klassets
python packaging_k2/stage.py .. ../artifacts/Portable
python packaging_k2/freeze.py ../artifacts/Frozen
python packaging_k2/deliver.py ../artifacts/Portable ../artifacts/Frozen ../artifacts/Release
```

`Klonoa2.exe --smoke` checks the UI and translation resources. With a built test project it also starts zone 0200, captures a new frame and closes the session. Use an isolated copy for testing. Tests requiring a real disc, a specific compiler or POSIX scripts have separate prerequisites. The optional collision audit with --pal uses an external local HLZ decoder and verified PAL data.

## GitHub

Keep source in Git and publish the EXE, ZIP and matching source ZIP as release assets with SHA256SUMS.txt. Never upload an installed copy, ISO, extracted banks, game executable, generated C++, VU includes, logs or saves. This is a local release candidate. Review the project artwork, translations and third-party notices before public distribution. There is no signing certificate or publishing token in this checkout.
