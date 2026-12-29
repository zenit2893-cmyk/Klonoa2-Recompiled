"""First-run strings, indexed by language code."""
TEXT = {
    "ru": ("Выберите ISO европейского диска PS2", "Путь к файлу .iso", "Обзор…",
           "Язык игры и лаунчера", "Я имею право использовать этот образ игры.",
           "Сборка выполняется один раз. Сохраните ISO и папку лаунчера.",
           "Собрать игру для Windows", "Укажите существующий файл ISO.", "Ошибка сборки",
           "Чтение диска", "Проверка ISO", "Извлечение файлов", "Анализ ELF", "Подготовка профиля",
           "Генерация C++", "Компиляция для Windows"),
    "uk": ("Виберіть ISO європейського диска PS2", "Шлях до файлу .iso", "Огляд…",
           "Мова гри й лаунчера", "Я маю право використовувати цей образ гри.",
           "Гру потрібно зібрати один раз. Збережіть ISO й папку лаунчера.",
           "Зібрати гру для Windows", "Виберіть наявний файл ISO.", "Помилка збирання",
           "Читання диска", "Перевірка ISO", "Видобування файлів", "Аналіз ELF", "Підготовка профілю",
           "Генерація C++", "Компіляція для Windows"),
    "be": ("Выберыце ISO еўрапейскага дыска PS2", "Шлях да файла .iso", "Агляд…",
           "Мова гульні і лаўнчара", "Я маю права выкарыстоўваць гэты вобраз гульні.",
           "Гульню трэба сабраць адзін раз. Захавайце ISO і папку лаўнчара.",
           "Сабраць гульню для Windows", "Выберыце існы файл ISO.", "Памылка зборкі",
           "Чытанне дыска", "Праверка ISO", "Выманне файлаў", "Аналіз ELF", "Падрыхтоўка профілю",
           "Генерацыя C++", "Кампіляцыя для Windows"),
    "en": ("Choose your European PS2 disc image", "Path to your .iso file", "Browse…",
           "Game and launcher language", "I have the right to use this disc image.",
           "This is a one-time build. Keep the ISO and the launcher folder in place.",
           "Build for Windows", "Choose an existing ISO file.", "Build failed",
           "Reading disc", "Verifying ISO", "Extracting files", "Analyzing ELF", "Preparing profile",
           "Generating C++", "Compiling for Windows")
}

def labels(lang):
    keys = "choose path browse language confirm help build_btn invalid error disc ownership extract analyze config recompile build"
    return dict(zip(keys.split(),TEXT[lang], strict=True))
