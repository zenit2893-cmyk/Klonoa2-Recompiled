"""Persist the PAL front end's language and video options using stable, untranslated values."""

from __future__ import annotations

from PySide6.QtCore import QSettings

LANGUAGES = {"ru": "Русский", "uk": "Українська", "be": "Беларуская", "en": "English"}
GENERAL = ("fullscreen", "volume", "counter", "glints", "language")
VIDEO = ("aspect", "height", "render_scale", "filter", "performance", "device")
CHOICES = {
    "language": tuple(LANGUAGES),
    "aspect": ("4:3", "16:9"),
    "height": ("system", "720", "1080", "1440", "2160"),
    "render_scale": ("1", "2", "3", "4"),
    "filter": ("nearest", "linear", "sharp"),
    "performance": ("normal", "eco"),
    "device": ("auto", "discrete", "integrated"),
}
DEFAULTS = {
    "language": "ru",
    "aspect": "16:9",
    "height": "720",
    "render_scale": "1",
    "filter": "linear",
    "performance": "normal",
    "device": "auto",
}


def choice(settings: QSettings, name: str) -> str:
    value = settings.value(name, DEFAULTS[name], type=str)
    return value if value in CHOICES[name] else DEFAULTS[name]


def preferences(settings: QSettings) -> list:
    # Apply the new display defaults once, including profiles saved by older
    # builds. Later explicit changes to windowed mode or 4:3 must persist.
    if not settings.value("wideFullscreenApplied", False, type=bool):
        settings.setValue("fullscreen", True)
        settings.setValue("aspect", "16:9")
        settings.setValue("wideFullscreenApplied", True)
    return [
        settings.value("fullscreen", True, type=bool),
        max(0, min(100, settings.value("volume", 90, type=int))),
        settings.value("counter", False, type=bool),
        settings.value("glints", True, type=bool),
    ]


def launch_env(settings: QSettings | None = None, opts=None) -> dict[str, str | None]:
    """Environment overrides for the PAL game only, including explicit clears."""
    if settings is None:
        settings = QSettings("PS2RecompLauncher", "Lunatea")
    if opts is None:
        opts = preferences(settings)
    height = choice(settings, "height")
    return {
        "KL_LANG": choice(settings, "language"),
        "KL_WIDE": "1" if choice(settings, "aspect") == "16:9" else None,
        "KL_HEIGHT": None if height == "system" else height,
        "KL_RENDER_SCALE": choice(settings, "render_scale"),
        "KL_FILTER": choice(settings, "filter"),
        "KL_ECO": "1" if choice(settings, "performance") == "eco" else None,
        "KL_DEVICE": choice(settings, "device"),
        "KL_BORDERLESS": "1" if opts[0] else None,
        "KL_GAME_VOLUME": str(opts[1]),
        "KL_SHOW_FPS": "1" if opts[2] else None,
    }


# Columns follow LANGUAGES; translated strings are never used as setting IDs.
STRINGS = {
    "play": ("Играть", "Грати", "Гуляць", "Play"),
    "levels": ("Выбор уровня", "Вибір рівня", "Выбар узроўню", "Level Select"),
    "options": ("Настройки", "Налаштування", "Налады", "Settings"),
    "keys": ("Управление", "Керування", "Кіраванне", "Controls"),
    "loading": ("Загрузка…", "Завантаження…", "Загрузка…", "Loading…"),
    "debug": ("Отладка игры", "Зневадження гри", "Адладка гульні", "Debug Game"),
    "dev": ("Разработка", "Розробка", "Распрацоўка", "Developer"),
    "pick": ("Выбор", "Вибір", "Выбар", "Select"),
    "open": ("Открыть", "Відкрити", "Адкрыць", "Open"),
    "back": ("Назад", "Назад", "Назад", "Back"),
    "launch": ("Запустить", "Запустити", "Запусціць", "Start"),
    "change": ("Изменить", "Змінити", "Змяніць", "Change"),
    "tab": ("Вкладка", "Вкладка", "Укладка", "Switch tab"),
    "skip": (
        "При быстром старте можно пропустить сюжетные события",
        "Швидкий старт може пропустити сюжетні події",
        "Пры хуткім старце можна прапусціць сюжэтныя падзеі",
        "Starting here may skip parts of the story.",
    ),
    "general": ("Основные", "Основні", "Асноўныя", "General"),
    "graphics": ("Графика", "Графіка", "Графіка", "Graphics"),
    "fullscreen": ("Режим экрана", "Режим екрана", "Рэжым экрана", "Display mode"),
    "volume": ("Громкость игры", "Гучність гри", "Гучнасць гульні", "Game volume"),
    "counter": ("Счётчик FPS окна", "Лічильник FPS вікна", "Лічыльнік FPS акна", "Show FPS"),
    "glints": ("Искры в меню", "Іскри в меню", "Іскры ў меню", "Menu sparkles"),
    "language": ("Язык", "Мова", "Мова", "Language"),
    "full": ("Весь экран", "На весь екран", "На ўвесь экран", "Fullscreen"),
    "window": ("В окне", "У вікні", "У акне", "Windowed"),
    "on": ("Вкл.", "Увімк.", "Укл.", "On"),
    "off": ("Выкл.", "Вимк.", "Выкл.", "Off"),
    "aspect": ("Формат экрана", "Формат екрана", "Фармат экрана", "Aspect ratio"),
    "height": (
        "Разрешение вывода",
        "Роздільність виводу",
        "Раздзяляльнасць вываду",
        "Output resolution",
    ),
    "render_scale": (
        "Внутреннее разрешение",
        "Внутрішня роздільність",
        "Унутраная раздзяляльнасць",
        "Internal resolution",
    ),
    "zone": ("Зона", "Зона", "Зона", "Zone"),
    "filter": ("Фильтр", "Фільтр", "Фільтр", "Filtering"),
    "performance": ("Режим работы", "Режим роботи", "Рэжым працы", "Performance"),
    "device": ("Видеокарта", "Відеокарта", "Відэакарта", "Graphics card"),
    "system": ("Системный", "Системний", "Сістэмны", "Desktop"),
    "nearest": ("Пиксельный", "Піксельний", "Піксельны", "Nearest"),
    "linear": ("Билинейный", "Білінійний", "Білінейны", "Bilinear"),
    "sharp": ("Резкость", "Різкість", "Рэзкасць", "Sharp"),
    "normal": ("Обычный", "Звичайний", "Звычайны", "Standard"),
    "eco": ("Экономичный", "Ощадний", "Эканомны", "Power saver"),
    "auto": ("Авто", "Авто", "Аўта", "Auto"),
    "discrete": ("Дискретная", "Дискретна", "Дыскрэтная", "Dedicated"),
    "integrated": ("Встроенная", "Вбудована", "Убудаваная", "Integrated"),
    "saved": (
        "Настройки игры применятся при следующем запуске",
        "Налаштування гри діятимуть із наступного запуску",
        "Налады гульні пачнуць дзейнічаць пры наступным запуску",
        "Game settings take effect the next time you start the game.",
    ),
    "move": (
        "Движение · любой стик",
        "Рух · будь-який стік",
        "Рух · любы стык",
        "Move · either stick",
    ),
    "jump": ("Прыжок / полёт", "Стрибок / політ", "Скачок / палёт", "Jump / Flutter"),
    "ring": ("Кольцо ветра", "Перстень вітру", "Пярсцёнак ветру", "Wind Ring"),
    "cancel": ("Отмена", "Скасувати", "Скасаваць", "Cancel"),
    "start": ("Старт / пауза", "Старт / пауза", "Старт / паўза", "Start / Pause"),
    "select": ("Выбор (Select)", "Вибір (Select)", "Выбар (Select)", "Select"),
    "toggle": ("На весь экран", "На весь екран", "На ўвесь экран", "Toggle fullscreen"),
    "quit": ("Закрыть игру", "Закрити гру", "Закрыць гульню", "Quit game"),
    "locked": (
        "Меню уже открыто или папка игры недоступна.",
        "Меню вже відкрито або папка гри недоступна.",
        "Меню ўжо адкрыта або папка гульні недаступная.",
        "The launcher is already open or the game folder is unavailable.",
    ),
    "missing": (
        "Не найдена иллюстрация lunatea.png.",
        "Не знайдено ілюстрацію lunatea.png.",
        "Ілюстрацыя lunatea.png не знойдзена.",
        "The launcher artwork (lunatea.png) is missing.",
    ),
    "ended": ("Игра завершилась", "Гру завершено", "Гульня завершана", "Game closed"),
    "code": ("Код", "Код", "Код", "Exit code"),
    "pal": (
        "Для этого меню нужна Klonoa 2 PAL SCES_503.54.",
        "Для цього меню потрібна Klonoa 2 PAL SCES_503.54.",
        "Для гэтага меню патрэбная Klonoa 2 PAL SCES_503.54.",
        "This launcher requires Klonoa 2 PAL (SCES_503.54).",
    ),
    "transition": ("Смена уровня", "Зміна рівня", "Змена ўзроўню", "Switch levels"),
    "confirm": (
        "Перезапустить игру в зоне {zone:04X}? Несохранённый прогресс будет потерян.",
        "Перезапустити гру в зоні {zone:04X}? Незбережений прогрес буде втрачено.",
        "Перазапусціць гульню ў зоне {zone:04X}? Незахаваны прагрэс будзе страчаны.",
        "Restart the game in zone {zone:04X}? You will lose any unsaved progress.",
    ),
    "yes": ("Да", "Так", "Так", "Yes"),
    "no": ("Нет", "Ні", "Не", "No"),
    "build": (
        "Откройте редактор по F9 и соберите Dev.",
        "Відкрийте редактор клавішею F9 і зберіть Dev.",
        "Адкрыйце рэдактар клавішай F9 і збярыце Dev.",
        "Press F9 to open the editor and build the game.",
    ),
    "starting": ("Запуск игры", "Запуск гри", "Запуск гульні", "Starting game"),
    "editor": ("Редактор", "Редактор", "Рэдактар", "Editor"),
}


def translate(language: str, key: str) -> str:
    return STRINGS[key][tuple(LANGUAGES).index(language)]
