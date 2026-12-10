#!/usr/bin/env bash
# Regenerates the app icons from se_tools_icon.svg (needs rsvg-convert: brew install librsvg; iconutil ships with macOS).
#   desktop/icon/Sample Collector.icns             macOS app icon (used by se_tools.spec)
#   webapps/static/images/se_tools_favicon.svg     browser tab icon (cropped to the rounded square, no padding)
#   webapps/static/images/se_tools_favicon_32.png  PNG fallback
#   webapps/static/images/se_tools_icon_180.png    apple-touch-icon
# Usage: bash desktop/icon/make_icons.sh
set -euo pipefail

ICON_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGES_DIR="$(cd "$ICON_DIR/../../sample_collector_app/webapps/static/images" && pwd)"
SRC="$ICON_DIR/se_tools_icon.svg"
ICONSET="$(mktemp -d)/Sample Collector.iconset"
mkdir -p "$ICONSET"

for size in 16 32 128 256 512; do
  rsvg-convert -w "$size" -h "$size" "$SRC" -o "$ICONSET/icon_${size}x${size}.png"
  rsvg-convert -w $((size * 2)) -h $((size * 2)) "$SRC" -o "$ICONSET/icon_${size}x${size}@2x.png"
done
iconutil -c icns "$ICONSET" -o "$ICON_DIR/Sample Collector.icns"
rm -rf "$(dirname "$ICONSET")"

# favicon: same artwork cropped to the 824px rounded square, without the drop shadow
sed -e 's|viewBox="0 0 1024 1024" width="1024" height="1024"|viewBox="100 100 824 824" width="824" height="824"|' \
    -e 's| filter="url(#shadow)"||' "$SRC" > "$IMAGES_DIR/se_tools_favicon.svg"
rsvg-convert -w 32 -h 32 "$IMAGES_DIR/se_tools_favicon.svg" -o "$IMAGES_DIR/se_tools_favicon_32.png"
rsvg-convert -w 180 -h 180 "$IMAGES_DIR/se_tools_favicon.svg" -o "$IMAGES_DIR/se_tools_icon_180.png"

echo "Icons written to $ICON_DIR and $IMAGES_DIR"
