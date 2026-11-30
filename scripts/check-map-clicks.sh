#!/bin/sh
set -eu
PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$PROJECT_DIR"
mkdir -p .build
SOURCES=apps/macos/Sources/VirtualLocation
swiftc -parse-as-library "$SOURCES/AppWindowStyle.swift" "$SOURCES/Coordinate.swift" "$SOURCES/MapCoordinates.swift" \
    "$SOURCES/FavoriteLocation.swift" "$SOURCES/AppPreferences.swift" "$SOURCES/PlaceSuggestions.swift" \
    "$SOURCES/AppModel.swift" "$SOURCES/Backend.swift" "$SOURCES/LocationPin.swift" "$SOURCES/ContentView.swift" \
    "$SOURCES/AppDialogs.swift" apps/macos/tests-swift/MapClickChecks.swift -o .build/map-click-checks
exec .build/map-click-checks "$@"
