"""Ship the license texts distributed with the Python binary dependencies."""
from importlib.metadata import distribution
from pathlib import Path
import shutil
import sys

target = Path(sys.argv[1])
for name in ("PySide6-Essentials","shiboken6","pypdf","olefile","xlrd","segno","pyinstaller"):
    dist = distribution(name)
    folder = target / name
    folder.mkdir(exist_ok=True)
    for file in dist.files or ():
        if any(term in file.name.lower() for term in ("license","copying","lgpl","notice","gpl")):
            source = Path(dist.locate_file(file))
            if source.is_file() and source.suffix.lower() not in (".dll",".exe",".pyd",".py",".pyc"):
                shutil.copyfile(source,folder / source.name)
python_license = Path(sys.base_prefix)/"LICENSE.txt"
if python_license.exists():
    shutil.copy(python_license,target/"Python-LICENSE.txt")
