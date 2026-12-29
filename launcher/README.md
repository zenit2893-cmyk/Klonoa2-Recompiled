# Klonoa 2 · Lunatea’s Veil — Windows recompilation launcher

Unofficial Windows x64 project for an original European PS2 disc, **SCES_503.54**. No ISO, BIOS, extracted game executable, compiled game, movies, music or saved games are included. A writable local folder and your own supported ISO are required. The supplied compiler runs locally. No separate Python or compiler installation is needed for players.

## Запуск

1. Откройте **Klonoa2-Recomp-Setup.exe** и выберите новую короткую папку с правом записи, например `D:\K2`. Либо распакуйте **Klonoa2-Win64.zip** целиком и запустите **Klonoa2.exe**. Достаточно одного варианта.
2. Выберите язык и свой ISO европейского диска. Подтвердите право на использование образа и нажмите **Собрать игру для Windows**. Оставьте около 12 ГБ свободного места для первой сборки и языковых файлов. Нужен процессор x64 с SSE4.1 и видеодрайвер с Vulkan.
3. После сборки нажмите **Играть**. Первой показывается заставка Namco. Выбор частоты пропускается, диспетчер работает с интервалом 16 667 мкс. Фактическая частота кадров зависит от компьютера.
4. **L** меняет язык. Оба стика управляют движением. Левый имеет приоритет. В лаунчере работают оба стика, крестовина и кнопки A/B. **F11** переключает полноэкранный режим. По умолчанию изображение занимает весь экран. При других пропорциях монитора режим 16:9 масштабируется по обеим осям. **F9** открывает инструменты разработки. Выбор уровня начинает новую игровую сессию. Сохраняйте прогресс перед переходом.
5. Для повторного запуска используйте **Klonoa2.exe** из той же папки. Сохраните ISO на месте. Сборка, настройки, журналы и карты памяти находятся в `launcher-games`. Перед переустановкой сохраните копию своей папки. Для ручной пересборки используйте `Klonoa2.exe --rebuild`. Журнал установки находится в `launcher-games/setup.log`.

### Внутреннее разрешение

Откройте **Настройки → Графика → Внутреннее разрешение**. Выбор сохраняется и действует со следующего запуска игры. Разрешение вывода задаётся отдельно. Масштаб **1×** сохраняет штатную детализацию, **2×** удваивает число отсчётов по каждой оси. Для **3×** Vulkan использует сетку 4×4 и усредняет её до 3×3, поэтому нагрузка близка к **4×**. Спрайты и исходные текстуры могут сохранять родную детализацию. При нехватке производительности попробуйте 2× или 1×. В журнале строка `[video] scanout` показывает фактическое разрешение игрового поля до растяжения на экран.

## Getting started

Run the setup EXE into a new writable directory or extract the entire portable ZIP. Launch **Klonoa2.exe**, choose your own PAL ISO, confirm your right to use it and build. Reserve about 12 GB of free space. You need a Windows x64 system with SSE4.1 and a Vulkan driver. Keep your ISO and the folder in place after building. Open **Klonoa2.exe** again to play. Press **L** for English, Russian, Ukrainian or Belarusian. Both sticks control movement, with priority given to the left stick. The launcher supports XInput sticks, the D-pad and A/B. Use **F11** to toggle fullscreen. Wide mode fills the display, stretching to fit non-16:9 panels. **F9** opens the developer tools. Save before switching stages. The startup sequence skips the PAL frequency selector and goes to Namco. English uses the disc's own files. The other three languages use local patches.

This experimental build targets 60 Hz. Performance, playthroughs and every graphics driver have not been verified. FFmpeg is disabled in this runtime. Some MPEG sequences may display substitute frames. The original English font may lack Cyrillic save-name glyphs.

### Internal resolution

Select **1×**, **2×**, **3×** or **4×** in the graphics settings, then start the game. This controls 3D sampling independently of display size. 1× is the default. 3× uses a 4×4 sample grid resolved to 3×3, so its GPU cost is close to 4×. Devices without the required 16-sample support fall back to 2×. The software renderer uses 1×. Look for `[video] scanout` in the log to check the actual field dimensions.

## Release contents

The setup program extracts the same files as the ZIP. It does not install system drivers or register services. Local files, settings and saves stay inside the selected directory. This build is unsigned. Check the SHA-256 manifest before installation. For bug reports include the stage ID, language, display settings and a short relevant log excerpt with personal paths removed. Never attach game files or memory cards.

This fan project is unaffiliated with the original publisher. Game names, artwork and trademarks belong to their respective owners. See THIRD_PARTY.md and the bundled license texts.

