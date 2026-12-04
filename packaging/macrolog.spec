# Builds dist/Macrolog.app with Python and all dependencies inside:  pyinstaller packaging/macrolog.spec
import os
from importlib.metadata import version

root = os.path.dirname(SPECPATH)
a = Analysis([os.path.join(SPECPATH, "entry.py")], pathex=[root],
             datas=[(os.path.join(root, "macrolog", "static"), "macrolog/static")])
exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="Macrolog", console=False)
app = BUNDLE(COLLECT(exe, a.binaries, a.datas, name="Macrolog"), name="Macrolog.app",
             icon=os.path.join(SPECPATH, "Macrolog.icns"), bundle_identifier="io.github.ericliswan.macrolog",
             version=version("macrolog"), info_plist={"NSHighResolutionCapable": True})
