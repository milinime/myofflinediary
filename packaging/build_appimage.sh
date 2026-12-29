#!/usr/bin/env bash
set -euo pipefail

SCALE="${1:?Usage: build_appimage.sh <10m|50m|110m>}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="OfflineMap-${SCALE}"
BUILD_DIR="${ROOT}/build_appimage_${SCALE}"
APPDIR="${BUILD_DIR}/${APP_NAME}.AppDir"
DIST_DIR="${ROOT}/dist"

rm -rf "${BUILD_DIR}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/share/applications" "${APPDIR}/usr/share/icons/hicolor/scalable/apps" "${DIST_DIR}"

pyinstaller --noconfirm --clean \
  --distpath "${BUILD_DIR}/pyi_dist" \
  --workpath "${BUILD_DIR}/pyi_work" \
  --specpath "${BUILD_DIR}" \
  --name "offline-map-${SCALE}" \
  "${ROOT}/app/map_app.py"

cp -a "${BUILD_DIR}/pyi_dist/offline-map-${SCALE}/." "${APPDIR}/usr/bin/"
printf '%s' "${SCALE}" > "${APPDIR}/usr/bin/scale.txt"

mkdir -p "${APPDIR}/usr/bin/web"
for f in "${ROOT}/geojson${SCALE}/"*; do
  base="$(basename "$f")"
  if [[ "$base" == "journal-data" || "$base" == "serve_map.py" ]]; then
    continue
  fi
  if [[ -f "$f" ]]; then
    cp -a "$f" "${APPDIR}/usr/bin/web/"
  fi
done

cat > "${APPDIR}/AppRun" <<EOF
#!/usr/bin/env bash
HERE="\$(dirname "\$(readlink -f "\${0}")")"
export MAP_SCALE="${SCALE}"
exec "\${HERE}/usr/bin/offline-map-${SCALE}" "\$@"
EOF
chmod +x "${APPDIR}/AppRun"

cat > "${APPDIR}/${APP_NAME}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Offline Map ${SCALE}
Exec=offline-map-${SCALE}
Icon=offline-map
Categories=Geography;Utility;
Terminal=false
EOF
cp "${APPDIR}/${APP_NAME}.desktop" "${APPDIR}/usr/share/applications/${APP_NAME}.desktop"

cat > "${APPDIR}/offline-map.svg" <<'EOF'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <rect width="128" height="128" rx="24" fill="#16213e"/>
  <circle cx="64" cy="64" r="46" fill="none" stroke="#00d4ff" stroke-width="6"/>
  <polygon points="64,22 76,64 64,56 52,64" fill="#e94560"/>
  <polygon points="64,106 76,64 64,72 52,64" fill="#94a3b8"/>
</svg>
EOF
cp "${APPDIR}/offline-map.svg" "${APPDIR}/usr/share/icons/hicolor/scalable/apps/offline-map.svg"

APPIMAGETOOL="${APPIMAGETOOL:-appimagetool}"
ARCH=x86_64 "${APPIMAGETOOL}" --appimage-extract-and-run "${APPDIR}" "${DIST_DIR}/${APP_NAME}-x86_64.AppImage"
echo "Built ${DIST_DIR}/${APP_NAME}-x86_64.AppImage"
