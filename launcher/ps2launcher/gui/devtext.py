"""Localized strings for the developer dialog. Native logs and source code stay intact."""

LANGUAGES = ("ru", "uk", "be", "en")

STRINGS = {
    "title": (
        "Разработка  ·  {serial}",
        "Розробка  ·  {serial}",
        "Распрацоўка  ·  {serial}",
        "Developer tools  ·  {serial}",
    ),
    "generate": ("Получить C++", "Отримати C++", "Атрымаць C++", "Generate C++"),
    "generation_tip": (
        "Анализ и рекомпиляция до этапа C++. Готовые файлы берутся из кэша.",
        "Аналіз і рекомпіляція до етапу C++. Готові файли беруться з кешу.",
        "Аналіз і рэкампіляцыя да этапу C++. Гатовыя файлы бяруцца з кэша.",
        "Analyze and recompile the game to C++. Reuse cached files when available.",
    ),
    "build": ("Собрать Dev", "Зібрати Dev", "Сабраць Dev", "Build Dev"),
    "launch": ("▶  Запустить Dev", "▶  Запустити Dev", "▶  Запусціць Dev", "▶  Launch Dev"),
    "developer": (
        "Режим разработчика",
        "Режим розробника",
        "Рэжым распрацоўкі",
        "Developer mode",
    ),
    "verified": (
        "   /   Профиль проверен по ELF",
        "   /   Профіль перевірено за ELF",
        "   /   Профіль правераны паводле ELF",
        "   /   ELF profile verified",
    ),
    "generic": (
        "   /   Общий режим. Профиль коллизий и команд игры не найден.",
        "   /   Загальний режим. Профіль зіткнень і команд гри не знайдено.",
        "   /   Агульны рэжым. Профіль сутыкненняў і каманд гульні не знойдзены.",
        "   /   Generic mode. No collision or command profile for this game.",
    ),
    "isolated": (
        "   /   Отдельные EXE и карты памяти",
        "   /   Окремі EXE та карти пам’яті",
        "   /   Асобныя EXE і карты памяці",
        "   /   Separate executable and memory cards",
    ),
    "log": ("Журнал", "Журнал", "Журнал", "Log"),
    "dev_only": (
        "Правки применяются только к Dev. Обычная версия остаётся в библиотеке.",
        "Зміни стосуються лише Dev. Звичайна версія залишається в бібліотеці.",
        "Змены тычацца толькі Dev. Звычайная версія застаецца ў бібліятэцы.",
        "Patches affect only the Dev build. The original disc image stays intact.",
    ),
    "folder": ("Папка Dev", "Тека Dev", "Папка Dev", "Dev folder"),
    "source_tab": (
        "Исходники и патчи",
        "Вихідний код і патчі",
        "Зыходны код і патчы",
        "Source and patches",
    ),
    "query": (
        "Имя функции или адрес EE, например 0x1B2720",
        "Назва функції або адреса EE, наприклад 0x1B2720",
        "Назва функцыі або адрас EE, напрыклад 0x1B2720",
        "Function name or EE address, e.g. 0x1B2720",
    ),
    "only_patches": ("Только патчи", "Лише патчі", "Толькі патчы", "Patches only"),
    "go": ("Перейти", "Перейти", "Перайсці", "Go to"),
    "select_tip": (
        "Выберите файл слева. Ctrl+S сохраняет патч в папку Dev.",
        "Виберіть файл ліворуч. Ctrl+S зберігає патч у теці Dev.",
        "Выберыце файл злева. Ctrl+S захоўвае патч у папцы Dev.",
        "Select a file on the left. Press Ctrl+S to save a patch to the Dev folder.",
    ),
    "choose_file": ("Выберите файл", "Виберіть файл", "Выберыце файл", "Select a file"),
    "save": ("Сохранить патч", "Зберегти патч", "Захаваць патч", "Save patch"),
    "reset": ("Сбросить", "Скинути", "Скінуць", "Reset"),
    "trace": ("Трассировать строку", "Трасувати рядок", "Трасіраваць радок", "Trace line"),
    "find": (
        "В файле  ·  Enter",
        "У файлі  ·  Enter",
        "У файле  ·  Enter",
        "Find in file  ·  Enter",
    ),
    "compare": ("Сравнить", "Порівняти", "Параўнаць", "Compare"),
    "debug_tab": ("Отладочное меню", "Меню налагодження", "Меню адладкі", "Debug menu"),
    "zone_change": (
        "Переход между зонами",
        "Перехід між зонами",
        "Пераход паміж зонамі",
        "Level select",
    ),
    "normal_start": ("Обычный старт", "Звичайний запуск", "Звычайны запуск", "Normal startup"),
    "zone_id": (
        "Зона {zone:04X}   ·   ID {number}",
        "Зона {zone:04X}   ·   ID {number}",
        "Зона {zone:04X}   ·   ID {number}",
        "Zone {zone:04X}   ·   ID {number}",
    ),
    "restart": (
        "Перезапуск в зоне",
        "Перезапуск у зоні",
        "Перазапуск у зоне",
        "Restart in zone",
    ),
    "apply_hp": ("Задать HP", "Задати HP", "Задаць HP", "Set HP"),
    "apply_lives": ("Задать жизни", "Задати життя", "Задаць жыцці", "Set lives"),
    "restart_tip": (
        "Переход заново запускает Dev, чтобы очистить память предыдущей зоны. Несохранённый прогресс будет потерян. Прямой вход может пропустить сюжетные условия.",
        "Під час переходу Dev перезапускається, щоб звільнити пам’ять попередньої зони. Незбережений прогрес буде втрачено. Прямий вхід може пропустити сюжетні події.",
        "Пры пераходзе Dev перазапускаецца, каб вызваліць памяць папярэдняй зоны. Незахаваны прагрэс будзе страчаны. Пры прамым уваходзе можна прапусціць сюжэтныя падзеі.",
        "Switching zones restarts the Dev build and clears the previous zone from memory. You will lose unsaved progress. Jumping straight to a zone may skip story events.",
    ),
    "generic_tip": (
        "Этой игре нужен отдельный профиль. В разделе исходников доступны правки C++ и трассировка инструкций.",
        "Для цієї гри потрібен окремий профіль. У розділі вихідного коду можна редагувати C++ і трасувати інструкції.",
        "Для гэтай гульні патрэбны асобны профіль. У раздзеле зыходнага кода можна рэдагаваць C++ і трасіраваць інструкцыі.",
        "This game needs a dedicated profile. You can edit C++ and trace instructions in the source tab.",
    ),
    "collision": (
        "Коллизии и положение",
        "Зіткнення та положення",
        "Сутыкненні і становішча",
        "Collision and position",
    ),
    "no_data": ("Нет данных", "Немає даних", "Няма даных", "No data"),
    "rays_tip": (
        "Проверки лучей появятся во время игры.",
        "Дані перевірки променів з’являться під час гри.",
        "Даныя праверкі прамянёў з’явяцца падчас гульні.",
        "Raycast results will appear during gameplay.",
    ),
    "metrics_tip": (
        "Замеры частоты кадров и звука появятся через 5 секунд.",
        "Показники частоти кадрів і звуку з’являться за 5 секунд.",
        "Паказчыкі частаты кадраў і гуку з’явяцца праз 5 секунд.",
        "Frame rate and audio statistics will appear after 5 seconds.",
    ),
    "sample": (
        "Кадр   ·   координаты XYZ   ·   попадания / лучи   ·   ближайшее пересечение",
        "Кадр   ·   координати XYZ   ·   влучання / промені   ·   найближчий перетин",
        "Кадр   ·   каардынаты XYZ   ·   траплянні / прамяні   ·   найбліжэйшае перасячэнне",
        "Frame   ·   XYZ coordinates   ·   hits / rays   ·   nearest intersection",
    ),
    "collision_function": (
        "К функции коллизий",
        "До функції зіткнень",
        "Да функцыі сутыкненняў",
        "Go to collision function",
    ),
    "rays_note": (
        "Проверяются лучи сцены. Они могут относиться к разным объектам.",
        "Промені сцени можуть належати різним об’єктам.",
        "Прамяні сцэны могуць належаць розным аб’ектам.",
        "Scene raycasts may come from different objects.",
    ),
    "missing_address": (
        "Адрес не найден",
        "Адресу не знайдено",
        "Адрас не знойдзены",
        "Address not found",
    ),
    "missing_label": (
        "В ближайшей функции нет точной метки этого адреса.",
        "У найближчій функції немає точної мітки цієї адреси.",
        "У найбліжэйшай функцыі няма дакладнай меткі гэтага адраса.",
        "The nearest function has no label at this exact address.",
    ),
    "editor": ("Редактор", "Редактор", "Рэдактар", "Editor"),
    "discard": (
        "Отбросить несохранённые изменения?",
        "Відкинути незбережені зміни?",
        "Адкінуць незахаваныя змены?",
        "Discard unsaved changes?",
    ),
    "patched": ("  •  патч", "  •  патч", "  •  патч", "  •  patched"),
    "trace_select": (
        "Выберите строку инструкции с адресом EE",
        "Виберіть рядок інструкції з адресою EE",
        "Выберыце радок інструкцыі з адрасам EE",
        "Select an instruction line with an EE address.",
    ),
    "trace_added": (
        "Добавлена запись регистров в журнал при первом и каждом 60-м повторном вызове. Сохраните патч.",
        "Додано запис регістрів до журналу під час першого та кожного 60-го повторного виклику. Збережіть патч.",
        "Дададзены запіс рэгістраў у журнал пры першым і кожным 60-м паўторным выкліку. Захавайце патч.",
        "Registers will be logged on the first call and every 60 calls after that. Save the patch.",
    ),
    "diff": (
        "Изменения относительно сгенерированного C++",
        "Зміни порівняно зі згенерованим C++",
        "Змены адносна згенераванага C++",
        "Changes from the generated C++",
    ),
    "unchanged": ("Изменений нет.", "Змін немає.", "Змен няма.", "No changes."),
    "saved": (
        "Сохранено. Пересоберите Dev для применения.",
        "Збережено. Зберіть Dev знову, щоб застосувати зміни.",
        "Захавана. Збярыце Dev зноў, каб ужыць змены.",
        "Patch saved. Rebuild Dev to apply it.",
    ),
    "reset_title": ("Сброс", "Скидання", "Скід", "Reset"),
    "remove_patch": (
        "Удалить патч этого файла и вернуть сгенерированный код?",
        "Видалити патч цього файлу й повернути згенерований код?",
        "Выдаліць патч гэтага файла і вярнуць згенераваны код?",
        "Remove this patch and restore the generated code?",
    ),
    "busy": ("В работе", "Виконується", "Выконваецца", "Working"),
    "running": ("Игра запущена", "Гру запущено", "Гульня запушчана", "Game running"),
    "ready": ("Dev готов", "Dev готовий", "Dev гатовы", "Dev ready"),
    "not_built": ("Нужна сборка", "Потрібна збірка", "Патрэбна зборка", "Build required"),
    "generated": (
        "Получено файлов C++ — {count}. Проверьте код перед сборкой.",
        "Отримано файлів C++ — {count}. Перевірте код перед збиранням.",
        "Атрымана файлаў C++ — {count}. Праверце код перад зборкай.",
        "Generated {count} C++ files. Review the code before building.",
    ),
    "building": ("Сборка Dev…", "Збирання Dev…", "Зборка Dev…", "Building Dev…"),
    "built": (
        "Сборка Dev готова. Можно запускать.",
        "Збірка Dev готова. Можна запускати.",
        "Зборка Dev гатовая. Можна запускаць.",
        "Dev build complete. Ready to launch.",
    ),
    "save_first": (
        "Сначала сохраните правку и пересоберите Dev.",
        "Спершу збережіть зміни й знову зберіть Dev.",
        "Спачатку захавайце змены і зноў збярыце Dev.",
        "Save your edits and rebuild Dev first.",
    ),
    "restarting": (
        "Завершаю текущий сеанс и запускаю выбранную зону…",
        "Завершення поточного сеансу й запуск вибраної зони…",
        "Завяршэнне бягучага сеанса і запуск выбранай зоны…",
        "Closing the current session and loading the selected zone…",
    ),
    "loading": ("Загрузка…", "Завантаження…", "Загрузка…", "Loading…"),
    "measuring": (
        "Собираю статистику…",
        "Збирання статистики…",
        "Збор статыстыкі…",
        "Collecting statistics…",
    ),
    "started": (
        "Сеанс запущен. Журнал в developer/logs.",
        "Сеанс запущено. Журнал у developer/logs.",
        "Сеанс запушчаны. Журнал у developer/logs.",
        "Session started. Logs are in developer/logs.",
    ),
    "sent": (
        "Команда отправлена. Жду подтверждения игры…",
        "Команду надіслано. Очікування підтвердження від гри…",
        "Каманда адпраўлена. Чаканне пацвярджэння ад гульні…",
        "Command sent. Waiting for the game to respond…",
    ),
    "exit_code": (
        "Игра завершилась с кодом {code}.",
        "Гра завершилася з кодом {code}.",
        "Гульня завяршылася з кодам {code}.",
        "Game exited with code {code}.",
    ),
    "accepted": (
        "Игра приняла команду.",
        "Гра прийняла команду.",
        "Гульня прыняла каманду.",
        "The game accepted the command.",
    ),
    "waiting": (
        "Ожидание персонажа",
        "Очікування персонажа",
        "Чаканне персанажа",
        "Waiting for player",
    ),
    "position": (
        "Зона {level}    /    Кадр {frame}    /    HP {hp}    /    Жизни {lives}      {position}",
        "Зона {level}    /    Кадр {frame}    /    HP {hp}    /    Життя {lives}      {position}",
        "Зона {level}    /    Кадр {frame}    /    HP {hp}    /    Жыцці {lives}      {position}",
        "Zone {level}    /    Frame {frame}    /    HP {hp}    /    Lives {lives}      {position}",
    ),
    "rays": (
        "Лучи  {rays}      С блоками  {blocks}      Попадания  {hits}      Ошибки  {bad}",
        "Промені  {rays}      З блоками  {blocks}      Влучання  {hits}      Помилки  {bad}",
        "Прамяні  {rays}      З блокамі  {blocks}      Траплянні  {hits}      Памылкі  {bad}",
        "Rays  {rays}      With blocks  {blocks}      Hits  {hits}      Errors  {bad}",
    ),
    "error": ("Разработка", "Розробка", "Распрацоўка", "Developer tools"),
    "wait": (
        "Дождитесь завершения операции.",
        "Дочекайтеся завершення операції.",
        "Дачакайцеся завяршэння аперацыі.",
        "Wait for the current operation to finish.",
    ),
    "metrics": (
        "Игра  {guest} Гц     Изменений кадра/с  {changed}     Звук за 5 с    Опустошения  {empty}    Потери  {dropped}",
        "Гра  {guest} Гц     Змін кадру/с  {changed}     Звук за 5 с    Спустошень буфера  {empty}    Втрати  {dropped}",
        "Гульня  {guest} Гц     Змен кадра/с  {changed}     Гук за 5 с    Спусташэнні буфера  {empty}    Страты  {dropped}",
        "Game  {guest} Hz     Changed frames/s  {changed}     Audio (5 s)    Underruns  {empty}    Dropped frames  {dropped}",
    ),
    "yes": ("Да", "Так", "Так", "Yes"),
    "no": ("Нет", "Ні", "Не", "No"),
    "ok": ("ОК", "Гаразд", "Добра", "OK"),
    "start_zone": ("Запустить зону", "Запустити зону", "Запусціць зону", "Start zone"),
    "confirm_restart": (
        "Перезапустить игру в выбранной зоне? Несохранённый прогресс будет потерян.",
        "Перезапустити гру у вибраній зоні? Незбережений прогрес буде втрачено.",
        "Перазапусціць гульню ў абранай зоне? Незахаваны прагрэс будзе страчаны.",
        "Restart in the selected zone? You will lose unsaved progress.",
    ),
}

# Diagnostic text from the Lab and Monitor backend. A single slot carries a filename or address.
MESSAGES = (
    (
        "Длительное падение без пересечений. Проверьте пол или яму.",
        "Тривале падіння без перетинів. Перевірте підлогу або яму.",
        "Доўгае падзенне без перасячэнняў. Праверце падлогу або яму.",
        "Long fall without intersections. Check for a gap or missing floor.",
    ),
    (
        "Получено некорректное расстояние луча.",
        "Отримано хибну відстань променя.",
        "Атрымана хібная адлегласць праменя.",
        "Invalid raycast distance.",
    ),
    (
        "Некорректные координаты персонажа.",
        "Хибні координати персонажа.",
        "Хібныя каардынаты персанажа.",
        "Invalid player coordinates.",
    ),
    (
        "Генерация исходников не завершена",
        "Генерацію вихідного коду не завершено",
        "Стварэнне зыходнага кода не завершана",
        "Source generation did not finish.",
    ),
    (
        "Сначала получите C++ для текущего образа.",
        "Спочатку отримайте C++ для поточного образу.",
        "Спачатку атрымайце C++ для бягучага вобраза.",
        "Generate C++ for the current disc image first.",
    ),
    (
        "Изменился ELF. Откройте проект заново.",
        "ELF змінився. Відкрийте проєкт знову.",
        "ELF змяніўся. Адкрыйце праект зноў.",
        "The ELF file has changed. Reopen the project.",
    ),
    (
        "Недопустимая команда для профиля игры",
        "Неприпустима команда для профілю гри",
        "Недапушчальная каманда для профілю гульні",
        "Invalid command for this game profile.",
    ),
    (
        "Игра ещё не завершилась. Закройте её окно и запустите Dev.",
        "Гра ще працює. Закрийте її вікно й запустіть Dev.",
        "Гульня яшчэ працуе. Закрыйце яе акно і запусціце Dev.",
        "The game is still running. Close its window and launch Dev.",
    ),
    (
        "Нет готовой сборки для перехода в эту зону.",
        "Немає готової збірки для переходу в цю зону.",
        "Няма гатовай зборкі для пераходу ў гэту зону.",
        "No build is ready for this zone.",
    ),
    (
        "Сначала соберите отладочную версию",
        "Спочатку зберіть версію для налагодження",
        "Спачатку збярыце версію для адладкі",
        "Build the debug version first.",
    ),
    (
        "Нет инструкции с таким адресом в открытом файле",
        "У відкритому файлі немає інструкції з цією адресою",
        "У адкрытым файле няма інструкцыі з гэтым адрасам",
        "No instruction at this address in the open file.",
    ),
    (
        "Точка трассировки уже добавлена",
        "Точку трасування вже додано",
        "Пункт трасіравання ўжо дададзены",
        "This trace point already exists.",
    ),
    ("Нужна сборка", "Потрібна збірка", "Патрэбна зборка", "Build required"),
    (
        "Подготовка каталога сборки игры",
        "Підготовка каталогу збірки гри",
        "Падрыхтоўка каталога зборкі гульні",
        "Preparing the game build directory",
    ),
    (
        "Файл отсутствует в output: {}",
        "В output немає файла {}",
        "У output няма файла {}",
        "Missing file in output folder — {}",
    ),
    (
        "Неизвестный исходник {}",
        "Невідомий файл вихідного коду {}",
        "Невядомы файл зыходнага кода {}",
        "Unknown source file {}",
    ),
    (
        "После рекомпиляции изменился {}. Сверьте правку с оригиналом и сохраните заново.",
        "Після рекомпіляції змінився файл {}. Звірте зміни з оригіналом і збережіть їх знову.",
        "Пасля рэкампіляцыі змяніўся файл {}. Зверце змены з арыгіналам і захавайце іх зноў.",
        "{} changed during recompilation. Compare your patch with the original and save it again.",
    ),
    (
        "Запуск ps2_recomp для {}",
        "Запуск ps2_recomp для {}",
        "Запуск ps2_recomp для {}",
        "Running ps2_recomp for {}",
    ),
    (
        "Версия генератора отличается. Не удалось найти однозначную метку {}.",
        "Версія генератора відрізняється. Не знайдено однозначної мітки {}.",
        "Версія генератара адрозніваецца. Не знойдзена адназначнай меткі {}.",
        "The generator version has changed. Could not identify a unique label for {}.",
    ),
    (
        "Нет функции {} в этом варианте рекомпиляции",
        "У цьому варіанті рекомпіляції немає функції {}",
        "У гэтым варыянце рэкампіляцыі няма функцыі {}",
        "This recompiled version has no function named {}.",
    ),
    (
        "Нет точки входа для проверки движения PAL",
        "Немає точки входу для перевірки руху в PAL",
        "Няма пункта ўваходу для праверкі руху ў PAL",
        "The PAL movement check has no entry point.",
    ),
    (
        "Недопустимый путь к файлу рантайма",
        "Неприпустимий шлях до файла середовища виконання",
        "Недапушчальны шлях да файла асяроддзя выканання",
        "Invalid runtime file path.",
    ),
    (
        "Изменилась версия PAL. Не найдена однозначная метка {}",
        "Версія PAL змінилася. Не знайдено однозначної мітки {}",
        "Версія PAL змянілася. Не знойдзена адназначнай меткі {}",
        "The PAL version has changed. Could not identify a unique label for {}.",
    ),
    (
        "В профиле PAL отсутствует функция {}",
        "У профілі PAL немає функції {}",
        "У профілі PAL няма функцыі {}",
        "The PAL profile has no function named {}.",
    ),
    (
        "Изменилась разметка функции столкновений {}",
        "Змінилася розмітка функції зіткнень {}",
        "Змянілася разметка функцыі сутыкненняў {}",
        "The layout of collision function {} has changed.",
    ),
    (
        "Изменился заголовок ключей анимации {}",
        "Змінився заголовок ключів анімації {}",
        "Змяніўся загаловак ключоў анімацыі {}",
        "The animation keyframe header has changed in {}.",
    ),
    (
        "Изменилась конвертация времени анимации {}",
        "Змінилося перетворення часу анімації {}",
        "Змянілася пераўтварэнне часу анімацыі {}",
        "The animation time conversion has changed in {}.",
    ),
    (
        "Изменилась операция PEXEW в функции анимации {}",
        "Змінилася операція PEXEW у функції анімації {}",
        "Змянілася аперацыя PEXEW у функцыі анімацыі {}",
        "The PEXEW instruction has changed in animation function {}.",
    ),
    (
        "Изменилась точка входа обработки моделей {}",
        "Змінилася точка входу обробки моделей {}",
        "Змяніўся пункт уваходу апрацоўкі мадэляў {}",
        "The model processing entry point has changed in {}.",
    ),
    (
        "Изменилась точка измерения FPS в PAL: {}",
        "Змінилося місце вимірювання FPS у PAL — {}",
        "Змянілася месца вымярэння FPS у PAL — {}",
        "The PAL frame rate measurement point has changed in {}.",
    ),
    (
        "Для звукового модуля Dev нужна отдельная папка.",
        "Для звукового модуля Dev потрібна окрема тека.",
        "Для гукавога модуля Dev патрэбная асобная папка.",
        "The Dev audio module requires a dedicated folder.",
    ),
    (
        "Неизвестная версия звукового модуля PAL, нет метки {}",
        "Невідома версія звукового модуля PAL, немає мітки {}",
        "Невядомая версія гукавога модуля PAL, няма меткі {}",
        "Unrecognized PAL audio module. Label {} is missing.",
    ),
    (
        "Не найдена граница блока звукового модуля PAL {}",
        "Не знайдено межу блока звукового модуля PAL {}",
        "Не знойдзена мяжа блока гукавога модуля PAL {}",
        "Could not locate the block boundary in PAL audio module {}.",
    ),
)


class EditorText:
    def __init__(self, language):
        self.language = language if language in LANGUAGES else "ru"
        self.column = LANGUAGES.index(self.language)

    def __call__(self, key, **values):
        return STRINGS[key][self.column].format(**values)

    def performance(self, metrics):
        return self(
            "metrics",
            guest=metrics.get("guest_vps", "—"),
            changed=metrics.get("changed_fps", "—"),
            empty=metrics.get("audio_underruns", "—"),
            dropped=metrics.get("audio_dropped_frames", "—"),
        )

    def message(self, original):
        if not self.column or not original or not ("А" <= original[0] <= "я"):
            return original
        for row in MESSAGES:
            start, slot, end = row[0].partition("{}")
            if not slot:
                if original == start:
                    return row[self.column]
            elif original.startswith(start) and original.endswith(end):
                return row[self.column].format(original[len(start) : len(original) - len(end)])
        return original
