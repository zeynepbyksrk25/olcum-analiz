import multiprocessing
import sys

from olcum.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # paketli exe'de paralel toplu rapor için
    sys.exit(main())
