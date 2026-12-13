#!/bin/sh
# Screenshots of ui/ in light and dark at 1440 and 390 px wide (headless Chrome, macOS paths).
# Serves ui/ on a free local port. The 390 px shots load the page in a 390 px iframe, because
# headless Chrome will not make a window narrower than about 500 px.
set -eu
cd "$(dirname "$0")/.."
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT=${PORT:-18611}
OUT=doc/screenshots
TMP=$(mktemp -d)
mkdir -p "$OUT"
python3 -m http.server "$PORT" --directory ui >/dev/null 2>&1 &
SERVER=$!
trap 'kill $SERVER; rm -rf "$TMP"' EXIT
sleep 1
for t in light dark; do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --virtual-time-budget=9000 \
    --window-size=1440,${HEIGHT_DESKTOP:-7400} --screenshot="$OUT/ui-$t-1440.png" "http://localhost:$PORT/?theme=$t" 2>/dev/null
  printf "<html><body style='margin:0'><iframe src='http://localhost:%s/?theme=%s' width='390' height='%s' style='border:0;display:block;margin:1px 0 0 1px'></iframe></body></html>" \
    "$PORT" "$t" "${HEIGHT_MOBILE:-9000}" > "$TMP/m.html"
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --virtual-time-budget=9000 \
    --window-size=600,$(( ${HEIGHT_MOBILE:-9000} + 2 )) --screenshot="$TMP/m.png" "file://$TMP/m.html" 2>/dev/null
  sips -c "${HEIGHT_MOBILE:-9000}" 390 --cropOffset 1 1 "$TMP/m.png" --out "$OUT/ui-$t-390.png" >/dev/null
done
# The case viewer alone, for the README.
sips -c 1560 1060 --cropOffset 1740 340 "$OUT/ui-light-1440.png" --out "$OUT/ui-light-1440-viewer.png" >/dev/null
ls -1 "$OUT"
