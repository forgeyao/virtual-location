"""Isolated, cancellable download worker; never connects to a device."""
import argparse
from pathlib import Path

from .device import DeviceAdapter

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cache", type=Path)
    DeviceAdapter.download_ddi(parser.parse_args().cache)
