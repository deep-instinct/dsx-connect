import multiprocessing
from sample_collector_app.desktop import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
