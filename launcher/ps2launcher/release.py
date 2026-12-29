"""Import Klonoa 2 from the player's PAL disc and build the native runner."""
from collections import defaultdict
from pathlib import Path
import json
import struct
from .developer import Lab, atomic
from hashlib import sha256
from .disc import _open, _boot_elf, _load_cnf
from .kl_profile import supported, PAL_ID
from .models import LauncherError
from .pipeline import Pipeline, serial_from_cnf
from .toolchain import detect_toolchain

SERIAL = "SCES_503.54"
DATA = Path(__file__).parent

def make_signatures(root, elf):
    groups = defaultdict(list)
    for key, name, pos, a, v, d in json.loads((DATA / "pal_vu.json").read_bytes()):
        if name != SERIAL:
            raise LauncherError("Неверный профиль VU")
        groups[key].append((struct.unpack_from("<Q", elf, pos)[0], a, v, d))
    lines = ["// Generated from the local PAL disc.", "switch(key){"]
    for key, rows in groups.items():
        lines.append(f"case {key}:")
        for w, shadow, v, d in rows:
            lo, hi = w & 0xffffffff, w >> 32
            lines.append(f" if(word==0x{w:016x}ull) return +[](Issue &i){{return i.template operator()<0x{lo:08x}u,0x{hi:08x}u,{shadow},{v},{d}>();}};")
        lines.append(" return nullptr;")
    lines += ["default:return nullptr;", "}"]
    vu = root / "PAL/host/ps2xRuntime/src/lib/vu"
    atomic(vu / "kl_blocks.inc", ("\n".join(lines)+"\n").encode())
    loop = ",".join(f"0x{groups[2048+j][0][0]:016x}ull" for j in range(0x1d0, 0x1e6))
    atomic(vu / "kl_projection.inc", (loop+"\n").encode())
    from .devperf_vu import specialize
    if not specialize(vu):
        raise LauncherError("Ошибка проверки профиля VU1.")

def prepare(root, iso, confirmed, progress):
    if not confirmed:
        raise LauncherError("Подтвердите право на использование образа.")
    with _open(iso) as image:
        cnf = _load_cnf(image)
        if serial_from_cnf(cnf) != SERIAL:
            raise LauncherError("Klonoa 2 PAL • SCES_503.54")
        digest = sha256()
        for chunk in image.chunks(_boot_elf(image, cnf)):
            digest.update(chunk)
        if digest.hexdigest() != PAL_ID:
            raise LauncherError("Klonoa 2 PAL • SCES_503.54 • ELF SHA-256 mismatch")
    tc = detect_toolchain(root)
    if tc.problems:
        raise LauncherError("\n".join(tc.problems))
    p = Pipeline(root, tc).add_game(iso, confirmed, progress)
    if not supported(p):
        raise LauncherError("Версия ELF не поддерживается. Нужен оригинальный диск PAL.")
    if not (p.dir / "overrides.toml").exists():
        atomic(p.dir / "overrides.toml", (DATA / "overrides.toml").read_bytes())
    make_signatures(root, (Path(p.disc.files_dir) / p.disc.boot_elf).read_bytes())
    lab = Lab(p, tc)
    lab.generate(progress)
    lab.build(progress)
    if not lab.built():
        raise LauncherError("Не удалось проверить результат сборки.")
    return lab
