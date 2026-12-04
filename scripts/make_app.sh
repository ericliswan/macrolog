#!/bin/sh
# Build Macrolog.app, a launcher for this checkout's .venv/bin/macrolog-app, into ~/Applications (or $1).
#   pip install -e ".[app]" && sh scripts/make_app.sh
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
bin="$root/.venv/bin/macrolog-app"
[ -x "$bin" ] || { echo "missing $bin: run pip install -e \".[app]\" first" >&2; exit 1; }
dest="${1:-$HOME/Applications}/Macrolog.app"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT

# Icon: render the SVG, shrink to the macOS icon grid (~80% with a transparent margin), then every .iconset size.
qlmanage -t -s 1024 -o "$tmp" "$root/macrolog/static/icon.svg" >/dev/null
sips -Z 824 "$tmp/icon.svg.png" >/dev/null && sips -p 1024 1024 "$tmp/icon.svg.png" >/dev/null
mkdir "$tmp/icon.iconset"
for s in 16 32 128 256 512; do
  sips -z $s $s "$tmp/icon.svg.png" --out "$tmp/icon.iconset/icon_${s}x${s}.png" >/dev/null
  sips -z $((s * 2)) $((s * 2)) "$tmp/icon.svg.png" --out "$tmp/icon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done

rm -rf "$dest"
mkdir -p "$dest/Contents/MacOS" "$dest/Contents/Resources"
iconutil -c icns -o "$dest/Contents/Resources/Macrolog.icns" "$tmp/icon.iconset"
cat > "$dest/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Macrolog</string>
  <key>CFBundleDisplayName</key><string>Macrolog</string>
  <key>CFBundleIdentifier</key><string>local.macrolog</string>
  <key>CFBundleExecutable</key><string>Macrolog</string>
  <key>CFBundleIconFile</key><string>Macrolog</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
EOF
# Framework Python (python.org, Homebrew) re-execs into its own Python.app, so the Dock would say "Python".
# Running a copy of that small stub from inside this bundle makes macOS treat the process as Macrolog;
# __PYVENV_LAUNCHER__ points it at the venv. Other Pythons just run the console script.
py="$root/.venv/bin/python"
stub="$("$py" -c 'import sys; print(sys.base_prefix)')/Resources/Python.app/Contents/MacOS/Python"
if [ -x "$stub" ]; then
  cp "$stub" "$dest/Contents/MacOS/python"
  codesign -f -s - "$dest/Contents/MacOS/python" 2>/dev/null  # the copy fails its original signature and gets killed
  run="env __PYVENV_LAUNCHER__=\"$py\" \"\$(dirname \"\$0\")/python\" -m macrolog.app"
else
  run="\"$bin\""
fi
# A script executable gets launched under Rosetta on Apple Silicon, where the venv's arm64 wheels won't load.
cat > "$dest/Contents/MacOS/Macrolog" <<EOF
#!/bin/sh
[ "\$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && exec arch -arm64 $run
exec $run
EOF
chmod +x "$dest/Contents/MacOS/Macrolog"
touch "$dest"  # make Finder and the Dock pick up the new icon
echo "built $dest"
