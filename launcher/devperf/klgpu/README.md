# Vulkan для PAL

В PowerShell из каталога `launcher` выполните

```powershell
.\.venv\Scripts\python.exe devperf\klgpu\build.py
.\.venv\Scripts\python.exe devperf\klgpu\probe.py
$env:KL_DEVICE = "integrated"
.\.venv\Scripts\python.exe devperf\klgpu\probe.py
Remove-Item Env:KL_DEVICE
```

Для сборки нужны исходники `Tools/parallel-gs` со всеми подмодулями, `PAL/gpu/bridge.cpp`, CMake, Ninja и LLVM-MinGW из `Tools`. Полученный `out/klgpu.dll` загружается рядом с Dev EXE и библиотеками LLVM-MinGW (`libc++.dll`, `libunwind.dll`). Сборка и проба не меняют установленную игру. Проба сверяет два блока пикселей после передачи в GS и чтения видеопамяти. Скорость игры она не измеряет.

В переменной окружения `KL_DEVICE` доступны `auto` и `discrete` с приоритетом дискретной карты и `integrated` с приоритетом встроенной. `KL_GPU_INDEX` задаёт предпочитаемый номер Vulkan из строки `[GPU] adapter` и имеет приоритет над типом. При отсутствии выбранной карты или необходимых функций DLL пробует остальные устройства. Фактический выбор виден в `[GPU] selected`. Для подробных таймингов включите `KL_GPU_PROFILE=1`.

Проверки соответствуют `GSRenderer::init` из локального paraLLEl-GS и включают адресацию буферов, индексацию дескрипторов, работу подгрупп и 32 КиБ общей памяти вычислительного блока. Совместимость и скорость зависят от карты и драйвера. Множитель `KL_RENDER_SCALE` задаёт разрешение рендера по обеим осям и принимает значения от 1 до 4. Для 3× берётся взвешенное среднее отсчётов сетки 4×4. Значение по умолчанию 1×. Лицензия paraLLEl-GS находится в `Tools/parallel-gs/COPYING.LGPLv3`.

## Отдельная экспериментальная сборка

```powershell
.\.venv\Scripts\python.exe devperf\klgpu\build.py --target eco
$env:KL_DEVICE = "integrated"
$env:KL_ECO = "1"
.\.venv\Scripts\python.exe devperf\klgpu\probe.py
```

Этот вариант собирается в `out/eco.dll`. При `KL_ECO=1` проба загружает его и сверяет данные прямой передачи и отрисованного спрайта. Для проверки в игре используйте отдельную копию Dev с этой библиотекой под именем `klgpu.dll`. Режим уменьшает порог отправки работы с 4096 до 2048 примитивов, при 1× пропускает предварительную компиляцию шейдеров SSAA и на совместимых GPU AMD выбирает Wave32. Для сравнения можно задать `KL_ECO_WAVE32=0` или `KL_ECO_PRIMS=4096`. Без `KL_ECO=1` используются стандартные параметры. Первый запуск может задержаться на компиляции шейдеров.

## Проверка детализации

После сборки выполните `python devperf/klgpu/check_scale.py --dll devperf/klgpu/out/eco.dll`. Тест проверяет изменение покрытия края треугольника при движении меньше одного исходного пикселя. После изменения шейдера в каталоге `devperf/klgpu` выполните `glslc -O --target-env=vulkan1.1 -mfmt=num resolve.comp -o resolve.inc` и пересоберите DLL.
