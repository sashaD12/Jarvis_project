import os
import shutil
import subprocess
from pathlib import Path
def _launch_path(target: str) -> None:
    path = Path(target)
    if path.is_file():
        os.startfile(str(path))
        return
    subprocess.run(["cmd", "/c", "start", "", target], check=False)


def resolve_program(name: str, programs: dict[str, str]) -> str | None:
    key = name.strip().lower()
    if not key:
        return None
    if key in programs:
        return programs[key]
    for alias, target in programs.items():
        if alias in key or key in alias:
            return target
    which = shutil.which(key)
    if which:
        return which
    if not key.endswith(".exe"):
        which = shutil.which(f"{key}.exe")
        if which:
            return which
    start_menu = Path(os.environ.get("ProgramData", "C:\\ProgramData")) / "Microsoft/Windows/Start Menu/Programs"
    user_menu = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"
    token = key.replace(" ", "")
    for root in (start_menu, user_menu):
        if not root.is_dir():
            continue
        for shortcut in root.rglob("*.lnk"):
            label = shortcut.stem.lower().replace(" ", "")
            if token in label or label in token:
                return str(shortcut)
    return None


def launch_program(name: str, programs: dict[str, str]) -> tuple[bool, str]:
    resolved = resolve_program(name, programs)
    if resolved is None:
        return False, f"Не знайшов програму '{name}'"
    try:
        _launch_path(resolved)
    except OSError as error:
        return False, f"Не вдалося запустити '{resolved}': {error}"
    return True, f"Запущено: {resolved}"