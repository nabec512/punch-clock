# PyInstaller build definition. Run through packaging\build.ps1.
# A folder build is used rather than one file: it starts faster and is less
# likely to be flagged by antivirus software. The exe also carries Windows
# version information (name, description, version), because an unsigned program
# with none looks more suspicious to antivirus software.
import re
from pathlib import Path

root = Path(SPECPATH).parent

version = re.search(r'__version__ = "(.+)"', (root / "src" / "punch_clock" / "__init__.py").read_text(encoding="utf-8")).group(1)
numbers = tuple((int(part) for part in version.split(".")[:4])) + (0,) * (4 - len(version.split(".")[:4]))

version_file = root / "build" / "version_info.txt"
version_file.parent.mkdir(parents=True, exist_ok=True)
version_file.write_text(
    f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Punch Clock'),
      StringStruct('FileDescription', 'Punch Clock'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'PunchClock'),
      StringStruct('OriginalFilename', 'PunchClock.exe'),
      StringStruct('ProductName', 'Punch Clock'),
      StringStruct('ProductVersion', '{version}'),
      StringStruct('LegalCopyright', 'Open source, see the project page on GitHub'),
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])]),
  ],
)
""",
    encoding="utf-8",
)

analysis = Analysis(
    [str(root / "packaging" / "launcher.py")],
    pathex=[str(root / "src")],
    excludes=["pytest", "_pytest", "setuptools", "pip"],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="PunchClock",
    console=False,
    upx=False,
    version=str(version_file),
)
COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    upx=False,
    name="PunchClock",
)
