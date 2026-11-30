#!/bin/sh
set -eu
PROJECT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$PROJECT_DIR"
mkdir -p .build
SOURCES=apps/macos/Sources/VirtualLocation
swiftc -parse-as-library "$SOURCES/Coordinate.swift" "$SOURCES/MapCoordinates.swift" \
    "$SOURCES/FavoriteLocation.swift" "$SOURCES/AppPreferences.swift" "$SOURCES/PlaceSuggestions.swift" \
    "$SOURCES/AppModel.swift" "$SOURCES/Backend.swift" apps/macos/tests-swift/CoordinateChecks.swift \
    -o .build/coordinate-checks
exec .build/coordinate-checks
